"""Debrider — https://debrider.app/api/v1 (Bearer apikey).
Cache check: POST /link/dlookup {data: [magnets]} -> result[] in the same
order, each {cached, hash, files: [{name, size, download_link}]}.
Resolve: the lookup's download_link, else POST /tasks -> GET /tasks/{id}."""

import asyncio

from .base import (CachedFile, DebridService, api_json, base_name, magnet_of,
                   pick_file)

_BASE = "https://debrider.app/api/v1"


class DebriderService(DebridService):
    name = "debrider"
    short = "DR"
    supports_cache_check = True
    cache_chunk = 50

    async def _api(self, client, method, path, **kw):
        status, d = await api_json(
            client, method, f"{_BASE}{path}",
            headers={"Authorization": f"Bearer {self.api_key}"}, **kw)
        return d if 200 <= status < 300 and isinstance(d, dict) else {}

    async def validate_key(self, client) -> bool:
        return bool((await self._api(client, "GET", "/account")).get("id"))

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            res = await self._lookup(client, chunk)
            for h, item in zip(chunk, res):
                if isinstance(item, dict) and item.get("cached"):
                    out[h.lower()] = _files(item)
        return out

    async def _lookup(self, client, hashes) -> list:
        d = await self._api(client, "POST", "/link/dlookup",
                            json={"data": [magnet_of(h) for h in hashes]})
        return d.get("result") or []

    async def resolve(self, client, info_hash, file_idx, season, episode):
        found = await self._lookup(client, [info_hash])
        if found and isinstance(found[0], dict) and found[0].get("cached"):
            target = pick_file(_files(found[0]), file_idx, season, episode)
            if target and target.link:
                return target.link
        d = await self._api(client, "POST", "/tasks",
                            json={"type": "magnet", "data": magnet_of(info_hash)})
        task = d.get("data") or {}
        tid = task.get("id")
        if not tid:
            return None
        for wait in (1, 2, 2, 0):
            if task.get("status") == "completed":
                target = pick_file(_files(task), file_idx, season, episode)
                if target and target.link:
                    return target.link
            if task.get("status") == "error" or not wait:
                return None
            await asyncio.sleep(wait)
            task = await self._api(client, "GET", f"/tasks/{tid}")
        return None


def _files(item: dict) -> list[CachedFile]:
    return [CachedFile(None, base_name(f.get("name")), f.get("size"),
                       f.get("download_link"))
            for f in item.get("files") or [] if isinstance(f, dict)]
