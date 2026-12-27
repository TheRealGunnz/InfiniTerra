"""AnimeTosho — feed.animetosho.net, public API, no key.
RSS2 with magnet_only=1 gives direct magnets (enclosure sizes included).
Includes SeaDex 'HQ' releases in results."""

import xml.etree.ElementTree as ET

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get, safe_xml


class AnimeToshoScraper(Scraper):
    name = "animetosho"

    def __init__(self, base_url: str = "https://feed.animetosho.net"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        # the JSON feed carries seeders and leechers, the RSS one doesn't
        got = await self._json(client, query)
        if got is not None:
            return got
        return await self._rss(client, query)

    async def _json(self, client, query):
        try:
            r = await bounded_get(client, f"{self.base_url}/json", params={"q": query})
            r.raise_for_status()
            rows = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(rows, list):
            return None
        out = []
        for it in rows:
            if not isinstance(it, dict):
                continue
            magnet = it.get("magnet_uri") or ""
            h = (it.get("info_hash") or hash_from_magnet(magnet) or "").lower()
            if len(h) != 40:
                continue
            seeds = it.get("seeders")
            out.append(Torrent(
                info_hash=h,
                title=it.get("title") or "",
                size=it.get("total_size") or None,
                seeders=seeds if isinstance(seeds, int) and seeds >= 0 else None,
                tracker="animetosho",
                magnet=magnet or None,
                posted=it.get("timestamp"),
            ))
        return out

    async def _rss(self, client, query):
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
