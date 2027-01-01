from app import pipeline
from app.filtering.config import FilterConfig
from app.parsing.titles import parse_title
from app.scrapers.base import Torrent


def _fc(**kw):
    return FilterConfig(**{"resultLimits": {"global": 9, "resolution": 3},
                           "preferredResolutions": ["2160p", "1080p", "720p"], **kw})


def _kept(**counts):
    out = []
    for res, n in counts.items():
        res = res.lstrip("r")
        for i in range(n):
            t = Torrent(f"{len(out):040x}", f"Film 2024 {res} WEB-DL", 1, i, "x", provider="a")
            out.append((t, parse_title(t.title)))
    return out


def test_enough_needs_every_resolution():
    assert pipeline._enough(_fc(), _kept(r2160p=12, r1080p=12, r720p=12), 1)
    assert not pipeline._enough(_fc(), _kept(r2160p=40, r1080p=40, r720p=6), 5)


def test_a_missing_resolution_stops_holding_after_three_batches():
    kept = _kept(r1080p=40, r720p=40)
    assert not pipeline._enough(_fc(), kept, 2)
    assert pipeline._enough(_fc(), kept, 3)


def test_copies_of_a_torrent_are_combined():
    a = Torrent("a" * 40, "Film 2024 1080p", None, 5, "one", provider="one", languages=["en"])
    b = Torrent("a" * 40, "Film 2024 1080p", 100, 50, "two", provider="two", languages=["fr"])
    kept = [(t, parse_title(t.title)) for t in (a, b)]
    [(best, _)] = pipeline._one_each(_fc(deduplicator={"enabled": True, "cached": "single_result", "uncached": "single_result",
                                                      "p2p": "single_result"}), kept, ["one", "two"])
    assert best.provider == "one" and best.seeders == 50 and best.size == 100
    assert best.languages == ["en", "fr"]
    assert a.seeders == 5 and a.size is None        # the cached original is untouched


def test_copies_stay_when_duplicates_are_kept():
    a = Torrent("a" * 40, "Film 2024 1080p", 1, 5, "one", provider="one")
    kept = [(a, parse_title(a.title))] * 2
    assert len(pipeline._one_each(_fc(deduplicator={"enabled": False}), kept, [])) == 2


def test_the_users_order_comes_first():
    assert pipeline._search_order(_fc(sourceOrder=["zeta", "beta"]),
                                  ["alpha", "beta", "zeta"])[:2] == ["zeta", "beta"]


def test_dcprip_is_its_own_quality():
    from app.filtering.attrs import parse_file
    for name in ("Film.2026.1080p.DCPRip.x264-GRP.mkv", "Film 2026 DCP Rip 2160p",
                 "Film.2026.DCP-Rip.mkv"):
        assert parse_file(name, None, None, None, []).quality == "DCPRip"
    assert parse_file("Film.2026.DCP.1080p.mkv", None, None, None, []).quality != "DCPRip"
