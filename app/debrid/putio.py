"""put.io — https://api.put.io/v2 (Bearer OAuth token).
No instant-availability API → optimistic resolve like Real-Debrid:
transfers/add -> poll status -> files/list (recursive folders) -> files/{id}/url."""

import asyncio

import httpx

from .base import CachedFile, DebridService, jdict, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://api.put.io/v2"


# SEEDING comes after the download has finished
_DONE = ("COMPLETED", "SEEDING")


class PutioService(DebridService):
    name = "putio"
    short = "P.IO"
    supports_cache_check = False

    def _h(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/account/info", headers=self._h())
            return r.status_code == 200 and bool(jdict(r).get("info") or jdict(r).get("username"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        magnet = f"magnet:?xt=urn:btih:{info_hash}"
        transfer = await self._add(client, magnet) or {}
        tid = transfer.get("id")
        if not tid:
            transfer = await self._find_by_hash(client, info_hash) or {}
            tid = transfer.get("id")
        if not tid:
            return None
        for _ in range(20):
            if transfer.get("status") in _DONE and transfer.get("file_id"):
                break
            await asyncio.sleep(1.5)
            transfer = await self._get_transfer(client, tid)
            if not transfer or transfer.get("status") in ("ERROR", "STALLED"):
                return None
        if not transfer or transfer.get("status") not in _DONE:
            return None
        root = transfer.get("file_id")
        files = await self._files(client, root)
        target = pick_file(files, file_idx, season, episode)
        if not target or not target.file_id:
            return None
        try:
            r = await bounded_get(client, f"{_BASE}/files/{target.file_id}/url",
                                 headers=self._h())
            return jdict(r).get("url")
        except (httpx.HTTPError, ValueError):
            return None

    async def _add(self, client, magnet):
        try:
            r = await client.post(f"{_BASE}/transfers/add",
                                  data={"url": magnet}, headers=self._h())
            d = jdict(r)
            return d.get("transfer") or (d.get("result") or {}).get("transfer") or {}
        except (httpx.HTTPError, ValueError):
            return None

    async def _find_by_hash(self, client, info_hash):
        try:
            r = await bounded_get(client, f"{_BASE}/transfers/list", headers=self._h())
            for t in jdict(r).get("transfers") or []:
                if info_hash.lower() == str(t.get("hash") or "").lower() \
                        or info_hash.lower() in str(t.get("source") or "").lower():
                    return t
        except (httpx.HTTPError, ValueError):
            pass
        return None

    async def _get_transfer(self, client, tid):
        try:
            r = await bounded_get(client, f"{_BASE}/transfers/{tid}", headers=self._h())
            d = jdict(r)
            return d.get("transfer") or d.get("result") or {}
        except (httpx.HTTPError, ValueError):
            return None

    async def _files(self, client, folder_id, depth=0) -> list[CachedFile]:
        if depth > 3 or folder_id is None:
            return []
        if depth == 0:
            try:
                r = await bounded_get(client, f"{_BASE}/files/{folder_id}",
                                     headers=self._h())
                node = jdict(r).get("file") or {}
                if node and (node.get("file_type") or "").upper() not in (
                        "FOLDER", "DIRECTORY"):
                    return [CachedFile(node.get("id"), node.get("name"),
                                       node.get("size"))]
            except (httpx.HTTPError, ValueError):
                pass
        try:
            r = await bounded_get(client, f"{_BASE}/files/list",
                                 params={"parent_id": folder_id}, headers=self._h())
            d = jdict(r)
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for f in d.get("files") or d.get("result") or []:
            if not isinstance(f, dict):
                continue
            ftype = (f.get("file_type") or "").upper()
            if ftype in ("FOLDER", "DIRECTORY"):
                out += await self._files(client, f.get("id"), depth + 1)
            elif ftype in ("VIDEO", "AUDIO") or "." in (f.get("name") or ""):
                out.append(CachedFile(f.get("id"), f.get("name"), f.get("size")))
        return out
