import xml.etree.ElementTree as ET

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get, safe_xml


class AnimeToshoScraper(Scraper):
    name = "animetosho"

    def __init__(self, base_url: str = "https://feed.animetosho.net"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, 
                f"{self.base_url}/rss2",
                params={"q": query, "magnet_only": 1},
            )
            r.raise_for_status()
            root = safe_xml(r.text)
        except (httpx.HTTPError, ET.ParseError):
            return []

        out = []
        for item in root.iter("item"):
            enc = item.find("enclosure")
            magnet = (enc.get("url") if enc is not None else None) or ""
            h = hash_from_magnet(magnet)
            if not h:
                continue
            size = None
            if enc is not None and enc.get("length"):
                try:
                    size = int(enc.get("length"))
                except ValueError:
                    pass
            out.append(Torrent(
                info_hash=h,
                title=item.findtext("title") or "",
                size=size or parse_size(item.findtext("description")),
                seeders=None,
                tracker="animetosho",
                magnet=magnet,
                posted=item.findtext("pubDate"),
            ))
        return out
