
from ..cometnet import get_node
from .base import Scraper, Torrent

class CometNetScraper(Scraper):
    name = "cometnet"

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        node = get_node()
        if node is None or not node.connections:
            return []
        if imdb_id:
            import asyncio
            asyncio.create_task(node.query(imdb_id=imdb_id, limit=100))
        items = node.store.for_imdb(imdb_id, 100) if imdb_id \
            else node.store.search_title(query, 50)
        out = []
        for t in items:
            out.append(Torrent(
                info_hash=t.info_hash,
                title=t.title,
                size=t.size or None,
                seeders=t.seeders,
                tracker=f"cometnet:{t.tracker}",
                file_idx=t.file_index))
        return out
