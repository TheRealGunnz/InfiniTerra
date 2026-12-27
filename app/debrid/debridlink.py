"""Debrid-Link — https://debrid-link.com/api/v2 (Bearer key).
Responses are {success, value}. The cache-check endpoint was removed, so
streams show as uncached; a cached magnet comes back at 100% when added.
Resolve: POST /seedbox/add {url} -> files[].downloadUrl (signed link)."""

import asyncio

from .base import CachedFile, DebridService, api_json, magnet_of, pick_file

_BASE = "https://debrid-link.com/api/v2"


class DebridLinkService(DebridService):
    name = "debridlink"
    short = "DL"
    supports_cache_check = False

    async def _api(self, client, method, path, **kw):
        """The `value`, or None on any failure."""
        _, d = await api_json(
            client, method, f"{_BASE}{path}",
            headers={"Authorization": f"Bearer {self.api_key}"}, **kw)
        return d.get("value") if isinstance(d, dict) and d.get("success") else None

    async def validate_key(self, client) -> bool:
        return bool(await self._api(client, "GET", "/account/infos"))

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        torrent = _one(await self._api(client, "POST", "/seedbox/add",
                                       json={"url": magnet_of(info_hash)}))
        tid = torrent.get("id")
        if not tid:
            return None
        for wait in (1, 2, 0):
            if torrent.get("downloadPercent") == 100 and torrent.get("files"):
                break
            if not wait:
                return None
            await asyncio.sleep(wait)
            torrent = _one(await self._api(client, "GET", "/seedbox/list",
                                           params={"ids": tid}))
        files = [CachedFile(None, f.get("name"), f.get("size"),
                            f.get("downloadUrl"))
                 for f in torrent["files"] if isinstance(f, dict)]
        target = pick_file(files, file_idx, season, episode)
        return target.link if target and target.link else None


def _one(value) -> dict:
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else {}
