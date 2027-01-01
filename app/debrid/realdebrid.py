"""Real-Debrid — https://api.real-debrid.com/rest/1.0
NOTE: /torrents/instantAvailability was removed Nov 2024. There is no
cache-check API anymore — supports_cache_check=False and we resolve
optimistically at click time (a cached magnet flips to 'downloaded' instantly)."""

import asyncio

import httpx

from .base import CachedFile, DebridService, jdict, pick_file
from .stremthru import StremThruService
from ..urlvalidate import bounded_get


_DEAD = ("error", "magnet_error", "virus", "dead")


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
            return r.status_code == 200 and bool(jdict(r).get("id"))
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

        # a just-added magnet needs a moment before its files can be selected,
        # and a cached one a moment more to become "downloaded"
        info, chosen = None, False
        for wait in (0.5, 1, 1.5, 2, 0):
            info = await self._get(client, f"{self.API}/torrents/info/{tid}")
            if not isinstance(info, dict) or not info:
                return None
            status = info.get("status")
            if status == "downloaded":
                break
            if status in _DEAD or not wait:
                return None
            if status == "waiting_files_selection" and not chosen:
                if await self._post(
                        client, f"{self.API}/torrents/selectFiles/{tid}",
                        {"files": "all"}) is None:
                    return None
                chosen = True
            await asyncio.sleep(wait)

        selected = [f for f in (info.get("files") or []) if f.get("selected")]
        links = info.get("links") or []
        if not selected or not links:
            return None

        # RD numbers files from 1, torrent indexes start at 0
        cfiles = [CachedFile((f.get("id") or 0) - 1, f.get("path"), f.get("bytes"))
                  for f in selected]
        target = pick_file(cfiles, file_idx, season, episode)
        if not target:
            return None
        pos = cfiles.index(target)
        if len(links) != len(selected):
            # RD packed the files together, so links no longer match files
            return None

        dl = await self._post(client, f"{self.API}/unrestrict/link", {"link": links[pos]})
        if not dl:
            return None
        return dl.get("download")

    async def progress(self, client, info_hash):
        tid = await self._find_torrent(client, info_hash)
        t = await self._get(client, f"{self.API}/torrents/info/{tid}") if tid else None
        if not isinstance(t, dict):
            return None
        status = t.get("status")
        if status in ("magnet_conversion", "waiting_files_selection", "queued"):
            return {"state": "queued", "percent": None, "eta": None}
        if status not in ("downloading", "compressing", "uploading"):
            return None
        try:
            done = float(t.get("progress") or 0)        # 0..100
            speed = float(t.get("speed") or 0)
            left = float(t.get("bytes") or 0) * (1 - done / 100)
        except (TypeError, ValueError):
            return None
        return {"state": "downloading", "percent": done,
                "eta": left / speed if speed > 0 else None}

    async def _find_torrent(self, client, info_hash) -> str | None:
        data = await self._get(client, f"{self.API}/torrents", {"limit": 100})
        if not isinstance(data, list):
            return None
        for t in data:
            if (t.get("hash") or "").lower() == info_hash.lower() \
                    and t.get("status") not in _DEAD:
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
            data = jdict(r) if r.content else {}
            if data.get("error_code") == 31:
                return {}
            return None if data.get("error") else data
        except (httpx.HTTPError, ValueError):
            return None


class RealDebridCachedService(RealDebridService):
    """Real-Debrid, with what's cached looked up in StremThru's shared record
    (the user's choice: the key goes to that server). Everything else, playing
    included, is still asked of Real-Debrid itself."""
    supports_cache_check = True
    # when nothing at all comes back, StremThru may simply be down: results are
    # then shown as not known, not dropped by "cached only" filters
    cache_optional = True

    async def check_cached(self, client, hashes):
        return await StremThruService(self.api_key, store_name="realdebrid") \
            .check_cached(client, hashes)
