"""The stream formatter: AIOStreams' template language, ported line for line
from packages/core/src/formatters (engine/parser.ts, compile.ts, modifiers.ts,
fields.ts, sentinels.ts, comparators.ts, utils.ts and base.ts).

A template is text with `{section.property::modifier...}` expressions,
`["true"||"false"||"absent"]` checks, `{? ... ?}` groups that disappear when
a field inside them is empty, and `{tools.newLine}` / `{tools.removeLine}`.
The reference is https://aiostreams.org/reference/custom-formatter.

Values follow JavaScript's rules (truthiness, String(), strict equality) so a
template renders here exactly as it does in AIOStreams; tests compare the two.
"""

import base64 as _b64
import json
import math
import random
import threading
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import regex

from .cache import TTLCache as _TTL

DATA = json.loads((Path(__file__).parent / "data" / "formatter.json").read_text())

MAX_TEMPLATE_LENGTH = 15000     # AIOStreams' MAX_FORMATTER_TEMPLATE_LENGTH default
MAX_RENDER_LENGTH = 8000
MAX_TEMPLATE_DEPTH = 5
MAX_EACH_RENDERS = 256

NEW_LINE = "\u0011"
REMOVE_LINE = "\u0012"

# ---------------------------------------------------------------- JavaScript

_JS_WS = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_NON_WS = regex.compile(f"[^{_JS_WS}]")
_WS_RUN = regex.compile(f"[{_JS_WS}]+")
_WS_ONE = regex.compile(f"[{_JS_WS}]")
_TRAILING_WS = regex.compile(f"[{_JS_WS}]+$")
_JS_NUMBER = regex.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


class _Undefined:
    """JavaScript's undefined: a field that does not exist, unlike None (null)."""
    __slots__ = ()

    def __repr__(self):
        return "undefined"


UNDEFINED = _Undefined()


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _js_trim(s: str) -> str:
    return regex.sub(f"^[{_JS_WS}]+|[{_JS_WS}]+$", "", s)


def _has_text(s: str) -> bool:
    return _NON_WS.search(s) is not None


def js_num_str(n) -> str:
    if isinstance(n, int):
        return str(n)
    if math.isnan(n):
        return "NaN"
    if math.isinf(n):
        return "Infinity" if n > 0 else "-Infinity"
    if n == 0:
        return "0"
    if n.is_integer() and abs(n) < 1e21:
        return str(int(n))
    r = repr(n)
    if "e" in r:
        mant, exp = r.split("e")
        sign = "-" if exp.startswith("-") else "+"
        r = f"{mant}e{sign}{exp.lstrip('+-').lstrip('0') or '0'}"
        if r.startswith("-") is False and mant.endswith(".0"):
            r = r.replace(".0e", "e")
    return r


def js_str(v) -> str:
    """String(v)."""
    if v is None:
        return "null"
    if v is UNDEFINED:
        return "undefined"
    if isinstance(v, bool):
        return "true" if v else "false"
    if _is_num(v):
        return js_num_str(v)
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return ",".join("" if x is None or x is UNDEFINED else js_str(x) for x in v)
    if isinstance(v, dict):
        return "[object Object]"
    return str(v)


def js_number(s: str) -> float:
    """Number(s) for a string."""
    t = _js_trim(s)
    if t == "":
        return 0
    low = t.lower()
    try:
        if low.startswith(("0x", "0o", "0b")) and len(t) > 2:
            return int(t[2:], {"x": 16, "o": 8, "b": 2}[low[1]])
    except ValueError:
        return math.nan
    if t in ("Infinity", "+Infinity"):
        return math.inf
    if t == "-Infinity":
        return -math.inf
    if _JS_NUMBER.match(t):
        return float(t)
    return math.nan


def js_truthy(v) -> bool:
    if v is None or v is UNDEFINED or v is False:
        return False
    if _is_num(v):
        return v != 0 and not (isinstance(v, float) and math.isnan(v))
    if isinstance(v, str):
        return v != ""
    return True


def js_strict_eq(a, b) -> bool:
    if a is UNDEFINED or b is UNDEFINED:
        return a is b
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_num(a) and _is_num(b):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return a is b


def _utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _to_fixed(x: float, digits: int) -> Decimal:
    return Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def _parse_float_fixed(x: float, digits: int) -> float:
    """parseFloat(x.toFixed(digits))."""
    return float(_to_fixed(x, digits))


def _js_lt(a, b) -> bool:
    return a < b


# ---------------------------------------------------------------- fields

FIELD_REGISTRY = {
    "config": ["addonName"],
    "stream": [
        "filename", "folderName", "size", "bitrate", "folderSize", "library", "failovers",
        "quality", "resolution", "subbed", "dubbed", "languages", "mediaInfoQuality",
        "mediaInfoSource", "uLanguages", "subtitles", "uSubtitles", "languageEmojis",
        "uLanguageEmojis", "subtitleEmojis", "uSubtitleEmojis", "languageCodes",
        "uLanguageCodes", "subtitleCodes", "uSubtitleCodes", "smallLanguageCodes",
        "uSmallLanguageCodes", "smallSubtitleCodes", "uSmallSubtitleCodes",
        "wedontknowwhatakilometeris", "uWedontknowwhatakilometeris", "visualTags",
        "dvProfile", "dvCompatibilityId", "dvLevel", "audioTags", "audioTracks",
        "subtitleTracks", "releaseGroup", "regexMatched", "rankedRegexMatched", "regexScore",
        "nRegexScore", "encode", "audioChannels", "edition", "editions", "remastered",
        "regraded", "repack", "proper", "uncensored", "unrated", "upscaled", "hasChapters",
        "network", "site", "container", "extension", "indexer", "year", "title", "country",
        "episodeTitle", "date", "folderSeasons", "formattedFolderSeasons", "seasons", "season",
        "formattedSeasons", "episodes", "episode", "formattedEpisodes", "folderEpisodes",
        "formattedFolderEpisodes", "seasonEpisode", "seasonPack", "seeders", "private",
        "freeleech", "age", "ageHours", "duration", "infoHash", "type", "message", "proxied",
        "seadex", "seadexBest", "seScore", "nSeScore", "seMatched", "rseMatched", "preloading",
        "idMatched",
    ],
    "metadata": [
        "queryType", "type", "isAnime", "title", "titles", "year", "yearEnd", "runtime",
        "episodeRuntime", "genres", "originalLanguage", "country", "season", "episode",
        "absoluteEpisode", "relativeAbsoluteEpisode", "episodeTitle", "episodeTitles",
        "latestSeason", "daysSinceRelease", "daysSinceFirstAired", "daysSinceLastAired",
        "hasNextEpisode", "daysUntilNextEpisode", "anilistId", "malId", "hasSeaDex",
    ],
    "user": [
        "languages", "subtitles", "resolutions", "qualities", "visualTags", "audioTags",
        "audioChannels", "encodes", "streamTypes", "releaseGroups", "keywords",
    ],
    "track": [
        "lang", "codec", "tag", "tags", "channels", "bitrate", "sampleRate", "title",
        "default", "forced", "commentary", "dub", "original", "hearingImpaired",
        "visualImpaired",
    ],
    "service": ["id", "shortName", "name", "cached"],
    "addon": ["name", "presetId", "manifestUrl"],
    "debug": ["json", "jsonf"],
}

_CANONICAL = {f"{s}.{p}".lower(): (s, p) for s, ps in FIELD_REGISTRY.items() for p in ps}


def canonical_field(section: str, prop: str):
    return _CANONICAL.get(f"{section}.{prop}".lower())


def read_field(source: str, pv: dict):
    parts = source.strip().split(".")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return UNDEFINED
    c = canonical_field(parts[0], parts[1])
    if not c:
        return UNDEFINED
    section = pv.get(c[0])
    if not isinstance(section, dict):
        return UNDEFINED
    return section.get(c[1], UNDEFINED)


def _resolve_variable(source, pv):
    v = read_field(source, pv)
    return None if v is None or v is UNDEFINED else js_str(v)


def _resolve_values(source, pv):
    v = read_field(source, pv)
    if v is None or v is UNDEFINED:
        return None
    if isinstance(v, list):
        return [x for x in v if isinstance(x, str)]
    return [js_str(v)]


# ---------------------------------------------------------------- sentinels

def _has_sentinel(text: str) -> bool:
    return NEW_LINE in text or REMOVE_LINE in text


def _sanitise(text: str) -> str:
    return text.replace(NEW_LINE, "").replace(REMOVE_LINE, "") if _has_sentinel(text) else text


def _substitute_tools(text: str) -> str:
    return text.replace("{tools.newLine}", NEW_LINE).replace("{tools.removeLine}", REMOVE_LINE)


# ---------------------------------------------------------------- formatting helpers

def _format_bytes(n, k, rnd=False) -> str:
    if n == 0:
        return "0 B"
    sizes = ["B", "KiB", "MiB", "GiB", "TiB"] if k == 1024 else ["B", "KB", "MB", "GB", "TB"]
    if n < 0 or not math.isfinite(n):
        return "NaN undefined"
    i = math.floor(math.log(n) / math.log(k))
    value = _parse_float_fixed(n / k ** i, 2)
    if rnd:
        value = _js_round(value)
    unit = sizes[i] if 0 <= i < len(sizes) else "undefined"
    return f"{js_num_str(value)} {unit}"


def _js_round(x: float) -> float:
    return math.floor(x + 0.5)


def _smart(raw: float) -> str:
    whole = math.floor(raw)
    if whole >= 100:
        return js_num_str(_js_round(raw))
    if whole >= 10:
        v = _parse_float_fixed(raw, 1)
        return str(_to_fixed(v, 0)) if v % 1 == 0 else str(_to_fixed(v, 1))
    return js_num_str(_parse_float_fixed(raw, 2))


def _format_smart_bytes(n, k) -> str:
    if n == 0:
        return "0 B"
    sizes = ["B", "KiB", "MiB", "GiB", "TiB"] if k == 1024 else ["B", "KB", "MB", "GB", "TB"]
    if n < 0 or not math.isfinite(n):
        return "NaN undefined"
    i = math.floor(math.log(n) / math.log(k))
    unit = sizes[i] if 0 <= i < len(sizes) else "undefined"
    return f"{_smart(n / k ** i)} {unit}"


_BITS = ["bps", "Kbps", "Mbps", "Gbps", "Tbps"]


def _bit_index(b) -> int:
    return min(len(_BITS) - 1, max(0, math.floor(math.log(b) / math.log(1000))))


def _format_bitrate(b, rnd=False) -> str:
    if not math.isfinite(b) or b <= 0:
        return "0 bps"
    i = _bit_index(b)
    v = b / 1000 ** i
    v = _js_round(v) if rnd else _parse_float_fixed(v, 2)
    return f"{js_num_str(v)} {_BITS[i]}"


def _format_smart_bitrate(b) -> str:
    if not math.isfinite(b) or b <= 0:
        return "0 bps"
    i = _bit_index(b)
    return f"{_smart(b / 1000 ** i)} {_BITS[i]}"


def normalise_duration(d):
    if d < 0:
        return 0
    if d < 1000:
        return d * 60 * 1000
    return d


def _format_duration(ms) -> str:
    seconds = math.floor(ms / 1000)
    minutes = math.floor(seconds / 60)
    hours = math.floor(minutes / 60)
    s, m = seconds % 60, minutes % 60
    if hours > 0:
        return f"{hours}h:{m}m:{s}s"
    if s > 0:
        return f"{m}m:{s}s"
    return f"{m}m"


def _render_pattern(pattern: str, resolve) -> str:
    stack = [{"text": "", "zero": True, "saw": False}]

    def close():
        g = stack.pop()
        parent = stack[-1]
        if not g["saw"] or not g["zero"]:
            parent["text"] += g["text"]
            parent["saw"] = parent["saw"] or g["saw"]
            if not g["zero"]:
                parent["zero"] = False

    i = 0
    while i < len(pattern):
        ch = pattern[i]
        top = stack[-1]
        if ch == "%":
            nxt = pattern[i + 1] if i + 1 < len(pattern) else None
            if nxt is None:
                top["text"] += "%"
                break
            if nxt in "%[]":
                top["text"] += nxt
                i += 2
                continue
            token = pattern[i + 1:i + 3] if nxt == "-" else nxt
            r = resolve(token)
            if r is None:
                top["text"] += "%" + token
            else:
                top["text"] += r[0]
                top["saw"] = True
                if not r[1]:
                    top["zero"] = False
            i += len(token) + 1
            continue
        if ch == "[":
            stack.append({"text": "", "zero": True, "saw": False})
        elif ch == "]" and len(stack) > 1:
            close()
        else:
            top["text"] += ch
        i += 1
    while len(stack) > 1:
        close()
    return stack[0]["text"]


def _format_duration_pattern(ms, pattern: str) -> str:
    units = set()

    def probe(token):
        unit = token[1:] if token.startswith("-") else token
        if unit not in ("H", "M", "S"):
            return None
        units.add(unit)
        return ("", True)
    _render_pattern(pattern, probe)
    total = max(0, math.floor(ms / 1000))
    total_min = math.floor(total / 60)
    values = {"H": math.floor(total / 3600),
              "M": total_min % 60 if "H" in units else total_min,
              "S": total % 60 if ("H" in units or "M" in units) else total}

    def resolve(token):
        padded = not token.startswith("-")
        v = values.get(token if padded else token[1:])
        if v is None:
            return None
        return (str(v).rjust(2, "0") if padded else str(v), v == 0)
    return _render_pattern(pattern, resolve)


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]
_DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def _ordinal(day: int) -> str:
    if 11 <= day % 100 <= 13:
        return f"{day}th"
    return f"{day}" + {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _format_date_pattern(value: str, pattern: str) -> str:
    import datetime as _dt
    m = regex.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", _js_trim(value))
    if not m:
        return value
    y, mo, d = int(m[1]), int(m[2]), int(m[3])
    try:
        date = _dt.date(y, mo, d)
    except ValueError:
        return value
    dow = _DAYS[(date.weekday() + 1) % 7]
    tokens = {"Y": str(y), "y": str(y % 100).rjust(2, "0"), "m": str(mo).rjust(2, "0"),
              "-m": str(mo), "d": str(d).rjust(2, "0"), "-d": str(d), "o": _ordinal(d),
              "B": _MONTHS[mo - 1], "b": _MONTHS[mo - 1][:3], "A": dow, "a": dow[:3]}
    return _render_pattern(pattern, lambda t: (tokens[t], False) if t in tokens else None)


def format_hours(hours) -> str:
    if hours < 24:
        return f"{js_num_str(hours)}h"
    return f"{math.floor(hours / 24)}d"


_SMALL_CAPS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"))


def make_small(s: str) -> str:
    return "".join(_SMALL_CAPS.get(c.upper(), c) for c in s)


# ---------------------------------------------------------------- languages

_QUALIFIER = regex.compile(r"^(.*\S)\s*\(([^()]+)\)$")
_REGIONS = {"latin america": "419", "latam": "419", "la": "419"}


def _language_name(v):
    """AIOStreams' normaliseLanguage: a name or code, and failing that the name
    with its "(region)" qualifier read as a region code or dropped."""
    from .filtering.attrs import language_name
    raw = v.strip()
    if len(raw) > 64:
        return None
    while raw:
        found = language_name(raw)
        if found:
            return found
        m = _QUALIFIER.match(raw)
        if not m:
            return None
        base, qualifier = m[1].strip(), m[2].strip()
        base_name = language_name(base)
        code = (language_to_code(base_name) or "").split("-")[0].lower() if base_name else ""
        region = _REGIONS.get(qualifier.lower()) or (
            qualifier if regex.match(r"^[a-zA-Z]{2}$", qualifier) else None)
        if code and region:
            found = language_name(f"{code}-{region.lower()}")
            if found:
                return found
        raw = base
    return None


def language_to_code(name: str):
    from .filtering.attrs import language_code
    return language_code(name)


def language_to_emoji(name: str):
    return DATA["languageEmojis"].get(name.lower())


def _to_language_code(v: str) -> str:
    name = _language_name(v) or v
    return language_to_code(name) or name.upper()


def _to_language_emoji(v: str) -> str:
    name = _language_name(v) or v
    return language_to_emoji(name) or ""


def _map_languages(value, convert):
    return list(dict.fromkeys(x for x in (convert(js_str(i)) for i in value) if x))


# ---------------------------------------------------------------- modifiers

_DIGITS = "0123456789+-=()"
_SUB = "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎"
_SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾"


def _map_chars(value: str, frm: str, to: str) -> str:
    table = dict(zip(frm, to))
    return "".join(table.get(c, c) for c in value)


def _title(v: str) -> str:
    return " ".join((w.lower()[:1].upper() + w.lower()[1:]) for w in v.split(" "))


def _js_reverse(v: str) -> str:
    return v[::-1]


STRING_MODIFIERS = {
    "upper": lambda v: v.upper(),
    "lower": lambda v: v.lower(),
    "trim": _js_trim,
    "title": _title,
    "length": lambda v: str(_utf16_len(v)),
    "reverse": _js_reverse,
    "base64": lambda v: _b64.b64encode(v.encode("utf-8", "surrogatepass")).decode(),
    "string": lambda v: v,
    "smallcaps": make_small,
    "subscript": lambda v: _map_chars(v, _DIGITS, _SUB),
    "superscript": lambda v: _map_chars(v, _DIGITS, _SUP),
    "languagecode": _to_language_code,
    "languageemoji": _to_language_emoji,
}


def is_object_list(v) -> bool:
    return isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict)


_OBJECT_LIST_MODIFIERS = {"length", "reverse"}


def _get_or_default(v, i):
    return js_str(v[i]) if v else ""


def _natural_key(s: str):
    parts = regex.split(r"(\d+)", s.casefold())
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p != ""]


def _sort_by(ascending):
    import functools

    def cmp(a, b):
        if _is_num(a) and _is_num(b):
            r = (a > b) - (a < b)
        else:
            ka, kb = _natural_key(js_str(a)), _natural_key(js_str(b))
            r = (ka > kb) - (ka < kb)
            if r == 0:
                sa, sb = js_str(a), js_str(b)
                r = (sa.swapcase() > sb.swapcase()) - (sa.swapcase() < sb.swapcase())
        return r if ascending else -r
    return lambda v: sorted(v, key=functools.cmp_to_key(cmp))


def _unique(v):
    seen, out = set(), []
    for item in v:
        k = js_str(item).lower()
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _lsort(v):
    defined = [x for x in v if x is not UNDEFINED]
    return sorted(defined, key=lambda x: js_str(x).encode("utf-16-be", "surrogatepass")) \
        + [x for x in v if x is UNDEFINED]


ARRAY_MODIFIERS = {
    "join": lambda v: ", ".join("" if x is None else js_str(x) for x in v),
    "length": lambda v: str(len(v)),
    "first": lambda v: _get_or_default(v, 0),
    "last": lambda v: _get_or_default(v, len(v) - 1),
    "random": lambda v: _get_or_default(v, random.randrange(len(v)) if v else 0),
    "sort": _sort_by(True),
    "rsort": _sort_by(False),
    "lsort": _lsort,
    "reverse": lambda v: list(reversed(v)),
    "unique": _unique,
    "languagecode": lambda v: _map_languages(v, _to_language_code),
    "languageemoji": lambda v: _map_languages(v, _to_language_emoji),
    "string": lambda v: js_str(v),
}


def _comma(v) -> str:
    if not math.isfinite(v):
        return "∞" if v > 0 else "-∞" if v < 0 else "NaN"
    d = _to_fixed(v, 3)
    whole, _, frac = f"{abs(d):f}".partition(".")
    frac = frac.rstrip("0")
    sign = "-" if d < 0 else ""
    return f"{sign}{int(whole):,}" + (f".{frac}" if frac else "")


def _radix(v, base) -> str:
    if isinstance(v, float) and not v.is_integer():
        return js_num_str(v) if base == 10 else _float_radix(v, base)
    n = int(v)
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if n == 0:
        return "0"
    s, m = "", abs(n)
    while m:
        s = digits[m % base] + s
        m //= base
    return ("-" if n < 0 else "") + s


def _float_radix(v, base) -> str:
    whole = _radix(math.trunc(v), base)
    frac = abs(v) - abs(math.trunc(v))
    out = ""
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    for _ in range(52):
        if frac == 0:
            break
        frac *= base
        d = int(frac)
        out += digits[d]
        frac -= d
    return f"{whole}.{out}" if out else whole


def _stars(pad):
    def f(v):
        if not math.isfinite(v):
            return ""
        full = max(0, min(MAX_RENDER_LENGTH + 1, math.floor(v / 20)))
        half = 1 if math.fmod(v, 20) >= 10 else 0
        empty = max(0, 5 - full - half) if pad else 0
        return "★" * full + "⯪" * half + "☆" * empty
    return f


NUMBER_MODIFIERS = {
    "comma": _comma,
    "hex": lambda v: _radix(v, 16),
    "octal": lambda v: _radix(v, 8),
    "binary": lambda v: _radix(v, 2),
    "bytes": lambda v: _format_bytes(v, 1000),
    "sbytes": lambda v: _format_smart_bytes(v, 1000),
    "sbytes10": lambda v: _format_smart_bytes(v, 1000),
    "sbytes2": lambda v: _format_smart_bytes(v, 1024),
    "rbytes": lambda v: _format_bytes(v, 1000, True),
    "bytes10": lambda v: _format_bytes(v, 1000),
    "rbytes10": lambda v: _format_bytes(v, 1000, True),
    "bytes2": lambda v: _format_bytes(v, 1024),
    "rbytes2": lambda v: _format_bytes(v, 1024, True),
    "bitrate": lambda v: _format_bitrate(v),
    "rbitrate": lambda v: _format_bitrate(v, True),
    "sbitrate": _format_smart_bitrate,
    "string": js_num_str,
    "time": lambda v: _format_duration(normalise_duration(v)),
    "star": _stars(False),
    "pstar": _stars(True),
}

BOOLEAN_MODIFIERS = {"string": lambda v: "true" if v else "false"}


def _exists(v) -> bool:
    if v is None or v is UNDEFINED:
        return False
    if isinstance(v, str):
        return _has_text(v)
    if isinstance(v, list):
        return len(v) > 0
    return True


EXACT = {"istrue": lambda v: v is True, "isfalse": lambda v: v is False, "exists": _exists}


def _starts(v, c):
    return v.startswith(c) if isinstance(v, str) else (bool(v) and js_strict_eq(v[0], c))


def _ends(v, c):
    return v.endswith(c) if isinstance(v, str) else (bool(v) and js_strict_eq(v[-1], c))


def _includes(v, c):
    return c in v if isinstance(v, str) else any(js_strict_eq(x, c) for x in v)


PREFIX = {
    "$": _starts,
    "^": _ends,
    "~": _includes,
    "=": js_strict_eq,
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
}
PREFIX_OPERATORS = sorted(PREFIX, key=len, reverse=True)

ALL_MODIFIER_NAMES = [*STRING_MODIFIERS, *BOOLEAN_MODIFIERS, *NUMBER_MODIFIERS,
                      *ARRAY_MODIFIERS, *EXACT]


def quoted_arguments(inner: str) -> list[str]:
    return [m[1] if m[1] is not None else (m[2] or "")
            for m in regex.finditer(r"\"([^\"]*)\"|'([^']*)'", inner)]


def reference_arguments(inner: str) -> list[str]:
    without = regex.sub(r"\"[^\"]*\"|'[^']*'", "", inner)
    found = {}
    for m in regex.finditer(r"\{\s*([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*\}", without):
        found[m[1]] = None
    return list(found)


def _resolve_list(literals, references, pv, lower=True):
    if not references:
        return list(literals)
    out = list(literals)
    for ref in references:
        for v in _resolve_values(ref, pv) or []:
            out.append(v.lower() if lower else v)
    return out


def _unquote(arg: str):
    q = arg[:1]
    if len(arg) >= 2 and q in ("'", '"') and arg.endswith(q):
        return arg[1:-1]
    return None


def _replace_all(value: str, search: str, rep: str) -> str:
    if not search:
        return value
    if len(rep) > len(search):
        k = MAX_RENDER_LENGTH // max(1, len(rep)) + 2
        return value.replace(search, rep, k)[:MAX_RENDER_LENGTH]
    return value.replace(search, rep)


def _replaceable(v) -> bool:
    return isinstance(v, str) or (isinstance(v, list) and not is_object_list(v))


def _replace_in(value, search, rep):
    if isinstance(value, str):
        return _replace_all(value, search, rep)
    t = search.lower()
    return [rep if js_str(x).lower() == t else x for x in value]


_NA = object()      # "this modifier does not apply to the value": undefined in AIOStreams


def _compile_conditional(lower: str):
    is_exact = lower in EXACT
    op = next((o for o in PREFIX_OPERATORS if lower.startswith(o)), None)
    if not is_exact and not op:
        return None
    raw = lower[len(op):] if op else ""
    array_ok = op in ("$", "^", "~")
    numeric_ok = op in ("<", "<=", ">", ">=", "=")

    def apply(value, pv):
        try:
            if not _exists(value):
                return False
            if is_exact:
                return EXACT[lower](value)
            if is_object_list(value):
                return _NA
            arr = [x.lower() for x in value] if isinstance(value, list) and \
                all(isinstance(x, str) for x in value) else None
            sv = js_str(value).lower()
            check = raw if _WS_ONE.search(sv) else _WS_RUN.sub("", raw)
            nv = js_number(regex.sub(r",\s", "", sv))
            nc = js_number(regex.sub(r",\s", "", check))
            numeric = numeric_ok and not math.isnan(nv) and not math.isnan(nc)
            a = nv if numeric else (arr if array_ok and arr is not None else sv)
            return bool(PREFIX[op](a, nc if numeric else check))
        except Exception:
            return False
    return apply


def _graphemes(s: str) -> list[str]:
    return regex.findall(r"\X", s)


def _compile_parameterised(source: str, lower: str):
    open_ = source.find("(")
    if open_ == -1 or not source.endswith(")"):
        return None
    name = lower[:open_]
    inner = source[open_ + 1:-1]

    if name == "replace":
        vf = regex.match(r"^\s*\{([^}]+)\}\s*,\s*(['\"])([\s\S]*)\2\s*$", inner)
        if vf:
            path, rep = vf[1], _substitute_tools(vf[3])

            def apply(value, pv):
                if not _replaceable(value):
                    return _NA
                r = _resolve_variable(path, pv)
                return _replace_in(value, r, rep) if r else value
            return apply
        oq = source[len("replace("):len("replace(") + 1]
        cq = source[-2:-1]
        body = source[len("replace(") + 1:-2]
        parts = regex.split(regex.escape(oq) + r"\s*,\s*" + regex.escape(cq), body)
        if len(parts) > 2 or not parts[0] or len(parts) < 2:
            return lambda value, pv: value if _replaceable(value) else _NA
        search, rep = parts[0], _substitute_tools(parts[1])
        key = search[1:-1] if search.startswith("{") and search.endswith("}") else None

        def apply(value, pv):
            if not _replaceable(value):
                return _NA
            if not key:
                return _replace_in(value, search, rep)
            r = _resolve_variable(key, pv)
            return _replace_in(value, r, rep) if r else value
        return apply

    if name in ("remove", "keep"):
        args = quoted_arguments(inner)
        refs = reference_arguments(inner)
        if not args and not refs:
            return lambda value, pv: _NA
        targets = [a for a in args if a]
        lowered = list(dict.fromkeys(t.lower() for t in targets))
        lowered_set = set(lowered)
        keeping = name == "keep"

        def apply(value, pv):
            if isinstance(value, str):
                if keeping:
                    return _NA
                out = value
                for t in _resolve_list(targets, refs, pv, False):
                    out = out.replace(t, "") if t else out
                return out
            if isinstance(value, list) and not is_object_list(value):
                s = set(_resolve_list(lowered, refs, pv)) if refs else lowered_set
                return [x for x in value if (js_str(x).lower() in s) == keeping]
            return _NA
        return apply

    if name == "join":
        raw = _unquote(inner)
        if raw is None:
            return None
        sep = _substitute_tools(raw)
        return lambda value, pv: sep.join("" if x is None else js_str(x) for x in value) \
            if isinstance(value, list) and not is_object_list(value) else _NA

    if name == "where":
        from .filtering.objectfilter import compile_filter
        try:
            flt = compile_filter(quoted_arguments(inner))
        except Exception:
            return lambda value, pv: _NA

        def apply(value, pv):
            if isinstance(value, list) and (not value or is_object_list(value)):
                return [x for x in value if flt(x, lambda p: _resolve_values(p, pv))]
            return _NA
        return apply

    if name == "pluck":
        key = _unquote(inner)
        if key is None:
            return None

        def apply(value, pv):
            if not isinstance(value, list):
                return _NA
            if value and not is_object_list(value):
                return _NA
            found = {}
            for item in value:
                f = item.get(key) if isinstance(item, dict) else None
                for e in (f if isinstance(f, list) else [f]):
                    if isinstance(e, str) and e:
                        found[_sanitise(e)] = None
            return list(found)
        return apply

    if name == "truncate":
        try:
            limit = int(regex.match(r"\s*([+-]?\d+)", inner)[1])
        except (TypeError, ValueError):
            return None
        if limit < 0:
            return None

        def apply(value, pv):
            if not isinstance(value, str):
                return _NA
            g = _graphemes(value)
            if len(g) <= limit:
                return value
            return _TRAILING_WS.sub("", "".join(g[:limit])) + "…"
        return apply

    if name == "slice":
        nums = []
        for part in inner.split(","):
            m = regex.match(r"\s*([+-]?\d+)", part)
            nums.append(int(m[1]) if m else None)
        if nums[0] is None:
            return None
        start, end = nums[0], (nums[1] if len(nums) > 1 and nums[1] is not None else None)
        return lambda value, pv: value[start:end] if isinstance(value, list) else _NA

    if name == "default":
        fb = _unquote(inner)
        if fb is None:
            return None
        return lambda value, pv: value if _exists(value) else fb

    if name == "trim":
        chars = _unquote(inner)
        if chars is None:
            return None
        strip = set(chars)

        def apply(value, pv):
            if not isinstance(value, str):
                return _NA
            s, e = 0, len(value)
            while s < e and value[s] in strip:
                s += 1
            while e > s and value[e - 1] in strip:
                e -= 1
            return value[s:e]
        return apply

    if name == "translate":
        qa = quoted_arguments(inner)
        if len(qa) < 2:
            return None
        frm, to = qa[0], qa[1]
        return lambda value, pv: _map_chars(value, frm, to) if isinstance(value, str) else _NA

    if name == "in":
        options = [o.lower() for o in quoted_arguments(inner)]
        refs = reference_arguments(inner)
        if not options and not refs:
            return None
        literal = set(options)

        def apply(value, pv):
            if value is None or value is UNDEFINED:
                return False
            if is_object_list(value):
                return _NA
            s = set(_resolve_list(options, refs, pv)) if refs else literal
            if isinstance(value, list):
                return any(isinstance(x, str) and x.lower() in s for x in value)
            return js_str(value).lower() in s
        return apply

    if name == "time":
        pat = _unquote(inner)
        if pat is None:
            return None
        return lambda value, pv: _format_duration_pattern(normalise_duration(value), pat) \
            if _is_num(value) else _NA

    if name == "date":
        pat = _unquote(inner)
        if pat is None:
            return None
        return lambda value, pv: _format_date_pattern(value, pat) if isinstance(value, str) else _NA

    return None


def _compile_plain(lower: str):
    def apply(value, pv):
        if isinstance(value, str):
            f = STRING_MODIFIERS.get(lower)
        elif isinstance(value, list):
            if is_object_list(value) and lower not in _OBJECT_LIST_MODIFIERS:
                return _NA
            f = ARRAY_MODIFIERS.get(lower)
        elif isinstance(value, bool):
            f = BOOLEAN_MODIFIERS.get(lower)
        elif _is_num(value):
            f = NUMBER_MODIFIERS.get(lower)
        else:
            return _NA
        return f(value) if f else _NA
    return apply


def compile_modifier(source: str):
    lower = source.lower()
    return _compile_conditional(lower) or _compile_parameterised(source, lower) \
        or _compile_plain(lower)


# ---------------------------------------------------------------- parser

def _xor(a, b):
    """(a || b) && !(a && b)"""
    either = a if js_truthy(a) else b
    both = b if js_truthy(a) else a
    return either if not js_truthy(either) else not js_truthy(both)


_COMPARATORS = {
    "and": lambda a, b: b if js_truthy(a) else a,
    "or": lambda a, b: a if js_truthy(a) else b,
    "xor": lambda a, b: _xor(a, b),
    "neq": lambda a, b: not js_strict_eq(a, b),
    "equal": js_strict_eq,
    "left": lambda a, b: a,
    "right": lambda a, b: b,
}
COMPARATOR_NAMES = list(_COMPARATORS)

_PLAIN = sorted({n.lower() for n in ALL_MODIFIER_NAMES}, key=len, reverse=True)

CALL_MODIFIERS = [
    ("replace", "replaceArgs"), ("remove", "loose"), ("keep", "loose"), ("join", "quoted"),
    ("truncate", "digits"), ("slice", "digitsOrPair"), ("time", "quoted"), ("date", "quoted"),
    ("default", "quoted"), ("in", "loose"), ("translate", "quotedPair"), ("trim", "quoted"),
    ("where", "quotedList"), ("pluck", "quoted"), ("each", "template"),
]

_LOOKS_LIKE_EXPRESSION = regex.compile(
    f"^[{_JS_WS}]*[A-Za-z_][A-Za-z0-9_]*[{_JS_WS}]*\\.[{_JS_WS}]*[A-Za-z_][A-Za-z0-9_]*")
_LOOSE_REFERENCE = regex.compile(
    r"^\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\.\s*[A-Za-z_][A-Za-z0-9_]*\s*\}$")
_IDENT = regex.compile(r"[A-Za-z0-9_]")


def _is_ws(c) -> bool:
    return c is not None and _WS_ONE.match(c) is not None


def _is_ident(c) -> bool:
    return c is not None and _IDENT.match(c) is not None


class _Scanner:
    __slots__ = ("s", "pos")

    def __init__(self, s: str, pos: int = 0):
        self.s, self.pos = s, pos

    @property
    def at_end(self):
        return self.pos >= len(self.s)

    def peek(self, off=0):
        i = self.pos + off
        return self.s[i] if 0 <= i < len(self.s) else None

    def starts(self, lit: str) -> bool:
        return self.s[self.pos:self.pos + len(lit)].lower() == lit.lower()

    def eat(self, lit: str) -> bool:
        if self.starts(lit):
            self.pos += len(lit)
            return True
        return False

    def slice(self, frm, to=None):
        return self.s[frm:self.pos if to is None else to]


def _skip_spaces(sc):
    while _is_ws(sc.peek()):
        sc.pos += 1


def _scan_prefix_argument(sc):
    while not sc.at_end:
        c = sc.peek()
        if c in ("}", "[", "]"):
            break
        if c == ":" and sc.peek(1) == ":":
            break
        sc.pos += 1


def _scan_quoted(sc) -> bool:
    q = sc.peek()
    if q not in ("'", '"'):
        return False
    sc.pos += 1
    while not sc.at_end:
        if sc.peek() == q:
            after = sc.peek(1)
            if after is None or after in (",", ")") or _is_ws(after):
                sc.pos += 1
                return True
        sc.pos += 1
    return False


def scan_template_argument(text: str, start: int):
    """(content, end) of an each('...') argument, or None."""
    q = text[start] if start < len(text) else None
    if q not in ('"', "'"):
        return None
    out, depth, pos = [], 0, start + 1
    while pos < len(text):
        c = text[pos]
        if c == "\\" and pos + 1 < len(text) and text[pos + 1] == q:
            out.append(q)
            pos += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif c == q and depth == 0:
            return "".join(out), pos + 1
        out.append(c)
        pos += 1
    return None


def each_template(source: str):
    if not regex.match(r"(?i)^each\(", source):
        return None
    start = len("each(")
    while start < len(source) and _is_ws(source[start]):
        start += 1
    r = scan_template_argument(source, start)
    return r[0] if r else None


def _scan_digits(sc) -> bool:
    start = sc.pos
    while sc.peek() is not None and sc.peek() in "0123456789":
        sc.pos += 1
    return sc.pos > start


def _scan_loose(sc) -> bool:
    last = -1
    while not sc.at_end:
        c = sc.peek()
        if c in ("'", '"'):
            close = sc.s.find(c, sc.pos + 1)
            if close != -1:
                sc.pos = close + 1
                continue
        if c == "{":
            close = sc.s.find("}", sc.pos)
            span = "" if close == -1 else sc.s[sc.pos:close + 1]
            if not _LOOSE_REFERENCE.match(span):
                break
            sc.pos = close + 1
            continue
        if c in ("}", "[", "]"):
            break
        if c == ":" and sc.peek(1) == ":":
            break
        if c == ")":
            last = sc.pos
        sc.pos += 1
    if last == -1:
        return False
    sc.pos = last
    return True


def _scan_call(sc, shape) -> bool:
    if not sc.eat("("):
        return False
    if shape == "quoted":
        if not _scan_quoted(sc):
            return False
    elif shape == "quotedPair":
        if not _scan_quoted(sc):
            return False
        _skip_spaces(sc)
        if not sc.eat(","):
            return False
        _skip_spaces(sc)
        if not _scan_quoted(sc):
            return False
    elif shape == "quotedList":
        while True:
            _skip_spaces(sc)
            if not _scan_quoted(sc):
                return False
            _skip_spaces(sc)
            if not sc.eat(","):
                break
    elif shape == "template":
        _skip_spaces(sc)
        r = scan_template_argument(sc.s, sc.pos)
        if not r:
            return False
        sc.pos = r[1]
        _skip_spaces(sc)
    elif shape == "replaceArgs":
        if sc.peek() == "{":
            while not sc.at_end and sc.peek() != "}":
                sc.pos += 1
            if not sc.eat("}"):
                return False
        elif not _scan_quoted(sc):
            return False
        _skip_spaces(sc)
        if not sc.eat(","):
            return False
        _skip_spaces(sc)
        if not _scan_quoted(sc):
            return False
    elif shape == "digits":
        if not _scan_digits(sc):
            return False
    elif shape == "digitsOrPair":
        _skip_spaces(sc)
        if not _scan_digits(sc):
            return False
        _skip_spaces(sc)
        if sc.eat(","):
            _skip_spaces(sc)
            if not _scan_digits(sc):
                return False
            _skip_spaces(sc)
    elif shape == "loose":
        return _scan_loose(sc) and sc.eat(")")
    return sc.eat(")")


def _parse_modifier(sc):
    start = sc.pos
    for name, shape in CALL_MODIFIERS:
        if not sc.starts(name + "("):
            continue
        sc.pos += len(name)
        if _scan_call(sc, shape):
            return sc.slice(start)
        sc.pos = start
        break
    for op in PREFIX_OPERATORS:
        if sc.starts(op):
            sc.pos += len(op)
            _scan_prefix_argument(sc)
            return sc.slice(start)
    for name in _PLAIN:
        if not sc.starts(name):
            continue
        if _is_ident(sc.peek(len(name))):
            continue
        sc.pos += len(name)
        return sc.slice(start)
    sc.pos = start
    return None


def _parse_head(sc):
    start = sc.pos
    while _is_ident(sc.peek()):
        sc.pos += 1
    section = sc.slice(start)
    if not section or sc.peek() != ".":
        sc.pos = start
        return None
    sc.pos += 1
    pstart = sc.pos
    while _is_ident(sc.peek()):
        sc.pos += 1
    prop = sc.slice(pstart)
    if not prop:
        sc.pos = start
        return None
    c = canonical_field(section, prop)
    if not c:
        sc.pos = start
        return None
    return {"section": c[0], "property": c[1]}


def _parse_operand(sc):
    if sc.peek() in ("'", '"'):
        q, start = sc.peek(), sc.pos
        sc.pos += 1
        frm = sc.pos
        while not sc.at_end and sc.peek() != q:
            sc.pos += 1
        if sc.at_end:
            sc.pos = start
            return None
        head = {"section": "", "property": "", "literal": sc.slice(frm)}
        sc.pos += 1
    else:
        head = _parse_head(sc)
    if not head:
        return None
    mods = []
    while sc.starts("::"):
        save = sc.pos
        sc.pos += 2
        if any(sc.starts(c + "::") for c in COMPARATOR_NAMES):
            sc.pos = save
            break
        m = _parse_modifier(sc)
        if m is None:
            sc.pos = save
            break
        mods.append(m)
    head["modifiers"] = mods
    return head


def _parse_check(sc):
    start = sc.pos

    def fail():
        sc.pos = start
        return None
    if not sc.eat("["):
        return fail()

    def branch():
        if not sc.eat('"'):
            return None
        out, depth = [], 0
        while not sc.at_end:
            c = sc.peek()
            if c == "\\" and sc.peek(1) == '"':
                out.append('"')
                sc.pos += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth = max(0, depth - 1)
            elif c == '"' and depth == 0:
                sc.pos += 1
                return "".join(out)
            out.append(c)
            sc.pos += 1
        return None
    t = branch()
    if t is None:
        return fail()
    if not sc.eat("||"):
        return fail()
    f = branch()
    if f is None:
        return fail()
    absent = None
    if sc.starts("||"):
        sc.pos += 2
        absent = branch()
        if absent is None:
            return fail()
    if not sc.eat("]"):
        return fail()
    return (t, f, absent)


def _parse_group_body(sc):
    start = sc.pos
    if not sc.eat("{?"):
        return None
    frm, depth = sc.pos, 1
    while not sc.at_end:
        if sc.starts("{?"):
            depth += 1
            sc.pos += 2
            continue
        if sc.starts("?}"):
            depth -= 1
            if depth == 0:
                body = sc.slice(frm)
                sc.pos += 2
                return body
            sc.pos += 2
            continue
        sc.pos += 1
    sc.pos = start
    return None


def _parse_tool(sc):
    start = sc.pos
    for tool in ("newLine", "removeLine"):
        if sc.eat("{tools." + tool + "}"):
            return ("tool", tool)
        sc.pos = start
    return None


def _parse_expression(sc):
    start = sc.pos

    def fail():
        sc.pos = start
        return None
    if not sc.eat("{"):
        return fail()
    _skip_spaces(sc)
    first = _parse_operand(sc)
    if not first:
        return fail()
    operands, comps = [first], []
    while sc.starts("::"):
        save = sc.pos
        sc.pos += 2
        comp = next((c for c in COMPARATOR_NAMES if sc.starts(c + "::")), None)
        if not comp:
            sc.pos = save
            break
        sc.pos += len(comp) + 2
        op = _parse_operand(sc)
        if not op:
            return fail()
        comps.append(comp)
        operands.append(op)
    check = _parse_check(sc) if sc.peek() == "[" else None
    _skip_spaces(sc)
    if not sc.eat("}"):
        return fail()
    return ("expr", operands, comps, check)


def parse_template(template: str) -> list:
    sc = _Scanner(template)
    nodes = []
    lit_start = 0

    def flush(end):
        if end > lit_start:
            nodes.append(("raw", template[lit_start:end]))

    while not sc.at_end:
        if sc.peek() != "{":
            sc.pos += 1
            continue
        brace = sc.pos
        if sc.starts("{?"):
            body = _parse_group_body(sc)
            if body is not None:
                flush(brace)
                nodes.append(("group", parse_template(body)))
                lit_start = sc.pos
                continue
        node = _parse_tool(sc) or _parse_expression(sc)
        if not node:
            closing = template.find("}", brace)
            inner = "" if closing == -1 else template[brace + 1:closing]
            if "{" not in inner and _LOOKS_LIKE_EXPRESSION.match(inner):
                flush(brace)
                nodes.append(("raw", f"{{invalid_expression({_js_trim(inner)})}}"))
                sc.pos = closing + 1
                lit_start = sc.pos
                continue
            sc.pos = brace + 1
            continue
        flush(brace)
        nodes.append(node)
        lit_start = sc.pos
    flush(len(template))
    return nodes


# ---------------------------------------------------------------- compiler

class _State(threading.local):
    budget = MAX_RENDER_LENGTH
    each = MAX_EACH_RENDERS


_state = _State()


def _emit(render, pv) -> str:
    if _state.budget <= 0:
        return ""
    text = render(pv)
    _state.budget -= len(text)
    return text


def _is_present(v) -> bool:
    return _exists(v)


def _has_default(op) -> bool:
    return any(m.lower().startswith("default(") for m in op["modifiers"])


def _prepare(op, depth, in_each):
    return (op, [(m, _compile_each(m, depth, in_each) or compile_modifier(m))
                 for m in op["modifiers"]])


def _compile_each(source, depth, in_each):
    tpl = each_template(source)
    if tpl is None:
        return None
    if in_each:
        return lambda value, pv: _NA
    render = _compile(tpl, depth + 1, True)

    def apply(value, pv):
        if not isinstance(value, list):
            return _NA
        if value and not is_object_list(value):
            return _NA
        out, length = [], 0
        for track in value:
            if _state.each <= 0 or length >= MAX_RENDER_LENGTH:
                break
            _state.each -= 1
            text = render({**pv, "track": track})
            length += len(text)
            if _has_text(text):
                out.append(text)
        return out
    return apply


def _resolve_operand(prep, pv):
    op, mods = prep
    if "literal" in op:
        value = op["literal"]
        for _src, apply in mods:
            nxt = apply(value, pv)
            if nxt is _NA:
                break
            value = nxt
            if isinstance(value, str) and len(value) > MAX_RENDER_LENGTH:
                value = value[:MAX_RENDER_LENGTH]
                break
        return {"result": value, "present": True}

    section = pv.get(op["section"])
    if not section:
        return {"error": f"{{unknown_variableType({op['section']})}}"}
    prop = section.get(op["property"], UNDEFINED) if isinstance(section, dict) else UNDEFINED
    if prop is UNDEFINED:
        return {"error": f"{{unknown_propertyName({op['section']}.{op['property']})}}"}

    result = prop
    if isinstance(prop, str):
        result = _sanitise(prop)
    elif isinstance(prop, list) and any(isinstance(x, str) and _has_sentinel(x) for x in prop):
        result = [_sanitise(x) if isinstance(x, str) else x for x in prop]

    present = _is_present(prop) or _has_default(op)
    for src, apply in mods:
        inp = result
        result = apply(inp, pv)
        if result is not _NA:
            if isinstance(result, str) and len(result) > MAX_RENDER_LENGTH:
                result = result[:MAX_RENDER_LENGTH]
                break
            continue
        if inp is None or inp is UNDEFINED:
            return {"result": "", "present": present}
        kind = "array" if isinstance(inp, list) else "boolean" if isinstance(inp, bool) \
            else "number" if _is_num(inp) else "string" if isinstance(inp, str) else "object"
        return {"error": f"{{unknown_{kind}_modifier({src})}}"}

    if is_object_list(result):
        return {"error": f"{{unrenderable_list({op['section']}.{op['property']})}}"}
    return {"result": result, "present": present}


def _operand_presence(prep, pv) -> bool:
    op = prep[0]
    if "literal" in op:
        return True
    if _has_default(op):
        return True
    section = pv.get(op["section"])
    return _is_present(section.get(op["property"])) if isinstance(section, dict) and section else False


def _resolve_expression(comps, preps, pv):
    if len(preps) == 1:
        return _resolve_operand(preps[0], pv)
    present = _operand_presence(preps[0], pv)
    for i in range(1, len(preps)):
        nxt = _operand_presence(preps[i], pv)
        present = (present or nxt) if comps[i - 1] == "or" else (present and nxt)
    same = all(c == comps[0] for c in comps)
    short = same and comps[0] in ("and", "or")
    result = _resolve_operand(preps[0], pv)
    for i in range(1, len(preps)):
        if "error" in result:
            return result
        comp = comps[i - 1]
        if short:
            if comp == "and" and result.get("result") is False:
                return {"result": False, "present": present}
            if comp == "or" and result.get("result") is True:
                return {"result": True, "present": present}
        nxt = _resolve_operand(preps[i], pv)
        if "error" in nxt:
            return nxt
        result = {"result": _COMPARATORS[comp](result.get("result"), nxt.get("result"))}
    return {"result": result.get("result"), "present": present}


def _stringify(v) -> str:
    return "" if v is None or v is UNDEFINED else js_str(v)


def _compile_node(node, depth, in_each):
    kind = node[0]
    if kind == "raw":
        text = node[1].replace("\\n", "\n")
        return lambda pv: text
    if kind == "tool":
        s = NEW_LINE if node[1] == "newLine" else REMOVE_LINE
        return lambda pv: s
    if kind == "group":
        return _compile_group(node, depth, in_each)
    _, operands, comps, check = node
    preps = [_prepare(o, depth, in_each) for o in operands]
    if not check:
        def render(pv):
            r = _resolve_expression(comps, preps, pv)
            return r["error"] if "error" in r else _stringify(r.get("result"))
        return render
    t = _compile(check[0], depth + 1, in_each)
    f = _compile(check[1], depth + 1, in_each)
    a = None if check[2] is None else _compile(check[2], depth + 1, in_each)

    def render(pv):
        r = _resolve_expression(comps, preps, pv)
        if "error" in r:
            return r["error"]
        v = r.get("result")
        if not _is_present(v):
            return a(pv) if a else ""
        if v is not True and v is not False:
            return f"{{cannot_coerce_boolean_for_check_from({js_str(v)})}}"
        return t(pv) if v else f(pv)
    return render


def _compile_group(node, depth, in_each):
    parts = []
    for child in node[1]:
        ops = None
        if child[0] == "expr" and not child[3]:
            ops = (child[2], [_prepare(o, depth, in_each) for o in child[1]])
        parts.append((_compile_node(child, depth, in_each), ops))

    def render(pv):
        out = ""
        for r, ops in parts:
            if ops:
                res = _resolve_expression(ops[0], ops[1], pv)
                if "error" not in res and res.get("present") is False:
                    return ""
            out += _emit(r, pv)
        return out
    return render


def _compile(template: str, depth: int = 0, in_each: bool = False):
    if depth > MAX_TEMPLATE_DEPTH:
        return lambda pv: template
    compiled = [_compile_node(n, depth, in_each) for n in parse_template(template)]
    if len(compiled) == 1:
        render = compiled[0]
    else:
        def render(pv):
            return "".join(_emit(p, pv) for p in compiled)
    if depth > 0:
        return render

    def outer(pv):
        _state.budget = MAX_RENDER_LENGTH
        _state.each = MAX_EACH_RENDERS
        return render(pv)
    return outer


_cache = _TTL(ttl=86400, maxsize=256)


def compile_template(template: str):
    fn = _cache.get(template)
    if fn is None:
        fn = _compile(template)
        _cache[template] = fn
    return fn


def render(template: str | None, pv: dict) -> str:
    """Render a template the way AIOStreams' BaseFormatter does: blank lines and
    lines holding {tools.removeLine} are dropped, {tools.newLine} becomes a
    line break."""
    if not template or len(template) > MAX_TEMPLATE_LENGTH:
        return ""
    if "debug" not in pv and "debug." in template.lower():
        pv = {**pv, "debug": _debug(pv)}
    text = compile_template(template)(pv)
    lines = [ln for ln in text.split("\n") if _js_trim(ln) != "" and REMOVE_LINE not in ln]
    return "\n".join(lines).replace(NEW_LINE, "\n")


def _jsonable(v):
    if v is UNDEFINED:
        return None
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return v


def _debug(pv: dict) -> dict:
    body = _jsonable({k: v for k, v in pv.items() if k != "debug"})
    return {"json": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
            "jsonf": json.dumps(body, ensure_ascii=False, indent=2)}


# ---------------------------------------------------------------- the values

def _sort_by_preference(items, prefs):
    if items is None:
        return None
    if not prefs:
        return list(items)
    idx = {}
    for i, p in enumerate(prefs):
        idx.setdefault(p, i)
    return sorted(items, key=lambda x: (0, idx[x]) if x in idx else (1, 0))


def _padded(n) -> str:
    return str(n).rjust(2, "0")


def _span(prefix, nums):
    if not nums:
        return None
    if len(nums) == 1:
        return f"{prefix}{_padded(nums[0])}"
    return f"{prefix}{_padded(nums[0])}-{_padded(nums[-1])}"


def _language_variants(values, user_values):
    s = _sort_by_preference(values, user_values)
    u = [v for v in s if v in user_values] if s is not None else None

    def code(v):
        return language_to_code(v) or v.upper()

    def emoji(v):
        return language_to_emoji(v)

    def us(e):
        return e.replace("🇬🇧", "🇺🇸🦅")
    return {
        "sorted": s, "user": u,
        "emojis": _chain(s, emoji), "uemojis": _chain(u, emoji),
        "codes": _chain(s, code), "ucodes": _chain(u, code),
        "small": _chain(s, language_to_code, make_small),
        "usmall": _chain(u, language_to_code, make_small),
        "us": _chain(s, emoji, us), "uus": _chain(u, emoji, us),
    }


def _chain(lst, *mods):
    """AIOStreams' applyModifiers: a step that gives undefined keeps the value
    it was given, except the first, whose undefined drops the value."""
    if lst is None:
        return None
    out = []
    for v in lst:
        acc = v
        for m in mods:
            if acc is None:
                break
            r = m(acc)
            acc = r if r is not None else acc
        out.append(acc)
    return list(dict.fromkeys(x for x in out if x))


def build_value(s=None, *, req=None, cfg=None, service: dict | None = None,
                addon_name: str = "InfiniTerra", max_regex: float | None = None,
                max_se: float | None = None, overrides: dict | None = None) -> dict:
    """What a template can read about one result, field for field as in
    AIOStreams' convertStreamToParseValue. `s` is a filtering Stream, `req` the
    filtering Request and `cfg` the FilterConfig."""
    f = s.file if s is not None else None

    def lists(key):
        if cfg is None:
            return []
        out = []
        for kind in ("preferred", "required", "included"):
            out += list(getattr(cfg, f"{kind}{key}", None) or [])
        return out

    orig = getattr(req, "original_language", None)
    ulang = list(dict.fromkeys(orig if x == "Original" and orig else x for x in lists("Languages")))
    usubs = list(dict.fromkeys(orig if x == "Original" and orig else x for x in lists("Subtitles")))
    lv = _language_variants(list(f.languages) if f else [], ulang)
    sv = _language_variants(list(f.subtitles) if f else [], usubs or ulang)

    def uniq(key):
        return list(dict.fromkeys(lists(key)))

    def tracks(ts):
        out = []
        for t in ts or []:
            if not any(k != "index" for k in t):
                continue
            row = {k: None for k in ("lang", "codec", "tag", "tags", "channels", "bitrate",
                                     "sampleRate", "title")}
            row.update({k: False for k in ("default", "forced", "commentary", "dub",
                                           "original", "hearingImpaired", "visualImpaired")})
            row.update({k: v for k, v in t.items() if k != "index" and v is not None})
            out.append(row)
        return out

    def norm(score, top):
        if score is None or top is None or top <= 0:
            return None
        return max(0, min(100, _js_round(score / top * 100)))

    seasons = list(f.seasons) if f else []
    episodes = list(f.episodes) if f else []
    sx, ex = _span("S", seasons), _span("E", episodes)
    age = getattr(s, "age", None) if s is not None else None
    stream = {
        "filename": (s.filename if s else None) or None,
        "folderName": (s.folder if s else None) or None,
        "size": (s.size if s else None) or None,
        "folderSize": (s.folder_size if s else None) or None,
        "library": bool(s.library) if s else False,
        "failovers": 0,
        "quality": (f.quality if f else None) or None,
        "resolution": (f.resolution if f else None) or None,
        "subbed": bool(f and (f.subbed or f.subtitles)),
        "dubbed": bool(f and f.dubbed),
        "mediaInfoQuality": f.media_quality if f else None,
        "mediaInfoSource": f.media_source if f else None,
        "languages": lv["sorted"], "uLanguages": lv["user"],
        "subtitles": sv["sorted"], "uSubtitles": sv["user"],
        "languageEmojis": lv["emojis"], "uLanguageEmojis": lv["uemojis"],
        "subtitleEmojis": sv["emojis"], "uSubtitleEmojis": sv["uemojis"],
        "languageCodes": lv["codes"], "uLanguageCodes": lv["ucodes"],
        "subtitleCodes": sv["codes"], "uSubtitleCodes": sv["ucodes"],
        "smallLanguageCodes": lv["small"], "uSmallLanguageCodes": lv["usmall"],
        "smallSubtitleCodes": sv["small"], "uSmallSubtitleCodes": sv["usmall"],
        "wedontknowwhatakilometeris": lv["us"], "uWedontknowwhatakilometeris": lv["uus"],
        "visualTags": _sort_by_preference(list(f.visual) if f else [], lists("VisualTags")),
        "dvProfile": f.dv_profile if f else None,
        "dvCompatibilityId": f.dv_compatibility if f else None,
        "dvLevel": None,
        "audioTags": _sort_by_preference(list(f.audio) if f else [], lists("AudioTags")),
        "audioTracks": tracks(f.audio_tracks if f else None),
        "subtitleTracks": tracks(f.subtitle_tracks if f else None),
        "releaseGroup": (f.group if f else None) or None,
        "regexMatched": ((s.regex_matched[1] if s and s.regex_matched else None)
                         or (s.ranked_regexes[0] if s and s.ranked_regexes else None)),
        "rankedRegexMatched": [x for x in (s.ranked_regexes if s else []) if isinstance(x, str)],
        "regexScore": s.regex_score if s else None,
        "nRegexScore": norm(s.regex_score if s else None, max_regex),
        "encode": (f.encode if f else None) or None,
        "audioChannels": _sort_by_preference(list(f.channels) if f else [],
                                             lists("AudioChannels")) or None,
        "indexer": (s.indexer if s else None) or None,
        "seeders": s.seeders if s else None,
        "private": bool(s.private) if s else False,
        "freeleech": None,
        "year": (f.year if f else None) or None,
        "type": (s.type if s else None) or None,
        "title": (f.title if f else None) or None,
        "country": (f.country if f else None) or None,
        "episodeTitle": (f.episode_title if f else None) or None,
        "date": (f.date if f else None) or None,
        "season": (seasons[0] if seasons else None) or None,
        "formattedSeasons": sx,
        "seasons": seasons or None,
        "folderSeasons": None,
        "formattedFolderSeasons": None,
        "episode": (episodes[0] if episodes else None) or None,
        "formattedEpisodes": ex,
        "episodes": episodes or None,
        "formattedFolderEpisodes": None,
        "folderEpisodes": None,
        "seasonEpisode": [x for x in (sx, ex) if x is not None],
        "seasonPack": bool(f and f.season_pack),
        "duration": (s.duration if s else None) or None,
        "bitrate": s.bitrate if s else None,
        "infoHash": (s.info_hash if s else None) or None,
        "age": format_hours(age) if age else None,
        "ageHours": age or None,
        "message": (s.message if s else None) or None,
        "proxied": False,
        "edition": (f.editions[0] if f and f.editions else None),
        "editions": (list(f.editions) if f else None) or None,
        "regraded": False,
        "remastered": None,
        "repack": bool(f and f.repack),
        "proper": bool(f and f.proper),
        "uncensored": False,
        "unrated": False,
        "upscaled": bool(f and f.upscaled),
        "hasChapters": False,
        "network": (f.network if f else None) or None,
        "site": None,
        "container": (f.container if f else None) or None,
        "extension": (f.extension if f else None) or None,
        "seadex": bool(s and s.seadex),
        "seadexBest": bool(s and s.seadex and s.seadex[0]),
        "nSeScore": norm(s.expr_score if s else None, max_se),
        "seScore": s.expr_score if s else None,
        "seMatched": (s.expr_matched[1] if s and s.expr_matched else None) or None,
        "rseMatched": [x for x in (s.ranked_exprs if s else []) if isinstance(x, str)],
        "preloading": False,
        "idMatched": bool(s.id_matched) if s else False,
    }
    ctx = req.expression_context() if req is not None else {}
    titles = [t for t, _ in getattr(req, "titles", [])] if req is not None else []
    ep_titles = [t for t, _ in getattr(req, "episode_titles", [])] if req is not None else []
    metadata = {
        "queryType": ctx.get("queryType") or None,
        "type": getattr(req, "type", None) or None,
        "isAnime": bool(ctx.get("isAnime")),
        "title": ctx.get("title") or None,
        "titles": titles or None,
        "year": ctx.get("year") or None,
        "yearEnd": ctx.get("yearEnd") or None,
        "runtime": ctx.get("runtime") or None,
        "episodeRuntime": None,
        "genres": ctx.get("genres") or None,
        "originalLanguage": ctx.get("originalLanguage") or None,
        "country": getattr(req, "country", None) or None,
        "season": ctx.get("season"),
        "episode": ctx.get("episode"),
        "absoluteEpisode": ctx.get("absoluteEpisode"),
        "relativeAbsoluteEpisode": getattr(req, "relative_episode", None),
        "episodeTitle": (ep_titles[0] if ep_titles else None) or None,
        "episodeTitles": ep_titles or None,
        "latestSeason": ctx.get("latestSeason"),
        "daysSinceRelease": ctx.get("daysSinceRelease"),
        "daysSinceFirstAired": ctx.get("daysSinceFirstAired"),
        "daysSinceLastAired": ctx.get("daysSinceLastAired"),
        "hasNextEpisode": bool(ctx.get("hasNextEpisode")),
        "daysUntilNextEpisode": ctx.get("daysUntilNextEpisode"),
        "anilistId": None,
        "malId": None,
        "hasSeaDex": bool(ctx.get("hasSeaDex")),
    }
    sid = (service or {}).get("id") or (s.service if s else None) or None
    known = DATA["services"].get(sid or "", {})
    cached = (service or {}).get("cached", s.cached if s else None)
    pv = {
        "user": {"languages": ulang, "subtitles": usubs or ulang,
                 "resolutions": uniq("Resolutions"), "qualities": uniq("Qualities"),
                 "visualTags": uniq("VisualTags"), "audioTags": uniq("AudioTags"),
                 "audioChannels": uniq("AudioChannels"), "encodes": uniq("Encodes"),
                 "streamTypes": uniq("StreamTypes"), "releaseGroups": uniq("ReleaseGroups"),
                 "keywords": uniq("Keywords")},
        "config": {"addonName": addon_name or "InfiniTerra"},
        "stream": stream,
        "metadata": metadata,
        "addon": {"name": (s.addon if s else None) or None,
                  "presetId": (s.addon_id if s else None) or None,
                  "manifestUrl": None},
        "service": {"id": sid,
                    "shortName": known.get("shortName") or (service or {}).get("shortName") if sid else None,
                    "name": known.get("name") or (service or {}).get("name") if sid else None,
                    "cached": cached if sid else None},
    }
    for section, values in (overrides or {}).items():
        pv[section] = {**pv.get(section, {}), **values}
    return pv
