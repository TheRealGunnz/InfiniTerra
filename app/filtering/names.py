"""Comparing a release's title with the titles a film or show is known by."""

import difflib
import math
import unicodedata

import regex

_FOLD = str.maketrans({"ß": "ss", "ı": "i", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d",
                       "Đ": "D", "æ": "ae", "Æ": "Ae", "œ": "oe", "Œ": "Oe", "ð": "d", "Ð": "D",
                       "þ": "th", "Þ": "Th"})
_TAG = regex.compile(r"\b(?:19\d{2}|20\d{2}|UK|US|AU|NZ)\b", regex.ASCII)
_LONG = {"US": ["USA"], "AU": ["Australia"], "NZ": ["New Zealand"]}
_SEPARATORS = [regex.compile(r"\s*[/|]\s*"),
               regex.compile(r"[\s.\-(\[]+a[\s.]?k[\s.]?a[\s.)\-\]]+", regex.I),
               regex.compile(r"\s*\(([^)]+)\)$")]


def normalise(title: str) -> str:
    """One spelling for a title: plain lowercase letters and digits only."""
    t = unicodedata.normalize("NFD", title.translate(_FOLD))
    t = regex.sub("[\u0300-\u036f]", "", t).replace("&", "and")
    t = regex.sub(r"[^\p{L}\p{N}+]", "", t).lower()
    for a, b in (("ae", "a"), ("oe", "o"), ("ue", "u"), ("aa", "a")):
        t = t.replace(a, b)
    return t


def _process(s: str) -> str:
    return " ".join(regex.sub(r"[^\p{L}\p{N}]", " ", s).lower().split())


def _lcs(a: str, b: str) -> int:
    """Longest common subsequence, computed on the bits of one big number."""
    where: dict[str, int] = {}
    for i, c in enumerate(a):
        where[c] = where.get(c, 0) | 1 << i
    full = (1 << len(a)) - 1
    v = full
    for c in b:
        u = v & where.get(c, 0)
        v = (v + u | v - u) & full
    return len(a) - v.bit_count()


def _round(x: float) -> int:
    return math.floor(x + 0.5)


def _ratio(a: str, b: str) -> float:
    n = len(a) + len(b)
    return 2 * _lcs(a, b) / n if n else 0.0


def _partial(a: str, b: str) -> int:
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if not short:
        return 0
    best = 0.0
    for i, j, _n in difflib.SequenceMatcher(None, short, long).get_matching_blocks():
        start = max(j - i, 0)
        r = _ratio(short, long[start:start + len(short)])
        if r > 0.995:
            return 100
        best = max(best, r)
    return _round(100 * best)


def best_match(title: str, titles: list[tuple[str, str | None]], threshold: float,
               contains: bool = False, limit: int = 0) -> tuple[bool, str | None]:
    """Whether a normalised title is close enough to any known one, and the
    language of the closest. `titles` holds (normalised title, language)."""
    titles = titles[:limit] if limit else titles
    if threshold == 1 and not contains:
        hit = next((t for t in titles if t[0] == title), None)
        return hit is not None, hit[1] if hit else None
    query, best, lang = _process(title), 0, None
    if query:
        for known, code in titles:
            choice = _process(known)
            if not choice:
                continue
            total = len(query) + len(choice)
            if not contains and _round(200 * min(len(query), len(choice)) / total) <= best:
                continue
            score = _partial(query, choice) if contains else _round(100 * _ratio(query, choice))
            if score > best:
                best, lang = score, code
    ok = best / 100 >= threshold
    return ok, lang if ok else None


class KnownTitles:
    """The titles of what was asked for, prepared once per request."""

    def __init__(self, titles: list[tuple[str, str | None]]):
        self.plain = [t for t, _ in titles]
        self.pairs = [(normalise(t), lang) for t, lang in titles]
        self.set = {n for n, _ in self.pairs}
        self.common = [bool(titles) and sum(bool(p.search(t.lower())) for t in self.plain)
                       / len(titles) > 0.2 for p in _SEPARATORS]

    def suffix(self, title: str, names) -> str | None:
        """A country or year the name parser took out of the title, when the
        title is only known with it ("Blade Runner 2049")."""
        base = normalise(title)
        if not base or not self.plain or base in self.set:
            return None
        for tag in [t for n in names if n for t in _TAG.findall(n)]:
            for form in [tag, *_LONG.get(tag, [])]:
                if base + normalise(form) in self.set:
                    return form
        return None

    def preprocess(self, title: str, names) -> str:
        for p, common in zip(_SEPARATORS, self.common):
            m = p.search(title)
            if m and not common and title[:m.start()].strip():
                title = title[:m.start()].strip()
                break
        s = self.suffix(title, names)
        return f"{title} {s}" if s else title
