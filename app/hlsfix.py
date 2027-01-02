import re

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse, RedirectResponse

from .settings import get_settings

router = APIRouter()

UPSTREAM = "https://vedge.cursed.st"
_HEADERS = {"Referer": "https://vidrock.net/", "Origin": "https://vidrock.net",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
_PART = r"[A-Za-z0-9_-]+"
_TITLE = r"(?:movie/tt\d+|tv/tt\d+/\d+/\d+)"
_M3U8 = "application/vnd.apple.mpegurl"


def apply(streams: list[dict]) -> list[dict]:
    base = get_settings().base_url.rstrip("/")
    out = []
    for s in streams:
        m = re.fullmatch(rf"{re.escape(UPSTREAM)}/({_TITLE}/master\.m3u8)", s.get("url") or "")
        if m:
            hints = {k: v for k, v in (s.get("behaviorHints") or {}).items()
                     if k not in ("proxyHeaders", "notWebReady")}
            s = {**s, "url": f"{base}/hlsfix/{m[1]}", "behaviorHints": hints}
        out.append(s)
    return out


def rewrite(text: str) -> str:
    text = re.sub(rf"(?m)^/({_TITLE}/v/{_PART}\.m3u8)$", r"/hlsfix/\1", text)
    return re.sub(rf"(?m)^/s/({_PART})/({_PART})/({_PART})\.jpg$", r"/hlsfix/s/\1/\2/\3.ts", text)


@router.get("/hlsfix/s/{a}/{b}/{name}.ts")
async def segment(a: str, b: str, name: str):
    if not all(re.fullmatch(_PART, p) for p in (a, b, name)):
        raise HTTPException(status_code=404)
    return RedirectResponse(f"{UPSTREAM}/s/{a}/{b}/{name}.jpg", status_code=302)


@router.get("/hlsfix/{path:path}")
async def playlist(path: str):
    if not re.fullmatch(rf"{_TITLE}/(?:master|v/{_PART})\.m3u8", path):
        raise HTTPException(status_code=404)
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{UPSTREAM}/{path}", headers=_HEADERS)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="source unreachable")
    if r.status_code != 200 or not r.text.startswith("#EXTM3U"):
        raise HTTPException(status_code=502, detail="source gave no playlist")
    return PlainTextResponse(rewrite(r.text), media_type=_M3U8)
