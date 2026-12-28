"""The formatter against AIOStreams' own engine: every case in the fixture was
rendered by AIOStreams (packages/core/dist/formatters/engine) with the same
values, and InfiniTerra has to give exactly the same text."""
import gzip
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.filtering.attrs import parse_file
from app.filtering.config import FilterConfig
from app.filtering.request import Request
from app.filtering.stream import Stream
from app.formatting import DATA, build_value, render
from app.main import create_app

_CASES = json.loads(gzip.open(Path(__file__).parent / "data" /
                              "aiostreams_formatter_cases.json.gz", "rt").read())


def test_renders_exactly_as_aiostreams():
    wrong = []
    total = 0
    for part in _CASES["sets"]:
        for t, p, want in part["cases"]:
            total += 1
            got = render(part["templates"][t], part["pvs"][p])
            if got != want:
                wrong.append((part["templates"][t][:120], want[:200], got[:200]))
    assert total > 1200
    assert not wrong, wrong[:5]


def test_presets_and_snippets_are_aiostreams_own():
    ids = [p["id"] for p in DATA["presets"]]
    # InfiniTerra's own preset first (promoted from /test/configure 2026-12-27), then AIOStreams'
    assert ids == ["infiniterra", "gdrive", "lightgdrive", "minimalisticgdrive", "prism", "tamtaro",
                   "torrentio", "torbox"]
    names = {p["id"]: p["label"] for p in DATA["presets"]}
    assert names["gdrive"] == "Google Drive" and names["minimalisticgdrive"] == "Minimalistic"
    assert "[Direct]" in next(p for p in DATA["presets"] if p["id"] == "torrentio")["name"]
    assert len(DATA["snippets"]) >= 20


def test_layout_tools_and_empty_lines():
    pv = {"stream": {"message": "x\u0012", "seeders": None, "title": "A"}}
    assert render("one{tools.newLine}two\n\n{stream.seeders}\nend", pv) == "one\ntwo\nend"
    assert render("keep\ngone {tools.removeLine}\nalso", pv) == "keep\nalso"
    # a value cannot forge a layout directive
    assert render("{stream.message}|", pv) == "x|"
    assert render("{?👤 {stream.seeders}?}{stream.title}", pv) == "A"


def test_values_come_from_the_filters():
    cfg = FilterConfig.model_validate({"preferredVisualTags": ["DV"], "preferredLanguages": ["English"]})
    name = "Film.2024.2160p.BluRay.REMUX.HDR10.DV.TrueHD.Atmos.7.1.English-GRP.mkv"
    s = Stream(id="1", type="debrid", service="realdebrid", cached=True, filename=name,
               file=parse_file(name), size=60_000_000_000, seeders=12, age=50.0,
               bitrate=40_000_000, indexer="knaben", ranked_exprs=["Remux"], expr_score=30)
    req = Request(type="movie", title="Film", titles=[("Film", "en")], year=2024, runtime=120)
    pv = build_value(s, req=req, cfg=cfg, max_se=60)
    assert pv["service"] == {"id": "realdebrid", "shortName": "RD", "name": "Real-Debrid",
                             "cached": True}
    assert pv["stream"]["visualTags"][0] == "DV"
    assert pv["stream"]["languageEmojis"] == ["🇬🇧"]
    assert pv["stream"]["age"] == "2d" and pv["stream"]["nSeScore"] == 50
    assert pv["metadata"]["title"] == "Film" and pv["metadata"]["queryType"] == "movie"
    out = render("[{service.shortName}{service.cached[\"⚡\"||\"⏳\"]}] {stream.resolution}\n"
                 "{stream.size::sbytes} · {stream.bitrate::sbitrate} · {stream.rseMatched::join(' ')}"
                 , pv)
    assert out == "[RD⚡] 2160p\n60 GB · 40 Mbps · Remux"
    # every field a template may name is there, so none renders as an error
    for section in ("stream", "metadata", "user", "service", "addon", "config"):
        for field in __import__("app.formatting").formatting.FIELD_REGISTRY[section]:
            assert "unknown" not in render("{%s.%s}" % (section, field), pv), field


def test_preview_and_presets_endpoints():
    from app.routes import api
    api._FORMAT_BUCKET.clear()
    c = TestClient(create_app())
    got = c.get("/api/format/presets").json()
    assert len(got["presets"]) == 8 and "track" in got["fields"]
    gd = next(p for p in got["presets"] if p["id"] == "gdrive")
    r = c.post("/api/format-preview", json={"name": gd["name"], "title": gd["description"],
                                            "kind": "series", "services": ["torbox"],
                                            "settings": {"preferredLanguages": ["English"]}}).json()
    assert len(r["samples"]) >= 4
    assert r["samples"][0]["name"].startswith("[TB⚡] InfiniTerra 2160p")
    assert any("P2P" in x["name"] for x in r["samples"])
    # bad settings fall back to the defaults rather than failing
    assert c.post("/api/format-preview", json={"name": "{stream.resolution}",
                                               "settings": {"excludedResolutions": 5}}).status_code == 200
    assert c.post("/api/format-preview", json={"name": "x" * 15001}).status_code == 422
