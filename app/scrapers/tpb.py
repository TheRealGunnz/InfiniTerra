
import re
import urllib.parse

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get

_MIRRORS = ("https://tpb.party", "https://thepiratebay.foundation")

class TPBScraper(Scraper):
    name = "tpb"

    def __init__(self, base_url: str = "https://tpb.party"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        q = urllib.parse.quote_plus(query)
        for base in (self.base_url, *_MIRRORS):
            try:
                r = await bounded_get(client, f"{base}/search/{q}/0/99/0")
                if r.status_code != 200 or "magnet:" not in r.text:
                    continue
                return self._parse(r.text)
            except httpx.HTTPError:
                continue
        return []

    @staticmethod
    def _parse(page):
        out = []
        for chunk in re.split(r"<tr\b", page):
            m = re.search(r'href="(magnet:\?xt=[^"]+)"', chunk)
            if not m:
                continue
            h = hash_from_magnet(m.group(1))
            if not h:
                continue
            t = re.search(r'title="Details for ([^"]{4,300})"', chunk)
            sm = re.search(r"([\d.,]+(?:&nbsp;|\s)+[KMGT]i?B)", chunk)
            td = re.findall(r'<td align="right">\s*([\d,]+)\s*</td>', chunk)
            out.append(Torrent(
                info_hash=h,
                title=t.group(1) if t else "",
                size=parse_size(
                    sm.group(1).replace("&nbsp;", " ")) if sm else None,
                seeders=int(td[0].replace(",", "")) if td else None,
                tracker="thepiratebay",
                magnet=m.group(1),
            ))
        return out
