"""ThePirateBay — HTML mirror search (apibay.org is degraded).
Search rows: title anchor 'Details for ...', inline magnet, size, SE/LE."""

import re
import urllib.parse

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get

# tpb.party stopped answering (2026-12-27); the foundation mirror works
_MIRRORS = ("https://thepiratebay.foundation", "https://tpb.party")
_API = "https://apibay.org/q.php"


class TPBScraper(Scraper):
    name = "tpb"

    def __init__(self, base_url: str = "https://thepiratebay.foundation"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        # %20, not "+": the mirrors read "+" as no search and show the front
        # page, so every query got the same unrelated recent uploads
        q = urllib.parse.quote(query)
        for base in dict.fromkeys((self.base_url, *_MIRRORS)):
            try:
                r = await bounded_get(client, f"{base}/search/{q}/0/99/0")
                if r.status_code != 200 or "magnet:" not in r.text:
                    continue
                return self._parse(r.text)
            except httpx.HTTPError:
                continue
        return await self._api(client, query)

    @staticmethod
    async def _api(client, query):
        """apibay's JSON search, when no HTML mirror answers."""
        try:
            r = await bounded_get(client, _API, params={"q": query, "cat": ""})
            rows = r.json() if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for it in rows if isinstance(rows, list) else []:
            h = (it.get("info_hash") or "").lower()
            if len(h) != 40 or h == "0" * 40:   # "No results returned" row
                continue
            try:
                size, seeds = int(it.get("size") or 0), int(it.get("seeders") or 0)
                posted = int(it.get("added") or 0) or None
            except ValueError:
                size, seeds, posted = None, None, None
            out.append(Torrent(info_hash=h, title=it.get("name") or "",
                               size=size or None, seeders=seeds,
                               tracker="thepiratebay", posted=posted,
                               # categories 500-599 are porn
                               adult=str(it.get("category", "")).startswith("5")))
        return out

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
                adult=bool(re.search(r'/browse/5\d\d"|[?&]category=5\d\d\b', chunk)),
            ))
        return out
