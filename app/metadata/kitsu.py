"""Kitsu id -> anime titles. kitsu.app/api/edge/anime/{id} — free JSON:API.
Release names use romaji (en_jp) most often; we collect every variant."""

import httpx

from ..cache import meta_cache
from .cinemeta import MetaInfo
from ..urlvalidate import bounded_get

_API = "https://kitsu.app/api/edge"


async def get_kitsu_meta(client: httpx.AsyncClient, kitsu_id: int) -> MetaInfo | None:
    ck = f"kitsu:{kitsu_id}"
    hit = meta_cache.get(ck)
    if hit is not None:
        return hit or None
    try:
        r = await bounded_get(client, f"{_API}/anime/{kitsu_id}")
        r.raise_for_status()
        a = (r.json().get("data") or {}).get("attributes") or {}
    except (httpx.HTTPError, ValueError):
        meta_cache[ck] = False
        return None

    titles = a.get("titles") or {}
    variants = [
        titles.get("en_jp"),
        a.get("canonicalTitle"),
        titles.get("en"),
        titles.get("ja_jp"),
    ]
    aliases = list(dict.fromkeys(t for t in variants if t))
    if not aliases:
        meta_cache[ck] = False
        return None

    year = None
    if a.get("startDate"):
        try:
            year = int(str(a["startDate"])[:4])
        except (TypeError, ValueError):
            pass
    mtype = "movie" if a.get("subtype") == "movie" else "series"
    count = a.get("episodeCount") or 0
    info = MetaInfo(imdb_id=f"kitsu:{kitsu_id}", name=aliases[0], year=year,
                    type=mtype, aliases=aliases,
                    episodes=[(1, i) for i in range(1, min(int(count or 0), 5000) + 1)],
                    runtime=a.get("episodeLength") or None, released=a.get("startDate"),
                    genres=["Animation", *(["Hentai"] if a.get("ageRating") == "R18"
                                           or a.get("nsfw") else [])], country="Japan")
    meta_cache[ck] = info
    return info
