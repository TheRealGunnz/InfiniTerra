"""DMM provider — searches the locally imported Debrid Media Manager hashlist
(SQLite store filled by app/dmm.py background ingest)."""

from .. import dmm
from .base import Scraper, Torrent


class DmmScraper(Scraper):
    name = "dmm"

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        rows = await dmm.search_async(query, 60)
        return [Torrent(info_hash=h, title=t, size=s or None,
                        seeders=None, tracker="dmm") for h, t, s in rows]
