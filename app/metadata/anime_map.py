
import time

import httpx
from ..urlvalidate import bounded_get

_URL = "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-full.json"
_TTL = 7 * 86400

_loaded_at = 0.0
_kitsu_to_anilist: dict[int, int] = {}
_kitsu_to_imdb: dict[int, str] = {}
_imdb_to_anilist: dict[str, int] = {}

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
            _imdb_to_anilist[str(imdb)] = anilist
    _loaded_at = time.time()

def kitsu_to_anilist(kitsu_id: int) -> int | None:
    return _kitsu_to_anilist.get(kitsu_id)

def imdb_to_anilist(imdb_id: str) -> int | None:
    return _imdb_to_anilist.get(imdb_id)
