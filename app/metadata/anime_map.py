"""Anime id mapping via Fribb's anime-lists (anime-offline-database style).
Lazy-loads a ~weekly-refreshed JSON mapping kitsu/anilist/imdb/mal/tvdb.
Used by SeaDex (needs anilist) and StremThru-scraper flows (needs imdb)."""

import time

import httpx
from ..urlvalidate import bounded_get

_URL = "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-full.json"
_TTL = 7 * 86400

_loaded_at = 0.0
_kitsu_to_anilist: dict[int, int] = {}
_kitsu_to_imdb: dict[int, str] = {}
# one show on IMDB is often several entries on AniList, one for each season or
# part of one: imdb id -> season -> [(episodes before this part, anilist id)]
_imdb_to_anilist: dict[str, dict[int | None, list[tuple[int, int]]]] = {}


async def ensure_loaded(client: httpx.AsyncClient):
    global _loaded_at
    if _loaded_at and time.time() - _loaded_at < _TTL:
        return
    try:
        r = await bounded_get(client, _URL, timeout=60)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return
    for item in data:
        kitsu = item.get("kitsu_id") or item.get("kitsu")
        anilist = item.get("anilist_id") or item.get("anilist")
        imdb = item.get("imdb_id") or item.get("imdb")
        if isinstance(imdb, list):
            imdb = imdb[0] if imdb else None
        try:
            kitsu = int(kitsu) if kitsu else None
            anilist = int(anilist) if anilist else None
        except (TypeError, ValueError):
            kitsu = anilist = None
        if kitsu and anilist:
            _kitsu_to_anilist[kitsu] = anilist
        if kitsu and imdb:
            _kitsu_to_imdb[kitsu] = f"tt{imdb}" if isinstance(imdb, int) else str(imdb)
        if anilist and imdb:
            season = (item.get("season") or {}).get("tvdb")
            skipped = (item.get("episode_offset") or {}).get("tvdb") or 0
            parts = _imdb_to_anilist.setdefault(str(imdb), {}).setdefault(season, [])
            if (skipped, anilist) not in parts:
                parts.append((skipped, anilist))
    _loaded_at = time.time()


def kitsu_to_anilist(kitsu_id: int) -> int | None:
    return _kitsu_to_anilist.get(kitsu_id)


def imdb_to_anilist(imdb_id: str, season: int | None = None,
                    episode: int | None = None) -> int | None:
    seasons = _imdb_to_anilist.get(imdb_id) or {}
    parts = seasons.get(season) or seasons.get(None) or []
    if not parts and len(seasons) == 1:     # one entry for the whole show
        parts = next(iter(seasons.values()))
    begun = [p for p in parts if p[0] < (episode or 1)]
    return max(begun)[1] if len({p[0] for p in begun}) > 1 else begun[0][1] if begun else None


def imdb_to_anilist_episode(imdb_id: str, season: int | None = None,
                            episode: int | None = None) -> tuple[int, int] | None:
    """The AniList entry holding an IMDb episode, and the episode's number
    within that entry (entries for later parts of a season count from 1)."""
    seasons = _imdb_to_anilist.get(imdb_id) or {}
    parts = seasons.get(season) or seasons.get(None) or []
    if not parts and len(seasons) == 1:
        parts = next(iter(seasons.values()))
    begun = [p for p in parts if p[0] < (episode or 1)]
    if not begun:
        return None
    skipped, aid = max(begun)
    return aid, (episode or 1) - skipped


def is_known_imdb(imdb_id: str) -> bool:
    return imdb_id in _imdb_to_anilist
