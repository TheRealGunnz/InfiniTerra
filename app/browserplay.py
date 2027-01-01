"""Is a direct link there to be played? Asked for "direct streams only"."""

import asyncio
import re
from urllib.parse import urljoin

import httpx

from .cache import TTLCache
from .urlvalidate import url_allowed

PLAY, DEAD = "play", "dead"
_ARCHIVE = re.compile(r"\.(?:zip|rar|7z|iso)(?![a-z0-9])", re.I)
_SEEN = TTLCache(ttl=600, maxsize=8192)


def is_direct(stream: dict) -> bool:
    """A link from a direct source: not a torrent, debrid or usenet result."""
    url = stream.get("url") or ""
    return bool(url) and ("/playback/" not in url or "/playback/direct/" in url)


async def probe(client: httpx.AsyncClient, stream: dict) -> str | None:
    """Asks for the first bytes. None when the site can't be reached in time."""
    url = stream["url"]
    if "/playback/direct/" in url:
        return PLAY
    hints = stream.get("behaviorHints") or {}
    headers = {**((hints.get("proxyHeaders") or {}).get("request") or {}),
               "Range": "bytes=0-511"}
    hit = _SEEN.get(url)
    if hit:
        return hit
    target = url
    try:
        for _ in range(5):
            if not await url_allowed(target):
                return None
            async with client.stream("GET", target, headers=headers) as r:
                if r.is_redirect and r.headers.get("location"):
                    target = urljoin(target, r.headers["location"])
                    continue
                head = b""
                async for chunk in r.aiter_bytes():
                    head += chunk
                    if len(head) >= 16:
                        break
                got = judge(r.status_code, r.headers, head, target)
                if got:
                    _SEEN[url] = got
                return got
    except (httpx.HTTPError, ValueError):
        return None
    return None


def judge(status: int, headers, head: bytes, url: str) -> str | None:
    """DEAD: gone, refused or a web page. PLAY: video of any kind."""
    if status in (401, 403, 404, 410):
        return DEAD
    if status not in (200, 206):
        return None
    kind = headers.get("content-type", "").lower()
    if head.startswith(b"#EXTM3U"):
        return PLAY
    if "text/html" in kind:
        return DEAD
    return PLAY


async def sort_out(streams: list[dict], only_direct: bool) -> list[dict]:
    """For "direct streams only": each direct link is tried, and dead ones and
    archives are left out. Stremio plays MKV, MP4 and HLS alike."""
    if not only_direct:
        return streams
    limit = asyncio.Semaphore(12)

    async def one(client, s):
        if not is_direct(s):
            return s
        if _ARCHIVE.search(str((s.get("behaviorHints") or {}).get("filename") or "")):
            return None
        async with limit:
            try:
                kind = await asyncio.wait_for(probe(client, s), 6.0)
            except asyncio.TimeoutError:
                kind = None
        return None if kind == DEAD else s      # can't tell: kept

    async with httpx.AsyncClient(timeout=6, follow_redirects=False,
                                 headers={"User-Agent": "Mozilla/5.0"}) as client:
        out = await asyncio.gather(*(one(client, s) for s in streams))
    return [s for s in out if s is not None]
