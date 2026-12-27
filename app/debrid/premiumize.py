"""Premiumize — https://www.premiumize.me/api (apikey query param).
Instant check: GET /cache/check?items[]={hashes} -> response[] bools.
Resolve: POST /transfer/directdl {src: magnet} -> content[] of
{path, size, link} — only succeeds for cached magnets."""

import httpx

from .base import CachedFile, DebridService, base_name, jdict, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://www.premiumize.me/api"


class PremiumizeService(DebridService):
    name = "premiumize"
    short = "PM"
    supports_cache_check = True
    cache_chunk = 100

    def _p(self, extra=None):
        p = {"apikey": self.api_key}
        p.update(extra or {})
        return p

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/account/info", params=self._p())
            return jdict(r).get("status") == "success"
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            try:
                r = await bounded_get(client, f"{_BASE}/cache/check",
                                     params=self._p({"items[]": chunk}))
                res = jdict(r)
            except (httpx.HTTPError, ValueError):
                continue
            if res.get("status") != "success":
                continue
            for h, ok in zip(chunk, res.get("response") or []):
                if ok:
                    out[h] = []
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        try:
            r = await client.post(f"{_BASE}/transfer/directdl",
                                  params=self._p(),
                                  data={"src": f"magnet:?xt=urn:btih:{info_hash}"})
            res = jdict(r)
        except (httpx.HTTPError, ValueError):
            return None
        if res.get("status") != "success":
            return None
        files: list[CachedFile] = []

        def walk(items):
            seq = items.values() if isinstance(items, dict) else (items or [])
            for f in seq:
                if not isinstance(f, dict):
                    continue
                kids = f.get("children") or f.get("content")
                if f.get("type") == "folder" or (kids and not f.get("link")):
                    walk(kids)
                elif f.get("link"):
                    files.append(CachedFile(
                        None, base_name(f.get("path") or f.get("name")),
                        f.get("size"), f.get("link")))

        walk(res.get("content") or [])
        target = pick_file(files, file_idx, season, episode)
        return target.link if target else None
