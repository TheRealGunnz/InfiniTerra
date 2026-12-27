"""Usenet searches: punctuation in names, pasted indexer links, refused
searches and the removal count (2026-12-22, "Love After Lockup: Relationship
Rehab" found nothing on Easynews and DrunkenSlug)."""

import asyncio
import json

import httpx
import pytest

from app import cfgstore, pipeline
from app.config_model import UserConfig
from app.scrapers.newznab import NewznabScraper
from app.settings import get_settings
from app.usenet import EasynewsSource, UsenetItem, UsenetRefused, newznab_key, usenet_query

KEY = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("raw,want", [
    ("Love After Lockup: Relationship Rehab S01E08", "Love After Lockup Relationship Rehab S01E08"),
    ("Grey's Anatomy", "Greys Anatomy"),
    ("Grey\u2019s Anatomy S02", "Greys Anatomy S02"),
    ("Spider-Man: No Way Home 2021", "Spider Man No Way Home 2021"),
    ("Law & Order", "Law and Order"),
    ("Pokémon!", "Pokémon"),
    ("Plain Name", "Plain Name"),
])
def test_usenet_query(raw, want):
    assert usenet_query(raw) == want


@pytest.mark.parametrize("raw", [
    KEY, f"  {KEY} ",
    f"https://drunkenslug.com/rss?t=5000&dl=1&i=123456&r={KEY}",
    f"https://api.nzbgeek.info/api?t=search&apikey={KEY}&q=x",
    f"https://idx.example/api?API_KEY={KEY}",
])
def test_newznab_key(raw):
    assert newznab_key(raw) == KEY


def test_newznab_key_leaves_unknown_links_alone():
    assert newznab_key("https://idx.example/rss?t=1") == "https://idx.example/rss?t=1"
    assert newznab_key("") == ""


def test_saved_config_keeps_only_the_key():
    c = UserConfig(newznabIndexers=[{"name": "DS", "url": "https://drunkenslug.com",
                                     "apiKey": f"https://drunkenslug.com/rss?i=1&r={KEY}"}])
    assert c.model_dump()["newznabIndexers"][0]["apiKey"] == KEY


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _allow(monkeypatch):
    async def ok(*a, **k):
        return True
    monkeypatch.setattr("app.scrapers.newznab.url_allowed", ok)


def test_newznab_sends_clean_query_and_plain_key(monkeypatch):
    _allow(monkeypatch)
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"channel": {"item": [{
            "title": "Love.After.Lockup.Relationship.Rehab.S01.1080p.WEB-DL-RAWR",
            "enclosure": {"@attributes": {"url": "https://idx/nzb/1", "length": "5"}}}]}})

    async def run():
        async with _client(handler) as c:
            s = NewznabScraper("DS", "https://idx.example", f"https://idx.example/rss?r={KEY}")
            return await s.search(c, "Love After Lockup: Relationship Rehab", "series", "tt1")
    got = asyncio.run(run())
    assert [x.url for x in got] == ["https://idx/nzb/1"]
    assert seen[0]["q"] == "Love After Lockup Relationship Rehab"
    assert seen[0]["apikey"] == KEY


@pytest.mark.parametrize("body,kind", [
    ('<?xml version="1.0"?><error code="100" description="Incorrect user credentials (wrong API key)"/>', "xml"),
    ({"error": {"@attributes": {"code": "100", "description": "Incorrect user credentials"}}}, "json"),
])
def test_newznab_refusal_is_raised(monkeypatch, body, kind):
    _allow(monkeypatch)

    def handler(req):
        if kind == "json":
            return httpx.Response(200, json=body)
        return httpx.Response(200, text=body)

    async def run():
        async with _client(handler) as c:
            await NewznabScraper("DS", "https://idx.example", "bad").search(c, "x", "series", "tt1")
    with pytest.raises(UsenetRefused) as e:
        asyncio.run(run())
    assert e.value.source == "DS" and "API key" in e.value.message


def test_newznab_limit_is_reported_as_said():
    with pytest.raises(UsenetRefused) as e:
        NewznabScraper("geek", "https://x", "k")._refused("500", "Request limit reached")
    assert e.value.message == "refused the search: Request limit reached"


def test_easynews_clean_query_and_refusal():
    seen = []

    def handler(req):
        seen.append(req.url.params["gps"])
        return httpx.Response(401 if len(seen) > 1 else 200, json={"data": []})

    async def run():
        async with _client(handler) as c:
            en = EasynewsSource("u", "p")
            assert await en.search(c, "Love After Lockup: Relationship Rehab") == []
            await en.search(c, "x")
    with pytest.raises(UsenetRefused) as e:
        asyncio.run(run())
    assert seen[0] == "Love After Lockup Relationship Rehab"
    assert e.value.source == "Easynews"


def _series(monkeypatch, tmp_path, search):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.metadata import MetaInfo
    monkeypatch.setattr(cfgstore, "_DIR", tmp_path)

    async def meta(*a, **k):
        return MetaInfo("tt0000002", "Love After Lockup: Relationship Rehab", 2026, "series",
                        episodes=[(1, i) for i in range(1, 10)])
    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(pipeline.NewznabScraper, "search", search)
    monkeypatch.setattr(get_settings(), "member_key", "it-test")
    c = TestClient(create_app(), headers={"Authorization": "Bearer it-test"})
    pipeline.stream_cache._data.clear()
    cfg = {"providers": [], "newznabIndexers": [
        {"name": "DS", "url": "https://idx.example", "apiKey": "bad"}],
        "statistics": {"showFilterStatsOnNoStreams": True}}
    cid = c.post("/api/config", json=cfg).json()["secret"]
    return c.get(f"/{cid}/stream/series/tt0000002:1:8.json").json()["streams"]


def test_refused_indexer_shows_an_error_row(monkeypatch, tmp_path):
    async def search(self, *a, **k):
        raise UsenetRefused(self.name, "refused the search: wrong API key")
    got = _series(monkeypatch, tmp_path, search)
    rows = [s for s in got if "DS" in s.get("name", "")]
    assert len(rows) == 1 and "wrong API key" in rows[0]["title"], json.dumps(got)


def test_other_episodes_count_as_not_this_episode(monkeypatch, tmp_path):
    asked = []

    async def search(self, client, q, *a, **k):
        asked.append(q)
        return [UsenetItem("Love.After.Lockup.Relationship.Rehab.S01E07.1080p.WEB-DL-RAWR",
                           10**9, "https://idx/nzb/7", "DS")]
    got = _series(monkeypatch, tmp_path, search)
    assert all(":" not in q for q in asked) and asked
    text = json.dumps(got, ensure_ascii=False)
    assert "not this title or episode: 1" in text, text
