
import httpx

from .base import CachedFile, DebridService, pick_file
from ..urlvalidate import bounded_get

class RealDebridService(DebridService):
    name = "realdebrid"
    short = "RD"
    supports_cache_check = False
    API = "https://api.real-debrid.com/rest/1.0"

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{self.API}/user", headers=self._h())
            return r.status_code == 200 and bool(r.json().get("id"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        tid = await self._find_torrent(client, info_hash)
        if not tid:
            tid = await self._add_magnet(client, info_hash)
        if not tid:
            return None

        ok = await self._post(
            client, f"{self.API}/torrents/selectFiles/{tid}", {"files": "all"}
        )
        if ok is None:
            return None

        info = await self._get(client, f"{self.API}/torrents/info/{tid}")
        if not info:
            return None
        if info.get("status") != "downloaded":
            return None

        selected = [f for f in (info.get("files") or []) if f.get("selected")]
        links = info.get("links") or []
        if not selected or not links:
            return None

        cfiles = [CachedFile(f.get("id"), f.get("path"), f.get("bytes")) for f in selected]
        target = pick_file(cfiles, file_idx, season, episode)
        if not target:
            return None
        pos = cfiles.index(target)
        if pos >= len(links):
            return None

        dl = await self._post(client, f"{self.API}/unrestrict/link", {"link": links[pos]})
        if not dl:
            return None
        return dl.get("download")

    async def _find_torrent(self, client, info_hash) -> str | None:
        data = await self._get(client, f"{self.API}/torrents", {"limit": 100})
        if not isinstance(data, list):
            return None
        for t in data:
            if (t.get("hash") or "").lower() == info_hash.lower():
                return t.get("id")
        return None

    async def _add_magnet(self, client, info_hash) -> str | None:
        magnet = f"magnet:?xt=urn:btih:{info_hash}"
        data = await self._post(client, f"{self.API}/torrents/addMagnet", {"magnet": magnet})
        if not data:
            return None
        return data.get("id")

    async def _get(self, client, url, params=None):
        try:
            r = await bounded_get(client, url, params=params, headers=self._h())
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            return None

    async def _post(self, client, url, form):
        try:
            r = await client.post(url, data=form, headers=self._h())
            if r.status_code >= 400:
                return None
            data = r.json() if r.content else {}
            if data.get("error_code") == 31:
                return {}
            return None if data.get("error") else data
        except (httpx.HTTPError, ValueError):
            return None
