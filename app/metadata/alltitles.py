"""Every title a film or show is released under, from TMDB (translations and
alternative titles), so a result can be judged by its name in any language."""

import re

import httpx

from ..settings import get_settings

_API = "https://api.themoviedb.org/3"
_CACHE: dict[str, list[str]] = {}


async def all_titles(client, imdb_id: str) -> list[str]:
    """Empty without the host's TMDB key, or when TMDB can't be reached."""
    key = get_settings().tmdb_api_key
    if not key or not re.fullmatch(r"tt\d+", imdb_id or ""):
        return []
    if imdb_id in _CACHE:
        return _CACHE[imdb_id]
    try:
        r = await client.get(f"{_API}/find/{imdb_id}", timeout=6,
                             params={"api_key": key, "external_source": "imdb_id"})
        found = r.json()
        kind = "movie" if found.get("movie_results") else "tv"
        hits = found.get(f"{kind}_results") or []
        if not hits:
            return []
        r = await client.get(f"{_API}/{kind}/{int(hits[0]['id'])}", timeout=6, params={
            "api_key": key, "append_to_response": "alternative_titles,translations"})
        d = r.json()
        label, alt = ("title", "titles") if kind == "movie" else ("name", "results")
        names = [d.get(label), d.get(f"original_{label}")]
        names += [t.get("title") for t in d["alternative_titles"][alt]]
        names += [t["data"].get(label) for t in d["translations"]["translations"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return []
    out = [n for n in dict.fromkeys(names) if n]
    if len(_CACHE) > 5000:
        _CACHE.clear()
    _CACHE[imdb_id] = out
    return out
