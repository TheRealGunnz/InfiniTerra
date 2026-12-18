
import httpx

from ..metadata import anime_map
from .base import Scraper, Torrent
from ..urlvalidate import bounded_get

class SeaDexScraper(Scraper):
    name = "seadex"
    supports = {"series", "movie", "anime"}
    BASE_URL = "https://seadex.moe"

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        await anime_map.ensure_loaded(client)
        aid = None
        if imdb_id and imdb_id.startswith("anilist:"):
            aid = int(imdb_id.split(":")[1])
        elif imdb_id and imdb_id.startswith("kitsu:"):
            aid = anime_map.kitsu_to_anilist(int(imdb_id.split(":")[1]))
        elif imdb_id:
            aid = anime_map.imdb_to_anilist(imdb_id)
        if not aid:
            return []

        try:
            r = await bounded_get(client, 
                f"{self.BASE_URL}/api/collections/entries/records",
                params={"expand": "trs", "filter": f"alID={aid}"},
            )
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []

        out = []
        for item in data.get("items") or []:
            trs = ((item.get("expand") or {}).get("trs")) or []
            for tr in trs:
                h = tr.get("infoHash")
                if not h or h == "<redacted>":
                    continue
                for idx, f in enumerate(tr.get("files") or []):
                    name = f.get("name")
                    if not name or "length" not in f:
                        continue
                    out.append(Torrent(
                        info_hash=h.lower(),
                        title=name,
                        size=f["length"],
                        seeders=None,
                        tracker="seadex",
                        file_idx=idx,
                    ))
        return out
