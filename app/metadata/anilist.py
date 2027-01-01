"""AniList id -> anime titles via graphql.anilist.co (free, no key).
Richer than Kitsu for matching: romaji + english + native + synonyms —
fansub releases use all of these (HxH, MHA, abbreviations)."""

import re

import httpx

from ..cache import meta_cache
from .cinemeta import MetaInfo

_API = "https://graphql.anilist.co"
_QUERY = """query($id:Int){Media(id:$id,type:ANIME){
  title{romaji english native}
  synonyms seasonYear episodes format duration genres countryOfOrigin isAdult
  startDate{year month day}
}}"""

_LATIN = re.compile(r"^[\x20-\x7e]+$")


def _date(d) -> str | None:
    if not d or not all(d.get(k) for k in ("year", "month", "day")):
        return None
    return f"{d['year']:04}-{d['month']:02}-{d['day']:02}"


async def get_anilist_meta(client: httpx.AsyncClient,
                           anilist_id: int) -> MetaInfo | None:
    ck = f"anilist:{anilist_id}"
    hit = meta_cache.get(ck)
    if hit is not None:
        return hit or None
    try:
        r = await client.post(_API, json={"query": _QUERY,
                                          "variables": {"id": anilist_id}})
        r.raise_for_status()
        m = (r.json().get("data") or {}).get("Media") or {}
        if not m:
            raise ValueError("no media")
    except (httpx.HTTPError, ValueError):
        meta_cache[ck] = False
        return None

    titles = m.get("title") or {}
    variants = [
        titles.get("romaji"),
        titles.get("english"),
        *(s for s in (m.get("synonyms") or []) if _LATIN.match(s)),
    ]
    aliases = list(dict.fromkeys(t for t in variants if t))
    if not aliases:
        meta_cache[ck] = False
        return None

    year = m.get("seasonYear")
    mtype = "movie" if m.get("format") == "MOVIE" else "series"
    count = m.get("episodes") or 0
    info = MetaInfo(imdb_id=f"anilist:{anilist_id}", name=aliases[0],
                    year=year, type=mtype, aliases=aliases,
                    episodes=[(1, i) for i in range(1, min(int(count or 0), 5000) + 1)],
                    runtime=m.get("duration") or None, released=_date(m.get("startDate")),
                    genres=["Animation", *(m.get("genres") or []),
                            *(["Adult"] if m.get("isAdult") else [])],
                    country=m.get("countryOfOrigin"))
    meta_cache[ck] = info
    return info
