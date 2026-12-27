"""StremThru — one API in front of many debrid stores
(https://github.com/MunifTanjim/stremthru). Its shared cache also knows
about Real-Debrid, AllDebrid and Debrid-Link, which have no cache check of
their own any more.

Endpoints, all under {host}/v0/store, all answering {"data": ...}:
  GET  /user                     account
  GET  /magnets/check?magnet=    comma-separated hashes -> items[]
  GET  /magnets?limit&offset     the account's magnets -> items[]
  GET  /magnets/{id}             one magnet with its files
  POST /magnets {magnet}         add
  POST /link/generate {link}     direct link
Headers: X-StremThru-Store-Name + X-StremThru-Store-Authorization."""

import asyncio
from urllib.parse import quote, urlparse

from ..settings import get_settings
from ..urlvalidate import url_allowed
from .base import CachedFile, DebridService, api_json, magnet_of, pick_file

_STORE_BADGES = {
    "torbox": "TB", "realdebrid": "RD", "alldebrid": "AD", "premiumize": "PM",
    "debridlink": "DL", "offcloud": "OC", "pikpak": "PK", "easydebrid": "ED",
    "debrider": "DR", "torrin": "TR",
}
_READY = ("cached", "downloaded")
_FAILED = ("failed", "invalid")


class StremThruService(DebridService):
    name = "stremthru"
    short = "ST"
    supports_cache_check = True
    cache_chunk = 100

    def __init__(self, api_key: str, store_name: str | None = None,
                 base_url: str | None = None, trusted_url: str | None = None):
        super().__init__(api_key)
        self.store_name = store_name or "torbox"
        self.short = _STORE_BADGES.get(self.store_name, "ST")
        # the operator's own default may be a LAN address; a user's may not
        self._trusted = not base_url
        self.base_url = (base_url or trusted_url
                         or get_settings().stremthru_url).rstrip("/")
        u = urlparse(self.base_url)
        if u.scheme not in ("http", "https") or not u.hostname \
                or u.username or u.password:
            raise ValueError("bad service URL")

    def _h(self) -> dict:
        return {
            "X-StremThru-Store-Name": self.store_name,
            "X-StremThru-Store-Authorization": f"Bearer {self.api_key}",
        }

    async def _api(self, client, method, path, **kw) -> dict:
        if not self._trusted and not await url_allowed(self.base_url):
            raise ValueError("stremthru URL blocked")
        status, d = await api_json(client, method,
                                   f"{self.base_url}/v0/store{path}",
                                   headers=self._h(), **kw)
        data = d.get("data") if 200 <= status < 300 and isinstance(d, dict) \
            else None
        return data if isinstance(data, dict) else {}

    async def validate_key(self, client) -> bool:
        user = await self._api(client, "GET", "/user")
        return bool(user.get("id") or user.get("email"))

    async def check_cached(self, client, hashes):
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            data = await self._api(client, "GET", "/magnets/check",
                                   params={"magnet": ",".join(chunk)})
            for item in data.get("items") or []:
                if item.get("status") == "cached" and item.get("hash"):
                    out[item["hash"].lower()] = _files(item)
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        magnet = None
        mid = await self._find_magnet(client, info_hash)
        if not mid:
            magnet = await self._api(client, "POST", "/magnets",
                                     json={"magnet": magnet_of(info_hash)})
            mid = magnet.get("id")
        if not mid:
            return None
        for wait in (1, 2, 2, 0):
            if not (magnet and magnet.get("status") in _READY
                    and magnet.get("files")):
                magnet = await self._api(client, "GET",
                                         f"/magnets/{quote(str(mid), safe='')}")
            if magnet.get("status") in _READY and magnet.get("files"):
                break
            if magnet.get("status") in _FAILED or not wait:
                return None
            await asyncio.sleep(wait)
        target = pick_file(_files(magnet), file_idx, season, episode)
        if not target or not target.link:
            return None
        gen = await self._api(client, "POST", "/link/generate",
                              json={"link": target.link})
        return gen.get("link")

    async def _find_magnet(self, client, info_hash) -> str | None:
        data = await self._api(client, "GET", "/magnets",
                               params={"limit": 500, "offset": 0})
        for m in data.get("items") or []:
            if (m.get("hash") or "").lower() == info_hash.lower() \
                    and m.get("status") not in _FAILED:
                return m.get("id")
        return None


class PikPakService(StremThruService):
    """PikPak has no public API, so it goes through StremThru. The key field
    holds "email:password"."""
    name = "pikpak"

    def __init__(self, api_key: str, base_url: str | None = None):
        super().__init__(api_key, store_name="pikpak", base_url=base_url)


def _files(item: dict) -> list[CachedFile]:
    # index -1 means the store does not know the torrent order
    return [CachedFile(f["index"] if (f.get("index") or 0) >= 0
                       and f.get("index") is not None else None,
                       f.get("name"), f.get("size"), f.get("link"))
            for f in item.get("files") or [] if isinstance(f, dict)]
