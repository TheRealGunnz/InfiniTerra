"""YTS — movies only. query_term accepts an imdb code directly."""

import httpx

from .base import Scraper, Torrent, parse_size
from ..urlvalidate import bounded_get


class YTSScraper(Scraper):
    by_id = "imdb"   # by IMDb ID when there is one, otherwise by the query
    name = "yts"
    supports = {"movie"}

    _MIRRORS = ["https://yts.mx", "https://yts.lt", "https://yts.rs"]

    def __init__(self, base_url: str = "https://yts.mx"):
        self.mirrors = [base_url.rstrip("/")] + [
            m for m in self._MIRRORS if m != base_url.rstrip("/")
        ]

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type != "movie":
            return []
        term = imdb_id or query
        movies = []
        for base in self.mirrors:
            try:
                r = await bounded_get(client, 
                    f"{base}/api/v2/list_movies.json",
                    params={"query_term": term, "limit": 20, "sort_by": "seeds"},
                    timeout=6.0,
                )
                r.raise_for_status()
                movies = (r.json().get("data") or {}).get("movies") or []
                if movies:
                    break
            except (httpx.HTTPError, ValueError):
                continue
        if not movies:
            return []

        out = []
        for mv in movies:
            title = mv.get("title_long") or mv.get("title") or ""
            for t in mv.get("torrents") or []:
                h = (t.get("hash") or "").lower()
                if not h:
                    continue
                synth = f"{title} {t.get('quality','')} {t.get('type','')} YTS"
                out.append(Torrent(
                    info_hash=h,
                    title=synth,
                    size=parse_size(t.get("size")),
                    seeders=t.get("seeds"),
                    tracker="yts",
                    magnet=t.get("url"),
                    posted=t.get("date_uploaded_unix"),
                ))
        return out
