"""Kwik embed resolution — kwik.si/cx serve pahe-hosted files via
Dean-Edwards-packed javascript. Pure-python unpacker + url extraction."""

import re

_PACKED = re.compile(
    r"eval\(function\(p,a,c,k,e,[dr]\).*?\.split\('\|'\)\)\)", re.S)


def unpack_packer(packed: str) -> str:
    """Standard Dean Edwards unpacker for
    eval(function(p,a,c,k,e,d){...}('payload',a,c,'keywords'.split('|'),e,{}))."""
    m = re.search(
        r"\}\('(?P<payload>.*?)',(?P<a>\d+),(?P<c>\d+),'(?P<keywords>.*?)'\.split\('\|'\)",
        packed, re.S)
    if not m:
        return ""
    payload = m.group("payload").replace("\\'", "'").replace('\\"', '"')
    try:
        radix = int(m.group("a"))
    except ValueError:
        return ""
    keywords = m.group("keywords").split("|")

    def _base36(num: int) -> str:
        digits = "0123456789abcdefghijklmnopqrstuvwxyz"
        if num == 0:
            return "0"
        out = ""
        while num:
            num, r = divmod(num, 36)
            out = digits[r] + out
        return out

    def repl(match):
        w = match.group(0)
        try:
            idx = int(w, radix)
        except ValueError:
            return w
        if 0 <= idx < len(keywords) and keywords[idx]:
            return keywords[idx]
        return w

    # tokens are base-N encoded indexes into the keyword table
    return re.sub(r"\b\w+\b", repl, payload)


_STREAM_URL = re.compile(r"source\s*=\s*'(https?://[^']+\.(?:m3u8|mp4)[^']*)'"
                         r'|"(https?://[^"]+\.(?:m3u8|mp4)[^"]*)"')


async def resolve_kwik(client, url: str, referer: str | None = None) -> str | None:
    """kwik embed page -> direct m3u8/mp4 url."""
    from . import cloudscrape
    headers = {"Referer": referer} if referer else None
    html = await cloudscrape.fetch(client, url, headers=headers)
    if not html:
        return None
    m = _PACKED.search(html)
    candidates = []
    if m:
        unpacked = unpack_packer(m.group(0))
        if unpacked:
            candidates.append(unpacked)
    candidates.append(html)
    for text in candidates:
        u = _STREAM_URL.search(text)
        if u:
            return u.group(1) or u.group(2)
    return None
