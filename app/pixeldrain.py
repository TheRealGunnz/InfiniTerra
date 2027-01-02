import copy
import logging
import re

import httpx

from .cache import TTLCache
from .debrid.base import is_video

log = logging.getLogger(__name__)

_LINK = re.compile(r"^https?://(?:www\.)?(?:pixeldrain\.(?:com|net|dev|in)|pixeldra\.in)"
                   r"/(?:api/file|u)/([A-Za-z0-9_-]+)/?(?:\?.*)?$")
_INFO = "https://pixeldrain.com/api/file/{}/info"
_BATCH = 100
_LOCKED = {"file_rate_limited_captcha_required", "hotlink_detected",
           "virus_detected_captcha_required", "unavailable_for_legal_reasons"}
_SITE_TAG = re.compile(r"^\s*\[+[^\[\]]*\.(?:com|net|org|in)\s*\]+[\s._-]*", re.I)
_RESOLUTION = re.compile(r"(?<![a-z0-9])(?:2160|1440|1080|720|576|480)[pi](?![a-z0-9])|\b4k\b", re.I)
_CACHE = TTLCache(ttl=10 * 60, maxsize=4096)
_GONE = {}


def file_id(url: str | None) -> str | None:
    m = _LINK.match(url or "")
    return m.group(1) if m else None


async def _info(client: httpx.AsyncClient, ids: list[str]) -> dict[str, dict]:
    out = {i: hit for i in ids if (hit := _CACHE.get(i)) is not None}
    ask = [i for i in ids if i not in out]
    for start in range(0, len(ask), _BATCH):
        part = ask[start:start + _BATCH]
        try:
            r = await client.get(_INFO.format(",".join(part)), timeout=5.0)
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            log.warning("PixelDrain info: %s", type(e).__name__)
            continue
        if r.status_code == 200:
            files = body if isinstance(body, list) else [body]
        elif r.status_code == 404 and isinstance(body, dict) and body.get("value") == "not_found":
            files = []
        else:
            log.warning("PixelDrain info: HTTP %s", r.status_code)
            continue
        found = {f["id"]: f for f in files if isinstance(f, dict) and f.get("id")}
        for i in part:
            out[i] = found.get(i, _GONE)
            _CACHE.put(i, out[i])
    return out


def _usable(f: dict) -> bool:
    if not f or f.get("abuse_type") or f.get("availability") in _LOCKED:
        return False
    return str(f.get("mime_type") or "").startswith("video/") or is_video(str(f.get("name") or ""))


def _named(t, f: dict):
    t = copy.copy(t)
    name = _SITE_TAG.sub("", str(f.get("name") or "")).strip()
    if name:
        res = _RESOLUTION.search(t.title or "")
        if res and not _RESOLUTION.search(name):
            name = f"{name} {res.group(0)}"
        t.title = name
    if isinstance(f.get("size"), int) and f["size"] > 0:
        t.size = f["size"]
    t.proxy_headers = None
    return t


async def check(client: httpx.AsyncClient, torrents: list) -> list:
    ids = {t.magnet: i for t in torrents if (i := file_id(t.magnet))}
    if not ids:
        return torrents
    info = await _info(client, list(dict.fromkeys(ids.values())))
    out = []
    for t in torrents:
        f = info.get(ids.get(t.magnet))
        if f is None:
            out.append(t)
        elif _usable(f):
            out.append(_named(t, f))
    return out
