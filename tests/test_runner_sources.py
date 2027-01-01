"""The provider runner's sources: read like a direct-stream addon, and only
our own runner may sit on a private address."""
import asyncio

import httpx

from app.scrapers.addon import DirectAddonScraper
from app.scrapers.runner import RUNNER, runner_scraper
from app import source_status


def _client(seen):
    def h(req):
        seen.append(str(req.url))
        if req.url.path.endswith(".json"):
            return httpx.Response(200, json={"streams": [
                {"name": "vidrock", "title": "Vidrock Atlas - 1080p\nThe Film", "url": "https://cdn.x/a.m3u8",
                 "behaviorHints": {"proxyHeaders": {"request": {"Referer": "https://vidrock.net/"}}}}]})
        return httpx.Response(200, headers={"content-type": "application/vnd.apple.mpegurl"})
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


def test_runner_source_reads_local_addon(monkeypatch):
    async def allowed(url, **k):
        return "127.0.0.1" not in url
    monkeypatch.setattr("app.urlvalidate.url_allowed", allowed)
    seen = []

    async def go():
        async with _client(seen) as c:
            got = await runner_scraper("vidrock", "http://127.0.0.1:52031").search(
                c, "The Film", "movie", "tt1")
            blocked = await DirectAddonScraper("x", "http://127.0.0.1:52031/vidrock").search(
                c, "The Film", "movie", "tt1")
        return got, blocked
    got, blocked = asyncio.run(go())
    assert seen[0] == "http://127.0.0.1:52031/vidrock/stream/movie/tt1.json"
    assert len(got) == 1 and got[0].tracker == "vidrock" and got[0].magnet == "https://cdn.x/a.m3u8"
    assert got[0].proxy_headers == {"Referer": "https://vidrock.net/"}
    assert blocked == [], "a user's addon on a private address stays refused"


def test_every_runner_source_is_listed():
    for n in RUNNER:
        assert source_status.SOURCES[n][1] == "Direct streams"
        assert source_status.available(n)


def test_runner_links_keep_their_headers(monkeypatch):
    """A runner source's link reaches the player with the headers it needs."""
    import pytest  # noqa: F401
    from app import pipeline
    from app.config_model import UserConfig
    from app.metadata import MetaInfo
    from app.scrapers import Torrent

    async def meta(*a, **k):
        return MetaInfo(imdb_id="tt0000001", name="Test Movie", year=2024, type="movie")
    monkeypatch.setattr(pipeline, "get_meta", meta)
    pipeline.stream_cache._data.clear()

    class Nothing:
        name, supports = "none", {"movie", "series"}

        async def search(self, *a, **k):
            return []

    class Runner:
        name, supports = "vidrock", {"movie", "series"}

        async def search(self, *a, **k):
            t = Torrent(info_hash="ab" * 20, title="Test Movie 2024 1080p", size=None,
                        seeders=None, tracker="vidrock", magnet="https://cdn.x/a.m3u8")
            t.proxy_headers = {"Referer": "https://vidrock.net/"}
            return [t]
    monkeypatch.setattr(pipeline, "_build_scrapers", lambda c: [Nothing()])
    _, badge = pipeline._DIRECT_MAKERS["vidrock"]
    monkeypatch.setitem(pipeline._DIRECT_MAKERS, "vidrock", (lambda s: Runner(), badge))
    ss = asyncio.run(pipeline.get_streams(UserConfig(providers=["vidrock"]), "movie", "tt0000001"))
    got = [s for s in ss if s.get("url") == "https://cdn.x/a.m3u8"]
    assert got, ss
    assert got[0]["behaviorHints"]["notWebReady"]
    assert got[0]["behaviorHints"]["proxyHeaders"] == {"request": {
        "Referer": "https://vidrock.net/", "Origin": "https://vidrock.net"}}
