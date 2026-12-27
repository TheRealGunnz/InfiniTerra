"""The filters. The recorded cases hold what AIOStreams' own code answered to
the same random settings and results, step by step."""

import asyncio
import copy
import gzip
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import cfgstore, pipeline
from app.config_model import UserConfig
from app.filtering import dedup, engine, ranking, sel, sync
from app.filtering.attrs import language_name, parse_file
from app.filtering.config import FilterConfig, fresh, migrate
from app.filtering.request import Request, to_date
from app.filtering.stream import Stream
from app.main import create_app

CASES = json.loads(gzip.decompress(
    (Path(__file__).parent / "data" / "aiostreams_filter_cases.json.gz").read_bytes()))
FIELDS = {"resolution": "resolution", "quality": "quality", "encode": "encode",
          "visualTags": "visual", "audioTags": "audio", "audioChannels": "channels",
          "languages": "languages", "subtitles": "subtitles", "releaseGroup": "group",
          "title": "title", "year": "year", "country": "country",
          "episodeTitle": "episode_title", "seasons": "seasons", "episodes": "episodes",
          "date": "date", "editions": "editions", "network": "network",
          "container": "container", "extension": "extension", "repack": "repack",
          "proper": "proper", "seasonPack": "season_pack"}


def _request(case) -> Request:
    x, meta = case["ctx"], case["meta"]
    m, sd, dates = meta["metadata"], meta["seadex"] or {}, meta["releaseDates"]
    q = Request(
        type=x["type"], is_anime=x["isAnime"], season=x["season"], episode=x["episode"],
        title=m["title"], titles=[(t["title"], t.get("language")) for t in m["titles"]],
        year=m["year"], year_end=m.get("yearEnd"), release_years=m.get("releaseYears") or [],
        season_year=m.get("seasonYear"), country=m.get("country"), runtime=m.get("runtime"),
        original_language=language_name(m.get("originalLanguage")),
        release_date=to_date(m.get("releaseDate")), episode_date=to_date(meta["airDate"]),
        episode_dates=m.get("episodeAirDates") or [],
        episode_titles=[(t["title"], t["language"]) for t in m.get("episodeTitles") or []],
        absolute_episode=m.get("absoluteEpisode"),
        relative_episode=m.get("relativeAbsoluteEpisode"),
        other_season=m.get("tvdbSeason"), other_episode=m.get("tvdbEpisode"),
        seasons={s["season_number"]: s["episode_count"] for s in m.get("seasons") or []},
        digital_dates=[to_date(r["release_date"]) for r in dates or [] if r["type"] >= 4],
        any_release_dates=bool(dates),
        conflicts=[(t["year"], None) for t in m.get("titleConflicts") or []],
        best_hashes=set(sd.get("bestHashes", [])), all_hashes=set(sd.get("allHashes", [])),
        best_groups=set(sd.get("bestGroups", [])), all_groups=set(sd.get("allGroups", [])))
    q.expression_context = lambda: x["expr"]
    return q


def _stream(s) -> Stream:
    t, v, f = s.get("torrent", {}), s.get("service", {}), parse_file(None)
    for theirs, ours in FIELDS.items():
        if theirs in s["parsedFile"]:
            setattr(f, ours, copy.deepcopy(s["parsedFile"][theirs]))
    return Stream(
        id=s["id"], type=s["type"], addon_id=s["addon"]["preset"]["id"], addon="x",
        service=v.get("id"), cached=v.get("cached"), filename=s["filename"],
        folder=s.get("folderName"), size=s.get("size"), age=s.get("age"),
        seeders=t.get("seeders"), private=t.get("private", False), info_hash=t.get("infoHash"),
        file_idx=t.get("fileIdx"), nzb_url=s.get("nzbUrl"), indexer=s.get("indexer"),
        bitrate=s.get("bitrate"), library=s["library"], id_matched=s["idMatched"], file=f)


@pytest.mark.parametrize("n", range(len(CASES)))
def test_same_answers_as_aiostreams(n):
    case, want = CASES[n]["case"], CASES[n]["want"]
    cfg, req = FilterConfig.model_validate(case["user"]), _request(case)
    services = [s["id"] for s in case["user"]["services"]]
    addons = [p["instanceId"] for p in case["user"]["presets"]]

    def ids(x):
        return [s.id for s in x]
    f = engine.Filterer(cfg, req)
    left = f.filter([_stream(s) for s in case["streams"]])
    assert ids(left) == want["filter"]
    assert {s.id: s.file.languages for s in left} == want["lang"]
    assert {s.id: s.bitrate for s in left} == want["bitrate"]
    left = dedup.deduplicate(cfg, left, services, addons)
    assert ids(left) == want["dedup"]
    ranking.score(cfg, left, f)
    assert {s.id: [
        s.keyword_matched, s.regex_matched and s.regex_matched[0], s.ranked_regexes,
        s.regex_score, s.expr_matched and s.expr_matched[0], s.ranked_exprs, s.expr_score or 0,
        s.seadex and list(s.seadex)] for s in left} == want["score"]
    left = ranking.sort(cfg, req, left, services, addons)
    assert ids(left) == want["sort"]
    left = f.expressions(left)
    assert ids(left) == want["expr"]
    assert ids(ranking.limit(cfg.resultLimits, left)) == want["limit"]


def _make(i, name="Film.2024.1080p.WEB-DL.x264-GRP.mkv", **k) -> Stream:
    k = {"type": "debrid", "service": "torbox", "cached": True, **k}
    return Stream(id=str(i), addon_id="knaben", filename=name, file=parse_file(name), **k)


def _run(cfg: dict, streams):
    req = Request(type="movie", title="Film", titles=[("Film", "en")], year=2024)
    return [s.id for s in engine.run(FilterConfig.model_validate(cfg), req, streams,
                                     ["torbox", "realdebrid"], ["knaben"], {})[0]]


def test_unknown_cache_state_is_not_uncached():
    streams = [_make(1, cached=False), _make(2, service="realdebrid", cached=None), _make(3)]
    assert _run({"excludeUncached": True}, streams) == ["3", "2"]


def test_copies_survive_unless_one_surely_is_cached():
    def pair(cached):
        return [_make(1, service="realdebrid", cached=cached, info_hash="a" * 40),
                _make(2, type="p2p", service=None, cached=None, info_hash="a" * 40)]
    on = {"deduplicator": {"enabled": True, "keys": ["infoHash"], "cached": "single_result",
                           "p2p": "single_result"}}
    assert set(_run(on, pair(None))) == {"1", "2"}
    assert _run(on, pair(True)) == ["1"]


def test_unknown_and_empty_values_are_dropped():
    f = FilterConfig.model_validate({
        "excludedResolutions": ["2160P", "900p", 3], "requiredSeederRange": ["x", 2],
        "rankedRegexPatterns": [{"pattern": ""}, {"pattern": "a", "score": 2}],
        "excludedStreamExpressions": ["", "streams"], "sortCriteria": {"global": ["nope", "size"]}})
    assert f.excludedResolutions == ["2160p"] and f.requiredSeederRange is None
    assert [p.pattern for p in f.rankedRegexPatterns] == ["a"]
    assert [e.expression for e in f.excludedStreamExpressions] == ["streams"]
    assert [k.key for k in f.sortCriteria.global_] == ["size"]


def test_older_settings_are_translated():
    f = migrate(UserConfig(
        maxReturnPerQuality=3, totalResults=9, disableUncached=True, maxSizeGB=10,
        filters={"visualTags": {"excluded": ["dv"]}, "quality": {"excluded": ["cam"]}},
        ranges={"seeders": {"min": 5}}))
    assert f.resultLimits.resolution == 3 and f.resultLimits.global_ == 9 and f.excludeUncached
    assert f.excludedVisualTags == ["DV"] and "CAM" in f.excludedQualities
    assert f.requiredSeederRange[0] == 5 and f.size.global_.movies[1] == 10 * 1024 ** 3


def test_a_runaway_pattern_or_expression_is_stopped():
    name = "Film.2024." + "a" * 60 + "!.mkv"
    _run({"excludedRegexPatterns": [r"(a+)+$"]}, [_make(i, name) for i in range(50)])
    assert sel.check("size(streams, '30GB'") and not sel.check("size(streams, '30GB')")


def test_synced_lists_take_their_place_and_changes(monkeypatch):
    async def fetch(client, url):
        return [{"name": "A", "pattern": "a", "score": 1}, {"name": "B", "pattern": "b",
                                                            "score": 2}], None
    monkeypatch.setattr(sync, "fetch", fetch)
    cfg = FilterConfig.model_validate({
        "syncedRankedRegexUrls": ["https://x.example/l.json"],
        "rankedRegexPatterns": [{"pattern": "own", "score": 5}],
        "regexOverrides": [{"pattern": "a", "disabled": True}, {"originalName": "B", "score": 9}]})
    got = asyncio.run(sync.resolve(None, cfg))
    assert [(p.pattern, p.score) for p in got.rankedRegexPatterns] == [("own", 5), ("b", 9)]


def test_page_options_and_checks():
    from app.routes import api
    api._FILTER_BUCKET.clear()
    c = TestClient(create_app())
    o = c.get("/api/filters/options").json()
    assert FilterConfig.model_validate(o["fresh"]) == fresh()
    assert "tmdbApiKey" not in o["settings"] and "excludedResolutions" in o["settings"]
    r = c.post("/api/filters/check", json={
        "patterns": ["a", "("], "expressions": ["streams", "nope("],
        "settings": {"excludedEncodes": ["hevc"], "junk": 1}}).json()
    assert r["patterns"][0] is None and r["patterns"][1]
    assert r["expressions"][0] is None and r["expressions"][1]
    assert r["settings"]["excludedEncodes"] == ["HEVC"] and "junk" not in r["settings"]
    assert c.post("/api/filters/check", json={
        "settings": {"deduplicator": {"cached": "x"}}}).status_code == 422
    # a list on this machine must not be fetched for anyone
    r = c.post("/api/filters/check", json={"urls": ["http://127.0.0.1:1/x.json"]}).json()
    assert r["urls"][0]["error"] == "not a public web address"


def test_tmdb_key_is_masked_and_kept(tmp_path, monkeypatch):
    stored = {"filtering": {"tmdbApiKey": "secret"}}
    shown = cfgstore.masked(stored)
    assert "secret" not in json.dumps(shown)
    assert cfgstore.unmask(shown, stored)["filtering"]["tmdbApiKey"] == "secret"


def test_old_config_is_shown_with_its_filters(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgstore, "_DIR", tmp_path)
    cfgstore.save("oldconfig1", {"maxReturnPerQuality": 2, "disableUncached": True})
    got = TestClient(create_app()).get("/api/config/oldconfig1").json()
    assert got["filtering"]["resultLimits"]["resolution"] == 2
    assert got["filtering"]["excludeUncached"] is True


def test_prefilter_does_not_judge_what_it_cannot_know():
    t = pipeline.Torrent(info_hash="a" * 40, title="Film 2024 480p WEB-DL",
                         size=9 * 10 ** 10, seeders=5, tracker="x")
    req = Request(type="movie", title="Film", year=2024)

    def ok(**k):
        return pipeline._Prefilter(FilterConfig.model_validate(k), req).ok(t)
    assert not ok(excludedResolutions=["480p"])
    assert ok(excludeUncached=True, size={"global": {"movies": [0, 10 ** 9]}})
    assert ok(excludedResolutions=["480p"], includedStreamExpressions=["streams"])


def test_library_is_only_listed_when_asked_for():
    from app.debrid import library
    assert not library.wanted(FilterConfig())
    assert library.wanted(FilterConfig.model_validate(
        {"sortCriteria": {"global": ["library"]}}))

    class Svc:
        name, api_key, API, calls = "realdebrid", "k", "", 0

        async def _get(self, client, url, params):
            self.calls += 1
            return [{"hash": "AB", "status": "downloaded"}, {"hash": "cd", "status": "queued"}]
    svc = Svc()
    library._cache.clear()
    for _ in range(2):
        assert asyncio.run(library.library(None, [("realdebrid", svc)])) == {"realdebrid": {"ab"}}
    assert svc.calls == 1


def test_debrid_results_go_through_the_filters(monkeypatch):
    """The whole way: scraped, looked up, filtered by the file inside, linked."""
    from app.debrid.base import CachedFile
    from app.metadata import MetaInfo

    async def meta(*a, **k):
        return MetaInfo(imdb_id="tt0000001", name="Film", year=2024, type="movie")

    async def nothing(client, cfg, m, req):
        return req

    class Source:
        name, supports = "knaben", {"movie", "series"}

        async def search(self, *a, **k):
            return [pipeline.Torrent(info_hash=c * 40, title=f"Film 2024 {res} WEB-DL x264-{c}",
                                     size=n * 10 ** 9, seeders=9, tracker="idx")
                    for n, (c, res) in enumerate((("a", "1080p"), ("b", "1080p"), ("c", "720p"),
                                                  ("d", "1080p")), 2)]

    class Svc:
        name, short, api_key, supports_cache_check = "torbox", "TB", "k", True

        async def validate_key(self, client):
            return True

        async def check_cached(self, client, hashes):
            return {c * 40: [CachedFile(7, f"Film.2024.{r}.mkv", 10 ** 9)]
                    for c, r in (("a", "1080p.WEB-DL.x264-a"), ("c", "720p.WEB-DL.x264-c"),
                                 ("d", "480p.WEB-DL.x264-d"))}
    monkeypatch.setattr(pipeline, "get_meta", meta)
    monkeypatch.setattr(pipeline.lookups, "complete", nothing)
    monkeypatch.setattr(pipeline, "_build_scrapers", lambda c: [Source()])
    monkeypatch.setattr(pipeline, "build_service", lambda *a: Svc())
    pipeline.stream_cache._data.clear()
    # b isn't cached, and the file inside d turns out to be 480p
    cfg = UserConfig(debridServices=[{"service": "torbox", "apiKey": "k"}], filtering={
        "excludeUncached": True, "excludedResolutions": ["480p"],
        "sortCriteria": {"global": [{"key": "resolution", "direction": "asc"}]},
        "preferredResolutions": ["1080p", "720p"]})
    got = asyncio.run(pipeline.get_streams(cfg, "movie", "tt0000001", "secret"))
    assert [g["url"].split("/playback/torbox/")[1][:42] for g in got] == [
        "c" * 40 + "/7", "a" * 40 + "/7"]


def test_tv_preset_locks_out_what_the_tv_cannot_play():
    from app.filtering import tv
    f = FilterConfig.model_validate({"tvPreset": "tizen55", "excludedAudioTags": ["DD"],
                                     "includedAudioTags": ["DTS", "AAC"], "preferredVisualTags": ["DV Only", "SDR"]})
    assert set(tv.DTS + ["TrueHD", "FLAC", "DD"]) <= set(f.excludedAudioTags)
    assert f.includedAudioTags == ["AAC"] and f.preferredVisualTags == ["SDR"]
    assert "DV Only" in f.excludedVisualTags
    assert FilterConfig.model_validate({"tvPreset": "nope"}).tvPreset is None
    for k, p in tv.PRESETS.items():     # every value is one the filters know
        for cat, vals in p["block"].items():
            assert set(vals) <= set(getattr(__import__("app.filtering.config", fromlist=["CATEGORIES"]), "CATEGORIES")[cat]), k
    streams = [_make(1, name="Film.2024.2160p.WEB-DL.DV.DTS-HD.MA.5.1.HEVC-GRP.mkv"),
               _make(2, name="Film.2024.2160p.WEB-DL.DV.HDR10.DDP5.1.HEVC-GRP.mkv"),
               _make(3, name="Film.2024.1080p.WEB-DL.AV1.DDP5.1-GRP.mkv"),
               _make(4, name="Film.2024.2160p.WEB-DL.DV.DDP5.1.HEVC-GRP.mkv")]
    # an include expression or list can't bring them back
    keep_all = {"includedStreamExpressions": [{"expression": "streams", "enabled": True}],
                "includedResolutions": ["2160p", "1080p"]}
    assert set(_run({**keep_all, "tvPreset": "tizen4"}, streams)) == {"2"}
    assert set(_run({**keep_all, "tvPreset": "tizen55"}, streams)) == {"2", "3"}
    assert set(_run({**keep_all, "tvPreset": "webos3"}, streams)) == {"1", "2", "4"}
    assert set(_run(keep_all, streams)) == {"1", "2", "3", "4"}


def test_sorting_follows_each_key_and_direction():
    a = _make(1, name="Film.2024.2160p.WEB-DL.DDP5.1.x265-GRP.mkv", size=30e9, seeders=5, age=10, cached=False)
    b = _make(2, name="Film.2024.1080p.BluRay.DTS.x264-GRP.mkv", size=10e9, seeders=50, age=2)
    c = _make(3, name="Film.2024.720p.WEB-DL.AAC.x264-GRP.mkv", size=2e9, seeders=500, age=100,
              type="p2p", service=None, cached=None)
    def order(keys, **extra):
        return _run({"sortCriteria": {"global": keys}, "preferredResolutions": ["2160p", "1080p", "720p"], **extra}, [a, b, c])
    assert order([{"key": "resolution", "direction": "desc"}]) == ["1", "2", "3"]
    assert order([{"key": "resolution", "direction": "asc"}]) == ["3", "2", "1"]
    assert order([{"key": "size", "direction": "asc"}]) == ["3", "2", "1"]
    assert order([{"key": "seeders", "direction": "desc"}]) == ["3", "2", "1"]
    assert order([{"key": "age", "direction": "asc"}]) == ["2", "1", "3"]          # newer first
    assert order([{"key": "cached", "direction": "desc"}, {"key": "size", "direction": "desc"}]) == ["2", "3", "1"]
    # cached and uncached apart, each by its own list
    split = {"global": [{"key": "cached", "direction": "desc"}], "cached": [{"key": "size", "direction": "asc"}],
             "uncached": [{"key": "size", "direction": "desc"}]}
    assert _run({"sortCriteria": split}, [a, b, c]) == ["3", "2", "1"]
    # movies replace "everything"
    assert _run({"sortCriteria": {"global": [{"key": "size", "direction": "asc"}],
                                  "movies": [{"key": "size", "direction": "desc"}]}}, [a, b, c]) == ["1", "2", "3"]


def test_source_order_is_kept_and_used():
    f = FilterConfig.model_validate({"sourceOrder": ["b", "a", "", "a"]})
    assert f.sourceOrder == ["b", "a"]
    x, y = _make(1), _make(2)
    x.addon_id, y.addon_id = "a", "b"
    req = Request(type="movie", title="Film", titles=[("Film", "en")], year=2024)
    cfg = FilterConfig.model_validate({"sortCriteria": {"global": [{"key": "addon", "direction": "desc"}]}})
    got = engine.run(cfg, req, [x, y], [], [*f.sourceOrder, "a", "b"], {})[0]
    assert [s.id for s in got] == ["2", "1"]


def test_sort_example_explains_each_step():
    from app.filtering import example
    settings = fresh().dump()
    settings["excludedQualities"] = ["CAM"]
    for kind in ("movie", "series", "anime"):
        r = example.run(settings, kind, ["torbox"], [], ["knaben"])
        rows = r["rows"]
        assert len(rows) == 8 and all(x["why"] is None for x in rows if x["hidden"])
        shown = [x for x in rows if not x["hidden"]]
        assert shown and shown[-1]["why"] is None and all(x["why"] for x in shown[:-1] if x is not shown[-1]) is not None
    r = example.run(settings, "movie", [], [], [])
    assert any(x["hidden"] and x["quality"] == "CAM" for x in r["rows"])
    assert [x["resolution"] for x in r["rows"] if not x["hidden"]][0] == "2160p"
