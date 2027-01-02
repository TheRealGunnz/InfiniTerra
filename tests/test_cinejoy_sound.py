import httpx
import pytest

from app.scrapers import addon

BASE = "https://lightspeed.st/hls/7ab0b271-c052-4695-9e27-e36bd24695d7/1"


def _client(master: str):
    return httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=master if r.url.path.endswith("master.m3u8") else "ok")))


@pytest.mark.asyncio
async def test_picture_only_links_become_the_one_master(monkeypatch):
    async def allowed(url):
        return True
    monkeypatch.setattr("app.urlvalidate.url_allowed", allowed)
    scraper = addon.DirectAddonScraper("cinejoy", "http://runner/cinejoy")

    async def streams(*a):
        return [{"url": f"{BASE}/{q}p/playlist.m3u8", "title": f"Film {q}p"}
                for q in (720, 2160, 1080)]
    monkeypatch.setattr(scraper, "fetch_streams", streams)
    addon._CJ_MASTER.clear() if hasattr(addon._CJ_MASTER, "clear") else None
    async with _client('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,URI="a.m3u8"\n') as client:
        out = await scraper.search(client, "Film", "movie", "tt1")
    assert [t.magnet for t in out] == [f"{BASE}/master.m3u8"]
    assert "2160p" in out[0].title
