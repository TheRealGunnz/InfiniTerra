"""Fan Favorite passes the live Cows addon through, unchanged."""
import pytest
from fastapi.testclient import TestClient

from app import cows
from app.config_model import UserConfig

UP = {
    "manifest.json": {"id": "live.infiniterra.cows", "idPrefixes": ["cows-247"], "types": ["movie"],
                      "catalogs": [{"type": "movie", "id": "cows", "name": "24/7 Cows",
                                    "extra": [{"name": "search"}]}]},
    "catalog/movie/cows.json": {"metas": [{"id": "cows-247", "name": "24/7 Cows"}]},
    "catalog/movie/cows/search=brown%20cow.json": {"metas": [{"id": "cows-247"}]},
    "meta/movie/cows-247.json": {"meta": {"id": "cows-247", "name": "24/7 Cows"}},
    "stream/movie/cows-247.json": {"streams": [{"name": "Cows 🐄",
                                                "url": "https://cows.infiniterra.live/cows.m3u8"}]},
}


@pytest.fixture
def client(monkeypatch):
    asked = []

    async def get(path):
        asked.append(path)
        return UP.get(path)
    monkeypatch.setattr(cows, "_get", get)
    monkeypatch.setattr(cows, "_MANIFEST", cows.TTLCache(ttl=60))
    import app.routes.stremio as st
    on = {"on": UserConfig(enableCows247=True), "off": UserConfig()}
    monkeypatch.setattr(st, "load_config", lambda secret: on.get(secret))
    monkeypatch.setattr(st, "_throttle", lambda *a, **k: None)
    from app.main import create_app
    c = TestClient(create_app())
    c.asked = asked
    return c


def test_manifest_takes_on_what_cows_offers(client):
    m = client.get("/on/manifest.json").json()
    assert m["catalogs"] == UP["manifest.json"]["catalogs"]
    assert "cows-247" in m["resources"][0]["idPrefixes"]
    assert m["resources"][1] == {"name": "meta", "types": ["movie"], "idPrefixes": ["cows-247"]}
    off = client.get("/off/manifest.json").json()
    assert off["catalogs"] == [] and len(off["resources"]) == 1


def test_answers_come_back_unchanged(client):
    assert client.get("/on/catalog/movie/cows.json").json() == UP["catalog/movie/cows.json"]
    assert client.get("/on/catalog/movie/cows/search=brown cow.json").json()["metas"]
    assert client.get("/on/meta/movie/cows-247.json").json() == UP["meta/movie/cows-247.json"]
    assert client.get("/on/stream/movie/cows-247.json").json() == UP["stream/movie/cows-247.json"]


def test_off_or_odd_requests_reach_nothing(client):
    assert client.get("/off/catalog/movie/cows.json").status_code == 404
    assert client.get("/off/stream/movie/cows-247.json").json() == {"streams": []}
    assert client.get("/on/meta/movie/tt0000001.json").json() == {"meta": None}
    assert client.get("/nope/catalog/movie/cows.json").status_code == 400
    assert not [p for p in client.asked if p.startswith("stream/") and "tt" in p]


def test_a_broken_cows_gives_empty_answers(client, monkeypatch):
    async def down(path):
        return None
    monkeypatch.setattr(cows, "_get", down)
    assert client.get("/on/stream/movie/cows-247.json").json() == {"streams": []}
    assert client.get("/on/catalog/movie/cows.json").json() == {"metas": []}
    assert client.get("/on/manifest.json").json()["catalogs"] == cows._FALLBACK["catalogs"]


def test_status_reads_the_landing_page(monkeypatch):
    import asyncio

    import httpx
    landing = {"services": {"cows": {"state": "up"}},
               "cams": {"main": {"state": "up", "playing": True}, "backup": {"state": "down"},
                        "third": {"state": "weird", "playing": True}}}

    async def get(client, url, **kw):
        return httpx.Response(200, json=landing, request=httpx.Request("GET", url))
    monkeypatch.setattr(cows, "bounded_get", get)
    monkeypatch.setattr(cows, "_STATUS", cows.TTLCache(ttl=30))
    assert asyncio.run(cows.status()) == {"cows": "up", "cams": [
        {"state": "up", "playing": True}, {"state": "down", "playing": False},
        {"state": "unknown", "playing": True}]}

    async def broken(client, url, **kw):
        raise httpx.ConnectError("no")
    monkeypatch.setattr(cows, "bounded_get", broken)
    monkeypatch.setattr(cows, "_STATUS", cows.TTLCache(ttl=30))
    assert asyncio.run(cows.status())["cows"] == "unknown"
