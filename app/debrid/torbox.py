"""TorBox — https://api-docs.torbox.app
Best-in-class instant availability: /torrents/checkcached (batch ~100)."""

import httpx

from .base import CachedFile, DebridService, jdict, pick_file
from ..urlvalidate import bounded_get


class TorboxService(DebridService):
    name = "torbox"
    short = "TB"
    cache_chunk = 100
    API = "https://api.torbox.app/v1/api"

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def validate_key(self, client) -> bool:
        try:
            r = await bounded_get(client, f"{self.API}/user/me", headers=self._h())
            return bool(jdict(r).get("success"))
        except (httpx.HTTPError, ValueError):
            return False

    async def check_cached(self, client, hashes):
        out: dict[str, list[CachedFile] | None] = {}
        for i in range(0, len(hashes), self.cache_chunk):
            chunk = hashes[i:i + self.cache_chunk]
            try:
                r = await bounded_get(client, 
                    f"{self.API}/torrents/checkcached",
                    params={"hash": ",".join(chunk), "format": "object", "list_files": "true"},
                    headers=self._h(),
                )
                r.raise_for_status()
                data = jdict(r).get("data") or {}
            except (httpx.HTTPError, ValueError):
                continue

            if isinstance(data, list):
                for item in data:
                    h = (item.get("hash") or "").lower()
                    if h:
                        out[h] = self._files(item.get("files"))
            else:
                for h, info in data.items():
                    h = h.lower()
                    if info:
                        out[h] = self._files(info.get("files") if isinstance(info, dict) else None)
        return out

    @staticmethod
    def _files(raw) -> list[CachedFile] | None:
        if not raw:
            return None
        return [
            CachedFile(
                f["id"] if f.get("id") is not None else f.get("file_id"),
                f.get("name"),
                f.get("size"),
            )
            for f in raw
        ]

    async def resolve(self, client, info_hash, file_idx, season, episode):
        import logging
        log = logging.getLogger("infiniterra")
        torrent = await self._find_torrent(client, info_hash)
        if not torrent:
            tid = await self._add_magnet(client, info_hash)
            if not tid:
                log.warning("torbox resolve: add_magnet failed hash=%s", info_hash[:12])
                return None
            torrent = await self._find_torrent(client, info_hash, torrent_id=tid)
        if not torrent:
            log.warning("torbox resolve: torrent not found after add hash=%s", info_hash[:12])
            return None

        detail = await self._find_torrent(client, info_hash, torrent_id=torrent.get("id"))
        raw_files = (detail or {}).get("files") or torrent.get("files")
        files = self._files(raw_files) or []
        target = pick_file(files, file_idx, season, episode)
        if not target or target.file_id is None:
            import logging
            logging.getLogger("infiniterra").warning(
                "torbox resolve: no file picked hash=%s idx=%s s=%s e=%s "
                "nfiles=%d sample=%s", info_hash[:12], file_idx, season,
                episode, len(files),
                [(f.file_id, (f.name or "")[:40]) for f in files[:4]])
            return None

        url = await self._request_dl(client, torrent.get("id"), target.file_id)
        if not url:
            log.warning("torbox resolve: requestdl failed hash=%s tid=%s fid=%s state=%s",
                        info_hash[:12], torrent.get("id"), target.file_id,
                        torrent.get("download_state"))
        return url

    async def progress(self, client, info_hash):
        t = await self._find_torrent(client, info_hash)
        if not t:
            try:
                r = await bounded_get(client, f"{self.API}/queued/getqueued",
                                      params={"type": "torrent"}, headers=self._h())
                queued = jdict(r).get("data") or []
            except (httpx.HTTPError, ValueError):
                return None
            hit = any(str(q.get("hash") or "").lower() == info_hash.lower()
                      for q in queued if isinstance(q, dict))
            return {"state": "queued", "percent": None, "eta": None} if hit else None
        state = str(t.get("download_state") or "").lower()
        if t.get("download_finished") or state.startswith(("error", "failed")):
            return None
        try:
            done = float(t.get("progress") or 0)        # 0..1
            speed = float(t.get("download_speed") or 0)
            eta = float(t.get("eta") or 0)
            left = float(t.get("size") or 0) * (1 - done)
        except (TypeError, ValueError):
            return None
        if not 0 < eta < 8_640_000:         # 8640000 is the client's "forever"
            eta = left / speed if speed > 0 else None
        return {"state": "queued" if state.startswith("queued") else "downloading",
                "percent": done * 100, "eta": eta}

    async def _find_torrent(self, client, info_hash, torrent_id=None) -> dict | None:
        try:
            params = {"bypass_cache": "true"}
            if torrent_id:
                params["id"] = torrent_id
            r = await bounded_get(client, f"{self.API}/torrents/mylist", params=params, headers=self._h())
            r.raise_for_status()
            data = jdict(r).get("data") or []
        except (httpx.HTTPError, ValueError):
            return None
        if isinstance(data, dict):
            data = [data]
        for t in data:
            if torrent_id and str(t.get("id")) == str(torrent_id):
                return t
            if (t.get("hash") or "").lower() == info_hash.lower():
                return t
        return None

    async def listing(self, client) -> list:
        try:
            r = await bounded_get(client, f"{self.API}/torrents/mylist", headers=self._h())
            r.raise_for_status()
            data = jdict(r).get("data")
        except (httpx.HTTPError, ValueError):
            return []
        return data if isinstance(data, list) else []

    async def _add_magnet(self, client, info_hash) -> str | None:
        magnet = f"magnet:?xt=urn:btih:{info_hash}"
        try:
            r = await client.post(
                f"{self.API}/torrents/createtorrent",
                headers=self._h(),
                files={"magnet": (None, magnet)},
            )
            r.raise_for_status()
            data = jdict(r).get("data") or {}
            return data.get("torrent_id") or data.get("id")
        except (httpx.HTTPError, ValueError):
            return None

    async def _request_dl(self, client, torrent_id, file_id) -> str | None:
        try:
            r = await bounded_get(client, 
                f"{self.API}/torrents/requestdl",
                params={
                    "token": self.api_key,
                    "torrent_id": torrent_id,
                    "file_id": file_id,
                    "redirect": "false",
                },
                headers=self._h(),
            )
            r.raise_for_status()
            data = jdict(r).get("data")
        except (httpx.HTTPError, ValueError):
            return None
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            return data.get("url") or data.get("link")
        return None
