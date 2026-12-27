"""SubsPlease — https://subsplease.org HorribleSubs' successor.
JSON API: /api/?f=search&tz=&s={q} -> {release: {show, episode, downloads:[{res, magnet}]}}.
Magnets carry &xl= (file size) so results are fully self-contained."""

import httpx
from urllib.parse import urlparse, parse_qs

from .base import Scraper, Torrent, hash_from_magnet
from ..urlvalidate import bounded_get


class SubsPleaseScraper(Scraper):
    name = "subsplease"
    supports = {"series", "anime"}

    def __init__(self, base_url: str = "https://subsplease.org"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, f"{self.base_url}/api/",
                                 params={"f": "search", "tz": "", "s": query})
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []
        if not isinstance(data, dict):
            return []

        out = []
        for release, info in data.items():
            downloads = (info or {}).get("downloads") or []
            for dl in downloads:
                magnet = dl.get("magnet") or ""
                h = hash_from_magnet(magnet)
                if not h:
                    continue
                res = dl.get("res") or ""
                out.append(Torrent(
                    info_hash=h,
                    title=f"{release} ({res}p)",
                    size=_xl(magnet),
                    seeders=None,
                    tracker="subsplease",
                    magnet=magnet,
                ))
        return out


def _xl(magnet: str) -> int | None:
    try:
        q = parse_qs(urlparse(magnet).query)
        return int(q["xl"][0]) if q.get("xl") else None
    except (ValueError, KeyError):
        return None
