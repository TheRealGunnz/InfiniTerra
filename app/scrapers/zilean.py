"""Zilean — self-hosted DMM-hashlist indexer (https://github.com/iPromKnight/zilean).
POST /dmm/search — every hash is one a debrid user already verified cached,
so hits have an outsized chance of being ⚡ on the user's service too."""

import httpx

from ..urlvalidate import revalidated_get, url_allowed
from .base import Scraper, Torrent, parse_size


class ZileanScraper(Scraper):
    name = "zilean"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not await url_allowed(self.base_url):
            return []
        try:
            r = await revalidated_get(client,
                f"{self.base_url}/dmm/search",
                json={"queryText": query},
                method="POST")
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []

        items = data if isinstance(data, list) else data.get("results") or []
        out = []
        for it in items:
            h = (it.get("infoHash") or it.get("info_hash") or "").lower()
            if not h:
                continue
            out.append(Torrent(
                info_hash=h,
                # newer Zilean names it raw_title (seen 2026-12-27); without it
                # every result had no name and the title check dropped them all
                title=it.get("raw_title") or it.get("filename") or it.get("title") or "",
                size=parse_size(it.get("size")),
                seeders=None,
                tracker="zilean",
            ))
        return out
