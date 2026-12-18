
import httpx

from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://debrid-link.com/api/v2"

class DebridLinkService(DebridService):
    name = "debridlink"
    short = "DL"
    supports_cache_check = True
    cache_chunk = 20

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/account/infos", headers=self._h())
            return r.json().get("result") is True
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        out = {}
        for h in hashes:
            try:
                r = await bounded_get(client, f"{_BASE}/seedbox/cached",
                                     params={"url": f"magnet:?xt=urn:btih:{h}"},
                                     headers=self._h())
                res = r.json()
            except (httpx.HTTPError, ValueError):
                continue
            value = res.get("value")
            if res.get("result") and value:
                out[h] = []
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        try:
            r = await client.post(f"{_BASE}/seedbox/add",
                                  json={"url": f"magnet:?xt=urn:btih:{info_hash}",
                                        "async": True},
                                  headers=self._h())
            res = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        if res.get("error") or not res.get("result"):
            return None
        value = res.get("value") or {}
        seedbox = value.get("seedbox") or value.get("seedboxes") or value
        tid = None
        if isinstance(seedbox, dict):
            tid = seedbox.get("id")
        elif isinstance(seedbox, list) and seedbox:
            tid = seedbox[0].get("id")
        if tid is None:
            return None
        try:
            r = await bounded_get(client, f"{_BASE}/files/{tid}/list", headers=self._h())
            res = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        entries = res.get("value") or []
        files = []
        for f in entries:
            if not isinstance(f, dict):
                continue
            files.append(CachedFile(f.get("id"), f.get("name"),
                                    f.get("size"), f.get("downloadUrl")))
        target = pick_file(files, file_idx, season, episode)
        return target.link if target and target.link else None
