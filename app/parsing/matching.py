"""Matching parsed torrent titles against canonical Cinemeta titles."""

import re

from .titles import ParsedTitle

_WORDS = re.compile(r"[a-z0-9]+")


def _norm(s: str) -> set[str]:
    return set(_WORDS.findall(s.lower()))


def _tokens(s: str) -> list[str]:
    return _WORDS.findall(s.lower())


def title_matches(parsed_raw: str, canonical: str) -> bool:
    """Loose containment: all canonical title words must appear in the torrent
    name (order-insensitive).
    Edge case: a title whose words normalize to a single repeated token
    ("Lady Lady!!" → {lady}) — the word must occur ≥2× (or merged, e.g.
    "ladylady") or every "The Lady"-ish result slips through."""
    want_seq = [w for w in _tokens(canonical) if w not in {"the", "a", "an", "of", "and"}]
    want = set(want_seq)
    have = _norm(parsed_raw)
    if len(want) == 1 and len(want_seq) > 1:
        w = next(iter(want))
        toks = _tokens(parsed_raw)
        for i, tok in enumerate(toks[:5]):
            if tok == w and i + 1 < len(toks) and toks[i + 1] == w:
                return True
            if len(tok) > len(w) and tok.count(w) >= 2:
                return True
        return False
    return bool(want) and want <= have


_RE_SERIES_PACK = re.compile(
    r"\b(complete|season|series|miniseries)\b.*\bs\d{1,2}\b"
    r"|\bs\d{1,2}\b.*\b(complete|season|series)\b", re.I)
_RE_NOT_THIS = re.compile(r"\(\s*not\s+", re.I)


def movie_matches(p: ParsedTitle, canonical: str, year: int | None,
                  tol: int = 1, drop_no_year: bool = False) -> bool:
    if _RE_NOT_THIS.search(p.raw):
        return False
    if not title_matches(p.raw, canonical):
        return False
    if p.seasons or p.episodes or _RE_SERIES_PACK.search(p.raw):
        return False
    if year is None:
        return True
    if p.year is None:
        return not drop_no_year
    return abs(p.year - year) <= tol


def episode_matches(p: ParsedTitle, canonical: str, season: int, episode: int) -> bool:
    if not title_matches(p.raw, canonical):
        return False
    if episode in p.episodes and (not p.seasons or season in p.seasons):
        return True
    if season in p.seasons and not p.episodes:
        return True
    if not p.seasons and not p.episodes:
        return True
    return False
