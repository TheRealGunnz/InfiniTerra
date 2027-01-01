"""Knaben meta-indexer — aggregates 1337x, TPB, TGx, Nyaa, RuTracker etc.
Public API, no key. https://knaben.org/api/v2/ — keep ~0.5 rps polite."""

import httpx

from ..parsing.adult import adult_category
from .base import Scraper, Torrent
from ..urlvalidate import bounded_get


class KnabenScraper(Scraper):
    name = "knaben"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        params = {
            "q": query,
            "sf": "title",
            "o": "seeders",
            "d": "desc",
            "s": 150,
        }
        try:
            r = await bounded_get(client, f"{self.base_url}/v2/search", params=params)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []

        items = data.get("results") or data.get("hits") or (data if isinstance(data, list) else [])
        out = []
        for it in items:
            h = (it.get("hash") or it.get("infoHash") or "").lower()
            if not h:
                continue
            out.append(Torrent(
                info_hash=h,
                title=it.get("title") or it.get("name") or "",
                size=it.get("bytes") or it.get("size"),
                seeders=it.get("seeders"),
                tracker=it.get("tracker") or "knaben",
                magnet=it.get("magnetUrl") or it.get("magnet"),
                posted=it.get("date"),
                adult=adult_category(it.get("category")) or any(
                    5_000_000 <= int(c) < 6_000_000 for c in it.get("categoryId") or []
                    if str(c).isdigit()),
            ))
        return out
