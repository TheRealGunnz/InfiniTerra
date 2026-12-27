"""The Mode tab: auto-play groups, "Are you still there?", download links,
errors, statistics, preloading and the next-episode cache, after AIOStreams."""
import asyncio

import pytest

from app import pipeline, playmode
from app.config_model import UserConfig
from app.debrid.base import CachedFile
from app.metadata import MetaInfo

GB = 1024 ** 3


class Svc:
    name, short, api_key, supports_cache_check = "torbox", "TB", "k", True
    key_ok = True
    resolved: list = []

    async def validate_key(self, client):
        return self.key_ok

    async def check_cached(self, client, hashes):
        # a and c are cached
        return {h: [CachedFile(0, f"Show.S01E0{h[0] == 'a' and 1 or 2}.1080p.mkv", int(2.5 * GB))]
                for h in hashes if h[0] in "ac"}

    async def resolve(self, client, info_hash, idx, s, e):
        Svc.resolved.append((info_hash[0], s, e))
        return f"https://cdn.example/{info_hash[0]}"


def _release(c, res, group, ep="S01E01"):
    return pipeline.Torrent(info_hash=c * 40, title=f"Show {ep} {res} WEB-DL x264-{group}",
                            size=int(2.5 * GB), seeders=9, tracker="idx")


@pytest.fixture
def world(monkeypatch):
    async def meta(client, kind, imdb):
        return MetaInfo(imdb_id="tt0000002", name="Show", year=2024, type="series",
                        episodes=[(1, 1), (1, 2), (1, 3)])

    async def nothing(client, cfg, m, req):
        return req

    found = {"items": [_release("a", "1080p", "AAA"), _release("b", "720p", "BBB"),
                       _release("d", "1080p", "DDD")]}

    class Source:
        # answers per episode, so not one of the sources keyed by words alone
        name, supports = "testidx", {"movie", "series"}

        async def search(self, client, q, kind, imdb, season, episode):
            ep = f"S{season or 1:02d}E{episode or 1:02d}"
            return [_release(t.info_hash[0], "1080p" if t.title.count("1080p") else "720p",
                             t.title.rsplit("-", 1)[1], ep) for t in found["items"]]
    Svc.key_ok = True
    Svc.resolved = []
    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(pipeline.lookups, "complete", nothing)
    monkeypatch.setattr(pipeline, "_build_scrapers", lambda c: [Source()])
    monkeypatch.setattr(pipeline, "build_service", lambda *a: Svc())
    monkeypatch.setattr(playmode, "_KEY_OK", playmode.TTLCache(ttl=60))
    pipeline.stream_cache._data.clear()
    pipeline._RUNS._data.clear()
    pipeline._FORCED._data.clear()
    return found


def _cfg(**kw):
    return UserConfig(debridServices=[{"service": "torbox", "apiKey": "k"}], **kw)


def _get(cfg, vid="tt0000002:1:1", secret="s"):
    return asyncio.run(pipeline.get_streams(cfg, "series", vid, secret))


def _playable(streams):
    return [s for s in streams if "url" in s]


def test_auto_play_groups_follow_the_chosen_method(world):
    got = _playable(_get(_cfg()))
    groups = [s["behaviorHints"]["bingeGroup"] for s in got]
    assert groups[0] == "infiniterra|1080p|WEB-DL|AAA"
    got = _playable(_get(_cfg(autoPlay={"method": "matchingIndex"})))
    assert [s["behaviorHints"]["bingeGroup"] for s in got] == [
        f"infiniterra|{i}" for i in range(len(got))]
    got = _playable(_get(_cfg(autoPlay={"method": "firstFile"})))
    assert {s["behaviorHints"]["bingeGroup"] for s in got} == {"infiniterra"}
    got = _playable(_get(_cfg(autoPlay={"attributes": ["service", "cached", "size", "nope"]})))
    assert got[0]["behaviorHints"]["bingeGroup"] == "infiniterra|torbox|cached|2-3GB"
    got = _playable(_get(_cfg(autoPlay={"enabled": False})))
    assert all("bingeGroup" not in s["behaviorHints"] for s in got)


def test_size_groups_match_aiostreams():
    MB = 1024 ** 2
    assert [playmode._size_bucket(x) for x in (50 * MB, 200 * MB, 2.5 * GB, 100 * MB, 7 * GB, 30 * GB)] \
        == ["0-100MB", "100-300MB", "2-3GB", "5GB+", "5-7GB", "25-38GB"]


def test_are_you_still_there_stops_auto_play(world, monkeypatch):
    from fastapi.testclient import TestClient

    from app import config_model
    from app.main import create_app
    cfg = _cfg(areYouStillThere={"enabled": True, "episodesBeforeCheck": 3})
    config_model.load_config.cache_clear()
    playmode._STILL._data.clear()
    import app.routes.stremio as st
    monkeypatch.setattr(st, "load_config", lambda secret: cfg)
    monkeypatch.setattr(st, "_throttle", lambda *a, **k: None)
    c = TestClient(create_app())
    has = []
    for ep in (1, 2, 3, 1):
        r = c.get(f"/sec/stream/series/tt0000002:1:{ep}.json").json()["streams"]
        has.append(all("bingeGroup" in s["behaviorHints"] for s in _playable(r)))
    assert has == [True, True, False, True]


def test_download_links_errors_and_statistics(world):
    got = _get(_cfg(externalDownloads=True))
    downloads = [s for s in got if "externalUrl" in s and "Download" in s["title"]]
    assert len(downloads) == len(_playable(got))
    i = got.index(downloads[0])
    assert got[i - 1]["url"] == downloads[0]["externalUrl"]

    Svc.key_ok = False
    playmode._KEY_OK._data.clear()      # answers are kept for an hour
    got = _get(_cfg())
    assert got[-1]["name"] == "[❌] torbox" and "API key" in got[-1]["title"]
    pipeline.stream_cache._data.clear()
    assert not any(s["name"].startswith("[❌]") for s in _get(_cfg(hideErrors=True)))
    Svc.key_ok = True
    playmode._KEY_OK._data.clear()

    got = _get(_cfg(statistics={"enabled": True}))
    titles = [s["name"] for s in got if "url" not in s]
    assert titles == ["🧩 Sources", "🔍 Removal Reasons", "⏱️ Timing"]
    assert "testidx: 3 found" in got[-3]["title"]
    got = _get(_cfg(statistics={"enabled": True, "position": "top", "statsToShow": ["timing"]}))
    assert got[0]["name"] == "⏱️ Timing" and "Total" in got[0]["title"]


def test_why_nothing_was_left_is_shown(world):
    cfg = _cfg(filtering={"excludedResolutions": ["1080p", "720p"]})
    got = _get(cfg)
    assert [s["name"] for s in got] == ["🔍 Removal Reasons"]
    assert "Nothing was left" in got[0]["title"] and "excluded Resolutions: 3" in got[0]["title"]
    pipeline.stream_cache._data.clear()
    assert _get(_cfg(filtering={"excludedResolutions": ["1080p", "720p"]},
                     statistics={"showFilterStatsOnNoStreams": False})) == []
    world["items"] = []
    pipeline.stream_cache._data.clear()
    from app import searchcache   # the sources' saved answers too
    searchcache._cache = searchcache.SearchCache(None, 10 ** 9)
    assert [s["name"] for s in _get(_cfg())] == ["🔍 No results"]


def test_preload_resolves_the_chosen_results(world, monkeypatch):
    calls = []

    async def resolve_link(config, service, h, idx, s, e):
        calls.append((service, h[0], s, e))
    import app.routes.playback as pb
    monkeypatch.setattr(pb, "resolve_link", resolve_link)

    async def go(cfg):
        out = await pipeline.get_streams(cfg, "series", "tt0000002:1:1", "s")
        await asyncio.sleep(0.05)
        return out
    got = asyncio.run(go(_cfg(preloadStreams={"enabled": True}, formatName="{stream.preloading[\"🔥\"||\"\"]}")))
    assert calls == [("torbox", "a", 1, 1)]
    assert _playable(got)[0]["name"] == "🔥"
    calls.clear()
    pipeline.stream_cache._data.clear()
    asyncio.run(go(_cfg(preloadStreams={"enabled": True, "singleStream": False,
                                        "selector": "uncached(streams)"},
                        filtering={"excludeUncached": False})))
    assert calls == [("torbox", "b", 1, 1), ("torbox", "d", 1, 1)]


def test_force_next_episode_uses_the_selector_not_the_name(world):
    # a formatter that hides ⚡ used to fool this; "exclude uncached" used to hide the candidates
    cfg = _cfg(forceCacheNextEpisode=True, formatName="{stream.resolution}",
               filtering={"excludeUncached": True})

    async def go(c):
        async with __import__("httpx").AsyncClient() as client:
            await pipeline.force_next_episode(client, c, "series", "tt0000002:1:1", "s")
    # the default adds nothing while a cached one exists
    asyncio.run(go(cfg))
    assert Svc.resolved == []
    pipeline._FORCED._data.clear()
    asyncio.run(go(cfg.model_copy(update={"precacheSelector": "uncached(streams)"})))
    assert Svc.resolved == [("b", 1, 2)]
    # once per episode
    asyncio.run(go(cfg.model_copy(update={"precacheSelector": "uncached(streams)"})))
    assert Svc.resolved == [("b", 1, 2)]


def test_prepared_next_episode_lasts_until_it_is_reached(world):
    import time

    async def go():
        await pipeline.get_streams(_cfg(prepareNextEpisode=True), "series", "tt0000002:1:1", "s")
        await asyncio.sleep(0.1)
    asyncio.run(go())
    key = pipeline._result_key(_cfg(prepareNextEpisode=True), "series", "tt0000002:1:2", "s")
    assert pipeline.stream_cache._data[key][1] - time.time() > 2.5 * 3600
