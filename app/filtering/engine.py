"""Decides which results stay. The rules, and the order they run in, are
AIOStreams'; see docs/FILTERS.md."""

import re
import logging
import time
from collections import Counter
from datetime import datetime, timezone

from ..parsing.matching import rerelease_of
from . import constants as C
from .attrs import country_code, language_code, language_name
from .config import FilterConfig
from .names import KnownTitles, best_match, normalise
from .patterns import Matcher, PatternError, compile_pattern, keyword_pattern
from .request import Request
from .sel import SelError, Selector, names_in
from .stream import Stream

log = logging.getLogger("infiniterra.filters")

_VAGUE = {"Unknown", "Dual Audio", "Multi", "Dubbed"}


def _open_range(r, top):
    """(low, high) with None for an open end; None when both are open."""
    if not r:
        return None
    lo, hi = (r[0] or None), (None if r[1] == top else r[1])
    return None if lo is None and hi is None else (lo, hi)


def _inside(v, r) -> bool:
    return (r[0] is None or v >= r[0]) and (r[1] is None or v <= r[1])


def _year_span(text: str) -> tuple[int, int] | None:
    try:
        parts = [int(x) for x in text.split("-")[:2]]
    except ValueError:
        return None
    return parts[0], parts[-1]


def compile_all(patterns: list[str]) -> list:
    out = []
    for p in patterns:
        try:
            out.append(compile_pattern(p))
        except PatternError as e:
            log.info("skipping a pattern that is not valid: %s", e)
    return out


def _single(value) -> list[str]:
    return [value or "Unknown"]


# category -> its values on a result; the order is the order they are checked in
_CATEGORIES = [
    ("Resolutions", lambda s: _single(s.file.resolution)),
    ("Qualities", lambda s: _single(s.file.quality)),
    ("Encodes", lambda s: _single(s.file.encode)),
    ("VisualTags", lambda s: s.effective("visual")),
    ("AudioTags", lambda s: s.effective("audio")),
    ("AudioChannels", lambda s: s.effective("channels")),
    ("Languages", lambda s: s.effective("languages")),
    ("Subtitles", lambda s: s.effective("subtitles")),
    ("ReleaseGroups", lambda s: _single(s.file.group)),
    ("Networks", lambda s: _single(s.file.network)),
    ("Editions", lambda s: editions(s)),
    ("Indexers", lambda s: [s.indexer or "Unknown", s.addon_id]),
    ("Services", lambda s: [s.service or ""]),
]
_ANY_CASE = {"ReleaseGroups", "Indexers", "Services"}


# these leave the film as released; any other edition is a different version
_SAME_CUT = {"Theatrical", "Remastered", "IMAX"}


def editions(s: Stream) -> list[str]:
    """"None" marks the regular version, to be ordered or filtered on."""
    f = s.file
    out = (f.editions + ["Proper"] * f.proper + ["Repack"] * f.repack) or ["Unknown"]
    return out + ["None"] if set(f.editions) <= _SAME_CUT else out


from .tv import blocked as tv_blocked


class Filterer:
    def __init__(self, cfg: FilterConfig, req: Request, matcher: Matcher | None = None,
                 health: dict[str, bool] | None = None):
        self.cfg, self.req = cfg, req
        self.matcher = matcher or Matcher()
        self.health = health
        self.removed: Counter[str] = Counter()
        self.known = KnownTitles(req.titles)
        self.episode_titles = [(normalise(t), lang) for t, lang in req.episode_titles]
        self.blocked: str | None = None         # why nothing is out yet, when so
        low = {c: c in _ANY_CASE for c, _ in _CATEGORIES}
        self.lists = {
            kind: [(c, get, {v.lower() if low[c] else v for v in vals}, low[c])
                   for c, get in _CATEGORIES if (vals := getattr(cfg, kind + c))]
            for kind in ("included", "excluded", "required")}
        self.regex = {k: compile_all(getattr(cfg, k + "RegexPatterns"))
                      for k in ("included", "excluded", "required")}
        self.words = {k: [compile_pattern(keyword_pattern(v))] if (v := getattr(
            cfg, k + "Keywords")) else [] for k in ("included", "excluded", "required")}
        self.seeders = {k: _open_range(getattr(cfg, f"{k}SeederRange"), C.MAX_SEEDERS)
                        for k in ("include", "exclude", "required")}
        self.age = {k: _open_range(getattr(cfg, f"{k}AgeRange"), C.MAX_AGE)
                    for k in ("include", "exclude", "required")}

    def selector(self) -> Selector:
        return Selector(self.req.expression_context(), self.matcher, self.health)

    def drop(self, why: str) -> bool:
        self.removed[why] += 1
        return False

    # ------------------------------------------------------------ the filters

    def filter(self, streams: list[Stream]) -> list[Stream]:
        self._seadex(streams)
        self._reconcile(streams)
        self._bitrates(streams)
        chosen = self._included(streams)
        self._tag(streams)
        streams = self._tv(streams)
        if chosen:
            ok = {s.id for s in streams}
            chosen = [s for s in chosen if s.id in ok]
        max_age = None
        allowed, reason = self._released()
        if allowed:
            max_age = reason
        else:
            exempt = [s for s in streams if self._release_exempt(s)]
            self.removed["not released yet"] += len(streams) - len(exempt)
            self.blocked = str(reason)
            if not exempt:
                return []
            streams = exempt
        # results picked by an expression skip every filter, unless the
        # expression also said which ones to skip
        first = [s for s in chosen if not s.passthrough]
        skip = {s.id for s in first}
        for s in first:         # for the language a matching title tells
            self._title_ok(s)
        rest = [s for s in streams if s.id not in skip and self._keep(s, max_age)]
        return list({s.id: s for s in first + rest}.values())

    def _seadex(self, streams):
        r = self.req
        if not r.is_anime or not self.cfg.enableSeadex:
            return
        for s in streams:
            h, g = (s.info_hash or "").lower(), (s.file.group or "").lower()
            if h and h in r.all_hashes:
                s.seadex = (h in r.best_hashes, "hash")
            elif g and g in r.all_groups:
                s.seadex = (g in r.best_groups, "group")

    def _reconcile(self, streams):
        """Puts back a year or country that belongs to the title itself."""
        for s in streams:
            f = s.file
            suffix = self.known.suffix(f.title, [s.filename, s.folder]) if f.title else None
            if suffix:
                f.title = f"{f.title} {suffix}"
                if suffix == f.year and str(self.req.year) != f.year:
                    f.year = None

    def _bitrates(self, streams):
        minutes = self.req.runtime
        if not minutes or not self.cfg.bitrate.useMetadataRuntime:
            return
        series = self.req.type == "series"
        for s in streams:
            if s.bitrate is not None or not s.size:
                continue
            size, f = s.size, s.file
            pack = bool(f.seasons) and not f.episodes
            if pack and not series:
                continue
            if series and not s.folder_size and len(f.episodes) > 5:
                size /= len(f.episodes)
            elif pack:
                counts = [self.req.seasons.get(n) for n in f.seasons]
                if not all(counts):
                    continue
                size /= sum(counts)
            s.bitrate = int(size * 8 / (minutes * 60) + 0.5)

    def _tag(self, streams):
        original = self.req.original_language
        for s in streams:
            v = s.file.visual
            if original and original in s.file.languages:
                s.file.languages.append("Original")
            hdr = next((i for i, t in enumerate(v) if t.startswith("HDR")), None)
            dv = next((i for i, t in enumerate(v) if t.startswith("DV")), None)
            if hdr is not None and dv is not None:
                v.insert(min(hdr, dv), "HDR+DV")
            elif dv is not None:
                v.append("DV Only")
            elif hdr is not None:
                v.append("HDR Only")

    def _tv(self, streams) -> list[Stream]:
        """Formats the chosen TV can't play: out, whatever else says keep."""
        block = tv_blocked(self.cfg.tvPreset)
        if not block:
            return streams
        get = dict(_CATEGORIES)
        out = [s for s in streams if not any(set(get[c](s)) & set(v) for c, v in block.items())]
        self.removed["TV can't play it"] += len(streams) - len(out)
        return out

    def _included(self, streams) -> list[Stream]:
        rules = [e for e in self.cfg.includedStreamExpressions if e.enabled]
        if not rules:
            return []
        selector, ids = self.selector(), set()
        for e in rules:
            try:
                ids |= {s.id for s in selector.select(streams, e.expression)}
            except SelError as err:
                log.info("an include expression failed: %s", err)
        return [s for s in streams if s.id in ids]

    def _keep(self, s: Stream, max_age: float | None) -> bool:
        cfg, req, f = self.cfg, self.req, s.file
        if max_age is not None and s.age is not None and s.age > max_age \
                and not self._release_exempt(s):
            return self.drop("older than the release")
        if s.skips("filter"):
            return True
        skip = {"Languages"} if s.skips("language") else set()
        if s.skips("subtitle"):
            skip.add("Subtitles")
        if s.exempt:
            skip.add("Resolutions")

        values = {}
        for kind in ("included", "excluded", "required"):
            for cat, get, _, low in self.lists[kind]:
                if cat not in values:
                    values[cat] = [v.lower() for v in get(s)] if low else get(s)
        texts = [s.filename, f.group, s.indexer, s.folder]

        # anything that matches an include list is kept without further checks
        if s.type in cfg.includedStreamTypes:
            return True
        for cat, _, want, _ in self.lists["included"]:
            if cat not in skip and want.intersection(values[cat]):
                return True
        if self.regex["included"] and self.matcher.any(self.regex["included"], texts) \
                or self.words["included"] and self.matcher.any(self.words["included"], texts):
            return True
        seeder_kind = {"p2p": "p2p", "debrid": "cached" if s.cached else "uncached"}.get(s.type)
        seeders_on = not cfg.seederRangeTypes or seeder_kind in cfg.seederRangeTypes
        age_on = not cfg.ageRangeTypes or s.type in cfg.ageRangeTypes
        seeders, age = s.seeders or 0, s.age or 0
        if seeders_on and (r := self.seeders["include"]) and _inside(seeders, r):
            return True
        if age_on and (r := self.age["include"]) and _inside(age, r):
            return True

        if s.type in cfg.excludedStreamTypes \
                or cfg.requiredStreamTypes and s.type not in cfg.requiredStreamTypes:
            return self.drop("stream type")
        if s.type == "info":
            return True

        unwanted = {cat: want for cat, _, want, _ in self.lists["excluded"]}
        needed = {cat: want for cat, _, want, _ in self.lists["required"]}
        for cat, vals in values.items():
            if cat in skip:
                continue
            if cat in unwanted:
                # several languages in one file: gone only if all are unwanted
                hit = (set(vals) <= unwanted[cat] if cat in ("Languages", "Subtitles")
                       else unwanted[cat].intersection(vals))
                if hit:
                    return self.drop(f"excluded {cat}")
            if cat in needed and not needed[cat].intersection(vals):
                return self.drop(f"required {cat}")

        why = self._cache_rule(s)
        if why:
            return self.drop(why)
        if cfg.excludeSeasonPacks and req.type == "series" and f.seasons and not f.episodes:
            return self.drop("season pack")

        for label, rules in (("regex", self.regex), ("keyword", self.words)):
            if rules["excluded"] and self.matcher.any(rules["excluded"], texts):
                return self.drop(f"excluded {label}")
            if rules["required"] and not self.matcher.any(rules["required"], texts):
                return self.drop(f"required {label}")

        for label, on, known, value, ranges in (
                ("seeders", seeders_on, s.seeders, seeders, self.seeders),
                ("age", age_on, s.age, age, self.age)):
            if not on:
                continue
            if r := ranges["required"]:
                if r[0] and value < r[0] or r[1] and known is not None and value > r[1]:
                    return self.drop(label)
            if (r := ranges["exclude"]) and _inside(value, r):
                return self.drop(label)

        if not s.skips("year") and not self._year_ok(s):
            return self.drop("year")
        if not s.skips("episode"):
            if not self._episode_ok(s):
                return self.drop("season or episode")
            if not self._episode_title_ok(s):
                return self.drop("episode title")
        if not s.skips("title") and not self._title_ok(s):
            return self.drop("title")

        r = self._limits_for(cfg.size, f.resolution, C.MAX_SIZE)
        if r and s.size and (r[0] and s.size < r[0] or r[1] and s.size > r[1]):
            return self.drop("size")
        r = self._limits_for(cfg.bitrate, f.resolution, C.MAX_BITRATE)
        if r and s.bitrate is not None and not _inside(s.bitrate, r):
            return self.drop("bitrate")
        return True

    def _limits_for(self, cfg, resolution, top):
        kinds = ["movies"] if self.req.type == "movie" else \
            ["anime", "series"] if self.req.is_anime else ["series"]
        for kind in kinds:
            for group in (cfg.resolution.get(resolution or ""), cfg.global_):
                r = _open_range(getattr(group, kind), top) if group else None
                if r:
                    return r
        return None

    def _cache_rule(self, s: Stream) -> str | None:
        cfg = self.cfg
        if not s.service or s.cached is None:
            return None
        which = "Cached" if s.cached else "Uncached"
        label = which.lower()
        if getattr(cfg, f"exclude{which}"):
            return label
        hits = [value in getattr(cfg, f"exclude{which}From{what}") for what, value in (
            ("Addons", s.addon_id), ("Services", s.service), ("StreamTypes", s.type))]
        every = getattr(cfg, f"exclude{which}Mode") == "and"
        return label if (all(hits) if every else any(hits)) else None

    # ----------------------------------------------------------- release dates

    def _release_exempt(self, s: Stream) -> bool:
        only = self.cfg.digitalReleaseFilter.addons
        return s.skips("digitalRelease") or bool(only and s.addon_id and s.addon_id not in only)

    def _released(self):
        """(True, greatest age a result may have or None), or (False, why not)."""
        cfg, req = self.cfg.digitalReleaseFilter, self.req
        if not cfg.enabled:
            return True, None
        if cfg.requestTypes and ("anime" if req.is_anime else req.type) not in cfg.requestTypes:
            return True, None
        series = req.type == "series"
        if not series and not req.release_date:
            return True, None
        now = datetime.now(timezone.utc)
        today = now.date()
        since = (today - req.release_date).days if req.release_date else None
        when = (req.episode_date or req.release_date) if series else req.release_date
        max_age = None
        if cfg.checkResultAge and when:
            hours = (now - datetime(when.year, when.month, when.day,
                                    tzinfo=timezone.utc)).total_seconds() / 3600
            if hours >= 0:
                max_age = hours + cfg.tolerance * 24
        if since is not None and since < -cfg.tolerance:
            return False, f"{req.title} comes out in {-since} days"
        if series:
            days = (today - when).days if when else None
            if days is not None and days < -cfg.tolerance:
                return False, f"{req.title} S{req.season}E{req.episode} airs in {-days} days"
            return True, max_age
        if since > 365 or not req.any_release_dates or any(d <= today for d in req.digital_dates):
            return True, max_age
        if req.digital_dates:
            wait = (min(req.digital_dates) - today).days
            return (True, max_age) if wait <= cfg.tolerance else (
                False, f"{req.title} is out digitally in {wait} days")
        return False, f"{req.title} has no digital release yet"

    # --------------------------------------------------------------- matching

    def _applies(self, rule, s: Stream) -> bool:
        return rule.enabled and self.req.in_scope(rule.requestTypes) \
            and (not rule.addons or s.addon_id in rule.addons)

    def _year_ok(self, s: Stream) -> bool:
        cfg, req, f = self.cfg.yearMatching, self.req, s.file
        if not req.year or not self._applies(cfg, s):
            return True
        span = _year_span(f.year) if f.year else None
        if span and rerelease_of(s.filename, req.titles) and span[1] >= req.year:
            return True
        if not span:
            # strict drops names without a year, so a same-name film can't get
            # in; a result found by the title's IMDb id is this film already
            # (Peerflix's "Ray Gunn Castellano-Ingles ..." for Ray Gunn, 2026-12-28)
            if s.id_matched:
                return True
            return not (cfg.strict and (req.type in cfg.strictTypes
                                        or req.is_anime and "anime" in cfg.strictTypes))
        lo, hi = span[0] - cfg.tolerance, span[1] + cfg.tolerance
        first_only = cfg.useInitialAirDate and req.type == "series"
        if not first_only and len(f.seasons) <= 1 and req.type == "series" and req.release_years:
            years = req.release_years + ([req.season_year] if req.is_anime and req.season_year
                                         else [])
            return any(lo <= y <= hi for y in years)
        end = req.year_end if req.year_end and not first_only else req.year
        return req.year <= hi and end >= lo

    def _episode_ok(self, s: Stream) -> bool:
        cfg, req, f = self.cfg.seasonEpisodeMatching, self.req, s.file
        if not self._applies(cfg, s):
            return True
        if req.type == "movie":
            return not (f.seasons or f.episodes)
        if f.date and req.episode_dates:
            return f.date in req.episode_dates
        seasons, episodes = f.seasons, f.episodes
        if cfg.strict:
            if not seasons and not episodes:
                return False
            seasons = seasons or [1]
        if req.other_season is not None and req.other_season in seasons \
                and (not episodes or req.other_episode in episodes):
            return True
        # anime is often numbered through all seasons
        through = [n for n in (req.absolute_episode, req.relative_episode) if n]
        counted = any(n in episodes for n in through)
        if req.season is not None and seasons and req.season not in seasons \
                and not (seasons[0] == 1 and counted):
            return False
        if req.episode is not None and episodes and req.episode not in episodes:
            if counted and (not seasons or seasons[0] == 1):
                return True
            absolute = req.absolute_episode
            return bool(req.is_anime and absolute and absolute in episodes
                        and seasons == [req.season]
                        and absolute > (req.seasons.get(req.season) or float("inf")))
        return True

    def _infer_language(self, s: Stream, code: str | None, source: str) -> None:
        cfg = self.cfg.languageInference
        code = (code or "").lower()
        # English and, for anime, Japanese titles are used everywhere
        if not cfg.enabled or cfg.sources and source not in cfg.sources or not code \
                or code == "en" or self.req.is_anime and code == "ja" \
                or any(x not in _VAGUE for x in s.file.languages):
            return
        name = language_name(code)
        if name and name not in s.file.languages:
            s.file.languages.append(name)

    def _episode_title(self, s: Stream, threshold: float) -> bool | None:
        """None when there is nothing to judge by."""
        known, title = self.episode_titles, s.file.episode_title
        if not title or not known:
            return None
        ok, lang = best_match(normalise(title), known, threshold)
        if ok:
            self._infer_language(s, lang, "episodeTitle")
            return True
        # a release names the episode in its own language, which may not be
        # among the known names
        codes = [language_code(x) for x in s.file.languages if x not in _VAGUE]
        if codes and not any(c and c.lower() == k for c in codes for _, k in known):
            return None
        return False

    def _episode_title_ok(self, s: Stream) -> bool:
        cfg = self.cfg.episodeTitleMatching
        return not self._applies(cfg, s) \
            or self._episode_title(s, cfg.similarityThreshold) is not False

    def _title_ok(self, s: Stream) -> bool:
        cfg, req, f = self.cfg.titleMatching, self.req, s.file
        if not req.titles or not self._applies(cfg, s):
            return True
        if not f.title or not s.filename:
            return False
        title = self.known.preprocess(f.title, [s.filename, s.folder])
        if rerelease_of(title, req.titles):
            title = re.sub(r"[\s:._-]+(?:encore|superfan)\b.*$", "", title, flags=re.I)
        ok, lang = best_match(normalise(title), self.known.pairs, cfg.similarityThreshold,
                              contains=cfg.mode == "contains", limit=100)
        if not ok:
            return False
        theirs, ours = country_code(f.country), country_code(req.country)
        if theirs and ours and theirs != ours:
            return False
        if cfg.ambiguousResults == "discard" and req.conflicts and not (
                req.year is not None and all(y is None or y >= req.year
                                             for y, _ in req.conflicts)):
            span = _year_span(f.year) if f.year else None
            years = req.release_years or ([req.year] if req.year else [])
            if not (theirs and theirs == ours
                    or span and any(abs(span[0] - y) <= 1 for y in years)
                    or self._episode_title(
                        s, self.cfg.episodeTitleMatching.similarityThreshold)):
                return False
        self._infer_language(s, lang, "title")
        return True

    # ------------------------------------------------------ after the sorting

    def expressions(self, streams: list[Stream]) -> list[Stream]:
        """The exclude and require expressions, then whatever they pinned."""
        pins: dict[str, str] = {}
        rules = [e for e in self.cfg.excludedStreamExpressions if e.enabled]
        if rules:
            selector, gone = self.selector(), set()
            for e in rules:
                try:
                    hits = selector.select([s for s in streams if s.id not in gone],
                                           e.expression)
                except SelError as err:
                    log.info("an exclude expression failed: %s", err)
                    continue
                new = {s.id for s in hits if not s.skips("excluded")} - gone
                gone |= new
                self.removed[f"expression: {label(e.expression)}"] += len(new)
            streams = [s for s in streams if s.id not in gone]
            pins.update(selector.pins)
        rules = [e for e in self.cfg.requiredStreamExpressions if e.enabled]
        if rules:
            selector, keep = self.selector(), set()
            for e in rules:
                try:
                    hits = selector.select([s for s in streams if s.id not in keep
                                            or s.skips("required")], e.expression)
                except SelError as err:
                    log.info("a require expression failed: %s", err)
                    continue
                keep |= {s.id for s in hits}
            kept = [s for s in streams if s.id in keep or s.skips("required")]
            self.removed["required expression"] += len(streams) - len(kept)
            streams = kept
            pins.update(selector.pins)
        if pins:
            place = {"top": 0, "bottom": 2}
            streams = sorted(streams, key=lambda s: place.get(pins.get(s.id), 1))
        return streams


def label(expression: str) -> str:
    return ", ".join(names_in(expression)) or expression[:50]


def run(cfg: FilterConfig, req: Request, streams: list[Stream], services: list[str],
        addons: list[str], health: dict[str, bool] | None = None
        ) -> tuple[list[Stream], Filterer]:
    """Everything, in order: filter, duplicates, scores, sorting, expressions,
    limits. Blocking; a big list takes a fraction of a second."""
    from .dedup import deduplicate
    from .ranking import limit, score, sort
    start = time.perf_counter()
    f = Filterer(cfg, req, health=health)
    total = len(streams)
    streams = f.filter(streams)
    kept = len(streams)
    streams = deduplicate(cfg, streams, services, addons)
    f.removed["duplicate"] += kept - len(streams)
    score(cfg, streams, f)
    streams = f.expressions(sort(cfg, req, streams, services, addons))
    out = limit(cfg.resultLimits, streams)
    f.removed["over a limit"] += len(streams) - len(out)
    log.info("kept %d of %d in %d ms; removed: %s", len(out), total,
             (time.perf_counter() - start) * 1000,
             ", ".join(f"{k} {v}" for k, v in f.removed.most_common() if v) or "none")
    return out, f
