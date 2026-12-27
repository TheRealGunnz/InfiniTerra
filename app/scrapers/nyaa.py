"""Nyaa — RSS feed, no HTML scrape needed (nyaa:infoHash etc. in items)."""

import xml.etree.ElementTree as ET

import httpx

from .base import Scraper, Torrent, parse_size
from ..urlvalidate import bounded_get, safe_xml

_NSS = ("https://nyaa.si/xmlns/nyaa", "https://sukebei.nyaa.si/xmlns/nyaa")


def _nyaa_field(item, field):
    for ns in _NSS:
        v = item.findtext(f"{{{ns}}}{field}")
        if v is not None:
            return v
    return None


class NyaaScraper(Scraper):
    name = "nyaa"

    def __init__(self, base_url: str = "https://nyaa.si"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        root = None
        for base, cat in ((self.base_url, "1_2"),):
            try:
                r = await bounded_get(client, 
                    f"{base}/",
                    params={"page": "rss", "q": query, "c": cat, "f": 0},
                )
                r.raise_for_status()
                root = safe_xml(r.text)
                break
            except (httpx.HTTPError, ET.ParseError):
                continue
        if root is None:
            return []

        out = []
        for item in root.iter("item"):
            h = (_nyaa_field(item, "infoHash") or "").lower()
            if not h:
                continue
            try:
                seeders = int(_nyaa_field(item, "seeders") or 0)
            except ValueError:
                seeders = None
            out.append(Torrent(
                info_hash=h,
                title=item.findtext("title") or "",
                size=parse_size(_nyaa_field(item, "size")),
                seeders=seeders,
                tracker="nyaa",
                posted=item.findtext("pubDate"),
            ))
        return out
