"""TRaSH quality presets: the converter folds a custom format's conditions the
way Radarr/Sonarr do, and every shipped preset loads as valid filter settings."""
import sys
from pathlib import Path

import pytest

from app.filtering import quality_presets as qp
from app.filtering.config import FilterConfig
from app.filtering.patterns import compile_pattern

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import trash_presets  # noqa: E402


def _cf(*specs):
    return {"name": "x", "specifications": [
        {"implementation": i, "negate": n, "required": r, "fields": {"value": v}} for i, v, n, r in specs]}


def _matches(app, cf, name):
    pat, why = trash_presets.format_pattern(app, cf)
    assert pat, why
    return bool(compile_pattern(pat).search(name))


def test_conditions_fold_like_arr():
    # x265 (HD): title x265, and not 2160p
    cf = _cf(("ReleaseTitleSpecification", r"[xh][ ._-]?265|\bHEVC(\b|\d)", False, True),
             ("ResolutionSpecification", 2160, True, True))
    assert _matches("radarr", cf, "Film.2023.1080p.WEB-DL.x265-GRP")
    assert not _matches("radarr", cf, "Film.2023.2160p.WEB-DL.x265-GRP")
    assert not _matches("radarr", cf, "Film.2023.1080p.WEB-DL.x264-GRP")


def test_groups_and_sources():
    tier = _cf(("ReleaseGroupSpecification", "^(FLUX)$", False, False),
               ("ReleaseGroupSpecification", "^(NTb)$", False, False),
               ("SourceSpecification", 7, False, False), ("SourceSpecification", 8, False, False))
    assert _matches("radarr", tier, "Film.2023.1080p.AMZN.WEB-DL.DDP5.1.H.264-FLUX")
    assert _matches("radarr", tier, "Film.2023.1080p.WEB-DL.H.264-NTb.mkv")
    assert not _matches("radarr", tier, "Film.2023.1080p.BluRay.x264-FLUX")      # says another source
    assert not _matches("radarr", tier, "Film.2023.1080p.WEB-DL.x264-FLUXX")
    fansub = _cf(("ReleaseGroupSpecification", "^(SubsPlease)$", False, False),
                 ("SourceSpecification", 3, False, False))
    assert _matches("sonarr", fansub, "[SubsPlease] Frieren - 01 (1080p) [ABCD1234].mkv")  # names no source


def test_unreadable_formats_are_left_out():
    pat, why = trash_presets.format_pattern("radarr", _cf(("LanguageSpecification", -2, True, False)))
    assert pat is None and why == "language"


@pytest.mark.parametrize("pid", sorted(qp.ids()))
def test_every_preset_is_valid_settings(pid):
    got = qp.settings(pid)
    for p in got["rankedRegexPatterns"]:
        compile_pattern(p["pattern"])
    f = FilterConfig.model_validate(got)
    assert f.qualityPreset == pid and f.requiredQualities[-1] == "Unknown"
    assert len(f.rankedRegexPatterns) == len(got["rankedRegexPatterns"]) > 30
    assert f.excludedStreamExpressions[0].expression.startswith(qp.RULE)


def test_web_1080p_scores_like_trash():
    rx = [(p["score"], compile_pattern(p["pattern"])) for p in qp.settings("web-1080p")["rankedRegexPatterns"]]
    score = lambda n: sum(s for s, r in rx if r.search(n))          # noqa: E731
    assert score("Film.2023.1080p.AMZN.WEB-DL.DDP5.1.H.264-FLUX") == 1775   # WEB Tier 01 + AMZN
    assert score("Film.2023.1080p.WEB-DL.x265-YIFY") < 0                    # x265 (HD), LQ
    assert score("Film.2023.3D.1080p.BluRay.x264-GRP") <= -10000


def test_unknown_preset_is_dropped():
    assert FilterConfig.model_validate({"qualityPreset": "nope"}).qualityPreset is None
