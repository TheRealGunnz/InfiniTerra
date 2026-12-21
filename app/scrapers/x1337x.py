import asyncio
import re

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get
import urllib.parse

_MIRRORS = ("1337x.tube", "1337x.to", "1337x.st", "x1337x.ws",
            "x1337x.eu", "x1337x.se", "x1337x.cc")
_ROW = re.compile(
    r'href="(?:https?://[^/]+)?(/torrent/\d+/[^/"]+/?)"[^>]*>([^<]+)</a>'
    r".*?seeds[^0-9]{0,60}([\d,]+)",
    re.S,
)
_MAX_DETAIL = 8


class X1337xScraper(Scraper):
    name = "1337x"

    def __init__(self, mirrors=_MIRRORS):
        self.mirrors = list(mirrors)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        for domain in self.mirrors:
            q = urllib.parse.quote(query, safe="")
            for path in (f"/search/{q}/1/", f"/search/?q={q}"):
                try:
                    r = await bounded_get(client, f"https://{domain}{path}")
                    if r.status_code != 200 or "/torrent/" not in r.text:
                        continue
                    rows = _parse_rows(r.text)
                    if rows:
                        return await self._resolve(client, f"https://{domain}", rows)
                    break
                except httpx.HTTPError:
                    continue
        return []

    async def _resolve(self, client, base, rows):
        async def one(path, title, seeds, size):
            try:
                r = await bounded_get(client, base + path)
                m = re.search(r'href="(magnet:\?xt=[^"]+)"', r.text)
                h = hash_from_magnet(m.group(1) if m else None)
                if not h:
                    return None
                return Torrent(
                    info_hash=h,
                    title=title,
                    size=size or parse_size(
                        re.search(r"(?i)total size[^<]*<[^>]*>\s*([^<]+)", r.text)
                        .group(1) if re.search(r"(?i)total size[^<]*<[^>]*>\s*([^<]+)", r.text) else None
                    ),
                    seeders=seeds,
                    tracker="1337x",
                    magnet=m.group(1) if m else None,
                )
            except (httpx.HTTPError, AttributeError):
                return None

        res = await asyncio.gather(
            *(one(*r) for r in rows[:_MAX_DETAIL]), return_exceptions=True
        )
        return [t for t in res if isinstance(t, Torrent)]


def _parse_rows(html: str):
    out = []
    for m in _ROW.finditer(html):
        try:
            seeds = int(m.group(3).replace(",", ""))
        except ValueError:
            seeds = None
        sm = re.search(r"([\d.,]+\s*[KMGT]i?B)",
                       html[m.end():m.end() + 500], re.I)
        out.append((m.group(1), m.group(2).strip(), seeds,
                    parse_size(sm.group(1)) if sm else None))
    return out
