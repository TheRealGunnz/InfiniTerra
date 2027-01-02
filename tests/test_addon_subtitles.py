import pytest

from app.scrapers import addon


@pytest.mark.asyncio
async def test_a_direct_addons_subtitles_are_kept(monkeypatch):
    async def yes(*a):
        return True

    async def no(*a):
        return False
    monkeypatch.setattr("app.urlvalidate.url_allowed", yes)
    monkeypatch.setattr(addon, "_is_dead", no)
    scraper = addon.DirectAddonScraper("hdhub4u", "http://runner/hdhub4u")

    async def streams(*a):
        return [{"url": "https://host.example/a.m3u8", "title": "Film 1080p",
                 "subtitles": [{"id": "1", "lang": "Hindi", "url": "https://host.example/hi.vtt"},
                               {"url": "file:///etc/passwd"}]}]
    monkeypatch.setattr(scraper, "fetch_streams", streams)
    out = await scraper.search(None, "Film", "movie", "tt1")
    assert [x["lang"] for x in out[0].subtitles] == ["Hindi"]
