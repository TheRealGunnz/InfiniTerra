"""A film's or show's titles in other languages, from TMDB (the host's
INFINITERRA_TMDB_API_KEY), so regional sources are asked in their own
language: Cinecalidad lists "Dune: Part Two" as "Duna: Parte dos", and an
English search there finds nothing (audit 2026-12-27).

One /find request per language, kept for a week; no key, no titles."""

import asyncio
import re
import time

import httpx

from ..settings import get_settings

# source -> the TMDB languages its release names use. LaMovie looks its
# Spanish titles up itself; Bitru and NNM-Club sit behind Cloudflare, where an
# extra search per title risks a slow re-check, and their names carry the
# original title anyway ("1+1 / Intouchables").
SOURCE_LANGS = {
    "pelispanda": ("es-MX", "es-ES"),
    "cinecalidad": ("es-MX", "es-ES"),
    "mejortorrent": ("es-ES", "es-MX"),
    "torrent9": ("fr-FR",),
    "rutor": ("ru-RU",),
    "megapeer": ("ru-RU",),
}
# SKTorrent was tried and left out: its names carry the original title
# ("Czech title / Original title") and the extra searches drew 429s

_KEEP = 7 * 24 * 3600
_CACHE: dict[tuple[str, str], tuple[float, str | None]] = {}
_PENDING: dict[tuple[str, str], asyncio.Task] = {}


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9а-яё]+", " ", t.lower()).strip()


async def _one(client, key: str, imdb_id: str, media_type: str, lang: str) -> str | None:
    headers, params = {}, {"external_source": "imdb_id", "language": lang}
    if len(key) > 60:       # a TMDB "read access token"
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    try:
        r = await client.get(f"https://api.themoviedb.org/3/find/{imdb_id}",
                             params=params, headers=headers, timeout=6)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return None
    hits = d.get("movie_results" if media_type == "movie" else "tv_results") or []
    if not hits:
        return None
    return (hits[0].get("title") or hits[0].get("name") or "").strip() or None


async def title_in(client, imdb_id: str, media_type: str, lang: str) -> str | None:
    key = get_settings().tmdb_api_key
    if not key or not re.fullmatch(r"tt\d+", imdb_id or ""):
        return None
    k = (imdb_id, f"{media_type}:{lang}")
    hit = _CACHE.get(k)
    if hit and hit[0] > time.time():
        return hit[1]
    task = _PENDING.get(k)
    if task is None:
        async def run():
            try:
                got = await _one(client, key, imdb_id, media_type, lang)
                if len(_CACHE) > 50000:
                    _CACHE.clear()
                _CACHE[k] = (time.time() + _KEEP, got)
                return got
            finally:
                _PENDING.pop(k, None)
        task = _PENDING[k] = asyncio.ensure_future(run())
    return await asyncio.shield(task)


async def local_names(client, imdb_id: str, media_type: str, english: str,
                      sources) -> dict[str, list[str]]:
    """source -> its local titles that differ from the English one."""
    langs = sorted({lang for s in sources for lang in SOURCE_LANGS.get(s, ())})
    if not langs:
        return {}
    got = await asyncio.gather(*(title_in(client, imdb_id, media_type, lang)
                                 for lang in langs))
    by_lang = dict(zip(langs, got))
    out = {}
    for s in sources:
        names = []
        for lang in SOURCE_LANGS.get(s, ()):
            t = by_lang.get(lang)
            # too short to search on its own: "1+1" (The Intouchables in
            # Russian) matched game repacks
            if t and len(re.findall(r"[^\W\d_]", t)) >= 3 \
                    and _norm(t) != _norm(english) and _norm(t) not in map(_norm, names):
                names.append(t)
        if names:
            out[s] = names
    return out
