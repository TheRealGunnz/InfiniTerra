
import httpx

from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

_BASE = "https://api.alldebrid.com/v4.1"
_AGENT = "infiniterra"

class AllDebridService(DebridService):
    name = "alldebrid"
    short = "AD"
    supports_cache_check = True
    cache_chunk = 50

    def _p(self, extra=None):
        p = {"agent": _AGENT, "apikey": self.api_key}
        p.update(extra or {})
        return p

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{_BASE}/user", params=self._p())
            d = r.json()
            return d.get("status") == "success" and bool(d.get("data", {}).get("user"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            try:
                r = await client.post(
                    f"{_BASE}/magnet/upload", params=self._p(),
                    data={"magnets[]": [f"magnet:?xt=urn:btih:{h}" for h in chunk]})
                data = r.json().get("data", {})
            except (httpx.HTTPError, ValueError):
                continue
            for m in data.get("magnets") or []:
                if not (m.get("ready") or m.get("instant")):
                    continue
                h = (m.get("hash") or _hash_from(m.get("magnet")) or "").lower()
                if h:
                    out[h] = []
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        magnet = f"magnet:?xt=urn:btih:{info_hash}"
        try:
            r = await client.post(f"{_BASE}/magnet/upload",
                                  params=self._p(),
                                  data={"magnets[]": magnet})
            mags = (r.json().get("data") or {}).get("magnets") or []
            mid = mags[0].get("id") if mags else None
        except (httpx.HTTPError, ValueError, IndexError):
            return None
        if mid is None:
            return None
        self._up[info_hash.lower()] = mid
        try:
            r = await bounded_get(client, f"{_BASE}/magnet/status", params=self._p({"id": mid}))
            mag = (r.json().get("data") or {}).get("magnets") or {}
        except (httpx.HTTPError, ValueError):
            return None
        if mag.get("statusCode") != 4:
            return None
        files = [CachedFile(None, f.get("n"), f.get("s"), f.get("l"))
                 for f in _flatten(mag.get("files") or [])]
        target = pick_file(files, file_idx, season, episode)
        if not target or not target.link:
            return None
        try:
            r = await bounded_get(client, f"{_BASE}/link/unlock",
                                 params=self._p({"link": target.link}))
            d = r.json()
            if d.get("status") != "success":
                return None
            return (d.get("data") or {}).get("link")
        except (httpx.HTTPError, ValueError):
            return None

def _flatten(nodes):
    out = []
    for n in nodes or []:
        if n.get("e"):
            out += _flatten(n["e"])
        else:
            out.append(n)
    return out

def _hash_from(magnet: str | None) -> str | None:
    if not magnet:
        return None
    import re
    m = re.search(r"xt=urn:btih:([a-fA-F0-9]{40})", magnet)
    return m.group(1) if m else None
