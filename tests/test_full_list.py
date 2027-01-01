"""A list that reaches its limit from torrents takes no direct streams, and
doesn't wait for them (user's call, 2027-01-01)."""
import asyncio

from app import pipeline
from app.config_model import UserConfig
from app.filtering.config import FilterConfig
from app.scrapers.base import Torrent

from test_searchcache import _world


def _run(monkeypatch, limit):
    calls, direct = [], {"started": 0, "cancelled": 0}
    _world(monkeypatch, calls)
    pipeline._DIRECT_TASKS._data.clear()
    pipeline.stream_cache._data.clear()

    class Slow:
        async def search(self, *a):
            direct["started"] += 1
            try:
                await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                direct["cancelled"] += 1
                raise
            return [Torrent(info_hash="d" * 40, title="Show S01E01 1080p", size=5, seeders=None,
                            tracker="cinejoy", magnet="https://v.example/a.mp4", trusted=True)]
    monkeypatch.setitem(pipeline._DIRECT_MAKERS, "cinejoy", (lambda s: Slow(), "CJY"))
    cfg = UserConfig(providers=["knaben", "cinejoy"], enableTorrent=True,
                     filtering=FilterConfig.model_validate(
                         {"resultLimits": {"mode": "independent", "global": limit}}))

    async def go():
        began = asyncio.get_running_loop().time()
        out = await pipeline.get_streams(cfg, "series", "tt0000001:1:1", "s")
        took = asyncio.get_running_loop().time() - began
        await asyncio.sleep(0.05)
        return out, took
    out, took = asyncio.run(go())
    return [s for s in out if "v.example" in s.get("url", "")], took, direct


def test_a_full_list_stops_the_direct_sources(monkeypatch):
    found, took, direct = _run(monkeypatch, limit=1)
    assert not found and took < 0.4
    assert direct["started"] == direct["cancelled"]


def test_a_short_list_still_gets_them(monkeypatch):
    found, _took, direct = _run(monkeypatch, limit=9)
    assert len(found) == 1 and direct == {"started": 1, "cancelled": 0}
