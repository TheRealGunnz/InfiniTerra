"""Quality presets: TRaSH-Guides' Radarr/Sonarr quality profiles, as
InfiniTerra filter settings (made by tools/trash_presets.py into
app/data/quality_presets.json; TRaSH-Guides data, MIT License).

A preset sets the Resolution and Quality lists from the profile's allowed
qualities, the profile's custom formats as ranked regex patterns named
"TRaSH · <format>" (so regexScore is the *arr custom-format score), and the
profile's minimum score as an Excluded stream expression. Picking another
preset, or none, takes the earlier one's patterns and rule back out; the
user's own patterns and the rest of Filters stay."""

import json
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).parent.parent / "data" / "quality_presets.json"
PREFIX = "TRaSH · "
RULE = "/* TRaSH: below the minimum score */ "


@lru_cache(maxsize=1)
def _all() -> dict[str, dict]:
    try:
        raw = json.loads(_DATA.read_text())
    except (OSError, ValueError):
        return {}
    return {p["id"]: p for p in raw.get("presets", [])}


def ids() -> set[str]:
    return set(_all())


def public() -> dict[str, dict]:
    """What the page lists: no patterns, which come with the pick."""
    return {k: {"label": p["label"], "audience": p["audience"], "note": p["note"],
                "from": p["from"], "resolutions": p["resolutions"], "qualities": p["qualities"],
                "formats": len(p["formats"]), "skipped": [s["name"] for s in p["skipped"]]}
            for k, p in _all().items()}


def settings(pid: str) -> dict | None:
    """The filter settings a preset sets."""
    p = _all().get(pid)
    if not p:
        return None
    # results that don't name their source would all go: the lists need Unknown
    qualities = [*p["qualities"], "Unknown"]
    return {
        "qualityPreset": pid,
        "requiredResolutions": p["resolutions"], "preferredResolutions": p["resolutions"],
        "requiredQualities": qualities, "preferredQualities": qualities,
        "rankedRegexPatterns": [{"name": PREFIX + f["name"], "pattern": f["pattern"],
                                 "score": f["score"]} for f in p["formats"]],
        "excludedStreamExpressions": [{"expression": RULE + (
            f"regexScore(streams, -1000000, {p['minScore'] - 0.5})")}],
    }
