"""Offcloud — https://offcloud.com/api (Bearer apikey).
Cache check: POST /api/cache/info {urls, includeFiles} -> [{cached, files}]
in the same order.
Resolve: POST /api/cloud {url} -> {requestId, status} ->
GET /api/cloud/explore/{rid}?format=detailed -> {files: [{path, size, url}]}."""

import asyncio

from .base import (CachedFile, DebridService, api_json, base_name, magnet_of,
                   pick_file)

_BASE = "https://offcloud.com/api"


class OffcloudService(DebridService):
    name = "offcloud"
    short = "OC"
    supports_cache_check = True
    cache_chunk = 100

    async def _api(self, client, method, path, **kw):
        status, d = await api_json(
            client, method, f"{_BASE}{path}",
            headers={"Authorization": f"Bearer {self.api_key}"}, **kw)
        return d if 200 <= status < 300 else None

    async def validate_key(self, client) -> bool:
        d = await self._api(client, "GET", "/account/info")
        return isinstance(d, dict) and bool(d.get("user_id"))

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            res = await self._api(client, "POST", "/cache/info",
                                  json={"urls": [magnet_of(h) for h in chunk],
                                        "includeFiles": True})
            for h, item in zip(chunk, res if isinstance(res, list) else []):
                if isinstance(item, dict) and item.get("cached"):
                    out[h.lower()] = [
                        CachedFile(None, f.get("filename"), None)
                        for f in item.get("files") or [] if isinstance(f, dict)]
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        res = await self._api(client, "POST", "/cloud",
                              json={"url": magnet_of(info_hash)})
        rid = res.get("requestId") if isinstance(res, dict) else None
        if not rid:
            return None
        status = res.get("status")
        for wait in (1, 2, 0):
            if status == "downloaded":
                break
            if status in ("error", "canceled") or not wait:
                return None
            await asyncio.sleep(wait)
            st = await self._api(client, "POST", "/cloud/status",
                                 json={"requestId": rid})
            st = st.get("status") if isinstance(st, dict) else None
            status = st.get("status") if isinstance(st, dict) else st
        res = await self._api(client, "GET", f"/cloud/explore/{rid}",
                              params={"format": "detailed"})
        rows = res.get("files") if isinstance(res, dict) else res
        files = []
        for f in rows or []:
            if isinstance(f, str):
                files.append(CachedFile(None, base_name(f), None, f))
            elif isinstance(f, dict) and f.get("url"):
                files.append(CachedFile(None, base_name(f.get("path") or f.get("name")),
                                        f.get("size"), f["url"]))
        target = pick_file(files, file_idx, season, episode)
        return target.link if target else None
