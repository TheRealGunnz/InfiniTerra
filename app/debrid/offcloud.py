
import httpx

from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://offcloud.com"

class OffcloudService(DebridService):
    name = "offcloud"
    short = "OC"
    supports_cache_check = True
    cache_chunk = 100

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/api/cloud/history", headers=self._h())
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            try:
                r = await client.post(f"{_BASE}/api/cache",
                                      json={"hashes": chunk}, headers=self._h())
                res = r.json()
            except (httpx.HTTPError, ValueError):
                continue
            items = res.get("cachedItems")
            if isinstance(items, list):
                for h in items:
                    out[str(h).lower()] = []
                continue
            result = res.get("result") or res.get("hashes") or {}
            if isinstance(result, dict):
                for h, ok in result.items():
                    if ok:
                        out[h.lower()] = []
            elif isinstance(result, list):
                for it in result:
                    if isinstance(it, dict) and it.get("cached") and it.get("hash"):
                        out[it["hash"].lower()] = []
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        try:
            r = await client.post(f"{_BASE}/api/cloud",
                                  json={"url": f"magnet:?xt=urn:btih:{info_hash}"},
                                  headers=self._h())
            res = r.json()
            rid = res.get("requestId") or (res.get("result") or {}).get("requestId")
            ready = res.get("status") == "downloaded"
        except (httpx.HTTPError, ValueError):
            return None
        if not rid:
            return None
        if not ready:
            try:
                r = await client.post(f"{_BASE}/api/cloud/status",
                                      json={"requestId": rid}, headers=self._h())
                st = r.json().get("status") or r.json().get("result") or {}
                ready = str(st.get("status", "")).lower() in (
                    "downloaded", "finished")
            except (httpx.HTTPError, ValueError):
                return None
        if not ready:
            return None
        try:
            r = await bounded_get(client, f"{_BASE}/api/cloud/explore/{rid}",
                                 headers=self._h())
            body = r.json()
            res = body if isinstance(body, list) else (body.get("result") or [])
        except (httpx.HTTPError, ValueError):
            return None
        files = []
        for i, f in enumerate(res):
            if isinstance(f, str):
                files.append(CachedFile(None, f.rsplit("/", 1)[-1], None, f))
            elif isinstance(f, dict) and (f.get("link") or f.get("url")):
                files.append(CachedFile(None, f.get("name") or "", f.get("size"),
                                        f.get("link") or f.get("url")))
        target = pick_file(files, file_idx, season, episode)
        return target.link if target else None
