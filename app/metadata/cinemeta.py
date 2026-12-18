
from dataclasses import dataclass, field

import httpx

from ..cache import meta_cache
from ..settings import get_settings
from ..urlvalidate import bounded_get

@dataclass
class MetaInfo:
    imdb_id: str
    name: str
    year: int | None
    type: str
    aliases: list[str] = field(default_factory=list)
    episodes: list[tuple[int, int]] = field(default_factory=list)

async def get_meta(client: httpx.AsyncClient, media_type: str, imdb_id: str) -> MetaInfo | None:
    ck = f"{media_type}:{imdb_id}"
    hit = meta_cache.get(ck)
    if hit is not None:
        return hit or None
    try:
        r = await bounded_get(client, f"{get_settings().cinemeta_url}/meta/{media_type}/{imdb_id}.json")
        r.raise_for_status()
        meta = r.json().get("meta") or {}
    except (httpx.HTTPError, ValueError):
        meta_cache[ck] = False
        return None
    name = meta.get("name")
    if not name:
        meta_cache[ck] = False
        return None
    year_raw = meta.get("releaseInfo") or meta.get("year") or ""
    try:
        year = int(str(year_raw)[:4])
    except (TypeError, ValueError):
        year = None
    eps = [
        (v.get("season"), v.get("episode"))
        for v in (meta.get("videos") or [])
        if v.get("season") is not None and v.get("episode") is not None
    ]
    info = MetaInfo(imdb_id=imdb_id, name=name, year=year, type=media_type,
                    episodes=[(s, e) for s, e in eps])
    meta_cache[ck] = info
    return info
