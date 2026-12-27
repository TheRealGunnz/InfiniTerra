"""nekoBT — https://nekobt.to Torznab endpoint (nekobt.com is dead).
Items carry magnet in <link>, seeders/size inside <description>."""

import re
import xml.etree.ElementTree as ET

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get, safe_xml


class NekoBTScraper(Scraper):
    name = "nekobt"

    def __init__(self, base_url: str = "https://nekobt.to"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, 
                f"{self.base_url}/api/torznab/api",
                params={"t": "search", "q": query})
            r.raise_for_status()
            root = safe_xml(r.text)
        except (httpx.HTTPError, ET.ParseError):
            return []

        out = []
        for item in root.iter("item"):
            desc = item.findtext("description") or ""
            link = item.findtext("link") or ""
            magnet = link if link.startswith("magnet:") else None
            if not magnet:
                m = re.search(r"(magnet:\?xt=urn:btih:[^\"'< ]+)", desc)
                magnet = m.group(1) if m else None
            h = hash_from_magnet(magnet)
            if not h:
                continue
            seeds = re.search(r"(?i)seeders?:\s*([\d,]+)", desc)
            out.append(Torrent(
                info_hash=h,
                title=item.findtext("title") or "",
                size=parse_size(desc),
                seeders=int(seeds.group(1).replace(",", "")) if seeds else None,
                tracker="nekobt",
                magnet=magnet,
                posted=item.findtext("pubDate"),
            ))
        return out
