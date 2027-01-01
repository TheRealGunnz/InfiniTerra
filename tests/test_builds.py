"""The Gunnz Preferred Build: what it sets, and that its limits fill 9 places
3 per resolution, handing short resolutions' places down."""
from app.filtering import engine
from app.filtering.builds import PERSONAL, gunnz, source_lineup
from app.filtering.config import FilterConfig
from app.filtering.constants import EDITIONS
from app.filtering.request import Request
from app.filtering.stream import Stream
from app.filtering.attrs import parse_file

ST = [{"id": "torrentio", "label": "Torrentio", "ok": True, "took": 500},
      {"id": "mediafusion", "label": "MediaFusion", "ok": True, "took": 150},
      {"id": "eztv", "label": "EZTV", "ok": True, "took": 300},
      {"id": "x1337x", "label": "1337x", "ok": True, "took": 5500},
      {"id": "wcotv", "label": "WCO", "ok": True, "took": 700},
      {"id": "nyaa", "label": "Nyaa", "ok": False, "took": 20},
      {"id": "orion", "label": "Orion", "ok": None, "took": None}]


def test_lineup_is_fast_broad_first_then_sector_slow_direct_down():
    order, slow = source_lineup(ST)
    assert order == ["mediafusion", "torrentio", "eztv", "x1337x", "orion", "wcotv", "nyaa"]
    assert slow == ["1337x", "Nyaa"]


def test_the_build_is_valid_and_locks_the_tv():
    b = gunnz(ST)
    f = FilterConfig.model_validate(b["filters"])
    assert f.tvPreset == "webos26_all"
    assert not f.excludeUncached
    assert "FLAC" in f.excludedAudioTags and "VC-1" in f.excludedEncodes
    assert not {"DTS", "DTS-HD MA", "TrueHD"} & set(f.excludedAudioTags)
    assert f.preferredAudioTags.index("DD+") < f.preferredAudioTags.index("TrueHD")
    assert "BluRay REMUX" not in f.excludedQualities
    assert f.preferredQualities[:2] == ["WEB-DL", "BluRay REMUX"]
    assert f.resultLimits.resolution == 3 and f.resultLimits.global_ == 9
    assert f.preferredResolutions[:3] == ["2160p", "1080p", "720p"]
    assert f.preferredResolutions[-1] == "1440p"
    assert f.preferredStreamTypes[-1] == "http" and "http" not in f.excludedStreamTypes
    assert b["mode"]["statistics"]["showFilterStatsOnNoStreams"] is True
    assert b["mode"]["areYouStillThere"] == {"enabled": True, "episodesBeforeCheck": 6,
                                             "cooldownMinutes": 60}
    assert not {"AI", "Upscaled"} & set(f.excludedVisualTags)
    assert f.preferredVisualTags[-4:] == ["Unknown", "AI", "Upscaled", "IMAX"]
    assert f.preferredEditions[-5:] == ["Proper", "IMAX", "Repack", "None", "Unknown"]
    assert f.preferredEditions[:-5] == sorted(f.preferredEditions[:-5])
    assert sorted(f.preferredEditions) == sorted(EDITIONS)
    assert [k.key for k in f.sortCriteria.global_[:3]] == ["cached", "resolution", "edition"]
    assert b["mode"]["hideErrors"] and not b["mode"]["externalDownloads"]
    assert "preferredLanguages" in PERSONAL and "tmdbApiKey" in PERSONAL


def _s(i, res, audio="DDP5.1"):
    name = f"Film.2024.{res}.WEB-DL.{audio}.H.265-G{i}.mkv"
    return Stream(id=str(i), type="debrid", addon_id="torrentio", service="torbox", cached=True,
                  filename=name, size=2 * 1024 ** 3, info_hash=f"{i:040x}",
                  file=parse_file(name, None, 2 * 1024 ** 3, None, []))


def test_nine_places_three_per_resolution_handed_down():
    f = FilterConfig.model_validate(gunnz(ST)["filters"])
    req = Request(type="movie", title="Film", year=2024)
    # one 4K, four 1080p, two 720p, three 480p, and a FLAC 4K the TV can't play
    streams = [_s(1, "2160p"), _s(2, "1080p"), _s(3, "1080p"), _s(4, "1080p"), _s(5, "1080p"),
               _s(6, "720p"), _s(7, "720p"), _s(8, "480p"), _s(9, "480p"), _s(10, "480p"),
               _s(11, "2160p", "FLAC.2.0")]
    out, _f = engine.run(f, req, streams, ["torbox"], ["torrentio"])
    assert [s.file.resolution for s in out] == ["2160p", "1080p", "1080p", "1080p",
                                                 "720p", "720p", "480p", "480p", "480p"]
    assert "11" not in {s.id for s in out}
