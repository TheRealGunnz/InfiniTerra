"""Deepbrid — https://www.deepbrid.com/api/v1 (Bearer apikey, premium-only).
No instant-availability endpoint -> optimistic adds like RD/putio.
POST /torrents/add -> GET /torrents/info{?id} -> status 'downloaded'
-> links[] ready-to-play urls (ordered per torrent file)."""

import asyncio
import re
from urllib.parse import unquote, urlparse

import httpx

from .base import CachedFile, DebridService, base_name, is_video, jdict, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://www.deepbrid.com/api/v1"
_DONE = ("downloaded",)
_DEAD = ("error", "dead", "magnet_error", "virus")

_FILENAME = re.compile(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", re.I)


class DeepbridService(DebridService):
    name = "deepbrid"
    short = "DB"
    supports_cache_check = False

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/user", headers=self._h())
            d = jdict(r)
            return r.status_code == 200 and bool(d.get("email") or d.get("username"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        before = await self._ids(client)
        tid = await self._add(client, info_hash)
        if tid is None:
            # Torrents carry no hash, so only one that this very call added
            # can be told apart from the rest of the account.
            after = await self._ids(client)
            if before is None or after is None or len(after - before) != 1:
                return None
            tid = (after - before).pop()
        for _ in range(20):
            info = await self._info(client, tid)
            if not info:
                return None
            st = str(info.get("status") or "").lower()
            if st in _DONE:
                links = info.get("links") or []
                if not links:
                    return None
                return await self._pick(client, links, file_idx, season, episode)
            if st in _DEAD:
                return None
            await asyncio.sleep(1.5)
        return None

    async def _add(self, client, info_hash):
        try:
            r = await client.post(f"{_BASE}/torrents/add",
                                  data={"magnet": f"magnet:?xt=urn:btih:{info_hash}"},
                                  headers=self._h())
            d = jdict(r)
            if d.get("error") == 2:
                return None
            return d.get("id") or (d.get("torrent") or {}).get("id")
        except (httpx.HTTPError, ValueError):
            return None

    async def _ids(self, client) -> set[str] | None:
        try:
            r = await bounded_get(client, f"{_BASE}/torrents/info", headers=self._h())
            d = jdict(r)
        except (httpx.HTTPError, ValueError):
            return None
        return {str(v["id"]) for v in (d.values() if isinstance(d, dict) else ())
                if isinstance(v, dict) and v.get("id")}

    async def _pick(self, client, links, file_idx, season, episode):
        """Links come without file names, so ask each one for its name."""
        if len(links) == 1:
            return links[0]

        async def name(link):
            try:
                r = await client.head(link, follow_redirects=False)
                m = _FILENAME.search(r.headers.get("content-disposition") or "")
                return unquote(m.group(1)) if m else \
                    base_name(unquote(urlparse(r.headers.get("location") or "").path))
            except httpx.HTTPError:
                return ""
        names = await asyncio.gather(*(name(link) for link in links[:60]))
        files = [CachedFile(i, n, None, link)
                 for i, (n, link) in enumerate(zip(names, links))]
        if any(is_video(n) for n in names):
            target = pick_file(files, file_idx, season, episode)
            return target.link if target else None
        if file_idx is not None and 0 <= file_idx < len(links):
            return links[file_idx]
        return links[0] if episode is None else None

    async def _info(self, client, tid):
        try:
            r = await bounded_get(client, f"{_BASE}/torrents/info",
                                 params={"id": tid}, headers=self._h())
            d = jdict(r)
            if isinstance(d, dict) and d.get("id") is None:
                for v in d.values():
                    if isinstance(v, dict) and str(v.get("id")) == str(tid):
                        return v
                return d if d.get("status") else None
            return d
        except (httpx.HTTPError, ValueError):
            return None
