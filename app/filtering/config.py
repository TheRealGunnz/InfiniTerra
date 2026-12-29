"""The filter settings. Key names and values are AIOStreams', so its exported
settings can be pasted in; `migrate` turns InfiniTerra's older ones into them."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, create_model, model_validator

from . import constants as C
from .attrs import LANGUAGES, language_name
from .tv import PRESETS as TV_PRESETS, blocked as tv_blocked
from . import quality_presets

MAX_LIST = 2000


def _known(values: list[str]):
    """A list of known values: right spelling, no repeats, others dropped."""
    by_low = {v.lower(): v for v in values}

    def fix(v):
        if not isinstance(v, list):
            return []
        return list(dict.fromkeys(by_low[x.lower()] for x in v
                                  if isinstance(x, str) and x.lower() in by_low))
    return Annotated[list[str], BeforeValidator(fix)]


def _texts(v):
    if not isinstance(v, list):
        return []
    return list(dict.fromkeys(x.strip() for x in v[:MAX_LIST] if isinstance(x, str) and x.strip()))


Texts = Annotated[list[str], BeforeValidator(_texts)]


def _tidy_range(v):
    """Two numbers, lowest first; anything else means no range."""
    try:
        a, b = (float(x) for x in v)
    except (TypeError, ValueError):
        return None
    return (min(a, b), max(a, b)) if a >= 0 and b >= 0 and a + b < float("inf") else None


Range = Annotated[tuple[float, float] | None, BeforeValidator(_tidy_range)]


class Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


CATEGORIES = {
    "Resolutions": C.RESOLUTIONS, "Qualities": C.QUALITIES, "Encodes": C.ENCODES,
    "VisualTags": C.VISUAL_TAGS, "AudioTags": C.AUDIO_TAGS, "AudioChannels": C.AUDIO_CHANNELS,
    "Languages": LANGUAGES, "Subtitles": LANGUAGES, "StreamTypes": C.STREAM_TYPES,
    "Networks": C.NETWORKS, "Editions": C.EDITIONS, "ReleaseGroups": None, "Keywords": None,
    "Indexers": None, "Services": None,
}
LISTS = ("excluded", "included", "required", "preferred")
_Lists = create_model("_Lists", __base__=Model, **{
    lst + cat: (_known(vals) if vals else Texts, Field(default_factory=list))
    for cat, vals in CATEGORIES.items() for lst in LISTS})


class ByType(Model):
    movies: Range = None
    series: Range = None
    anime: Range = None


class Sizes(Model):
    # AIOStreams leaves these out when unset
    global_: ByType = Field(default_factory=ByType, alias="global")
    resolution: dict[str, ByType] = Field(default_factory=dict)
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Bitrates(Sizes):
    useMetadataRuntime: bool = True


def _expression(v):
    return {"expression": v} if isinstance(v, str) else v


def _pattern(v):
    return {"pattern": v} if isinstance(v, str) else v


Score = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]


class Expression(Model):
    expression: str = Field(min_length=1, max_length=20000)
    enabled: bool = True


class RankedExpression(Expression):
    score: Score = 0


class NamedPattern(Model):
    pattern: str = Field(min_length=1, max_length=20000)
    name: str | None = None


class RankedPattern(NamedPattern):
    score: Score = 0


class Override(Model):
    pattern: str | None = None
    expression: str | None = None
    name: str | None = None
    originalName: str | None = None
    exprNames: list[str] = Field(default_factory=list)
    score: Score | None = None
    disabled: bool | None = None


def _filled(field: str):
    """Rows left empty on the page are not errors."""
    def fix(v):
        if not isinstance(v, list):
            return []
        return [x for x in v if not isinstance(x, (dict, str))
                or str((x.get(field) if isinstance(x, dict) else x) or "").strip()]
    return BeforeValidator(fix)


Expressions = Annotated[list[Annotated[Expression, BeforeValidator(_expression)]],
                        _filled("expression")]
RankedExpressions = Annotated[list[Annotated[RankedExpression, BeforeValidator(_expression)]],
                              _filled("expression")]
NamedPatterns = Annotated[list[Annotated[NamedPattern, BeforeValidator(_pattern)]],
                          _filled("pattern")]
RankedPatterns = Annotated[list[Annotated[RankedPattern, BeforeValidator(_pattern)]],
                           _filled("pattern")]


class Scope(Model):
    enabled: bool = False
    requestTypes: Texts = Field(default_factory=list)
    addons: Texts = Field(default_factory=list)


class YearMatching(Scope):
    tolerance: int = Field(1, ge=0, le=100)
    strict: bool = True
    strictTypes: list[str] = Field(default_factory=lambda: ["movie"])
    useInitialAirDate: bool = False


class TitleMatching(Scope):
    mode: Literal["exact", "contains"] = "exact"
    similarityThreshold: float = Field(0.85, ge=0, le=1)
    ambiguousResults: Literal["keep", "discard"] = "keep"


class EpisodeMatching(Scope):
    strict: bool = False


class EpisodeTitleMatching(Scope):
    similarityThreshold: float = Field(0.8, ge=0, le=1)


class LanguageInference(Model):
    enabled: bool = True
    sources: list[Literal["title", "episodeTitle"]] = Field(default_factory=list)


class DigitalRelease(Scope):
    tolerance: int = Field(0, ge=0, le=365)
    checkResultAge: bool = False
    showInfoOnFilter: bool = False


class Limits(Model):
    """0 or missing means no limit."""
    mode: Literal["independent", "conjunctive"] = "independent"
    service: int | None = Field(None, ge=0)
    addon: int | None = Field(None, ge=0)
    resolution: int | None = Field(None, ge=0)
    quality: int | None = Field(None, ge=0)
    streamType: int | None = Field(None, ge=0)
    indexer: int | None = Field(None, ge=0)
    releaseGroup: int | None = Field(None, ge=0)
    serviceResolution: int | None = Field(None, ge=0)   # InfiniTerra's own
    global_: int | None = Field(None, ge=0, alias="global")
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


Mode = Literal["single_result", "per_service", "per_addon", "disabled"]


class Tiebreaker(Model):
    type: Literal["torrent_seeders", "usenet_age"]
    position: Literal["before_addon", "after_addon"] = "before_addon"


class Merge(Model):
    enabled: bool = False
    fields: _known(C.MERGE_FIELDS) = Field(default_factory=list)


class Deduplicator(Model):
    enabled: bool = False
    excludeAddons: Texts = Field(default_factory=list)
    multiGroupBehaviour: Literal["aggressive", "conservative", "keep_all"] = "aggressive"
    keys: _known(["filename", "infoHash", "smartDetect"]) = Field(
        default_factory=lambda: ["filename", "infoHash"])
    cached: Mode = "per_addon"
    uncached: Mode = "per_addon"
    p2p: Mode = "per_addon"
    http: Mode = "disabled"
    live: Mode = "disabled"
    youtube: Mode = "disabled"
    external: Mode = "disabled"
    smartDetectAttributes: _known(C.SMART_ATTRIBUTES) = Field(
        default_factory=lambda: list(C.DEFAULT_SMART_ATTRIBUTES))
    smartDetectRounding: float = Field(10, gt=0, le=50)
    libraryBehaviour: Literal["ignore", "prefer", "exclusive"] = "ignore"
    tiebreakers: list[Tiebreaker] = Field(default_factory=lambda: [
        Tiebreaker(type="torrent_seeders"), Tiebreaker(type="usenet_age")])
    merge: Merge = Field(default_factory=Merge)


class SortKey(Model):
    key: str
    direction: Literal["asc", "desc"] = "desc"


def _sort_keys(v):
    out = []
    for x in v if isinstance(v, list) else []:
        x = {"key": x} if isinstance(x, str) else x
        if isinstance(x, SortKey) or (isinstance(x, dict) and x.get("key") in C.SORT_KEYS):
            out.append(x)
    return out


SortKeys = Annotated[list[SortKey], BeforeValidator(_sort_keys)]


def default_sort() -> list[SortKey]:
    return [SortKey(key=k) for k in (
        "cached", "resolution", "streamType", "service", "quality", "releaseScore", "visualTag",
        "audioTag", "seeders", "size")]


class SortCriteria(Model):
    global_: SortKeys = Field(default_factory=default_sort, alias="global")
    movies: SortKeys = Field(default_factory=list)
    series: SortKeys = Field(default_factory=list)
    anime: SortKeys = Field(default_factory=list)
    cached: SortKeys = Field(default_factory=list)
    uncached: SortKeys = Field(default_factory=list)
    cachedMovies: SortKeys = Field(default_factory=list)
    uncachedMovies: SortKeys = Field(default_factory=list)
    cachedSeries: SortKeys = Field(default_factory=list)
    uncachedSeries: SortKeys = Field(default_factory=list)
    cachedAnime: SortKeys = Field(default_factory=list)
    uncachedAnime: SortKeys = Field(default_factory=list)
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


CacheMode = Literal["or", "and"]
SYNC_LISTS = [f"synced{lst}{what}Urls" for what in ("Regex", "StreamExpression")
              for lst in ("Preferred", "Excluded", "Included", "Required", "Ranked")]


class FilterConfig(_Lists):
    excludedRegexPatterns: Texts = Field(default_factory=list)
    includedRegexPatterns: Texts = Field(default_factory=list)
    requiredRegexPatterns: Texts = Field(default_factory=list)
    preferredRegexPatterns: NamedPatterns = Field(default_factory=list, max_length=MAX_LIST)
    rankedRegexPatterns: RankedPatterns = Field(default_factory=list, max_length=MAX_LIST)
    excludedStreamExpressions: Expressions = Field(default_factory=list, max_length=MAX_LIST)
    includedStreamExpressions: Expressions = Field(default_factory=list, max_length=MAX_LIST)
    requiredStreamExpressions: Expressions = Field(default_factory=list, max_length=MAX_LIST)
    preferredStreamExpressions: Expressions = Field(default_factory=list, max_length=MAX_LIST)
    rankedStreamExpressions: RankedExpressions = Field(default_factory=list, max_length=MAX_LIST)
    syncedPreferredRegexUrls: Texts = Field(default_factory=list, max_length=20)
    syncedExcludedRegexUrls: Texts = Field(default_factory=list, max_length=20)
    syncedIncludedRegexUrls: Texts = Field(default_factory=list, max_length=20)
    syncedRequiredRegexUrls: Texts = Field(default_factory=list, max_length=20)
    syncedRankedRegexUrls: Texts = Field(default_factory=list, max_length=20)
    syncedPreferredStreamExpressionUrls: Texts = Field(default_factory=list, max_length=20)
    syncedExcludedStreamExpressionUrls: Texts = Field(default_factory=list, max_length=20)
    syncedIncludedStreamExpressionUrls: Texts = Field(default_factory=list, max_length=20)
    syncedRequiredStreamExpressionUrls: Texts = Field(default_factory=list, max_length=20)
    syncedRankedStreamExpressionUrls: Texts = Field(default_factory=list, max_length=20)
    regexOverrides: list[Override] = Field(default_factory=list, max_length=MAX_LIST)
    selOverrides: list[Override] = Field(default_factory=list, max_length=MAX_LIST)

    excludeUncached: bool = False
    excludeUncachedFromAddons: Texts = Field(default_factory=list)
    excludeUncachedFromServices: Texts = Field(default_factory=list)
    excludeUncachedFromStreamTypes: Texts = Field(default_factory=list)
    excludeUncachedMode: CacheMode = "or"
    excludeCached: bool = False
    excludeCachedFromAddons: Texts = Field(default_factory=list)
    excludeCachedFromServices: Texts = Field(default_factory=list)
    excludeCachedFromStreamTypes: Texts = Field(default_factory=list)
    excludeCachedMode: CacheMode = "or"

    requiredSeederRange: Range = None
    excludeSeederRange: Range = None
    includeSeederRange: Range = None
    seederRangeTypes: _known(["p2p", "cached", "uncached"]) = Field(default_factory=list)
    requiredAgeRange: Range = None
    excludeAgeRange: Range = None
    includeAgeRange: Range = None
    ageRangeTypes: _known(["usenet", "debrid", "p2p"]) = Field(default_factory=list)

    yearMatching: YearMatching = Field(default_factory=YearMatching)
    titleMatching: TitleMatching = Field(default_factory=TitleMatching)
    seasonEpisodeMatching: EpisodeMatching = Field(default_factory=EpisodeMatching)
    episodeTitleMatching: EpisodeTitleMatching = Field(default_factory=EpisodeTitleMatching)
    languageInference: LanguageInference = Field(default_factory=LanguageInference)
    digitalReleaseFilter: DigitalRelease = Field(default_factory=DigitalRelease)
    enableSeadex: bool = True
    enableMediaInfo: bool = False
    excludeSeasonPacks: bool = False

    size: Sizes = Field(default_factory=Sizes)
    bitrate: Bitrates = Field(default_factory=Bitrates)
    resultLimits: Limits = Field(default_factory=Limits)
    deduplicator: Deduplicator = Field(default_factory=Deduplicator)
    sortCriteria: SortCriteria = Field(default_factory=SortCriteria)

    tmdbApiKey: str | None = Field(None, max_length=400)
    # InfiniTerra's own: the order of the sources, for the "addon" sort key
    sourceOrder: Texts = Field(default_factory=list, max_length=200)
    # InfiniTerra's own: the TV whose unplayable formats stay excluded
    tvPreset: Annotated[str | None, BeforeValidator(
        lambda v: v if isinstance(v, str) and v in TV_PRESETS else None)] = None
    # InfiniTerra's own: the TRaSH quality preset last picked (the page shows it)
    qualityPreset: Annotated[str | None, BeforeValidator(
        lambda v: v if isinstance(v, str) and v in quality_presets.ids() else None)] = None

    @model_validator(mode="after")
    def _tv_locks(self):
        """What the chosen TV can't play is always excluded, and can't be wanted."""
        for cat, vals in tv_blocked(self.tvPreset).items():
            setattr(self, "excluded" + cat, list(dict.fromkeys([*getattr(self, "excluded" + cat), *vals])))
            for kind in ("required", "included", "preferred"):
                cur = getattr(self, kind + cat)
                if any(v in vals for v in cur):
                    setattr(self, kind + cat, [v for v in cur if v not in vals])
        return self

    def dump(self) -> dict:
        return self.model_dump(by_alias=True, exclude_none=True)


def fresh() -> FilterConfig:
    """What a new configuration starts with."""
    return FilterConfig.model_validate({
        "excludeUncached": True, "preferredResolutions": C.RESOLUTIONS,
        "preferredQualities": C.QUALITIES,
        "preferredEncodes": ["AV1", "HEVC", "AVC", "VC-1", "Unknown"],
        "preferredVisualTags": ["HDR+DV", "DV", "HDR10+", "HDR10", "HDR", "HLG", "10bit", "SDR",
                                "Unknown"],
        "preferredAudioTags": ["Atmos", "TrueHD", "DTS:X", "DTS-HD MA", "DTS-HD", "DD+", "DD",
                               "DTS", "AAC", "Unknown"],
        "preferredStreamTypes": ["debrid", "usenet", "stremio-usenet", "http", "p2p"],
        "resultLimits": {"resolution": 5},
        "deduplicator": {"enabled": True, "keys": ["filename", "infoHash", "smartDetect"],
                         "cached": "per_service", "uncached": "per_service",
                         "p2p": "single_result"}})


# ------------------------------------------------ InfiniTerra's older settings

_QUALITY = {"remux": ["BluRay REMUX"], "bluray": ["BluRay"], "bdrip": ["BluRay"],
            "brrip": ["BluRay"], "uhdrip": ["BluRay"], "webdl": ["WEB-DL"], "web": ["WEB-DL"],
            "webrip": ["WEBRip"], "hdtv": ["HDTV"], "hdrip": ["HDRip", "HC HD-Rip"],
            "dvdrip": ["DVDRip"], "dvd": ["DVDRip", "DVD REMUX"], "cam": ["CAM"],
            "ts": ["TS", "TC"], "scr": ["SCR"], "r5": ["SCR"], "unknown": ["Unknown"]}
_VISUAL = {"hdr10+": ["HDR10+"], "hdr10": ["HDR10"], "hdr": ["HDR"], "dv": ["DV"],
           "sdr": ["SDR"], "imax": ["IMAX"], "10bit": ["10bit"], "3d": ["3D"],
           "ai": ["AI", "Upscaled"], "dv only": ["DV Only"], "hdr only": ["HDR Only"],
           "hdr+dv": ["HDR+DV"], "unknown": ["Unknown"]}
_AUDIO = {"atmos": ["Atmos"], "dd+": ["DD+"], "dd": ["DD"], "truehd": ["TrueHD"],
          "dts-hd": ["DTS-HD", "DTS-HD MA", "DTS:X"],
          "dts": ["DTS", "DTS-ES", "DTS-HD", "DTS-HD MA", "DTS:X"], "flac": ["FLAC"],
          "aac": ["AAC"], "opus": ["OPUS"], "lpcm": ["PCM"], "unknown": ["Unknown"]}
_NETWORK = {"netflix": ["Netflix"], "amzn": ["Prime Video"], "hulu": ["Hulu"],
            "disney+": ["Disney+"], "hbo": ["HBO Max"], "atvp": ["Apple TV"],
            "paramount+": ["Paramount+"], "peacock": ["Peacock"], "unknown": ["Unknown"]}
_EDITION = {"directors.cut": ["Director's Cut"], "extended": ["Extended Edition"],
            "special.edition": ["Collector's Edition"], "proper": ["Proper"],
            "repack": ["Repack"], "remastered": ["Remastered"], "theatrical": ["Theatrical"]}
_STREAM = {"p2p": ["p2p"], "debrid": ["debrid"], "usenet": ["usenet", "stremio-usenet", "http"]}
_OLD = {"quality": ("Qualities", _QUALITY), "encode": ("Encodes", None),
        "visualTags": ("VisualTags", _VISUAL), "audioTags": ("AudioTags", _AUDIO),
        "audioChannels": ("AudioChannels", None), "language": ("Languages", "lang"),
        "subtitles": ("Subtitles", "lang"), "releaseGroup": ("ReleaseGroups", None),
        "indexer": ("Indexers", None), "network": ("Networks", _NETWORK),
        "editions": ("Editions", _EDITION), "streamTypes": ("StreamTypes", _STREAM),
        "service": ("Services", None), "keyword": ("Keywords", None)}
_SORT = {"cached": "cached", "service": "service", "quality": "quality", "group": "releaseScore",
         "seeders": "seeders", "encode": "encode", "size": "size", "provider": "addon",
         "resolution": "resolution"}
_PREFERRED = ["visualTag", "audioTag", "audioChannel", "encode", "language", "subtitle",
              "keyword", "regexPatterns", "releaseGroup", "indexer", "network", "edition"]


def _lang(v: str) -> list[str]:
    n = {"multi": "Multi", "dual": "Dual Audio", "unknown": "Unknown"}.get(v) or language_name(v)
    return [n] if n else []


def _translate(table, values) -> list[str]:
    out = []
    for v in values or []:
        v = str(v)
        out += _lang(v.lower()) if table == "lang" else \
            table.get(v.lower(), [v]) if table else [v]
    return list(dict.fromkeys(out))


def _resolutions(values) -> list[str]:
    """240p and 144p used to count as unknown."""
    out = []
    for v in values or []:
        out += ["240p", "144p", "Unknown"] if v == "unknown" else [v]
    return out


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def migrate(old: Any) -> FilterConfig:
    """InfiniTerra's settings from before the AIOStreams-style filters."""
    d: dict[str, Any] = {}
    lists = old.filters or {}
    for cat, (name, table) in _OLD.items():
        cur = lists.get(cat) or {}
        for lst in LISTS:
            d[lst + name] = _translate(table, cur.get(lst))
        if cat in ("quality", "encode", "visualTags", "audioTags", "audioChannels"):
            # TV presets put what a TV plays here, which let those results
            # past every other filter; preferring them is what was meant
            d["preferred" + name] = list(dict.fromkeys(
                d["preferred" + name] + d["included" + name]))
            d["included" + name] = []
    # "every DTS" and "BluRay rips" must not drag in what was left allowed
    old_q = {str(v).lower() for v in (lists.get("quality") or {}).get("excluded") or []}
    if "bluray" not in old_q:
        d["excludedQualities"] = [q for q in d["excludedQualities"] if q != "BluRay"]
        rips = [q for q in ("bdrip", "brrip", "uhdrip") if q in old_q]
        d["excludedKeywords"] = d["excludedKeywords"] + rips
    if "web" in old_q and "webdl" not in old_q:
        d["excludedQualities"] = [q for q in d["excludedQualities"] if q != "WEB-DL"]
    trash = [q for q in old.excludedQualities or [] if q in ("cam", "ts", "scr", "r5")]
    d["excludedQualities"] += _translate(_QUALITY, trash)

    rx = lists.get("regex") or {}
    for lst in LISTS:
        d[f"{lst}RegexPatterns"] = list(rx.get(lst) or [])

    res = _resolutions(old.resolutions)
    d["requiredResolutions"] = [] if set(C.RESOLUTIONS) <= {*res, "576p"} else res
    r = lists.get("resolution") or {}
    d["excludedResolutions"] = [x for x in _resolutions(r.get("excluded")) if x not in res]
    order = _resolutions(old.resolutionOrder)
    d["preferredResolutions"] = order + [x for x in C.RESOLUTIONS if x not in order]
    d["preferredQualities"] = d["preferredQualities"] or list(C.QUALITIES)
    d["preferredEncodes"] = d["preferredEncodes"] or ["AV1", "HEVC", "AVC", "VC-1"]
    modes = []
    for m in old.modeOrder or ["debrid", "usenet", "p2p"]:
        modes += _STREAM.get(m, [])
    d["preferredStreamTypes"] = modes

    d["excludeUncached"] = old.disableUncached
    ranges = old.ranges or {}
    s = ranges.get("seeders") or {}
    lo, hi = _num(s.get("min")), _num(s.get("max"))
    if lo is not None or hi is not None:
        d["requiredSeederRange"] = [lo or 0, C.MAX_SEEDERS if hi is None else hi]
    s = ranges.get("sizeGB") or {}
    lo, hi = _num(s.get("min")), _num(s.get("max"))
    lo, hi = (lo or 0) * 1e9, C.MAX_SIZE if hi is None else hi * 1e9
    if old.maxSizeGB:
        hi = min(hi, old.maxSizeGB * 1024 ** 3)
    if lo or hi != C.MAX_SIZE:
        d["size"] = {"global": {"movies": [lo, hi], "series": [lo, hi]}}

    m = old.matching or {}
    tolerance = int(_num(m.get("yearTolerance")) if _num(m.get("yearTolerance")) is not None
                    else 1)
    d["yearMatching"] = {"enabled": bool(m), "tolerance": min(max(tolerance, 0), 100),
                         "strict": bool(m.get("dropNoYear")), "strictTypes": ["movie"],
                         "requestTypes": ["movie"]}
    d["seasonEpisodeMatching"] = {"enabled": bool(m.get("strictEpisode")),
                                  "strict": bool(m.get("strictEpisode"))}

    by = old.limitsBy or {}
    d["resultLimits"] = {
        "resolution": old.maxReturnPerQuality or None, "global": old.totalResults or None,
        "serviceResolution": old.resultsPerProvider or None, "indexer": by.get("indexer") or None,
        "releaseGroup": by.get("group") or None, "quality": by.get("quality") or None}

    dd = old.dedup or {}
    per = "per_addon" if dd.get("mode") == "per-provider" else "per_service"
    d["deduplicator"] = {
        # the same torrent was never shown twice, whatever this said
        "enabled": True,
        "keys": ["infoHash"] if dd.get("enabled") is False else ["infoHash", "smartDetect"],
        "smartDetectAttributes": ["resolution", "encode", "quality", "releaseGroup", "size"],
        "smartDetectRounding": 5 if dd.get("smart") else 0.01,
        "multiGroupBehaviour": "keep_all", "cached": per, "uncached": per,
        "p2p": "per_addon" if per == "per_addon" else "single_result"}

    keys = ["resolution", "streamType", "service"]
    for k in old.sortKeys or []:
        for n in _PREFERRED if k == "preferred" else [_SORT.get(k)]:
            if n and n not in keys:
                keys.append(n)
    d["sortCriteria"] = {"global": [{"key": k} for k in keys]}
    return FilterConfig.model_validate(d)
