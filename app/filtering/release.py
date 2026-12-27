"""Release-name parser: title, year, seasons, episodes, episode title, group,
editions, network and so on from a torrent, NZB or file name.

A port of @aiostreams/release-parser 1.0.1 (MIT License, Copyright (c) 2025
Viren070), so names are read the way AIOStreams reads them. The rules are in
app/data/release_handlers.json, in order; order matters, because each rule may
remove what it matched before the next one runs."""

import json
from functools import lru_cache
from pathlib import Path

import regex

_DATA = Path(__file__).parent.parent / "data" / "release_handlers.json"
_VALUE_SETS = {"audio", "channels", "editions", "hdr", "languages", "releaseTypes"}


def rx(src: str, flags: str = "") -> regex.Pattern:
    f = regex.V0 | regex.ASCII
    if "i" in flags:
        f |= regex.IGNORECASE
    return regex.compile(src, f)


class Meta:
    __slots__ = ("index", "text", "matched", "value", "remove", "processed")

    def __init__(self, value=None, index=0, text=""):
        self.index, self.text, self.matched = index, text, []
        self.value, self.remove, self.processed = value, False, False


def _add(m: Meta, v) -> None:
    if isinstance(m.value, dict):
        m.value.setdefault(v)


def _int(s) -> int | None:
    m = regex.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else None


# ------------------------------------------------------------- transforms

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_RE_MONTH = rx(r"(?:feb(?:ruary)?|jan(?:uary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
               r"|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)", "i")
_RE_ORDINAL = rx(r"(\d+)(?:st|nd|rd|th)")


def _date(text: str, fmt: str) -> str:
    from datetime import date, timedelta
    text = regex.sub(r"[.\-/\\]", " ", text)
    y = mo = d = 0
    if fmt == "20060102":
        if len(text) == 8 and text.isdigit():
            y, mo, d = int(text[:4]), int(text[4:6]), int(text[6:])
    else:
        for f, v in zip(fmt.split(), text.split()):
            if f == "2006":
                y = _int(v) or 0
            elif f == "06":
                y = 2000 + (_int(v) or 0)
                y -= 100 if y > 2069 else 0
            elif f == "01":
                mo = _int(v) or 0
            elif f in ("02", "_2"):
                d = _int(v) or 0
            elif f == "Jan":
                mo = _MONTHS.index(v.lower()[:3]) + 1 if v.lower()[:3] in _MONTHS else 0
    if not (y and mo and d):
        return ""
    try:
        return str(date(y + (mo - 1) // 12, (mo - 1) % 12 + 1, 1) + timedelta(d - 1))
    except (ValueError, OverflowError):
        return ""


def _numbers(v) -> list[int]:
    return [int(x) for x in regex.findall(r"\d+", v, regex.ASCII)]


def _t_year(m):
    if not isinstance(m.value, str):
        m.value = ""
        return
    parts = regex.findall(r"\d+", m.value, regex.ASCII)
    if not parts:
        m.value = ""
    elif len(parts) == 1:
        m.value = parts[0]
    else:
        start, end = int(parts[0]), int(parts[1])
        if end < 100:
            end += start - start % 100
        m.value = f"{start}-{end}" if end > start else ""


def _t_int_range(m):
    if not isinstance(m.value, str):
        m.value = None
        return
    nums = _numbers(m.value)
    if len(nums) == 2 and nums[0] < nums[1]:
        m.value = list(range(nums[0], min(nums[1], nums[0] + 5000) + 1))
    elif any(a + 1 != b for a, b in zip(nums, nums[1:])):
        m.value = None
    else:
        m.value = nums


def _t_int_array(m):
    n = _int(m.value) if isinstance(m.value, str) else None
    m.value = [] if n is None else [n]


def _t_till(m):
    nums = _numbers(m.value) if isinstance(m.value, str) else []
    m.value = list(range(1, nums[0] + 1)) if nums else None


def _t_year_range(m, result):
    _t_year(m)
    if "complete" not in result and isinstance(m.value, str) and "-" in m.value:
        c = result["complete"] = Meta(True, m.index, m.text)
        c.matched.append(m.text)


def _clean_date(m, fmt):
    v = _RE_ORDINAL.sub(r"\1", m.value)
    m.value = _date(_RE_MONTH.sub(lambda x: x.group(0)[:3], v), fmt)


_RE_CAP = rx(r"(\d{1,2})(\d{2})(?:[ _-](\d{1,2})(\d{2}))?\b\s*$")


def _t_cap(m, result):
    """Spanish "Cap.205" is season 2 episode 05, unless the season says no."""
    c = _RE_CAP.search(m.text)
    if not c:
        m.value = None
        return
    season, first = int(c[1]), int(c[2])
    last = int(c[4]) if c[4] else None
    sm = result.get("seasons")
    parsed = sm.value[0] if sm and isinstance(sm.value, list) and len(sm.value) == 1 else None
    if parsed is not None and parsed != season:
        first = int(c[1] + c[2])
        last = int(c[3] + c[4]) if c[3] else None
    m.value = list(range(first, last + 1)) if last and last > first else [first]


def _t_season_dash(m, result):
    sm = result.get("seasons")
    if sm and isinstance(sm.value, list) and len(sm.value) > 1:
        m.value = None
    else:
        _t_int_array(m)


def _set_value(v):
    def f(m, result):
        m.value = v
    return f


_SIMPLE = {
    "toLowercase": lambda m, r: setattr(m, "value", m.value.lower()),
    "toUppercase": lambda m, r: setattr(m, "value", m.value.upper()),
    "toTrimmed": lambda m, r: setattr(m, "value", m.value.strip()),
    "toYear": lambda m, r: _t_year(m),
    "toIntRange": lambda m, r: _t_int_range(m),
    "toIntArray": lambda m, r: _t_int_array(m),
    "toIntRangeTill": lambda m, r: _t_till(m),
    "toBoolean": _set_value(True),
}


def _transform(spec, i):
    fn, a = spec["fn"], spec.get("a") or []
    if fn in _SIMPLE:
        return _SIMPLE[fn]
    match fn:
        case "toValue":
            return _set_value(a[0])
        case "toDate":
            return lambda m, r: setattr(m, "value", _date(m.value, a[0]))
        case "toWithSuffix":
            return lambda m, r: setattr(
                m, "value", m.value + a[0] if isinstance(m.value, str) else "")
        case "toValueSet":
            return lambda m, r: _add(m, a[0])
        case "toValueSetWithTransform":
            up = "toUpperCase" in a[0]["js"]
            return lambda m, r: _add(m, m.text.upper() if up else m.text.lower())
        case "toValueSetMultiWithTransform":
            return lambda m, r: [_add(m, p.upper()) for p in
                                 regex.split(r"\W+", m.text, flags=regex.ASCII) if p]
    return {26: lambda m, r: _clean_date(m, "_2 Jan 2006"),
            27: lambda m, r: _clean_date(m, "_2 Jan 06"),
            29: _t_year_range, 30: _t_year_range,
            226: _t_season_dash, 230: _t_cap}[i]


# ------------------------------------------------------------- validators
# each takes (text, spans); spans[2*n], spans[2*n+1] bound group n

def _not_decimal(t, s):
    return not (t[s[0]:s[0] + 1] == "." and s[0] > 0 and t[s[0] - 1].isdigit())


def _v_season_range(t, s):
    if regex.search(r"\.\w{2,4}$", t, regex.ASCII):
        return False
    part = t[s[2]:s[3]]
    if regex.search(r"\s{2,}", part):
        return False
    return not (regex.match(r"\[[^\]]+\]", t) and regex.match(r"\d{1,2} - \d{2,4}$", part))


def _v_list_not_decimal(t, s):
    a, b = s[2], s[3]
    if a >= 2 and regex.search(r"\d\.", t[a - 2:a]):
        return False
    return not regex.match(r"\.\d", t[b:b + 2])


def _v_bare_year(t, s):
    v = t[s[0]:s[1]]
    if len(v) == 4:
        return s[0] != 0
    return len(regex.sub(r"[()\[\]]", "", v)) == 4


_INLINE_VALID = {
    32: lambda t, s: s[0] >= 2 and s[3] - s[2] == 4,
    33: _v_bare_year,
    79: lambda t, s: not t[s[0]:s[1]].lower().endswith("rip"),
    182: _v_season_range, 195: _not_decimal, 233: _not_decimal,
    241: lambda t, s: not _RE_XH.search(t[:s[0]]),
}
_RE_XH = rx(r"\b[xh]\b", "i")


def _validator(spec, i):
    if "js" in spec:
        return _v_list_not_decimal
    fn, a = spec["fn"], spec.get("a") or []
    match fn:
        case "inline":
            return _INLINE_VALID[i]
        case "validateAnd" | "validateOr":
            vs = [_validator(x, i) for x in a]
            join = all if fn == "validateAnd" else any
            return lambda t, s: join(v(t, s) for v in vs)
        case "validateNotAtStart":
            return lambda t, s: s[0] != 0
        case "validateNotAtEnd":
            return lambda t, s: s[1] != len(t)
        case "validateNotStartSpaced":
            return lambda t, s: s[0] != 0 or not t[s[0]:s[1]][-1:].isspace()
        case "validateMatch" | "validateNotMatch":
            p, want = rx(a[0]["re"], a[0]["f"]), fn == "validateMatch"
            return lambda t, s: bool(p.search(t[s[0]:s[1]])) is want
        case "validateMatchedGroupsAreSame":
            return lambda t, s: len({t[max(s[n * 2], 0):max(s[n * 2 + 1], 0)] for n in a}) == 1
        case "validateLookbehind":
            p = rx(a[0] + "$", a[1])
            return lambda t, s: bool(p.search(t[:s[0]])) is a[2]
        case "validateLookahead":
            p = rx("^" + a[0], a[1])
            return lambda t, s: bool(p.search(t[s[1]:])) is a[2]
    raise ValueError(fn)


# ------------------------------------------------------------- processors

_RE_VOLUME = rx(r"\bvol(?:ume)?[. -]*(\d{1,3})", "i")


def _p_volume(title, m, result):
    start = min(result["year"].index, len(title)) if "year" in result else 0
    v = _RE_VOLUME.search(title[start:])
    if v:
        m.index, m.text, m.value, m.remove = start + v.start(), v[0], [int(v[1])], True
    return m


_BT = rx(r"(?:movie\W*|film\W*|^)?(?:[ .]+-[ .]+|[(\[][ .]*)(\d{1,4})(?:a|b|v\d|\.\d)?(?:\W|$)(?:movie|film|\d+)?", "i")
_BT_BEFORE = rx(r"(?:movie\W*|film\W*)(?:[ .]+-[ .]+|[(\[][ .]*)(\d{1,4})", "i")
_BT_AFTER = rx(r"(?:movie|film)|(\d{1,4})(?:a|b|v\d|\.\d)(?:\W)(?:\d+)", "i")
_MT = rx(r"^(?:[(\[-][ .]?)?(\d{1,4})(?:a|b|v\d)?(?:\Wmovie|\Wfilm|-\d)?(?:\W|$)", "i")
_MT_AFTER = rx(r"(\d{1,4})(?:a|b|v\d)?(?:\Wmovie|\Wfilm|-\d)", "i")
_NEG_RES = rx(r"\[(?:480|720|1080)\]")
_NEG_FPS = rx(r"\d+(?:fps|帧率?)", "i")
_DOT_EP = rx(r"[ ._](\d{2,3})(?:[ ._]?v\d)?[ ._(\[]*$", "i")


def _p_episode(title, m, result):
    """A bare number where an episode number usually stands."""
    if m.value is not None:
        return m
    start = 0
    for f in ("year", "seasons"):
        if f in result and result[f].index > 0 and (start == 0 or result[f].index < start):
            start = result[f].index
    end = min([len(title)] + [result[f].index for f in
                              ("resolution", "quality", "codec", "audio")
                              if f in result and result[f].index > 0])
    begin = title[:end]
    start = min(start, len(title))
    found = ""
    b = _BT.search(begin)
    if b:
        s = b[0]
        word_next = b.end() >= len(begin) and end < len(title) \
            and regex.match(r"\w", title[end], regex.ASCII)
        if not (b.start() == 0 or _BT_BEFORE.search(s) or _BT_AFTER.search(s)
                or _NEG_RES.search(s) or _NEG_FPS.search(s) or word_next):
            found = b[1] or s
    if not found and 0 < end < len(title):
        d = _DOT_EP.search(begin)
        if d:
            at = d.start() + d[0].index(d[1])
            sm, ym = result.get("seasons"), result.get("year")
            in_season = sm and sm.text and sm.index <= at < sm.index + len(sm.text)
            if not in_season and not (ym and at <= ym.index <= end):
                found = d[1]
    if not found:
        middle = title[start:max(end, start)]
        x = _MT.search(middle)
        if x and x[1] and not _MT_AFTER.search(middle[x.start() + x[0].index(x[1]):]):
            found = x[1]
    if found:
        found = regex.sub(r"\D", "", found, flags=regex.ASCII)
        ym = result.get("year")
        if found and not (ym and str(ym.value) == found):
            m.index, m.text, m.value = title.find(found), found, [int(found)]
    return m


def _p_portuguese(title, m, result):
    m.index, m.text = 0, ""
    if isinstance(m.value, dict) and ("pt" in m.value or "es" in m.value):
        return m
    em = result.get("episodes")
    if (em and em.text and regex.search(r"capitulo|ao", em.text, regex.I)) \
            or regex.search("dublado", title, regex.I):
        if not isinstance(m.value, dict):
            m.value = {}
        m.value.setdefault("pt")
    return m


def _p_from_languages(*names):
    def f(title, m, result):
        lm = result.get("languages")
        if lm and isinstance(lm.value, dict) and any(n in lm.value for n in names):
            m.value = True
        return m
    return f


def _p_group(title, m, result):
    if m.value:
        return m
    g = _group(title, result)
    if g is None:
        m.value = None
    else:
        m.value, m.text, m.index = g[0], g[0], g[1]
    return m


def _processor(spec, i):
    if spec["fn"] == "removeFromValue":
        p = rx(spec["a"][0]["re"], spec["a"][0]["f"])

        def strip(title, m, result):
            if isinstance(m.value, str) and m.value:
                m.value = p.sub("", m.value, count=1)
            return m
        return strip
    return {157: _p_volume, 245: _p_episode, 380: _p_portuguese,
            384: _p_from_languages("multi subs"),
            390: _p_from_languages("multi audio", "dual audio"),
            436: _p_group}[i]


# ----------------------------------------------------------------- rules

class _Rule:
    __slots__ = ("field", "pattern", "validate", "transform", "process", "remove",
                 "keep", "skip_first", "skip_before", "skip_title", "retry",
                 "must_end", "match_group", "value_group")

    def __init__(self, h: dict, i: int):
        self.field = h["field"]
        self.pattern = rx(h["pattern"]["re"], h["pattern"]["f"]) if "pattern" in h else None
        self.validate = _validator(h["validateMatch"], i) if "validateMatch" in h else None
        self.transform = _transform(h["transform"], i) if "transform" in h else None
        self.process = _processor(h["process"], i) if "process" in h else None
        self.remove = h.get("remove", False)
        self.keep = h.get("keepMatching", False)
        self.skip_first = h.get("skipIfFirst", False)
        self.skip_before = h.get("skipIfBefore") or ()
        self.skip_title = h.get("skipFromTitle", False)
        r = h.get("retryPastTitle")
        self.retry = rx(r["re"], r["f"]) if r else None
        self.must_end = h.get("mustEndTitle", False)
        self.match_group = h.get("matchGroup") or 0
        self.value_group = h.get("valueGroup") or 0


@lru_cache(maxsize=1)
def _rules() -> list[_Rule]:
    return [_Rule(h, i) for i, h in enumerate(json.loads(_DATA.read_text()))]


def _spans(m, t: str) -> list[int]:
    """Group bounds, found the way the original finds them: the first place
    the group's text occurs from the start of the match."""
    out = [m.start(), m.end()]
    for g in m.groups():
        at = t.find(g, m.start()) if g is not None else -1
        out += [at, at + len(g)] if g is not None else [-1, -1]
    return out


_BEFORE_TITLE = rx(r"^\[([^\[\]]+)]")
_TRAILING_EP = rx(r"[ .]+-[ .]*\d{1,4}[ .]*$")


def parse_release(name: str) -> dict:
    """The fields found in a release name; absent ones are missing. Cached:
    treat the result as read-only."""
    return _parse(name[:400])


@lru_cache(maxsize=20000)
def _parse(title: str) -> dict:
    result: dict[str, Meta] = {}
    title = regex.sub(r"\s+", " ", title)
    title = regex.sub("_+", " ", title)
    end = len(title)
    ep_start, marker_seen = -1, False
    for r in _rules():
        skip_title = r.skip_title
        m = result.get(r.field)
        had = m is not None
        if r.pattern is not None:
            if had and not r.keep:
                continue
            hit = r.pattern.search(title)
            if hit is None:
                continue
            if r.retry and hit.start() < end and r.retry.search(hit[0]):
                hit = next((x for x in r.pattern.finditer(title) if x.start() >= end), None)
                if hit is None:
                    continue
            spans = None
            if r.validate:
                spans = _spans(hit, title)
                if not r.validate(title, spans):
                    continue
            start = hit.start()
            if r.skip_first:
                others = [x.index for f, x in result.items() if f != r.field and x.text]
                if others and not any(start >= x for x in others):
                    continue
            if any(f in result and start < result[f].index for f in r.skip_before):
                continue
            if r.must_end and hit.end() < end - 1:
                continue
            raw = part = hit[0]
            groups = hit.re.groups
            if groups:
                if not r.value_group:
                    part = hit[1] or ""
                elif r.value_group <= groups:
                    part = hit[r.value_group] or ""
            if title[0] == "[":
                b = _BEFORE_TITLE.match(title)
                if b and raw in b[0]:
                    skip_title = True
            if not had:
                m = result[r.field] = Meta({} if r.field in _VALUE_SETS else None)
            m.index, m.text = start, raw
            m.matched.append(raw)
            if r.field not in _VALUE_SETS:
                m.value = part
            if r.match_group:
                spans = spans or _spans(hit, title)
                m.index, m.text = spans[r.match_group * 2], hit[r.match_group] or ""
        if r.process:
            if had:
                m = r.process(title, m, result)
            else:
                m = r.process(title, Meta(), result)
                if m.value is not None:
                    result[r.field] = m
        if m is None:
            continue
        if m.value is not None and r.transform:
            r.transform(m, result)
        if m.value is None:
            result.pop(r.field, None)
            continue
        if r.field not in result or (m.processed and not r.keep
                                     and r.field not in _VALUE_SETS):
            continue
        first_marker = r.field == "episodes" and not marker_seen and m.text
        anchors = False
        if first_marker:
            b = _BEFORE_TITLE.match(title)
            mid_word = m.index > 0 and title[m.index - 1].isalpha() and m.text[0].isalnum()
            anchors = not mid_word and not (b and m.index < b.end())
        removed = r.remove or m.remove
        if removed:
            m.remove = True
            if 0 <= m.index < ep_start:
                ep_start = ep_start - len(m.text) if m.index + len(m.text) <= ep_start \
                    else m.index
            at = max(m.index, 0)
            title = title[:at] + title[at + len(m.text):]
        if first_marker:
            marker_seen = True
            if anchors:
                ep_start = m.index if removed else m.index + len(m.text)
        if not skip_title and m.index != 0 and m.index < end:
            end = m.index
        if m.remove and (skip_title or m.index == 0) and m.index < end:
            end -= len(m.text)
        m.remove, m.processed = False, True

    out = {f: list(m.value) if isinstance(m.value, dict) else m.value
           for f, m in result.items()}
    if "es-419" in out.get("languages", ()):
        out["languages"] = [x for x in out["languages"] if x != "es"]
    raw = title[:max(min(end, len(title)), 0)]
    if out.get("episodes"):
        raw = _TRAILING_EP.sub("", raw)
        em = result["episodes"]
        if regex.search(r"\D", em.text, regex.ASCII) and not em.text[-1].isalpha() \
                and 0 < ep_start < len(title):
            et = _episode_title(title, ep_start, out.get("group"))
            if et:
                out["episodeTitle"] = et
    out["title"] = _clean_title(raw)
    return out


# ----------------------------------------------------------------- titles

_FOREIGN = "\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff\u0400-\u04ff"
_CAST = rx(rf"(\([^)]*[{_FOREIGN}][^)]*\))$|(?:\/.*?)(\(.*\))$")
_ALT = rx(rf"[^/|(]*[{_FOREIGN}][^/|]*[/|]|[/|][^/|(]*[{_FOREIGN}][^/|]*")
_NOT_ONLY = rx(rf"(?:[a-zA-Z][^{_FOREIGN}]+)([{_FOREIGN}].*[{_FOREIGN}])"
               rf"|([{_FOREIGN}].*[{_FOREIGN}])(?:[^{_FOREIGN}]+[a-zA-Z])")
_EDGES = rx(rf"^[^\w{_FOREIGN}#\[【★]+|[ \-:/\\\[|{{(#$&^]+$")
_EDGES2 = rx(rf"^[^\w{_FOREIGN}#]+|[\[\]({{}} ]+$")
_MOVIE_FLAG = rx(r"[\[(]movie[)\]]", "i")


def _clean_title(t: str) -> str:
    t = t.strip()
    foreign = any(ord(c) >= 128 for c in t)
    t = _EDGES.sub("", _MOVIE_FLAG.sub("", t.replace("_", " ")))
    if foreign or "/" in t:
        c = _CAST.search(t)
        for g in (c.groups() if c else ()):
            if g:
                t = t.replace(g, "", 1)
    if t[:1] and t[0] in "[【★":
        t = regex.sub(r"^[\[【★].*[\]】★][ .]?(.+)", r"\1", t, count=1)
    if t[-1:] and t[-1] in "]】★":
        t = regex.sub(r"(.+)[ .]?[\[【★].*[\]】★]$", r"\1", t, count=1)
    if foreign:
        t = _ALT.sub("", t)
        n = _NOT_ONLY.search(t)
        if n:
            t = t.replace(n[1] or n[2], "", 1)
    t = _EDGES2.sub("", t)
    if " " not in t and "." in t:
        t = regex.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    for a, b in ("{}", "[]", "()"):
        if t.count(a) != t.count(b):
            t = t.replace(a, "").replace(b, "")
    t = regex.sub(r"[ \-:./\\]+$", "", t)
    return regex.sub(r"\s+", " ", t).strip()


EXTENSIONS = ("3g2|3gp|avi|flv|mkv|mk3d|mov|mp2|mp4|m4v|mpe|mpeg|mpg|mpv|webm|wmv|ogm"
              "|divx|ts|m2ts|iso|vob|sub|idx|ttxt|txt|smi|srt|ssa|ass|vtt|nfo|html")
_HARD_STOP = rx("^(?:complete[sd]?|completas?|incomplete|final|multi|dual|integrale?|nordic"
                "|true?french|subs?|subbed|subtitles?|legendas?|legendad[oa]|subtitulad[oa]"
                "|vostfr|vosta|dubbed|dublado|doblado)$", "i")
_LANG_WORD = rx("^(?:french|fran(?:c|ç)ais|german|deutsch|spanish|espa(?:n|ñ)ol|castellano"
                "|latino|italian|italiano|portuguese|portugu(?:e|ê)s|brazilian|dutch"
                "|nederlands|english|ingles|swedish|svenska?|norwegian|norska?|danish|danska?"
                "|finnish|finska?|suomi|greek|polish|polski|czech|russian|japanese|korean"
                "|chinese|hindi|tamil|telugu|arabic|hebrew|turkish|thai)$", "i")
_TAIL_TAG = rx(r"^(?:\d{3,4}[pi]|[48]k|u?hd|dl|synced)$", "i")
_LANG_CODE = rx("^(?:ENG|ITA|GER|DEU|FRE|FRA|SPA|ESP|POR|RUS|JPN|JAP|KOR|CHI|DUT|NLD|SWE|NOR"
                "|DAN|FIN|POL|CZE|GRE|TUR|ARA|HEB|HIN|TAM|TEL|THA|VIE|HUN|UKR|BUL|HRV|SRP"
                "|SLO|RON|EST|LAV|LIT)$")
_EXT_TOKEN = rx(f"^({EXTENSIONS})$", "i")
_EP_TOKEN = rx(r"[^ .\[\]() {}/\\|]+")


def _bare(token: str) -> str:
    return regex.sub(r"^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$", "", token)


def _is_stop(token: str) -> bool:
    w = _bare(token)
    return bool(_HARD_STOP.match(w) or _LANG_WORD.match(w))


def _has_word(s: str) -> bool:
    return any(c.isalnum() for c in s)


def _episode_title(w: str, start: int, group: str | None) -> str | None:
    def sep(i):
        return 0 <= i < len(w) and w[i] in " ."
    before, i = 0, start - 1
    while sep(i):
        before, i = before + 1, i - 1
    if not before and start > 1 and w[start - 1] == "-" and not sep(start - 2) \
            and start < len(w) and not sep(start):
        before = 1
    after, i = 0, start
    while sep(i):
        after, i = after + 1, i + 1
    if min(before, 1) + after != 1 or i >= len(w):
        return None
    tokens, stop = [], ""
    while i < len(w):
        t = _EP_TOKEN.match(w, i)
        if not t:
            stop = w[i]
            break
        if t[0] != "&" and not _has_word(t[0]):
            if tokens:
                break
        else:
            tokens.append(t[0])
        i = t.end()
        if sep(i):
            if sep(i + 1):
                break
            i += 1
    if stop and stop in ")]}":
        return None
    if tokens:
        tokens[0] = tokens[0].lstrip("-")
        if not tokens[0]:
            tokens.pop(0)
    while tokens:
        last = tokens[-1]
        if group and last.lower().endswith("-" + group.lower()):
            last = tokens[-1] = last[:len(last) - len(group) - 1]
        if not last or _EXT_TOKEN.match(last) \
                or regex.match(r"(?:v\d{1,2}|rs\d{1,2})$", last, regex.I) \
                or (group and last.lower() == group.lower()) or _is_stop(last) \
                or _TAIL_TAG.match(_bare(last)) or _LANG_CODE.match(_bare(last)):
            tokens.pop()
            continue
        break
    if tokens:
        tokens[-1] = tokens[-1].rstrip("-")
        if not tokens[-1]:
            tokens.pop()
    if not tokens or len(tokens) > 12:
        return None
    first = _bare(tokens[0])
    if _HARD_STOP.match(first) or regex.match(r"(?:\d{3,4}[pi]|[48]k)$", first, regex.I):
        return None
    if _LANG_WORD.match(first) and (len(tokens) <= 2 or _is_stop(tokens[1])
                                    or not regex.search(r"\p{Ll}", tokens[1])):
        return None
    if len(tokens) == 1 and (len(first) < 3 or not regex.search(r"\p{Ll}", first)):
        return None
    out = " ".join(tokens)
    if not regex.search(f"[a-zA-Z{_FOREIGN}]", out) \
            or regex.match(r"(?:of|из|iz) \d+$", out, regex.I) \
            or regex.match(r"ep(?:isode)?s?[ .]*\d{1,4}$", out, regex.I):
        return None
    return out


# ------------------------------------------------------------------ group

_TOKEN = r"[^\s.\-\[\]()/\\]+"
_EXT = rx(rf"(?:[. ][a-z]{{2,3}}(?:-[a-z]{{2}})?)?[. ](?:{EXTENSIONS})$", "i")
_TAIL_BRACKET = rx(r"\s?[\[(]([^\[\]()]*)[\])]$")
_BRACKET_GROUP = rx(rf"-[\s.]?({_TOKEN})[\])]$")
_LAST_TOKEN = rx(rf"{_TOKEN}$")
_TAIL_GROUP = rx(rf"(?:([\s.])-[\s.]|-)({_TOKEN})$")
_EPISODE_LIKE = rx(r"^(?:\d+|\d+[a-z]|\d+v\d+|\d+x\d+|s\d+\w*|ep?\d+\w*)$", "i")


def _has_token(text: str, token: str) -> bool:
    i = text.find(token)
    while i != -1:
        j = i + len(token)
        if (i == 0 or not text[i - 1].isalnum()) and (j == len(text) or not text[j].isalnum()):
            return True
        i = text.find(token, i + 1)
    return False


def _group(w: str, result: dict) -> tuple[str, int] | None:
    texts = [x.lower() for f, m in result.items() if f != "group"
             for x in {*m.matched, m.text}]

    def claimed(token):
        low = token.lower()
        return any(_has_token(x, low) for x in texts)

    def accept(token):
        return not _EPISODE_LIKE.match(token) and not claimed(token)

    def follows_tag(s, hyphen):
        before = s[:hyphen]
        if before[-1:] and before[-1] in " .\t":
            return True
        p = _LAST_TOKEN.search(before)
        return bool(p and claimed(p[0]))

    lead = _BEFORE_TITLE.match(w)
    leading = lead[1] if lead and not regex.search(
        r"^[\s.\-_]|[\s.\-_]$|[\s.\-_]{2}", lead[1]) else None
    tagged = any(f not in ("group", "container", "extension") for f in result)
    after_tags = leading is None and any(
        f in result for f in ("resolution", "quality", "codec", "audio"))
    s, trimmed = _EXT.sub("", w), False
    while True:
        cut = s.rstrip(" \t.-")
        if cut != s:
            s, trimmed = cut, True
        b = _TAIL_BRACKET.search(s)
        if not b:
            break
        g = _BRACKET_GROUP.search(s) if after_tags and regex.search(r"[\s.]", b[1]) else None
        if g and follows_tag(s, g.start()) and accept(g[1]):
            return g[1], g.end() - 1 - len(g[1])
        s = s[:b.start()]
    t = _TAIL_GROUP.search(s) if tagged else None
    if t and ((not trimmed or follows_tag(s, t.start())) if t[1] is None
              else after_tags and not trimmed) and accept(t[2]):
        return t[2], t.end() - len(t[2])
    return (leading, 0) if leading is not None else None
