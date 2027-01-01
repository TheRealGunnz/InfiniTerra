"""Scores, sorting and limits."""

import logging
import math
from collections import Counter

from .config import FilterConfig, Limits, SortKey
from .engine import compile_all, editions
from .patterns import PatternError, compile_pattern, keyword_pattern, negated
from .request import Request
from .sel import SelError, names_in
from .stream import Stream

log = logging.getLogger("infiniterra.filters")


def score(cfg: FilterConfig, streams: list[Stream], filterer) -> None:
    """Marks what each result matched: preferred patterns and keywords, ranked
    patterns, ranked expressions, preferred expressions, in that order, so
    that each can use what came before."""
    m = filterer.matcher
    words = compile_all([keyword_pattern(cfg.preferredKeywords)]) if cfg.preferredKeywords else []
    preferred, ranked = [], []
    for i, p in enumerate(cfg.preferredRegexPatterns):
        try:
            preferred.append((i, p.name, negated(p.pattern), compile_pattern(p.pattern)))
        except PatternError:
            continue
    for p in cfg.rankedRegexPatterns:
        try:
            ranked.append((p.name, p.score, compile_pattern(p.pattern)))
        except PatternError:
            continue
    for s in streams:
        texts = [s.filename, s.folder, s.file.group, s.indexer]
        s.keyword_matched = bool(words) and m.any(words, texts)
        s.regex_matched = next(((i, name) for i, name, no, p in preferred
                                if m.any([p], texts) != no), None)
        if ranked and s.filename:
            hits = [(name, points) for name, points, p in ranked if m.any([p], texts[:2])]
            s.ranked_regexes = [name for name, _ in hits if name]
            if s.ranked_regexes:
                s.regex_score = sum(points for _, points in hits)

    rules = [e for e in cfg.rankedStreamExpressions if e.enabled]
    if rules:
        selector = filterer.selector()
        for s in streams:
            s.expr_score, s.ranked_exprs = 0, []
        for e in rules:
            try:
                hits = selector.select(streams, e.expression)
            except SelError as err:
                log.info("a ranked expression failed: %s", err)
                continue
            names = names_in(e.expression)
            for s in hits:
                s.expr_score += e.score
                s.ranked_exprs += names

    if any(e.enabled for e in cfg.preferredStreamExpressions):
        selector = filterer.selector()
        for i, e in enumerate(cfg.preferredStreamExpressions):
            if not e.enabled:
                continue
            try:
                hits = selector.select([s for s in streams if s.expr_matched is None],
                                       e.expression)
            except SelError as err:
                log.info("a preferred expression failed: %s", err)
                continue
            for s in hits:
                s.expr_matched = (i, next(iter(names_in(e.expression)), None))


_LISTED = {
    "encode": ("preferredEncodes", lambda s: [s.file.encode or "Unknown"]),
    "resolution": ("preferredResolutions", lambda s: [s.file.resolution or "Unknown"]),
    "quality": ("preferredQualities", lambda s: [s.file.quality or "Unknown"]),
    "visualTag": ("preferredVisualTags", lambda s: s.effective("visual")),
    "audioTag": ("preferredAudioTags", lambda s: s.effective("audio")),
    "audioChannel": ("preferredAudioChannels", lambda s: s.effective("channels")),
    "streamType": ("preferredStreamTypes", lambda s: [s.type]),
    "language": ("preferredLanguages", lambda s: s.effective("languages")),
    "subtitle": ("preferredSubtitles", lambda s: s.effective("subtitles")),
    "releaseGroup": ("preferredReleaseGroups", lambda s: [s.file.group or "Unknown"]),
    "indexer": ("preferredIndexers", lambda s: [s.indexer or "Unknown"]),
    "network": ("preferredNetworks", lambda s: [s.file.network or "Unknown"]),
    "edition": ("preferredEditions", editions),
}


def _readiness(s: Stream) -> float:
    """Not every service can tell what it has ready; "don't know" goes between."""
    return 1 if not s.service or s.cached else 0.5 if s.cached is None else 0


_PLAIN = {
    "cached": _readiness, "library": lambda s: s.library,
    "size": lambda s: s.size, "bitrate": lambda s: s.bitrate, "seeders": lambda s: s.seeders,
    "private": lambda s: s.private, "age": lambda s: s.age, "regexScore": lambda s: s.regex_score,
    "streamExpressionScore": lambda s: s.expr_score, "keyword": lambda s: s.keyword_matched,
    "seadex": lambda s: 0 if not s.seadex else 2 if s.seadex[0] else 1,
    "releaseScore": lambda s: s.release_score,
}
_RANKED = {"regexPatterns": lambda s: s.regex_matched,
           "streamExpressionMatched": lambda s: s.expr_matched}


def _place_in(order: list[str]):
    places: dict[str, int] = {}
    for i, v in enumerate(order):
        places.setdefault(v.lower(), i)
    return lambda vals: -min((places.get(str(v).lower(), math.inf) for v in vals),
                             default=math.inf)


def _parts(cfg: FilterConfig, keys: list[SortKey], services, addons) -> list:
    parts = []
    for k in keys:
        sign = 1 if k.direction == "asc" else -1
        if k.key in _PLAIN:
            get = _PLAIN[k.key]
            parts.append(lambda s, g=get, n=sign: n * (g(s) or 0))
        elif k.key in _RANKED:
            get = _RANKED[k.key]
            parts.append(lambda s, g=get, n=sign: n * -(r[0] if (r := g(s)) else math.inf))
        else:
            if k.key in _LISTED:
                name, get = _LISTED[k.key]
                order = getattr(cfg, name)
            else:
                order, get = {"service": (services, lambda s: [s.service]),
                              "addon": (addons, lambda s: [s.addon_id])}[k.key]
            place = _place_in(order)
            parts.append(lambda s, g=get, p=place, n=sign: n * p(g(s)))
    return parts


def _sort(cfg: FilterConfig, streams, keys: list[SortKey], services, addons) -> list[Stream]:
    parts = _parts(cfg, keys, services, addons)
    return sorted(streams, key=lambda s: [p(s) for p in parts])


def _lists(cfg: FilterConfig, req: Request):
    c = cfg.sortCriteria
    kind = "anime" if req.is_anime else "movies" if req.type == "movie" else "series"
    main = getattr(c, kind) or c.global_
    cached = getattr(c, "cached" + kind.capitalize()) or c.cached
    uncached = getattr(c, "uncached" + kind.capitalize()) or c.uncached
    split = bool(cached and uncached and main and main[0].key == "cached")
    return main, cached, uncached, split


def _waiting(s: Stream) -> bool:
    return bool(s.service) and s.cached is False


def explain(cfg: FilterConfig, req: Request, streams: list[Stream], services: list[str],
            addons: list[str]) -> list[tuple[Stream, str | None]]:
    """The sorted list, each with the key that put it above the next one
    (None when nothing told them apart)."""
    out = sort(cfg, req, streams, services, addons)
    main, cached, uncached, split = _lists(cfg, req)
    why = []
    for a, b in zip(out, out[1:]):
        if split and _waiting(a) != _waiting(b):
            why.append("cached")
            continue
        keys = (uncached if _waiting(a) else cached) if split else main
        parts = _parts(cfg, keys, services, addons)
        why.append(next((k.key for k, p in zip(keys, parts) if p(a) != p(b)), None))
    return list(zip(out, why + [None]))


def sort(cfg: FilterConfig, req: Request, streams: list[Stream], services: list[str],
         addons: list[str]) -> list[Stream]:
    """Best first. With a list of their own for cached and for uncached
    results, the two are sorted apart."""
    out = _ordered(cfg, req, streams, services, addons)
    main, cached, uncached, _ = _lists(cfg, req)
    if any(k.key == "edition" for keys in (main, cached, uncached) for k in keys or ()):
        return out                      # the user's sorting places editions itself
    # Editions lead, ahead of the per-resolution limits: in the order of the
    # preferred list ("None" = the regular version), or extended cuts when
    # there is none. Never a camera recording, nor an uncached result over a
    # cached one
    order = cfg.preferredEditions or ["Extended Edition"]
    place = _place_in(order)
    by_cache = bool(main) and main[0].key == "cached" and main[0].direction == "desc"

    def lead(s: Stream) -> float:
        if s.file.quality in ("CAM", "TS", "TC", "SCR"):
            return math.inf
        return -place(editions(s))

    return sorted(out, key=lambda s: (-_readiness(s) if by_cache else 0, lead(s)))


def _ordered(cfg: FilterConfig, req: Request, streams: list[Stream], services: list[str],
             addons: list[str]) -> list[Stream]:
    main, cached, uncached, split = _lists(cfg, req)
    if split:
        ready = [s for s in streams if not _waiting(s)]
        waiting = [s for s in streams if _waiting(s)]
        both = [_sort(cfg, ready, cached, services, addons),
                _sort(cfg, waiting, uncached, services, addons)]
        return sum(both if main[0].direction == "desc" else both[::-1], [])
    return _sort(cfg, streams, main, services, addons)


_COUNTED = {
    "indexer": lambda s: s.indexer, "releaseGroup": lambda s: s.file.group,
    "resolution": lambda s: s.file.resolution or "Unknown",
    "quality": lambda s: s.file.quality or "Unknown", "addon": lambda s: s.addon_id,
    "streamType": lambda s: s.type, "service": lambda s: s.service,
    "serviceResolution": lambda s: (s.service, s.file.resolution) if s.service else None,
}


def limit(cfg: Limits, streams: list[Stream]) -> list[Stream]:
    """Cuts a sorted list. "independent" counts each category by itself;
    "conjunctive" counts each combination, by the lowest of the limits."""
    caps = {k: n for k in _COUNTED if (n := getattr(cfg, k))}
    counts: Counter = Counter()
    out, total = [], 0
    for s in streams:
        if cfg.global_ and total >= cfg.global_:
            break
        if s.skips("limit") or s.type == "info":
            out.append(s)
            continue
        values = {k: _COUNTED[k](s) for k in caps}
        if cfg.mode == "conjunctive":
            key = tuple(values.values())
            over = bool(caps) and counts[key] >= min(caps.values())
            used = [key]
        else:
            # AIOStreams counts a result against the limits before the one it
            # fails; that only wastes places, so it is not copied
            used = [(k, v) for k, v in values.items() if v is not None]
            over = any(counts[u] >= caps[u[0]] for u in used)
        if over:
            continue
        counts.update(used)
        total += 1
        out.append(s)
    return out
