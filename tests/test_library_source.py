import asyncio

import pytest

from app import library_source, pipeline
from app.config_model import UserConfig
from app.debrid import library
from app.metadata.cinemeta import MetaInfo
from app.scrapers.base import Torrent


def test_only_names_holding_the_title_are_looked_at():
    items = [Torrent(c * 40, n, None, None, "library") for c, n in
             (("a", "The.Dark.Knight.2008.1080p.mkv"), ("b", "Holiday videos"))]
    assert [t.title for t in library_source.about(items, ["The Dark Knight"])] \
        == ["The.Dark.Knight.2008.1080p.mkv"]


def test_finished_torrents_are_read_with_their_names():
    got = library._entries([{"hash": "AB", "filename": "x", "bytes": 5, "status": "downloaded"},
                            {"hash": "cd", "filename": "y", "status": "queued"}],
                           lambda x: x["status"] == "downloaded", "filename", "bytes")
    assert got == [("ab", "x", 5)]


@pytest.mark.parametrize("ticked", [True, False])
def test_the_library_is_a_source_when_ticked(monkeypatch, ticked):
    async def meta(*a, **k):
        return MetaInfo(imdb_id="tt0468569", type="movie", name="The Dark Knight", year=2008)

    async def entries(client, name, svc):
        return [("a" * 40, "The.Dark.Knight.2008.1080p.BluRay.x264-GRP.mkv", 8 * 10**9),
                ("b" * 40, "Another.Film.2008.1080p.mkv", 8 * 10**9)]

    async def check_cached(self, client, hashes):
        return {}

    from app.debrid.torbox import TorboxService

    async def nothing(self, client):
        return []
    from app.nzb_services import TorboxUsenet
    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(library, "entries", entries)
    monkeypatch.setattr(library_source, "entries", entries)
    monkeypatch.setattr(TorboxService, "check_cached", check_cached)
    monkeypatch.setattr(TorboxUsenet, "downloads", nothing)
    config = UserConfig(providers=[], searchLibrary=ticked,
                        debridServices=[{"service": "torbox", "apiKey": "k"}])
    out = asyncio.run(pipeline.get_streams(config, "movie", "tt0468569", f"lib{ticked}"))
    urls = [s.get("url", "") for s in out]
    assert any("a" * 40 in u for u in urls) is ticked
    assert not any("b" * 40 in u for u in urls)
