"""Seedr — https://www.seedr.cc/docs/api/rest/v1/ (HTTP basic auth with the
account's email and password, premium plans only). The key field holds
"email:password". No cache check.
Resolve: POST /transfer/magnet -> poll GET /transfer/{id} (101% = moved to a
folder) -> walk GET /folder/{id} -> GET /file/{id} redirects to the CDN."""

import asyncio

import httpx

from ..cache import TTLCache
from ..crypto import cache_key
from .base import CachedFile, DebridService, api_json, magnet_of, pick_file

_BASE = "https://www.seedr.cc/rest"
# account+hash -> transfer title, so a replay does not add the torrent again
_ADDED = TTLCache(ttl=24 * 3600, maxsize=2048)


class SeedrService(DebridService):
    name = "seedr"
    short = "SR"
    supports_cache_check = False

    def _auth(self):
        user, _, password = self.api_key.partition(":")
        return httpx.BasicAuth(user, password)

    async def _api(self, client, method, path, **kw) -> dict:
        status, d = await api_json(client, method, f"{_BASE}{path}",
                                   auth=self._auth(), **kw)
        ok = 200 <= status < 300 and isinstance(d, dict)
        return d if ok and d.get("result") is not False else {}

    async def validate_key(self, client) -> bool:
        return ":" in self.api_key and bool(
            await self._api(client, "GET", "/user"))

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        memo = cache_key(self.api_key, info_hash.lower())
        title = _ADDED.get(memo)
        files = await self._files(client, title) if title else []
        if not files:
            d = await self._api(client, "POST", "/transfer/magnet",
                                data={"magnet": magnet_of(info_hash)})
            tid = d.get("user_torrent_id") or d.get("id")
            title = d.get("title") or d.get("name")
            if not tid:
                return None
            for _ in range(10):
                t = await self._api(client, "GET", f"/transfer/{tid}")
                title = t.get("title") or t.get("name") or title
                files = await self._files(client, title) if title else []
                if files:
                    break
                await asyncio.sleep(1.5)
            if not files:
                return None
            _ADDED[memo] = title
        target = pick_file(files, file_idx, season, episode)
        return await self._link(client, target.file_id) if target else None

    async def _files(self, client, title) -> list[CachedFile]:
        root = await self._api(client, "GET", "/folder")
        for f in root.get("folders") or []:
            if (f.get("name") or f.get("fullname")) == title:
                return await self._walk(client, f.get("id"))
        return [CachedFile(f.get("id"), f.get("name"), f.get("size"))
                for f in root.get("files") or [] if f.get("name") == title]

    async def _walk(self, client, folder_id, depth=0) -> list[CachedFile]:
        if folder_id is None or depth > 3:
            return []
        d = await self._api(client, "GET", f"/folder/{folder_id}")
        out = [CachedFile(f.get("id"), f.get("name"), f.get("size"))
               for f in d.get("files") or []]
        for sub in d.get("folders") or []:
            out += await self._walk(client, sub.get("id"), depth + 1)
        return out

    async def _link(self, client, file_id) -> str | None:
        """Only a redirect is usable: the endpoint itself needs the account
        password, which must not be handed to the player."""
        try:
            async with client.stream("GET", f"{_BASE}/file/{file_id}",
                                     auth=self._auth(),
                                     follow_redirects=False) as r:
                loc = r.headers.get("location")
                return loc if r.is_redirect and loc and \
                    loc.startswith("https://") else None
        except httpx.HTTPError:
            return None
