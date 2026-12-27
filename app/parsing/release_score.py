"""Release-group quality scoring — community tier list ranked regexes.
Source: brevityA/Core-Builds Filtering/ranked-regex-patterns.json (upstream:
vidhin05's regexes snapshot — used by the AIOStreams community). Patterns are
JavaScript-style /pat/i; 104 of 107 compile under Python re (3 use variable
lookbehind JS-only — silently skipped)."""

import json
import re
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).parent.parent / "data" / "ranked_regex.json"


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern, int]]:
    try:
        raw = json.loads(_DATA.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for p in raw:
        pat = p.get("pattern") or ""
        m = re.fullmatch(r"/(.*)/([a-z]*)", pat, re.S)
        if not m:
            continue
        flags = re.I if "i" in m.group(2) else 0
        try:
            out.append((re.compile(m.group(1), flags), int(p.get("score") or 0)))
        except re.error:
            continue
    out.sort(key=lambda t: -t[1])
    return out


@lru_cache(maxsize=20000)
def release_score(title: str | None) -> int:
    """Best tier score (0-100) among matching ranked patterns; 0 = unrated."""
    if not title:
        return 0
    best = 0
    for pat, score in _patterns():
        if score <= best:
            break
        if pat.search(title):
            best = score
    return best
