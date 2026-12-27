"""SeaDex — https://seadex.moe community-curated best-quality anime encodes.
PocketBase API needs an anilist id (resolved via anime_map). Each entry's
trs[] items are release torrents with per-file metadata — great for kitsu."""

import httpx

from ..metadata import anime_map
from ..cache import TTLCache
from .base import Scraper, Torrent
from ..urlvalidate import bounded_get


_URL = "https://seadex.moe/api/collections/entries/records"
_cache = TTLCache(ttl=6 * 3600, maxsize=2000)


async def anilist_id(client, media_id: str | None, season: int | None,
                     episode: int | None) -> int | None:
    await anime_map.ensure_loaded(client)
    if not media_id:
        return None
    if media_id.startswith("anilist:"):
        return int(media_id.split(":")[1])
    if media_id.startswith("kitsu:"):
        return anime_map.kitsu_to_anilist(int(media_id.split(":")[1]))
    return anime_map.imdb_to_anilist(media_id, season, episode)


async def releases(client, media_id: str | None, season: int | None = None,
                   episode: int | None = None) -> list[dict]:
    """Every release SeaDex lists for an anime: infoHash, isBest, releaseGroup, files."""
    aid = await anilist_id(client, media_id, season, episode)
    if not aid:
        return []
    hit = _cache.get(str(aid))
    if hit is None:
        try:
            r = await bounded_get(client, _URL, params={"expand": "trs", "filter": f"alID={aid}"})
            r.raise_for_status()
            items = r.json().get("items") or []
        except (httpx.HTTPError, ValueError, AttributeError):
            return []
        hit = _cache[str(aid)] = [tr for item in items
                                  for tr in (item.get("expand") or {}).get("trs") or []]
    return hit


class SeaDexScraper(Scraper):
    by_id = True     # looks up by IMDb ID: the query text doesn't matter
    name = "seadex"
    supports = {"series", "movie", "anime"}

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        out = []
        for tr in await releases(client, imdb_id, season, episode):
            h = tr.get("infoHash")
            if not h or h == "<redacted>":
                continue
            for idx, f in enumerate(tr.get("files") or []):
                if f.get("name") and "length" in f:
                    out.append(Torrent(info_hash=h.lower(), title=f["name"], size=f["length"],
                                       seeders=None, tracker="seadex", file_idx=idx))
        return out
