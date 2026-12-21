import asyncio
import json

import httpx
import pytest

from app import dmm
from app.cometnet import remote
from app.scrapers.base import Torrent
from app.scrapers.cometnet import CometNetScraper
from app.settings import get_settings


@pytest.fixture
def node(monkeypatch, tmp_path):
    s = get_settings()
    monkeypatch.setattr(s, "cometnet_enabled", True)
    monkeypatch.setattr(s, "cometnet_url", "http://127.0.0.1:8766/")
    monkeypatch.setattr(remote, "_CURSOR", tmp_path / "c.json")
    seen = []

    def h(req):
        seen.append(req)
        p, q = req.url.path, req.url.params
        if p == "/search":
            return httpx.Response(200, json={"torrents": [
                {"info_hash": "a" * 40, "title": "T", "size": 5, "seeders": None,
                 "tracker": "x", "file_index": 2}]})
        if p == "/torrents":
            rows = [[i, f"{i:040x}", f"t{i}", 9] for i in (1, 2, 3)]
            return httpx.Response(200, json={
                "last": 3, "rows": [r for r in rows if r[0] > int(q["after"])]})
        return httpx.Response(200, json={"shared": 1})
    real = httpx.AsyncClient
    monkeypatch.setattr(remote.httpx, "AsyncClient",
                        lambda **k: real(transport=httpx.MockTransport(h)))
    return seen


def test_search(node):
    async def go():
        async with remote.httpx.AsyncClient() as c:
            return await CometNetScraper().search(c, "q", "series", "tt1234567", 1, 2)
    got = asyncio.run(go())
    assert (got[0].tracker, got[0].file_idx) == ("cometnet:x", 2)
    assert dict(node[0].url.params) == {
        "imdb_id": "tt1234567", "season": "1", "episode": "2",
        "limit": "200", "wait": "2"}


def test_share_skips_what_came_from_cometnet(node):
    def t(h, tracker, size=1):
        return Torrent(info_hash=h * 40, title="T", size=size, seeders=1,
                       tracker=tracker), None

    async def go():
        remote.share("tt1234567", [t("a", "yts"), t("b", "cometnet:yts"),
                                   t("c", "yts", None)], None, None)
        remote.share("kitsu:1", [t("a", "yts")], None, None)
        await asyncio.gather(*remote._tasks)
    asyncio.run(go())
    assert len(node) == 1
    assert [x["info_hash"][0] for x in json.loads(node[0].content)["torrents"]] == ["a"]


def test_sync_resumes_and_survives_a_reset_node(node, monkeypatch):
    got = []
    monkeypatch.setattr(dmm, "upsert_rows", lambda rows: got.extend(rows) or len(rows))
    assert asyncio.run(remote.sync_once()) == 3
    assert asyncio.run(remote.sync_once()) == 0
    remote._CURSOR.write_text('{"after": 999}')
    assert asyncio.run(remote.sync_once()) == 3
