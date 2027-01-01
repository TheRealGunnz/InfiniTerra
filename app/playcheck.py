"""Does a direct-stream source's link actually play? (2026-12-27 audit: a
source can find "results" while every link is a dead mirror.) Used by the
status board for direct sources and by the monthly audit.

Page links (WCO, AniPM, KimCartoon) are resolved the way playback resolves
them; the first bytes must be video or an HLS playlist, not a web page."""

import httpx

_UA = "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"


def _referer(url: str, target: str) -> dict:
    if "wco.tv" in url or "wcostream" in url or "wcostream" in target:
        return {"Referer": "https://embed.wcostream.com/"}
    if "anipm.pk" in url or "settlar" in target:
        return {"Referer": "https://embed.settlar.io/", "Origin": "https://embed.settlar.io"}
    if "kimcartoon" in url:
        return {"Referer": "https://megaplay.buzz/"}
    if "miruro.cx" in url:
        from .scrapers.miruro import headers_of
        return headers_of(url)
    return {}


async def _resolve(url: str) -> str | None:
    from .scrapers.sitereaders import is_embed, resolve_embed
    if is_embed(url):
        resolver = resolve_embed
    elif "wco.tv" in url or "wcostream.tv" in url:
        from .scrapers.wcotv import resolve_wco as resolver
    elif "anipm.pk" in url:
        from .scrapers.anipm import resolve_anipm as resolver
    elif "kimcartoon" in url:
        from .scrapers.kimcartoon import resolve_direct as resolver
    elif "miruro.cx" in url:
        from .scrapers.miruro import resolve_miruro as resolver
    else:
        return url
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as c:
            return await resolver(c, url)
    except httpx.HTTPError:
        return None


async def plays(url: str, headers: dict | None = None) -> tuple[bool, str]:
    target = await _resolve(url)
    if not target:
        return False, "the link doesn't resolve"
    hdrs = {"User-Agent": _UA, **_referer(url, target), **(headers or {}),
            "Range": "bytes=0-2047"}
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
            r = await c.get(target, headers=hdrs)
    except httpx.HTTPError as e:
        return False, type(e).__name__
    ct = r.headers.get("content-type", "").lower()
    head = r.content[:16]
    if 200 <= r.status_code < 300 and (head.startswith(b"#EXTM3U") or not ct.startswith("text/html")):
        return True, f"{r.status_code} {ct.split(';')[0]}"
    return False, f"HTTP {r.status_code} {ct.split(';')[0]}"


async def any_plays(found, tries: int = 3) -> tuple[bool, str]:
    """True when one of the first few results plays. A file host that refused
    (403/429, e.g. a throttled Google Drive) is skipped for the rest of the list,
    so the links on other hosts still get a turn."""
    from urllib.parse import urlparse
    last, tried, refused = "no links", 0, set()
    for t in list(found)[:12]:
        host = urlparse(t.magnet).netloc
        if host in refused:
            continue
        ok, last = await plays(t.magnet, getattr(t, "proxy_headers", None))
        if ok:
            return True, last
        if last.startswith(("HTTP 403", "HTTP 429")):
            refused.add(host)
        tried += 1
        if tried >= tries:
            break
    return False, last
