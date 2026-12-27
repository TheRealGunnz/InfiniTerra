"""Stream expressions: AIOStreams' small language for picking results, such as
`negate(resolution(streams, '2160p'), streams)`. Same grammar, functions and
constants; nothing in it can reach outside the list of results."""

import math
import random as _random
import time
from functools import lru_cache

import regex

from .constants import PASSTHROUGH_STAGES, SERVICES
from .objectfilter import compile_filter
from .patterns import Matcher, compile_pattern, keyword_pattern
from .stream import Stream

MAX_LENGTH = 20000
MAX_DEPTH = 60


class SelError(ValueError):
    pass


# ---------------------------------------------------------------- parsing

_SPACE = regex.compile(r"(?:[ \t\n\r]+|/\*.*?(?:\*/|$))+", regex.S)
_NUMBER = regex.compile(r"0x[0-9a-fA-F]+|0b[01]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NAME = regex.compile(r"[\p{L}_$][\p{L}\p{N}_$]*")
_OPS = (">=", "<=", "==", "!=", ">", "<", "+", "-", "*", "/", "?", ":", ".",
        "(", ")", "[", "]", ",", ";")
_WORD_OPS = {"and", "or", "not", "in"}
_UNARY = {"sqrt", "ceil", "floor", "round", "trunc"}
_ESCAPES = {"'": "'", '"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n",
            "r": "\r", "t": "\t"}


def _string(s: str, at: int) -> tuple[str, int]:
    quote, out, i = s[at], [], at + 1
    while i < len(s):
        c = s[i]
        if c == quote:
            return "".join(out), i + 1
        if c == "\\" and i + 1 < len(s):
            e = s[i + 1]
            if e == "u" and regex.match(r"[0-9a-fA-F]{4}", s[i + 2:i + 6]):
                out.append(chr(int(s[i + 2:i + 6], 16)))
                i += 6
                continue
            if e not in _ESCAPES:
                raise SelError(f'Illegal escape sequence: "\\{e}"')
            out.append(_ESCAPES[e])
            i += 2
            continue
        out.append(c)
        i += 1
    raise SelError("a quoted text is not closed")


def _tokens(s: str) -> list[tuple[str, object]]:
    out, i = [], 0
    while i < len(s):
        m = _SPACE.match(s, i)
        if m:
            i = m.end()
            continue
        c = s[i]
        if c in "'\"":
            v, i = _string(s, i)
            out.append(("str", v))
            continue
        m = _NUMBER.match(s, i)
        if m:
            t = m[0]
            out.append(("num", int(t, 0) if t[:2] in ("0x", "0b") else float(t)))
            i = m.end()
            continue
        m = _NAME.match(s, i)
        if m:
            out.append(("op" if m[0] in _WORD_OPS else "name", m[0]))
            i = m.end()
            continue
        op = next((o for o in _OPS if s.startswith(o, i)), None)
        if op is None:
            raise SelError(f'Unknown character "{c}"')
        out.append(("op", op))
        i += len(op)
    out.append(("end", None))
    return out


class _Parser:
    def __init__(self, text: str):
        self.t, self.i, self.depth = _tokens(text), 0, 0

    def op(self, *ops):
        kind, v = self.t[self.i]
        if kind == "op" and v in ops:
            self.i += 1
            return v
        return None

    def need(self, op):
        if not self.op(op):
            kind, v = self.t[self.i]
            raise SelError(f"Expected {op}" + ("" if kind == "end" else f", found {v!r}"))

    def program(self):
        node = self.expression()
        if self.t[self.i][0] != "end":
            raise SelError(f"unexpected {self.t[self.i][1]!r}")
        return node

    def expression(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise SelError("nested too deeply")
        node = self.conditional()
        while self.op(";"):
            kind, v = self.t[self.i]
            if kind != "end" and not (kind == "op" and v in (")", ";")):
                node = ("last", node, self.conditional())
        self.depth -= 1
        return node

    def conditional(self):
        node = self.either()
        while self.op("?"):
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise SelError("nested too deeply")
            yes = self.conditional()
            self.need(":")
            node = ("if", node, yes, self.conditional())
            self.depth -= 1
        return node

    def _left(self, ops, down, kind):
        node = down()
        while True:
            op = self.op(*ops)
            if not op:
                return node
            node = (kind or op, node, down()) if kind is None else (kind, op, node, down())

    def either(self):
        return self._left(("or",), self.both, None)

    def both(self):
        return self._left(("and",), self.compare, None)

    def compare(self):
        return self._left(("==", "!=", "<", "<=", ">=", ">", "in"), self.add, "bin")

    def add(self):
        return self._left(("+", "-"), self.term, "bin")

    def term(self):
        return self._left(("*", "/"), self.factor, "bin")

    def factor(self):
        """`not`, `-` and the rounding words bind tighter than anything else."""
        op = self.op("-", "+", "not")
        kind, v = self.t[self.i]
        if not op and kind == "name" and v in _UNARY:
            nk, nv = self.t[self.i + 1]
            if nk == "end" or (nk == "op" and nv in (")", ",", ";")):
                return self.postfix()
            self.i += 1
            op = v
        if op:
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise SelError("nested too deeply")
            node = ("un", op, self.factor())
            self.depth -= 1
            return node
        return self.postfix()

    def postfix(self):
        node = self.atom()
        while True:
            if self.op("("):
                args = []
                while not self.op(")"):
                    args.append(self.expression())
                    while self.op(","):
                        args.append(self.expression())
                node = ("call", node, args)
            elif self.op("."):
                kind, v = self.t[self.i]
                if kind != "name":
                    raise SelError("Expected a name after .")
                self.i += 1
                node = ("get", node, v)
            elif self.op("["):
                node = ("at", node, self.expression())
                self.need("]")
            else:
                return node

    def atom(self):
        kind, v = self.t[self.i]
        self.i += 1
        if kind in ("num", "str"):
            return ("val", v)
        if kind == "name":
            return ("name", v)
        if kind == "op" and v == "(":
            node = self.expression()
            self.need(")")
            return node
        if kind == "op" and v == "[":
            items = []
            while not self.op("]"):
                items.append(self.expression())
                while self.op(","):
                    items.append(self.expression())
            return ("list", items)
        raise SelError("the expression ends too early" if kind == "end" else f"unexpected {v!r}")


@lru_cache(maxsize=4000)
def parse(text: str):
    if len(text) > MAX_LENGTH:
        raise SelError(f"longer than {MAX_LENGTH} characters")
    return _Parser(text).program()


# ----------------------------------------------------- JavaScript's values

def _truthy(v) -> bool:
    if isinstance(v, (list, Stream)) or callable(v):
        return True
    return bool(v) and v == v


def _number(v) -> float:
    if isinstance(v, (bool, int, float)):
        return float(v)
    if isinstance(v, list):
        v = ",".join(map(_show, v))
    if isinstance(v, str):
        try:
            return float(v) if v.strip() else 0.0
        except ValueError:
            pass
    return math.nan


def _show(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e21:
        return str(int(v))
    return str(v)


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return a is b


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _round(x: float) -> float:
    return math.floor(x + 0.5) if math.isfinite(x) else x


def _binary(op, a, b):
    if op == "==":
        return _same(a, b)
    if op == "!=":
        return not _same(a, b)
    if op == "in":
        if not isinstance(b, (list, str)):
            raise SelError("'in' needs a list on its right")
        return any(_same(x, a) for x in b)
    if op in ("<", "<=", ">", ">="):
        if not (isinstance(a, str) and isinstance(b, str)):
            a, b = _number(a), _number(b)
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    a, b = _number(a), _number(b)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if b == 0:
        return math.nan if a == 0 or a != a else math.copysign(math.inf, a) * math.copysign(1, b)
    return a / b


def _unary(op, v):
    if op == "not":
        return not _truthy(v)
    n = _number(v)
    if op == "-":
        return -n
    if op == "+":
        return n
    if not math.isfinite(n):
        return n
    if op == "sqrt":
        return math.sqrt(n) if n >= 0 else math.nan
    return float({"ceil": math.ceil, "floor": math.floor, "trunc": math.trunc,
                  "round": _round}[op](n))


# fields that can be read off a single result, streams[0].size
_FIELDS = {
    "id": lambda s: s.id, "type": lambda s: s.type, "filename": lambda s: s.filename,
    "folderName": lambda s: s.folder, "size": lambda s: s.size, "age": lambda s: s.age,
    "folderSize": lambda s: s.folder_size, "bitrate": lambda s: s.bitrate,
    "duration": lambda s: s.duration, "indexer": lambda s: s.indexer,
    "library": lambda s: s.library, "idMatched": lambda s: s.id_matched,
    "message": lambda s: s.message, "regexScore": lambda s: s.regex_score,
    "streamExpressionScore": lambda s: s.expr_score, "seeders": lambda s: s.seeders,
    "parsedFile": lambda s: s.file, "torrent": lambda s: {
        "infoHash": s.info_hash, "seeders": s.seeders, "fileIdx": s.file_idx,
        "private": s.private},
    "service": lambda s: {"id": s.service, "cached": s.cached} if s.service else None,
    "addon": lambda s: {"name": s.addon},
}
_FILE_FIELDS = {"title": "title", "year": "year", "resolution": "resolution",
                "quality": "quality", "encode": "encode", "releaseGroup": "group",
                "visualTags": "visual", "audioTags": "audio", "audioChannels": "channels",
                "languages": "languages", "subtitles": "subtitles", "seasons": "seasons",
                "episodes": "episodes", "seasonPack": "season_pack", "network": "network",
                "editions": "editions", "container": "container", "extension": "extension"}


def _get(o, key):
    if key == "length" and isinstance(o, (list, str)):
        return float(len(o))
    if isinstance(o, Stream):
        return _FIELDS[key](o) if key in _FIELDS else None
    if isinstance(o, dict):
        return o.get(key)
    if o is None:
        raise SelError(f"cannot read '{key}' of nothing")
    attr = _FILE_FIELDS.get(key)
    return getattr(o, attr, None) if attr and not isinstance(o, (str, list, float)) else None


# -------------------------------------------------------------- functions

_NOT_STREAMS = "Your streams input must be an array of streams"


def _streams(v, what=_NOT_STREAMS) -> list[Stream]:
    if not isinstance(v, list) or any(not isinstance(s, Stream) for s in v):
        raise SelError(what)
    return v


def _strings(vals, what, optional=False):
    if (not vals and not optional) or any(not isinstance(v, str) for v in vals):
        raise SelError(f"You must provide one or more {what}")
    return list(vals)


def _numbers(args, name):
    arr = args[0] if args and isinstance(args[0], list) else list(args)
    if any(not _is_num(n) or n != n for n in arr):
        raise SelError(f"{name} requires all values to be valid numbers")
    return [float(x) for x in arr]


def _percentile(nums, p):
    if not nums:
        return 0.0
    s = sorted(nums)
    pos = (len(s) - 1) * p / 100
    base = math.floor(pos)
    if base >= len(s) - 1:
        return s[-1]
    return s[base] + (pos - base) * (s[base + 1] - s[base])


def _mean(n):
    return sum(n) / len(n) if n else 0.0


def _variance(n):
    m = _mean(n)
    return sum((x - m) ** 2 for x in n) / len(n) if n else 0.0


def _moment(n, power, least):
    m, v = _mean(n), _variance(n)
    if len(n) < least or v == 0:
        return None
    return sum((x - m) ** power for x in n) / len(n) / math.sqrt(v) ** power


def _mode(n):
    best, most, seen = (n[0] if n else 0.0), 0, {}
    for x in n:
        seen[x] = seen.get(x, 0) + 1
        if seen[x] > most:
            best, most = x, seen[x]
    return best


_MATH = {
    "max": lambda n: max(n, default=0.0), "min": lambda n: min(n, default=0.0),
    "avg": _mean, "mean": _mean, "sum": lambda n: float(sum(n)),
    "q1": lambda n: _percentile(n, 25), "q2": lambda n: _percentile(n, 50),
    "median": lambda n: _percentile(n, 50), "q3": lambda n: _percentile(n, 75),
    "iqr": lambda n: _percentile(n, 75) - _percentile(n, 25), "variance": _variance,
    "stddev": lambda n: math.sqrt(_variance(n)),
    "range": lambda n: max(n) - min(n) if n else 0.0, "mode": _mode,
    "skewness": lambda n: _moment(n, 3, 3) or 0.0,
    "kurtosis": lambda n: (_moment(n, 4, 4) or 3.0) - 3.0,
}


def parse_bytes(v):
    """'10 GB' in bytes, with 1 GB = 1024 MB; None when it is not a size."""
    if not isinstance(v, str):
        return v
    m = regex.match(r"^([-+]?\d+(?:\.\d+)?) *(kb|mb|gb|tb|pb)$", v, regex.I)
    if m:
        return math.floor(float(m[1]) * 1024 ** (" kmgtp".index(m[2][0].lower())))
    m = regex.match(r"^\s*([-+]?\d+)", v)
    return int(m[1]) if m else None


def parse_bitrate(v):
    if not isinstance(v, str):
        return v
    m = regex.match(r"^(\d+(?:\.\d+)?)\s*(bps|kbps|mbps|gbps|tbps)$", v, regex.I)
    if m:
        return float(m[1]) * 1000 ** ("bkmgt".index(m[2][0].lower()))
    return float(v) if regex.match(r"^\s*\d+(\.\d+)?\s*$", v) else None


def _among(*values):
    """Filter by a set of names, whatever their case; no value is "Unknown"."""
    def make(read, what):
        def f(streams, *wanted):
            streams = _streams(streams)
            want = {w.lower() for w in _strings(wanted, what)}
            return [s for s in streams if want & {x.lower() for x in (read(s) or ["Unknown"])}]
        return f
    return make(*values)


def _one(attr):
    return lambda s: [v] if (v := getattr(s.file, attr)) else []


def _many(attr):
    return lambda s: getattr(s.file, attr)


def _between(read, what, lo=None, hi=None):
    """AIOStreams treats a bound of 0 as no bound here."""
    return lambda s: not (lo and (read(s) or 0) < lo) and not (hi and (read(s) or 0) > hi)


def _bound(v, what):
    if v is not None and not _is_num(v):
        raise SelError(f"{what} must be a number")
    return v


def _seeders(streams, lo=None, hi=None):
    streams = _streams(streams)
    if not _is_num(lo) and not _is_num(hi):
        raise SelError("Min and max seeders must be a number")
    return [s for s in streams if _between(lambda x: x.seeders, "", lo, hi)(s)]


def _age(streams, lo=None, hi=None):
    streams = _streams(streams)
    if not _is_num(lo) and not _is_num(hi):
        raise SelError("Min and max age must be a number")
    if (lo or 0) < 0 or (hi or 0) < 0:
        raise SelError("Age cannot be negative")
    if lo and hi and hi < lo:
        raise SelError("Max age cannot be less than min age")
    return [s for s in streams if _between(lambda x: x.age, "", lo, hi)(s)]


def _size_of(read, what):
    def f(streams, lo=None, hi=None):
        streams = _streams(streams)
        if any(x is not None and not _is_num(x) and not isinstance(x, str) for x in (lo, hi)):
            raise SelError(f"Min and max {what} must be a number or string")
        if lo is None and hi is None:
            raise SelError(f"You must provide at least one {what} boundary")
        a, b = parse_bytes(lo), parse_bytes(hi)
        return [s for s in streams if _between(read, "", a, b)(s)]
    return f


def _bitrate(streams, lo=None, hi=None):
    streams = _streams(streams)
    if any(x is not None and not _is_num(x) and not isinstance(x, str) for x in (lo, hi)):
        raise SelError("Min and max bitrate must be a number or string")
    if lo is None and hi is None:
        raise SelError("You must provide at least one bitrate boundary")
    a, b = parse_bitrate(lo), parse_bitrate(hi)
    for given, got in ((lo, a), (hi, b)):
        if given is not None and got is None:
            raise SelError(f"Invalid bitrate: {given}")
    return [s for s in streams if (a is None or (s.bitrate or 0) >= a)
            and (b is None or (s.bitrate or 0) <= b)]


def _score(attr):
    def f(streams, lo=None, hi=None):
        streams = _streams(streams)
        lo, hi = _bound(lo, "Score boundaries"), _bound(hi, "Score boundaries")
        return [s for s in streams if (v := getattr(s, attr)) is not None
                and (lo is None or v >= lo) and (hi is None or v <= hi)]
    return f


def _values(streams, attr=None):
    read = {"bitrate": lambda s: s.bitrate, "size": lambda s: s.size,
            "folderSize": lambda s: s.folder_size, "age": lambda s: s.age,
            "duration": lambda s: s.duration, "seeders": lambda s: s.seeders,
            "seScore": lambda s: s.expr_score, "regexScore": lambda s: s.regex_score}
    streams = _streams(streams)
    if not isinstance(attr, str):
        raise SelError("You must provide a string path for the attribute")
    if attr not in read:
        if not streams:
            return []
        raise SelError(f"Invalid attribute for values: '{attr}'")
    return [float(v) for s in streams if (v := read[attr](s)) is not None]


def _regex_matched(streams, *names):
    streams = _streams(streams)
    if not names:
        return [s for s in streams if s.regex_matched or s.ranked_regexes]
    return [s for s in streams if (s.regex_matched and s.regex_matched[1] in names)
            or any(r in names for r in s.ranked_regexes)]


def _in_range(attr):
    def f(streams, lo=None, hi=None):
        out = []
        for s in _streams(streams):
            m = getattr(s, attr)
            if m and not (_is_num(lo) and m[0] < lo) and not (_is_num(hi) and m[0] > hi):
                out.append(s)
        return out
    return f


def _expr_matched(streams, *names):
    return [s for s in _streams(streams) if s.expr_matched
            and (not names or s.expr_matched[1] in names)]


def _ranked_matched(streams, *names):
    return [s for s in _streams(streams) if s.ranked_exprs
            and (not names or any(n in s.ranked_exprs for n in names))]


_KEYWORD_ATTRS = {"filename": lambda s: s.filename, "foldername": lambda s: s.folder,
                  "indexer": lambda s: s.indexer, "releasegroup": lambda s: s.file.group}


def _service(streams, *names):
    streams = _streams(streams)
    for n in _strings(names, "service string parameters"):
        if n not in SERVICES:
            raise SelError("Service must be a string and one of: " + ", ".join(SERVICES))
    return [s for s in streams if s.service in names]


def _release_group(streams, *names):
    _strings(names, "release groups", optional=True)
    return [s for s in _streams(streams)
            if (s.file.group in names if names else s.file.group)]


def _season_pack(streams, mode="onlySeasons"):
    streams = _streams(streams)
    if mode not in ("seasonPack", "onlySeasons"):
        raise SelError("Mode must be either 'seasonPack' or 'onlySeasons'")
    return [s for s in streams if (s.file.season_pack if mode == "seasonPack"
                                   else s.file.seasons and not s.file.episodes)]


def _multi_episode(streams, least=2):
    streams = _streams(streams)
    if not _is_num(least) or least < 1:
        raise SelError("minEpisodes must be a positive number")
    return [s for s in streams if s.file.episodes and len(s.file.episodes) >= least]


def _addon(streams, *names):
    streams, names = _streams(streams), _strings(names, "addon string parameters")
    low = {n.lower() for n in names}
    return [s for s in streams if s.addon.lower() in low or s.addon_id.lower() in low]


def _seadex(streams, which="all", method="any"):
    which, method = str(which or "all").lower(), str(method or "any").lower()
    return [s for s in _streams(streams) if s.seadex
            and not (which == "best" and not s.seadex[0])
            and not (which == "alt" and s.seadex[0])
            and method in ("any", s.seadex[1])]


def _message(streams, mode=None, *texts):
    streams = _streams(streams)
    _strings(texts, "message string parameters")
    if mode not in ("exact", "includes"):
        raise SelError("Mode must be either 'exact' or 'includes'")
    return [s for s in streams if ((s.message or "") in texts if mode == "exact"
                                   else any(t in (s.message or "") for t in texts))]


def _passthrough(streams, *stages):
    streams = _streams(streams)
    bad = [str(x) for x in stages if x not in PASSTHROUGH_STAGES]
    if bad:
        raise SelError(f"Invalid passthrough stage(s): {', '.join(bad)}. Valid stages are: "
                       + ", ".join(PASSTHROUGH_STAGES))
    for s in streams:
        if not stages:
            s.passthrough = True
        else:
            s.passthrough = (set() if s.passthrough is True else set(s.passthrough)) | set(stages)
    return streams


def _negate(streams=None, original=None):
    if not isinstance(streams, list) or not isinstance(original, list):
        raise SelError("Both arguments of the 'negate' function must be arrays of streams")
    ids = {s.id for s in _streams(streams)}
    return [s for s in _streams(original) if s.id not in ids]


def _merge(*lists):
    out = {}
    for one in lists:
        for s in _streams(one):
            out.setdefault(s.id, s)
    return list(out.values())


def _index(v):
    if v is None:
        return None
    n = _number(v)
    return 0 if n != n else int(max(min(n, 1e9), -1e9))


def _slice(streams, start=None, end=None):
    return _streams(streams)[_index(start):_index(end)]


def _dv_profile(streams, *profiles):
    streams = _streams(streams)
    if not profiles or any(not isinstance(p, str) and not _is_num(p) for p in profiles):
        raise SelError("You must provide one or more Dolby Vision profiles, e.g. 7 or 8.1")
    want = {_show(p).strip() for p in profiles}
    return [s for s in streams if s.file.dv_profile is not None and (
        str(s.file.dv_profile) in want
        or f"{s.file.dv_profile}.{s.file.dv_compatibility}" in want)]


def _track(attr, label):
    def f(streams, *conditions):
        streams = _streams(streams)
        if any(not isinstance(c, str) for c in conditions):
            raise SelError(f"{label}: conditions must be strings")
        try:
            match = compile_filter(conditions)
        except ValueError as e:
            raise SelError(f"{label}: {e}") from e
        return [s for s in streams if any(
            match(t) for t in getattr(s.file, attr) if any(k != "index" for k in t))]
    return f


_GROUP_KEYS = {
    "resolution": _one("resolution"), "quality": _one("quality"), "encode": _one("encode"),
    "type": lambda s: [s.type], "service": lambda s: [s.service or "none"],
    "indexer": lambda s: [s.indexer] if s.indexer else [], "releaseGroup": _one("group"),
    "visualTag": _many("visual"), "audioTag": _many("audio"), "audioChannel": _many("channels"),
    "language": _many("languages"), "subtitle": _many("subtitles"),
}


def _per_group(streams, attr=None, n=None, *only):
    streams = _streams(streams, "perGroup: first argument must be an array of streams")
    if attr not in _GROUP_KEYS:
        raise SelError(f"perGroup: unsupported attribute '{attr}'. Supported: "
                       + ", ".join(_GROUP_KEYS))
    if not _is_num(n) or n != int(n) or n < 1:
        raise SelError("perGroup: third argument must be a positive integer")
    if any(not isinstance(v, str) for v in only):
        raise SelError("perGroup: filter values must be strings")
    want, groups, added = [v.lower() for v in only], {}, set()
    for s in streams:
        keys = [k.lower() for k in (_GROUP_KEYS[attr](s) or ["unknown"])]
        key = next((k for k in keys if k in want), None) if want else keys[0]
        if key is None:
            continue
        g = groups.setdefault(key, [])
        if len(g) < n and s.id not in added:
            g.append(s)
            added.add(s.id)
    rounds = max(map(len, groups.values()), default=0)
    return [g[i] for i in range(rounds) for g in groups.values() if i < len(g)]


def _cached(streams, want):
    return [s for s in _streams(streams) if s.service and s.cached is want]


def _apply(f, *args):
    if not callable(f):
        raise SelError("First argument is not a function")
    return f(*args)


def _listed(a, name):
    if not isinstance(a, list):
        raise SelError(f"Second argument to {name} is not an array")
    return a


def _fold(f, init, a):
    for i, x in enumerate(_listed(a, "fold")):
        init = _apply(f, init, x, float(i))
    return init


def _index_of(target, s):
    if isinstance(s, str):
        return float(s.find(_show(target)))
    return float(next((i for i, x in enumerate(_listed(s, "indexOf")) if _same(x, target)), -1))


def _percentile_fn(nums=None, p=None):
    nums = _numbers([nums], "percentile")
    if not _is_num(p) or not 0 <= p <= 100:
        raise SelError("Percentile must be between 0 and 100")
    return _percentile(nums, p)


def _round_to(v, digits=0):
    d = _number(digits)
    m = 10 ** int(max(-15, min(d, 15)) if math.isfinite(d) else 0)
    return _round(_number(v) * m) / m


def _math_fn(name, f):
    return lambda *a: f(_numbers(a, name))


_FUNCTIONS = {
    **{k: _math_fn(k, f) for k, f in _MATH.items()}, "percentile": _percentile_fn,
    "values": _values, "regexMatched": _regex_matched,
    "regexMatchedInRange": _in_range("regex_matched"), "seMatched": _expr_matched,
    "seMatchedInRange": _in_range("expr_matched"), "rseMatched": _ranked_matched,
    "indexer": lambda st, *n: [s for s in _streams(st) if (s.indexer or "Unknown")
                               in _strings(n, "indexer strings")],
    "resolution": _among(_one("resolution"), "resolution strings"),
    "quality": _among(_one("quality"), "quality strings"),
    "encode": _among(_one("encode"), "encode strings"),
    "type": _among(lambda s: [s.type], "type string parameters"),
    "visualTag": _among(_many("visual"), "visual tag string parameters"),
    "audioTag": _among(_many("audio"), "audio tag string parameters"),
    "audioChannels": _among(_many("channels"), "audio channel string parameters"),
    "language": _among(_many("languages"), "language string parameters"),
    "subtitle": _among(_many("subtitles"), "subtitle string parameters"),
    "subtitles": _among(_many("subtitles"), "subtitle string parameters"),
    "editions": _among(_many("editions"), "edition string parameters"),
    "network": _among(_one("network"), "network string parameters"),
    "container": _among(_one("container"), "container string parameters"),
    "extension": _among(_one("extension"), "extension string parameters"),
    "mediaInfoQuality": _among(_one("media_quality"), "mediaInfoQuality strings"),
    "mediaInfoSource": _among(_one("media_source"), "mediaInfoSource strings"),
    "dvProfile": _dv_profile, "audioTrack": _track("audio_tracks", "audioTrack"),
    "subtitleTrack": _track("subtitle_tracks", "subtitleTrack"),
    "seeders": _seeders, "age": _age, "size": _size_of(lambda s: s.size, "size"),
    "folderSize": _size_of(lambda s: s.folder_size, "folder size"), "bitrate": _bitrate,
    "service": _service, "cached": lambda st: _cached(st, True),
    "uncached": lambda st: _cached(st, False), "releaseGroup": _release_group,
    "seasonPack": _season_pack, "multiEpisode": _multi_episode, "addon": _addon,
    "library": lambda st: [s for s in _streams(st) if s.library],
    "idMatched": lambda st: [s for s in _streams(st) if s.id_matched],
    "seadex": _seadex, "seScore": _score("expr_score"),
    "streamExpressionScore": _score("expr_score"), "regexScore": _score("regex_score"),
    "message": _message, "passthrough": _passthrough,
    "count": lambda st: float(len(_streams(st))), "negate": _negate, "merge": _merge,
    "slice": _slice, "perGroup": _per_group,
    # from the expression library itself
    "random": lambda n=1: _random.random() * (_number(n) or 1),
    "hypot": lambda *a: math.hypot(*map(_number, a)),
    "pyt": lambda *a: math.hypot(*map(_number, a)),
    "pow": lambda a, b: _power(_number(a), _number(b)),
    "atan2": lambda a, b: math.atan2(_number(a), _number(b)),
    "if": lambda c, a=None, b=None: a if _truthy(c) else b, "roundTo": _round_to,
    "map": lambda f, a: [_apply(f, x) for x in _listed(a, "map")],
    "filter": lambda f, a: [x for x in _listed(a, "filter") if _truthy(_apply(f, x))],
    "fold": _fold, "indexOf": _index_of,
    "join": lambda sep, a: _show(sep).join(map(_show, _listed(a, "join"))),
    **{u: (lambda op: lambda v=None: _unary(op, v))(u) for u in _UNARY},
}


def _power(a, b):
    try:
        r = a ** b
        return r if isinstance(r, float) else math.nan
    except (OverflowError, ZeroDivisionError):
        return math.inf


CONTEXT = {
    "queryType": "", "isAnime": False, "season": -1, "episode": -1, "genres": [], "title": "",
    "year": 0, "yearEnd": 0, "daysSinceRelease": -1, "runtime": 0, "absoluteEpisode": -1,
    "originalLanguage": "", "hasSeaDex": False, "hasNextEpisode": False,
    "daysUntilNextEpisode": -1, "daysSinceFirstAired": -1, "daysSinceLastAired": -1,
    "latestSeason": -1, "ongoingSeason": False,
}


class Selector:
    """Evaluates expressions for one request and remembers what pin() asked."""

    def __init__(self, context: dict | None = None, matcher: Matcher | None = None,
                 health: dict[str, bool] | None = None):
        self.consts = {**CONTEXT, "true": True, "false": False, "E": math.e, "PI": math.pi,
                       **{k: v for k, v in (context or {}).items()
                          if v is not None and k in CONTEXT}}
        self.matcher = matcher or Matcher()
        self.pins: dict[str, str] = {}
        health = health or {}
        self.functions = {**_FUNCTIONS, "pin": self._pin, "keyword": self._keyword,
                          "keywords": self._keyword,
                          "health": lambda x=None: bool(health.get(_show(x).lower(), False))}

    def _pin(self, streams, position="top", keep=False):
        streams = _streams(streams,
                           "The first argument must be a filtered subset of streams to pin")
        if position not in ("top", "bottom"):
            raise SelError("Position must be 'top' or 'bottom'")
        for s in streams:
            self.pins[s.id] = position
        return streams if _truthy(keep) else []

    def _keyword(self, streams, attributes=None, *words):
        streams = _streams(streams)
        if not isinstance(attributes, str) or not attributes.strip():
            raise SelError("keyword: attributes must be a non-empty string "
                           "(comma-separated, or 'all' / '*')")
        _strings(words, "keyword string parameters")
        a = attributes.strip().lower()
        names = list(_KEYWORD_ATTRS) if a in ("*", "all") else \
            [p.strip() for p in a.split(",") if p.strip()]
        for n in names:
            if n not in _KEYWORD_ATTRS:
                raise SelError(f"keyword: invalid attribute '{n}'. Allowed values: filename, "
                               "folderName, indexer, releaseGroup (or 'all' / '*' for all)")
        p = compile_pattern(keyword_pattern(list(words)))
        return [s for s in streams
                if self.matcher.any([p], [_KEYWORD_ATTRS[n](s) for n in names])]

    def _run(self, node):
        kind = node[0]
        if kind == "val":
            return node[1]
        if kind == "name":
            n = node[1]
            if n in self.consts:
                return self.consts[n]
            if n in self.functions:
                return self.functions[n]
            raise SelError(f"undefined variable: {n}")
        if kind == "bin":
            return _binary(node[1], self._run(node[2]), self._run(node[3]))
        if kind == "un":
            return _unary(node[1], self._run(node[2]))
        if kind == "and":
            return _truthy(self._run(node[1])) and _truthy(self._run(node[2]))
        if kind == "or":
            return _truthy(self._run(node[1])) or _truthy(self._run(node[2]))
        if kind == "if":
            return self._run(node[2] if _truthy(self._run(node[1])) else node[3])
        if kind == "last":
            self._run(node[1])
            return self._run(node[2])
        if kind == "list":
            return [self._run(x) for x in node[1]]
        if kind == "get":
            return _get(self._run(node[1]), node[2])
        if kind == "at":
            o, i = self._run(node[1]), _number(self._run(node[2]))
            i = int(i) if math.isfinite(i) else 0
            return o[i] if isinstance(o, (list, str)) and 0 <= i < len(o) else None
        f = self._run(node[1])
        if not callable(f):
            raise SelError(f"{node[1][1] if node[1][0] == 'name' else 'that'} is not a function")
        args = [self._run(x) for x in node[2]]
        try:
            return f(*args)
        except TypeError as e:
            name = node[1][1] if node[1][0] == "name" else "function"
            raise SelError(f"{name}: wrong arguments") from e

    def evaluate(self, text: str, **consts):
        self.consts.update(consts)
        try:
            return self._run(parse(text))
        except SelError:
            raise
        except (RecursionError, OverflowError, ValueError, TypeError) as e:
            raise SelError(str(e) or "the expression could not be evaluated") from e

    def select(self, streams: list[Stream], text: str) -> list[Stream]:
        if self.matcher.expression_time <= 0:
            raise SelError("the expressions take too long together; the rest were skipped")
        start = time.perf_counter()
        try:
            r = self.evaluate(text, streams=streams)
        finally:
            self.matcher.expression_time -= time.perf_counter() - start
        if isinstance(r, bool):
            return list(streams) if r else []
        return _streams(r, "an expression must give a list of streams, or true or false")


def names_in(text: str) -> list[str]:
    """Names given in comments, /* like this */; those starting with # are not names."""
    return [c for c in regex.findall(r"/\*\s*(.*?)\s*\*/", text) if not c.startswith("#")]


def check(text: str) -> str | None:
    """What is wrong with an expression, tried on sample results; None if fine."""
    from .attrs import File
    try:
        sample = [Stream(str(i), t, "test", "Test Addon", "realdebrid", True, "test.mkv",
                         "Test Folder", 2 ** 30, 2 ** 31, 24, 100, indexer="Test Indexer",
                         file=File(title="Test Title", year="2024", seasons=[1], episodes=[1],
                                   resolution="1080p", quality="BluRay", encode="AVC",
                                   group="TEST", visual=["HDR"], audio=["AAC"],
                                   channels=["2.0"], languages=["English"]))
                  for i, t in enumerate(["debrid"] * 3 + ["usenet"] + ["p2p"] * 2)]
        Selector({"queryType": "movie"}).select(sample, text)
    except SelError as e:
        return str(e)
    return None
