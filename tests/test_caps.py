"""Cap/ordering semantics — stub scrapers + meta so the pipeline is offline."""

import pytest

from app import pipeline
from app.config_model import UserConfig
from app.metadata import MetaInfo
from app.scrapers import Torrent

_META = MetaInfo(imdb_id="tt0000001", name="Test Movie", year=2024, type="movie")


def _torrent(i, res_label, seeds=100):
    return Torrent(info_hash=f"{i:040x}", title=f"Test Movie 2024 {res_label}",
                   size=1_000_000_000 + i * 50_000_000, seeders=seeds, tracker="test")


class _FakeScraper:
    name = "fake"
    supports = {"movie", "series"}

    def __init__(self, torrents):
        self._torrents = torrents

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        return self._torrents


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    async def _meta(*a, **k):
        return _META
    monkeypatch.setattr(pipeline, "get_meta", _meta)
    pipeline.stream_cache._data.clear()


async def _run(config, torrents):
    monkey_scraper = _FakeScraper(torrents)
    orig = pipeline._build_scrapers
    pipeline._build_scrapers = lambda c: [monkey_scraper]
    try:
        return await pipeline.get_streams(config, "movie", "tt0000001")
    finally:
        pipeline._build_scrapers = orig


@pytest.mark.asyncio
async def test_per_resolution_cap():
    ts = [_torrent(i, "1080p") for i in range(10)] + [_torrent(i + 10, "2160p") for i in range(10)]
    cfg = UserConfig(maxReturnPerQuality=3, enableTorrent=True)
    ss = await _run(cfg, ts)
    res_names = [s["name"].split("\n")[1] for s in ss]
    assert res_names.count("1080p") == 3 and res_names.count("2160p") == 3


@pytest.mark.asyncio
async def test_total_cap():
    ts = [_torrent(i, "1080p") for i in range(10)]
    cfg = UserConfig(totalResults=4, maxReturnPerQuality=0, enableTorrent=True)
    ss = await _run(cfg, ts)
    assert len(ss) == 4


@pytest.mark.asyncio
async def test_resolution_order():
    ts = [_torrent(1, "720p"), _torrent(2, "1080p"), _torrent(3, "2160p")]
    cfg = UserConfig(resolutionOrder=["720p", "1080p", "2160p"], enableTorrent=True)
    ss = await _run(cfg, ts)
    assert [s["name"].split("\n")[1] for s in ss] == ["720p", "1080p", "2160p"]
