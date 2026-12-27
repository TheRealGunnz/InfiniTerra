"""EZTV — series only, imdb_id lookup only (no title search)."""

import httpx

from .base import Scraper, Torrent
from ..urlvalidate import bounded_get


class EZTVScraper(Scraper):
    by_id = True     # looks up by IMDb ID: the query text doesn't matter
    name = "eztv"
    supports = {"series"}

    def __init__(self, base_url: str = "https://eztvx.to"):
        self.base_url = base_url.rstrip("/")

    _MAX_PAGES = 4

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type != "series" or not imdb_id:
            return []
        numeric = imdb_id.lstrip("t")
        if not numeric.isdigit():
            return []

        torrents = []
        for page in range(1, self._MAX_PAGES + 1):
            try:
                r = await bounded_get(client, 
                    f"{self.base_url}/api/get-torrents",
                    params={"imdb_id": numeric, "limit": 100, "page": page},
                )
                r.raise_for_status()
                batch = r.json().get("torrents") or []
            except (httpx.HTTPError, ValueError):
                break
            torrents.extend(batch)
            if season is not None and any(
                int(it.get("season") or -1) == season for it in batch
            ):
                break
            if len(batch) < 100:
                break

        out = []
        for it in torrents:
            h = (it.get("hash") or "").lower()
            if not h:
                continue
            if season is not None and int(it.get("season") or 0) != season:
                continue
            if episode is not None and int(it.get("episode") or 0) != episode:
                continue
            try:
                size = int(it.get("size_bytes", 0))
            except (TypeError, ValueError):
                size = None
            out.append(Torrent(
                info_hash=h,
                title=it.get("title") or it.get("filename") or "",
                size=size,
                seeders=it.get("seeds"),
                tracker="eztv",
                magnet=it.get("magnet_url"),
                posted=it.get("date_released_unix"),
            ))
        return out
