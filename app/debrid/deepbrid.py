
import asyncio

import httpx

from .base import DebridService
from ..urlvalidate import bounded_get

_BASE = "https://www.deepbrid.com/api/v1"
_DONE = ("downloaded", "finished", "done")
_DEAD = ("error", "deleted")

class DeepbridService(DebridService):
    name = "deepbrid"
    short = "DB"
    supports_cache_check = False

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/user", headers=self._h())
            d = r.json()
            return r.status_code == 200 and bool(d.get("email") or d.get("username"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        tid = await self._add(client, info_hash)
        if tid is None:
            tid = await self._find_id(client)
            if tid is None:
                return None
        for _ in range(20):
            info = await self._info(client, tid)
            if not info:
                return None
            st = str(info.get("status") or "").lower()
            if st in _DONE:
                links = info.get("links") or []
                if not links:
                    return None
                idx = file_idx if isinstance(file_idx, int) else None
                if idx is not None and 0 <= idx < len(links):
                    return links[idx]
                return links[0]
            if st in _DEAD:
                return None
            await asyncio.sleep(1.5)
        return None

    async def _add(self, client, info_hash):
        try:
            r = await client.post(f"{_BASE}/torrents/add",
                                  data={"magnet": f"magnet:?xt=urn:btih:{info_hash}"},
                                  headers=self._h())
            d = r.json()
            if d.get("error") == 2:
                return None
            return d.get("id") or (d.get("torrent") or {}).get("id")
        except (httpx.HTTPError, ValueError):
            return None

    async def _find_id(self, client):
        try:
            r = await bounded_get(client, f"{_BASE}/torrents/info", headers=self._h())
            d = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        best = None
        for v in (d or {}).values():
            if isinstance(v, dict) and v.get("id"):
                best = v.get("id")
        return best

    async def _info(self, client, tid):
        try:
            r = await bounded_get(client, f"{_BASE}/torrents/info",
                                 params={"id": tid}, headers=self._h())
            d = r.json()
            if isinstance(d, dict) and d.get("id") is None:
                for v in d.values():
                    if isinstance(v, dict) and str(v.get("id")) == str(tid):
                        return v
                return d if d.get("status") else None
            return d
        except (httpx.HTTPError, ValueError):
            return None
