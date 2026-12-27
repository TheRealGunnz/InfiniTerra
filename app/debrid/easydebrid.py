"""EasyDebrid — https://easydebrid.com/api/v1 (Bearer apikey).
Cache check: POST /link/lookupdetails {urls} -> result[] in the same order,
each {cached, files: [{name, size, folder}]}.
Resolve: POST /link/generate {url} -> files[{filename, directory, size, url}]
(cached magnets only)."""

from .base import CachedFile, DebridService, api_json, magnet_of, pick_file

_BASE = "https://easydebrid.com/api/v1"


class EasyDebridService(DebridService):
    name = "easydebrid"
    short = "ED"
    supports_cache_check = True
    cache_chunk = 100

    async def _api(self, client, method, path, **kw) -> dict:
        # without Accept: application/json a bad key answers with a login page
        status, d = await api_json(
            client, method, f"{_BASE}{path}",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Accept": "application/json"}, **kw)
        return d if 200 <= status < 300 and isinstance(d, dict) else {}

    async def validate_key(self, client) -> bool:
        return bool((await self._api(client, "GET", "/user/details")).get("id"))

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            d = await self._api(client, "POST", "/link/lookupdetails",
                                json={"urls": [magnet_of(h) for h in chunk]})
            for h, item in zip(chunk, d.get("result") or []):
                if isinstance(item, dict) and item.get("cached"):
                    out[h.lower()] = [
                        CachedFile(None, f.get("name"), f.get("size"))
                        for f in item.get("files") or [] if isinstance(f, dict)]
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        d = await self._api(client, "POST", "/link/generate",
                            json={"url": magnet_of(info_hash)})
        files = [CachedFile(None, f.get("filename"), f.get("size"), f.get("url"))
                 for f in d.get("files") or [] if isinstance(f, dict)]
        target = pick_file(files, file_idx, season, episode)
        return target.link if target else None
