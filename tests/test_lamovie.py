"""LaMovie: its JSON API gives magnets per film or episode, with audio languages."""
import asyncio

import httpx

from app.scrapers import spanish
from app.scrapers.spanish import LaMovieScraper

MAG = "magnet:?xt=urn:btih:{h}&dn={dn}"


def _site(seen):
    def h(req):
        p, q = req.url.path, dict(req.url.params)
        seen.append((req.url.host, p, q.get("q") or q.get("postId") or q.get("language")))
        if req.url.host == "api.themoviedb.org":
            return httpx.Response(200, json={"movie_results": [{"title": "Proyecto Fin del Mundo"}]})
        if p.endswith("/search"):
            posts = {"ray gunn": [{"_id": 1, "type": "movies", "title": "Ray Gunn (2026)",
                                   "original_title": "Ray Gunn", "release_date": "2026-12-02"}],
                     "breaking bad": [{"_id": 2, "type": "tvshows", "title": "Breaking Bad (2008)",
                                       "original_title": "Breaking Bad", "release_date": "2008-01-20"}],
                     "proyecto fin del mundo": [{"_id": 3, "type": "movies", "title": "Proyecto Fin del Mundo (2026)",
                                                 "original_title": "Project Hail Mary", "release_date": "2026-03-20"}]
                     }.get(q["q"].lower())
            return httpx.Response(200, json={"error": not posts, "message": "" if posts else "empty",
                                             "data": {"posts": posts or []}})
        if p.endswith("/episodes/list"):
            return httpx.Response(200, json={"error": False, "data": {"posts": [
                {"_id": 20, "season_number": 1, "episode_number": 1},
                {"_id": 21, "season_number": 1, "episode_number": 2}]}})
        if p.endswith("/player"):
            dl = {"1": [("a" * 40, "Ray.Gunn.2026.1080P-Dual-Lat", "Latino - Ingles - Portugues"),
                        ("b" * 40, "Ray.Gunn.2026.720p", "Latino - Ingles - Portugues")],
                  "21": [("c" * 40, "Breaking.Bad.S01E02.2008.1080P-Dual-Lat", "Latino/Inglés")],
                  "3": [("d" * 40, "", "Latino")]}[q["postId"]]
            return httpx.Response(200, json={"error": False, "data": {"embeds": [], "downloads": [
                {"provider": "utorrent", "quality": "1080p", "language": lang, "url": MAG.format(h=x, dn=dn)}
                for x, dn, lang in dl] + [{"provider": "mega", "url": "https://mega.nz/file/x", "language": "Latino"}]}})
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


def run(*args, key=None, monkeypatch=None):
    seen = []
    if monkeypatch:
        monkeypatch.setattr(spanish.LaMovieScraper, "gate", spanish.Gate(burst=99, every=0.001))
    async def go():
        async with _site(seen) as c:
            return await LaMovieScraper("https://lamovie.org").search(c, *args)
    return asyncio.run(go()), seen


def test_film_magnets_with_languages(monkeypatch):
    got, _ = run("Ray Gunn 2026", "movie", "tt1", None, None, monkeypatch=monkeypatch)
    assert [t.info_hash for t in got] == ["a" * 40, "b" * 40], "magnets only, not the file hosts"
    assert got[0].title == "Ray.Gunn.2026.1080P-Dual-Lat" and got[0].tracker == "lamovie"
    assert got[0].languages == ["Latino", "English", "Portuguese"]


def test_episode(monkeypatch):
    got, _ = run("Breaking Bad", "series", "tt2", 1, 2, monkeypatch=monkeypatch)
    assert [t.info_hash for t in got] == ["c" * 40]
    assert got[0].languages == ["Latino", "English"]


def test_spanish_title_from_tmdb_when_keyed(monkeypatch):
    spanish._ES_TITLES.clear()
    got, seen = run("Project Hail Mary 2026", "movie", "tt12042730", None, None, monkeypatch=monkeypatch)
    assert got == [] and not any(h == "api.themoviedb.org" for h, *_ in seen), "no key: no TMDB"
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "tmdb_api_key", "k")
    got, _ = run("Project Hail Mary 2026", "movie", "tt12042730", None, None, monkeypatch=monkeypatch)
    assert [t.info_hash for t in got] == ["d" * 40]
    assert got[0].title.startswith("Project Hail Mary 2026")
