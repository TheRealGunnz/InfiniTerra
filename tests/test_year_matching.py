"""Strict year matching: a movie result whose name has no year is dropped,
unless it was found by the title's IMDb id (2026-12-28, Peerflix's yearless
Spanish/English releases of Ray Gunn were dropped)."""
from app.filtering import engine
from app.filtering.attrs import parse_file
from app.filtering.config import FilterConfig
from app.filtering.request import Request
from app.filtering.stream import Stream


def _s(i, name, by_id):
    return Stream(id=str(i), type="debrid", addon_id="peerflix", service="torbox", cached=True,
                  filename=name, size=2 * 1024 ** 3, info_hash=f"{i:040x}", id_matched=by_id,
                  file=parse_file(name, None, 2 * 1024 ** 3, None, []))


def test_yearless_names_pass_only_when_found_by_id():
    f = FilterConfig.model_validate({"yearMatching": {"enabled": True, "tolerance": 1,
                                                      "strict": True, "strictTypes": ["movie"]}})
    req = Request(type="movie", title="Ray Gunn", year=2026)
    streams = [
        _s(1, "Ray Gunn Castellano-Ingles BD-Rip 1080p.mkv", True),    # found by id: kept
        _s(2, "Ray Gunn BD-Rip 1080p.mkv", False),                      # by name, no year: dropped
        _s(3, "Ray Gunn 1998 BD-Rip 1080p.mkv", True),                  # another year: dropped
        _s(4, "Ray Gunn (2026) BluRay 1080p.mkv", False),               # the year: kept
    ]
    out, _ = engine.run(f, req, streams, ["torbox"], ["peerflix"])
    assert sorted(s.id for s in out) == ["1", "4"]
