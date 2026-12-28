"""The shared answer cache and the per-source pace (2026-12-24)."""
import asyncio
import os
import time

import pytest

from app import pacing, pipeline, searchcache
from app.metadata import MetaInfo
from app.scrapers.base import Torrent


def _t(c="a", title="Show S01E01 1080p"):
    return Torrent(info_hash=c * 40, title=title, size=10, seeders=3, tracker="x",
                   posted="2024-01-01", languages=["English"], provider="knaben")


class Src:
    provider = "knaben"

    def __init__(self, name="knaben", base_url="https://k"):
        self.name, self.base_url = name, base_url


def test_saved_answers_survive_a_restart(tmp_path):
    path = str(tmp_path / "s.db")

    async def first():
        c = searchcache.SearchCache(path, 10 ** 9)
        c.put("k1", "knaben", [_t()], 3600)
        c.failed("k2", "tpb")
        await c.flush()

    async def second():
        c = searchcache.SearchCache(path, 10 ** 9)
        got = await c.get_many(["k1", "k2", "k3"])
        return c, got

    asyncio.run(first())
    c, got = asyncio.run(second())
    assert set(got) == {"k1", "k2"}
    assert got["k1"].fresh and got["k1"].ok
    t = got["k1"].results[0]
    assert (t.info_hash, t.title, t.languages, t.provider) == ("a" * 40, "Show S01E01 1080p",
                                                                ["English"], "knaben")
    assert t.age and t.age > 1000           # worked out again from the date
    assert not got["k2"].ok
    assert c.total > 0


def test_stale_answers_are_used_and_old_ones_dropped(monkeypatch):
    c = searchcache.SearchCache(None, 10 ** 9)
    c.put("k", "knaben", [_t()], 60)
    now = time.time()
    monkeypatch.setattr(searchcache.time, "time", lambda: now + 120)
    hit = asyncio.run(c.get("k"))
    assert hit and not hit.fresh and hit.results
    monkeypatch.setattr(searchcache.time, "time", lambda: now + searchcache.MAX_AGE + 1)
    assert asyncio.run(c.get("k")) is None


def test_failures_are_remembered_briefly(monkeypatch):
    c = searchcache.SearchCache(None, 10 ** 9)
    c.failed("k", "tpb", 300)
    assert not asyncio.run(c.get("k")).ok
    now = time.time()
    monkeypatch.setattr(searchcache.time, "time", lambda: now + 301)
    assert asyncio.run(c.get("k")) is None


def test_the_cap_drops_the_oldest_first(tmp_path):
    async def go():
        c = searchcache.SearchCache(str(tmp_path / "s.db"), 6000)
        for i in range(30):
            c.put(f"k{i}", "knaben", [_t(title=f"Title {i} " + os.urandom(200).hex())], 3600)
            await c.flush()
        return c
    c = asyncio.run(go())
    rows = c._writer.submit(lambda: c._conn().execute(
        "SELECT key FROM answers ORDER BY stored").fetchall()).result()
    keys = [k for (k,) in rows]
    assert c.total <= 6000 and "k29" in keys and "k0" not in keys


def test_a_damaged_file_is_started_over(tmp_path):
    p = tmp_path / "s.db"
    p.write_bytes(b"this is not a database" * 100)
    c = searchcache.SearchCache(str(p), 10 ** 9)
    assert c.ok and c.total == 0


def test_keys_share_what_can_be_shared():
    k = searchcache.key_for
    a = k(Src(), "Show", "series", "tt1", 1, 1, query_only=True, by_id=False)
    b = k(Src(), "show ", "series", "tt1", 1, 2, query_only=True, by_id=False)
    assert a == b                    # the words alone, every episode
    assert k(Src(), "Show", "series", "tt1", 1, 1, False, False) != \
        k(Src(), "Show", "series", "tt1", 1, 2, False, False)
    assert k(Src(), "x", "series", "tt1", 1, 1, False, True) == \
        k(Src(), "y", "series", "tt1", 1, 1, False, True)       # by id
    # a source someone set up themselves never shares with others
    assert a != k(Src(base_url="https://mine"), "Show", "series", "tt1", 1, 1, True, False)


def test_freshness_follows_the_age_of_the_title():
    from datetime import date, timedelta
    day = lambda n: (date.today() - timedelta(days=n)).isoformat()
    m = MetaInfo(imdb_id="tt1", name="x", year=2020, type="series",
                 episode_info={(1, 1): ("a", day(2)), (1, 2): ("b", day(30))},
                 released=day(2000))
    assert pipeline._freshness(m, 1, 1) == 30 * 60
    assert pipeline._freshness(m, 1, 2) == 3 * 3600
    assert pipeline._freshness(m, None, None) == 12 * 3600
    new = MetaInfo(imdb_id="tt2", name="y", year=date.today().year, type="movie")
    assert pipeline._freshness(new, None, None) == 3 * 3600


def test_the_pace_holds_users_back_briefly_and_refreshes_more():
    pacing._budgets.clear()
    b = pacing.budget("sktorrent")           # 3 at once, then one every 3 s
    assert asyncio.run(pacing.take("sktorrent"))
    assert pacing.spare("sktorrent") is False  # refreshes leave the last 2 to users
    assert asyncio.run(pacing.take("sktorrent")) and asyncio.run(pacing.take("sktorrent"))
    t0 = time.monotonic()
    assert asyncio.run(pacing.take("sktorrent")) is False   # 3 s away: not waited for
    assert time.monotonic() - t0 < 0.1
    assert asyncio.run(pacing.take("dmm"))                  # ours: no limit
    assert b.burst == 3


def _world(monkeypatch, calls, answer=None):
    async def meta(client, kind, imdb):
        return MetaInfo(imdb_id="tt0000002", name="Show", year=2020, type="series",
                        episodes=[(1, 1), (1, 2)], released="2020-01-01")

    async def nothing(client, cfg, m, req):
        return req

    class Source:
        name = provider = "knaben"
        supports = {"movie", "series"}

        async def search(self, client, q, kind, imdb, season, episode):
            calls.append(q)
            if answer == "fail":
                raise RuntimeError("down")
            return [_t("b", "Show S01E01 1080p WEB-DL x264-A"),
                    _t("c", "Show S01E02 1080p WEB-DL x264-A")]

    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(pipeline.lookups, "complete", nothing)
    monkeypatch.setattr(pipeline, "_build_scrapers", lambda c: [Source()])
    pipeline.stream_cache._data.clear()


def test_the_next_user_and_episode_come_from_the_cache(monkeypatch):
    from app.config_model import UserConfig
    calls = []
    _world(monkeypatch, calls)
    cfg = UserConfig(providers=["knaben"], emitRawStreams=True)
    asyncio.run(pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u1"))
    asked = len(calls)
    assert asked >= 1
    pipeline.stream_cache._data.clear()
    asyncio.run(pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u2"))
    assert len(calls) == asked               # nobody asked the site again
    asyncio.run(pipeline.get_streams(cfg, "series", "tt0000002:1:2", "u3"))
    # the next episode: only its own "Show S01E02"; "Show S01" and "Show" are saved
    assert calls[asked:] == ["Show S01E02"]


def test_a_failing_site_is_not_asked_by_everyone(monkeypatch):
    from app.config_model import UserConfig
    calls = []
    _world(monkeypatch, calls, "fail")
    cfg = UserConfig(providers=["knaben"], emitRawStreams=True)
    asyncio.run(pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u1"))
    asked = len(calls)
    pipeline.stream_cache._data.clear()
    asyncio.run(pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u2"))
    assert len(calls) == asked


def test_same_search_at_once_is_made_once(monkeypatch):
    from app.config_model import UserConfig
    calls = []
    _world(monkeypatch, calls)
    cfg = UserConfig(providers=["knaben"], emitRawStreams=True)

    async def both():
        await asyncio.gather(pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u1"),
                             pipeline.get_streams(cfg, "series", "tt0000002:1:1", "u2"))
    asyncio.run(both())
    assert len(calls) == len(set(calls))


def test_keyed_sources_are_checked_with_the_hosts_own_key(monkeypatch):
    from app import source_status
    from app.settings import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "orion_api_key", None)
    assert source_status.paused("orion")
    monkeypatch.setattr(s, "orion_api_key", "k" * 32)
    assert not source_status.paused("orion")
    sc = source_status._scraper("orion")
    assert sc.name == "orion" and "k" * 8 not in sc.base_url    # in the encoded config
    assert not source_status.paused("knaben")


def test_orion_is_checked_every_three_hours(monkeypatch):
    from app import source_status
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "orion_api_key", "k" * 32)
    now = time.time()
    monkeypatch.setattr(source_status, "_load", lambda: {
        "orion": {"ok": True, "checkedAt": (now - 2 * 3600) * 1000}})
    assert source_status.start(["orion"]) == []        # 2 hours: not yet
    assert 2.5 * 3600 < source_status.REST_ALWAYS["orion"] <= 3 * 3600   # 8 a day at most
