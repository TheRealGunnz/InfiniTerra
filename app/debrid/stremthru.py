
import httpx

from ..settings import get_settings
from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

_STORE_BADGES = {
    "torbox": "TB", "realdebrid": "RD", "alldebrid": "AD", "premiumize": "PM",
    "debridlink": "DL", "offcloud": "OC", "pikpak": "PK",
}

class StremThruService(DebridService):
    name = "stremthru"
    short = "ST"
    supports_cache_check = True
    cache_chunk = 100

    def __init__(self, api_key: str, store_name: str = "torbox",
                 base_url: str | None = None):
        super().__init__(api_key)
        self.store_name = store_name or "torbox"
        self.short = _STORE_BADGES.get(self.store_name, "ST")
        self.base_url = (base_url or get_settings().stremthru_url).rstrip("/")
        if base_url:
            import ipaddress
            from urllib.parse import urlparse
            u = urlparse(self.base_url)
            if u.scheme not in ("http", "https") or u.username or u.password \
                    or not u.hostname:
                raise ValueError("bad service URL")
            try:
                ip = ipaddress.ip_address(u.hostname)
                if ip.is_private or ip.is_loopback or ip.is_link_local \
                        or ip.is_reserved or ip.is_multicast:
                    raise ValueError("service URL host blocked")
            except ValueError as e:
                if "blocked" in str(e):
                    raise

    def _h(self) -> dict:
        return {
            "X-StremThru-Store-Name": self.store_name,
            "X-StremThru-Store-Authorization": f"Bearer {self.api_key}",
        }

    async def validate_key(self, client) -> bool:
        await self._guard()
        try:
            r = await bounded_get(client, f"{self.base_url}/v0/store/user", headers=self._h())
            return r.status_code == 200 and bool((r.json().get("data") or {}).get("id") or
                                                 (r.json().get("data") or {}).get("email"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        await self._guard()
        out = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            data = await self._get(
                client, "/magnets/check",
                {"magnet": ",".join(f"btih:{h}" for h in chunk)},
            )
            for item in (data.get("items") or []):
                if item.get("status") != "cached":
                    continue
                h = item.get("hash") or item.get("magnet_hash")
                if h and h.startswith("btih:"):
                    h = h[5:]
                files = [
                    CachedFile(f.get("index"), f.get("name"), f.get("size"))
                    for f in (item.get("files") or [])
                    if isinstance(f, dict)
                ]
                if h:
                    out[h.lower()] = files
        return out

    async def resolve(self, client, info_hash, file_idx, season, episode):
        await self._guard()
        magnet_id = await self._find_magnet(client, info_hash)
        if not magnet_id:
            magnet_id = await self._add_magnet(client, info_hash)
        if not magnet_id:
            return None
        info = await self._get(client, f"/magnets/{magnet_id}")
        items = (info or {}).get("items") or ([info] if isinstance(info, dict) else [])
        magnet = items[0] if items else None
        if not magnet or magnet.get("status") not in ("cached", "downloaded"):
            return None
        files = [
            CachedFile(f.get("index"), f.get("name"), f.get("size"), f.get("link"))
            for f in (magnet.get("files") or [])
            if isinstance(f, dict)
        ]
        target = pick_file(files, file_idx, season, episode)
        if not target or not target.link:
            return None
        gen = await self._post(client, "/link/generate", {"link": target.link})
        link = (gen.get("data") or {}).get("link") if gen else None
        return link or (target.link if str(target.link).startswith("http") else None)

    async def _find_magnet(self, client, info_hash) -> str | None:
        await self._guard()
        data = await self._get(client, "/magnets", {"limit": 100, "offset": 0})
        for m in (data or {}).get("items") or []:
            if (m.get("hash") or "").lower() == info_hash.lower():
                return m.get("id")
        return None

    async def _add_magnet(self, client, info_hash) -> str | None:
        await self._guard()
        from ..pipeline import _TRACKERS
        magnet = (f"magnet:?xt=urn:btih:{info_hash}&"
                  + "&".join(f"tr={t}" for t in _TRACKERS))
        data = await self._post(client, "/magnets", {"magnet": magnet})
        item = ((data or {}).get("items") or [None])[0] or (data or {})
        return item.get("id") or item.get("magnet_id")

    _url_checked: bool | None = None

    async def _guard(self) -> None:
        if self._url_checked is None:
            from ..urlvalidate import url_allowed
            self._url_checked = await url_allowed(self.base_url)
        if not self._url_checked:
            raise ValueError("stremthru URL blocked")

    async def _get(self, client, path, params=None):
        await self._guard()
        try:
            r = await bounded_get(client, f"{self.base_url}/v0/store{path}",
                                 params=params, headers=self._h(),
                                 follow_redirects=False)
            r.raise_for_status()
            return r.json().get("data") if isinstance(r.json(), dict) else r.json()
        except (httpx.HTTPError, ValueError):
            return None

    async def _post(self, client, path, payload):
        await self._guard()
        try:
            r = await client.post(f"{self.base_url}/v0/store{path}",
                                  json=payload, headers=self._h(),
                                  follow_redirects=False)
            if r.status_code >= 400:
                return None
            return r.json()
        except (httpx.HTTPError, ValueError):
            return None
