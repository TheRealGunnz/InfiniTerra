"""Atlantic (atlantic.bz): its player reads one HLS master playlist per title,
addressed by IMDb id, so there is nothing to search."""

import hashlib
import logging
import re

import httpx

from .base import Scraper, Torrent

log = logging.getLogger(__name__)

BASE = "https://vedge.cursed.st"
# what the site's own player sends (user's report, 2027-01-01)
HEADERS = {"Origin": "https://atlantic.bz", "Referer": "https://atlantic.bz/",
           "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:153.0) Gecko/20100101 Firefox/153.0"}
_SIZE = re.compile(r"RESOLUTION=(\d+)x(\d+)")


def _label(width: int, height: int) -> str:
    """By width too: a wide film's 1080p picture is only 800 lines high."""
    for name, w, h in (("2160p", 3800, 2000), ("1440p", 2500, 1400), ("1080p", 1900, 1000),
                       ("720p", 1200, 700)):
        if width >= w or height >= h:
            return name
    return "480p" if height >= 400 else "360p"


class AtlanticScraper(Scraper):
    name = "atlantic"

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not imdb_id or not re.fullmatch(r"tt\d+", imdb_id):
            return []
        if media_type == "movie":
            url = f"{BASE}/movie/{imdb_id}/master.m3u8"
        elif season is not None and episode is not None:
            url = f"{BASE}/tv/{imdb_id}/{season}/{episode}/master.m3u8"
        else:
            return []
        try:
            r = await client.get(url, headers=HEADERS, timeout=6)
        except httpx.HTTPError as e:
            log.info("atlantic: %s", type(e).__name__)
            return []
        if r.status_code != 200 or not r.text.startswith("#EXTM3U"):
            return []
        sizes = [(int(w), int(h)) for w, h in _SIZE.findall(r.text)]
        number = f"S{season:02d}E{episode:02d}" if media_type != "movie" else ""
        resolution = _label(*max(sizes)) if sizes else ""
        title = " ".join(p for p in (query, number, resolution, "Atlantic") if p)
        t = Torrent(info_hash=hashlib.sha1(url.encode()).hexdigest(), title=title, size=None,
                    seeders=None, tracker=self.name, magnet=url, trusted=True,
                    languages=["English"])
        t.proxy_headers = dict(HEADERS)
        return [t]
