"""Conditions on one audio or subtitle track: `key`, `key=a|b`, `key~a|b`,
with a leading `!` to negate. Case does not matter."""

import regex

_CONDITION = regex.compile(r"^(!?)\s*([A-Za-z]+)\s*(?:([=~])(.*))?$")


def _text(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).lower()


_REFERENCE = regex.compile(r"^\{\s*([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*\}$")


def _one(condition: str):
    m = _CONDITION.match(condition.strip())
    if not m:
        raise ValueError(f"invalid condition '{condition}'")
    negate, key, op = m[1] == "!", m[2], m[3]
    if not op:
        return lambda o, resolve=None: bool(o.get(key)) != negate
    parts = [v.strip() for v in m[4].split("|")]
    refs = [r[1] for r in map(_REFERENCE.match, parts) if r]
    literals = [v.lower() for v in parts if v and not _REFERENCE.match(v)]

    def test(o, resolve=None):
        values = literals
        if refs:
            values = literals + [x.lower() for r in refs for x in ((resolve and resolve(r)) or [])]
        actual = o.get(key)
        entries = [_text(x) for x in (actual if isinstance(actual, list) else [actual])
                   if x is not None]
        hit = any(e in values if op == "=" else any(v in e for v in values) for e in entries)
        return hit != negate
    return test


def compile_filter(conditions):
    """`resolve(path)` gives the values a `{section.property}` stands for."""
    tests = [_one(c) for c in conditions]
    return lambda obj, resolve=None: all(t(obj, resolve) for t in tests)
