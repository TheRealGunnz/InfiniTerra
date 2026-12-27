"""Cinemeta: IMDB id -> canonical title, year, dates and episodes."""

import re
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
    year_end: int | None = None
    runtime: int | None = None          # minutes
    genres: list[str] = field(default_factory=list)
    country: str | None = None
    released: str | None = None         # dates are YYYY-MM-DD
    dvd_release: str | None = None
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    # (season, episode) -> (title, time of first airing)
    episode_info: dict[tuple[int, int], tuple[str | None, str | None]] = field(
        default_factory=dict)


def _int(v) -> int | None:
    m = re.search(r"\d+", str(v or ""))
    return int(m[0]) if m else None


def minutes(v) -> int | None:
    """"181 min", "3h 1m", 45"""
    m = re.fullmatch(r"\s*(?:(\d+)\s*h\w*)?\s*(?:(\d+)\s*m?\w*)?\s*", str(v or ""))
    return (int(m[1] or 0) * 60 + int(m[2] or 0)) or None if m else None


def _day(v) -> str | None:
    return str(v)[:10] if re.match(r"\d{4}-\d\d-\d\d", str(v or "")) else None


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
                    episodes=[(s, e) for s, e in eps],
                    year_end=_int(str(year_raw)[5:]), runtime=minutes(meta.get("runtime")),
                    genres=[str(g) for g in meta.get("genres") or meta.get("genre") or []],
                    country=meta.get("country"), released=_day(meta.get("released")),
                    dvd_release=_day(meta.get("dvdRelease")), tmdb_id=_int(meta.get("moviedb_id")),
                    tvdb_id=_int(meta.get("tvdb_id")))
    for v in meta.get("videos") or []:
        if v.get("season") is not None and v.get("episode") is not None:
            info.episode_info[(v["season"], v["episode"])] = (
                v.get("name") or v.get("title"), str(v.get("released") or v.get("firstAired") or "") or None)
    meta_cache[ck] = info
    return info
