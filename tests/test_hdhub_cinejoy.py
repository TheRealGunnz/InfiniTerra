import asyncio

from app.scrapers import addon
from app.scrapers.base import Torrent


def test_cinejoy_link_gets_its_headers_and_one_site(monkeypatch):
    async def allowed(url, **k):
        return True

    monkeypatch.setattr("app.urlvalidate.url_allowed", allowed)

    class Answer:
        status_code = 200
        text = "#EXTM3U\n#EXT-X-STREAM-INF:X\nhttps://v.example/hls/ab-12/1080p/playlist.jpg\n"

    class Client:
        async def get(self, *a, **k):
            return Answer()

    addon._CJ_MASTER.__init__(60, 8)
    t = Torrent(info_hash="x", title="t", size=None, seeders=None, tracker="hdhub",
                magnet="http://h/resolve/cj/tmdb/1/1080p.m3u8")
    asyncio.run(addon._from_cinejoy(Client(), t))
    assert t.magnet == "https://v.example/hls/ab-12/master.m3u8"
    assert t.proxy_headers["Referer"] == "https://cinejoy.pk/"


def test_asks_again_until_the_link_is_there_then_remembers(monkeypatch):
    answers = [[{"url": "http://h/other"}], [{"url": "http://h/resolve/cj/x.m3u8"}],
               [{"url": "http://h/other"}]]

    async def fetch(self, *a):
        return answers.pop(0)

    monkeypatch.setattr(addon.DirectAddonScraper, "fetch_streams", fetch)
    addon._CJ_FOUND.__init__(60, 8)
    hd = addon.HdHubScraper("hdhub", "http://h")
    first = asyncio.run(hd.fetch_streams(None, "movie", "tt1", None, None))
    assert first == [{"url": "http://h/resolve/cj/x.m3u8"}]
    later = asyncio.run(hd.fetch_streams(None, "movie", "tt1", None, None))
    assert [s["url"] for s in later] == ["http://h/other", "http://h/resolve/cj/x.m3u8"]


def test_a_refused_signed_link_counts_as_dead():
    class Answer:
        status_code, text = 401, ""
        headers = {"content-type": "application/xml"}

    class Client:
        async def get(self, *a, **k):
            return Answer()

    assert asyncio.run(addon._is_dead(Client(), "https://x.r2.example/f", None))
