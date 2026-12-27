"""CometNet provider — asks the separate CometNet service if one is set, else
queries the built-in node's gossip-fed torrent store and
broadcasts torrent_query to peers (imdb_id lookup)."""

from ..cometnet import get_node, remote
from .base import Scraper, Torrent


class CometNetScraper(Scraper):
    name = "cometnet"

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if remote.remote_url():
            return [Torrent(
                info_hash=t["info_hash"], title=t["title"],
                size=t.get("size") or None, seeders=t.get("seeders"),
                tracker=f"cometnet:{t.get('tracker')}",
                file_idx=t.get("file_index"))
                for t in await remote.search(client, imdb_id, query,
                                             season, episode)]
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
