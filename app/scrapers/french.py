"""Pepetorrent (portail.pepetorrent.org): the French catalogue that went up on
YggTorrent's old domains after Ygg shut down (March 2026); yggtorrent.org now
points to it. Its JSON API (api/v1, openapi.json) needs an account's key
(INFINITERRA_PEPETORRENT_API_KEY, made 2026-12-28 for a throwaway account;
6000 requests per 10 minutes). Results carry name, info hash, size and
seeders, so one request a search. Never raise: [] on failure."""

import re

import httpx

from .base import Scraper, Torrent
from .regional import _limited, _resting
from ..urlvalidate import bounded_get

# the API matches the start of words: "S01E02" finds nothing, "S01" a
# season's packs and episodes
_EPISODE = re.compile(r"\b(S\d{1,2})E\d{1,3}\b", re.I)


class PepetorrentScraper(Scraper):
    name = "pepetorrent"

    def __init__(self, base_url: str, api_key: str | None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not self.api_key:
            return []
        q = _EPISODE.sub(r"\1", query).strip()
        if not q:
            return []
        url = f"{self.base_url}/api/v1/torrents"
        if _resting(url):
            return []
        try:
            r = await bounded_get(client, url, params={
                "q": q, "category": "film-video", "sort": "seeders", "limit": 100,
            }, headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"})
            items = None if _limited(url, r) or r.status_code != 200 \
                else r.json().get("torrents")
        except (httpx.HTTPError, ValueError, AttributeError):
            return []
        out = []
        for t in items or []:
            if not isinstance(t, dict) or t.get("state") == "lost":
                continue
            h = str(t.get("info_hash") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{40}", h):
                continue
            size = t.get("size")
            out.append(Torrent(
                info_hash=h, title=str(t.get("name") or ""),
                size=size if isinstance(size, int) and size > 0 else None,
                seeders=t.get("seeders") if isinstance(t.get("seeders"), int) else None,
                tracker="pepetorrent", posted=t.get("added_at")))
        return out
