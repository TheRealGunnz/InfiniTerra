"""TokyoTosho — https://www.tokyotosho.info RSS; magnet is embedded in the
item <description>, not the <link>."""

import re
import xml.etree.ElementTree as ET

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get, safe_xml


class TokyoToshoScraper(Scraper):
    name = "tokyotosho"

    def __init__(self, base_url: str = "https://www.tokyotosho.info"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, f"{self.base_url}/rss.php", params={"terms": query})
            r.raise_for_status()
            root = safe_xml(r.text)
        except (httpx.HTTPError, ET.ParseError):
            return []

        out = []
        for item in root.iter("item"):
            desc = item.findtext("description") or ""
            m = re.search(r"(magnet:\?xt=urn:btih:[^\"'< ]+)", desc)
            magnet = m.group(1) if m else None
            h = hash_from_magnet(magnet)
            if not h:
                continue
            out.append(Torrent(
                info_hash=h,
                title=item.findtext("title") or "",
                size=parse_size(desc),
                seeders=None,
                tracker="tokyotosho",
                magnet=magnet,
                posted=item.findtext("pubDate"),
            ))
        return out
