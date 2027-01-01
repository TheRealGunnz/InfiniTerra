"""TheRarBg (RARBG successor) — public JSON API + per-imdb lookup.
https://therarbg.com/developers/ — anon ~30 req/min."""

import httpx

from ..parsing.adult import adult_category
from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get


class TheRarBgScraper(Scraper):
    name = "therarbg"

    def __init__(self, base_url: str = "https://therarbg.com"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        out = []
        urls = []
        if imdb_id:
            urls.append((f"{self.base_url}/api/v1/title/{imdb_id}/", None))
        urls.append((f"{self.base_url}/api/v1/search/", {"q": query, "sort": "seeders"}))

        for url, params in urls:
            try:
                r = await bounded_get(client, url, params=params)
                if r.status_code != 200:
                    continue
                data = r.json()
            except (httpx.HTTPError, ValueError):
                continue
            items = (
                data.get("data") or data.get("results") or data.get("items")
                if isinstance(data, dict) else data
            ) or []
            for it in items:
                magnet = it.get("magnet") or it.get("magnet_url") or it.get("magnetUrl")
                h = (it.get("hash") or it.get("info_hash") or it.get("infoHash")
                     or hash_from_magnet(magnet) or "").lower()
                if not h:
                    continue
                try:
                    seeders = int(it.get("seeders", it.get("seeds", 0)) or 0)
                except (TypeError, ValueError):
                    seeders = None
                out.append(Torrent(
                    info_hash=h,
                    title=it.get("name") or it.get("n") or it.get("title") or "",
                    adult=adult_category(it.get("c") or it.get("category")),
                    size=parse_size(it.get("size") or it.get("size_bytes")),
                    seeders=seeders,
                    tracker="therarbg",
                    magnet=magnet,
                    posted=it.get("timestamp") or it.get("added") or it.get("date"),
                ))
            if out:
                break
        return out
