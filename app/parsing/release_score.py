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
    if not title:
        return 0
    best = 0
    for pat, score in _patterns():
        if score <= best:
            break
        if pat.search(title):
            best = score
    return best
