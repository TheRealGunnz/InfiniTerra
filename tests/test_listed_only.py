"""Hashes only DMM, Zilean or CometNet returned are shown only when the
user's debrid service has them cached (2026-12-24)."""
import asyncio

from app import pipeline, playmode
from app.config_model import UserConfig
from app.debrid.base import CachedFile
from app.metadata import MetaInfo
from app.scrapers.base import Torrent

GB = 1024 ** 3


class Svc:
    name, short, api_key, supports_cache_check, key_ok = "torbox", "TB", "k", True, True

    async def validate_key(self, client):
        return True

    async def check_cached(self, client, hashes):
        # only hashes starting with "a" are cached
        return {h: [CachedFile(0, "Film.2020.1080p.mkv", 2 * GB)] for h in hashes if h[0] == "a"}


def _t(c, group, tracker="x"):
    return Torrent(info_hash=c * 40, title=f"Film 2020 1080p WEB-DL x264-{group}",
                   size=2 * GB, seeders=None if tracker != "x" else 5, tracker=tracker)


def _run(monkeypatch, sources, cfg):
    async def meta(client, kind, imdb):
        return MetaInfo(imdb_id="tt0000009", name="Film", year=2020, type="movie")

    async def nothing(client, c, m, req):
        return req

    scrapers = []
    for name, found in sources.items():
        class S:
            supports = {"movie", "series"}

            async def search(self, client, q, *a, _f=found):
                return [Torrent(**{**vars(t)}) for t in _f]
        s = S()
        s.name = s.provider = name
        scrapers.append(s)
    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(pipeline.lookups, "complete", nothing)
    monkeypatch.setattr(pipeline, "_build_scrapers", lambda c: scrapers)
    monkeypatch.setattr(pipeline, "build_service", lambda *a: Svc())
    monkeypatch.setattr(playmode, "_KEY_OK", playmode.TTLCache(ttl=60))
    pipeline.stream_cache._data.clear()
    got = asyncio.run(pipeline.get_streams(cfg, "movie", "tt0000009", "s"))
    return " ".join(s.get("name", "") + s.get("title", "") + s.get("url", "") for s in got)


def test_list_only_hashes_need_to_be_cached(monkeypatch):
    out = _run(monkeypatch, {
        "dmm": [_t("a", "CACHED", "dmm"), _t("b", "DEADDMM", "dmm")],
        "cometnet": [_t("c", "DEADNET", "cometnet:yts")],
    }, UserConfig(providers=["dmm", "cometnet"],
                  debridServices=[{"service": "torbox", "apiKey": "k"}]))
    assert "CACHED" in out
    assert "b" * 40 not in out and "c" * 40 not in out


def test_uncached_only_when_a_tracker_found_it_too(monkeypatch):
    out = _run(monkeypatch, {
        "dmm": [_t("b", "ALSOLISTED", "dmm"), _t("e", "DEADDMM", "dmm")],
        "cometnet": [_t("c", "DEADNET", "cometnet:yts")],
        "knaben": [_t("d", "SEEDED"), _t("b", "ALSOSEEDED")],
    }, UserConfig(providers=["dmm", "cometnet", "knaben"],
                  debridServices=[{"service": "torbox", "apiKey": "k"}],
                  filtering={"excludeUncached": False}))
    assert "d" * 40 in out and "b" * 40 in out       # uncached, from a tracker
    assert "c" * 40 not in out and "e" * 40 not in out


def test_no_plain_torrents_from_the_lists(monkeypatch):
    out = _run(monkeypatch, {
        "dmm": [_t("b", "DEADDMM", "dmm")],
        "knaben": [_t("d", "SEEDED")],
    }, UserConfig(providers=["dmm", "knaben"]))
    assert "SEEDED" in out and "DEADDMM" not in out and "b" * 40 not in out
