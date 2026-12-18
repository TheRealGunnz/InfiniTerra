
import re

import httpx

from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://debrider.app/api/v1"

class DebriderService(DebridService):
    name = "debrider"
    short = "DR"
    supports_cache_check = True
    cache_chunk = 20

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/account", headers=self._h())
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            magnets = {f"magnet:?xt=urn:btih:{h}": h for h in chunk}
            try:
                r = await client.post(f"{_BASE}/link/lookup",
                                      json={"data": list(magnets)},
                                      headers=self._h())
                res = r.json()
            except (httpx.HTTPError, ValueError):
                continue
            for u in res.get("result") or []:
                h = magnets.get(u) or _hash_from(str(u))
                if h:
                    out[h] = []
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        try:
            r = await client.post(f"{_BASE}/link/generate",
                                  json={"data": f"magnet:?xt=urn:btih:{info_hash}"},
                                  headers=self._h())
            if r.status_code >= 400:
                return None
            res = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        link = res.get("link") or (res.get("data") or {}).get("link")
        if isinstance(link, str) and link.startswith("http"):
            return link
        files = res.get("files") or []
        if files:
            cfiles = [CachedFile(None, f.get("name"), f.get("size"), f.get("link"))
                      for f in files if isinstance(f, dict)]
            target = pick_file(cfiles, file_idx, season, episode)
            if target and target.link:
                return target.link
        return None

def _hash_from(url: str) -> str | None:
    m = re.search(r"xt=urn:btih:([a-fA-F0-9]{40})", url)
    return m.group(1).lower() if m else None
