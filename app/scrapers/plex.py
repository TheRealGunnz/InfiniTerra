"""Plex's free, ad-supported titles, as a link into Plex's own player.

Its video is copy-protected, so there is nothing to play here: the result
opens Plex's web player, which plays it with Plex's ads.
Only the open catalog search and the public pages are used."""

import html
import re
import unicodedata

import httpx

from ..cache import TTLCache
from .base import Torrent

_SEARCH = "https://discover.provider.plex.tv/library/search"
_SITE = "https://watch.plex.tv"
_FOUND = TTLCache(ttl=6 * 3600, maxsize=4000)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).casefold().replace("&", "and")
    return "".join(c for c in text if c.isalnum())


def is_free_page(body: str, season: int | None, episode: int | None) -> bool:
    """A page that offers the title itself free: "Watch ... Free", with
    Plex's own video behind it. "Where to Watch ..." pages only list shops."""
    m = re.search(r"<title>([^<]*)", body)
    title = html.unescape(m[1]) if m else ""
    if not (title.startswith("Watch ") and "Free" in title and "tv.plex.provider.vod" in body):
        return False
    return season is None or bool(re.search(
        rf"Season {season}\b\W+Episode {episode}\b", title))


def player_link(body: str, url: str) -> str:
    """The page's "Watch Free" button: Plex's player for this very title.
    The page itself when it has none."""
    path = url.removeprefix(_SITE)
    m = re.search(rf"/watch{re.escape(path)}\?uri=provider%3A%2F%2Ftv\.plex\.provider\.vod"
                  r"%2Flibrary%2Fmetadata%2F[0-9a-f]{24}", body)
    return _SITE + m[0] if m else url


def pick(found: list[dict], names, year: int | None) -> list[str]:
    """Slugs of the entries that are exactly this title, of this year."""
    known = {_plain(n) for n in names if n} - {""}
    out = []
    for m in found:
        slug = str(m.get("slug") or "")
        if _plain(str(m.get("title") or "")) in known and re.fullmatch(r"[a-z0-9-]+", slug) \
                and (not year or not m.get("year") or abs(int(m["year"]) - year) <= 1):
            out.append(slug)
    return list(dict.fromkeys(out))


async def free_link(media_type: str, names, year: int | None,
                    season: int | None = None, episode: int | None = None) -> str | None:
    names = [n for n in names if n]
    if not names:
        return None
    movie = media_type == "movie"
    key = (movie, _plain(names[0]), year, season, episode)
    hit = _FOUND.get(key)
    if hit is not None:
        return hit or None
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=False,
                                     headers={"User-Agent": "Mozilla/5.0",
                                              "Accept-Language": "en-US"}) as c:
            r = await c.get(_SEARCH, headers={"Accept": "application/json"}, params={
                "query": names[0], "limit": 10, "searchTypes": "movies" if movie else "tv",
                "searchProviders": "discover,plexAVOD", "includeMetadata": 1})
            r.raise_for_status()
            found = [x["Metadata"]
                     for g in r.json()["MediaContainer"].get("SearchResults", [])
                     for x in g.get("SearchResult", []) if x.get("Metadata")]
            link = ""
            for slug in pick(found, names, year)[:2]:
                url = f"{_SITE}/movie/{slug}" if movie \
                    else f"{_SITE}/show/{slug}/season/{season or 1}/episode/{episode or 1}"
                page = await c.get(url)
                if page.status_code == 200 and is_free_page(
                        page.text, None if movie else season or 1, episode or 1):
                    link = player_link(page.text, url)
                    break
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None             # not remembered: asked again next time
    _FOUND.put(key, link)
    return link or None


class PlexScraper:
    """For the status board, which asks every source the same way."""
    name = "plex"
    supports = ("movie", "series")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        title = re.sub(r"\s+(?:S\d+E\d+|(?:19|20)\d\d)\s*$", "", query, flags=re.I)
        url = await free_link(media_type, [title], None, season, episode)
        if not url:
            return []
        return [Torrent(info_hash="", title=title, size=None, seeders=None,
                        tracker="plex", provider="plex", magnet=url)]
