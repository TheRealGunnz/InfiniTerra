"""Fan Favorite: the live Cows addon, passed through.

InfiniTerra holds no copy of Cows. Its catalog, meta and stream requests go to
the Cows addon (INFINITERRA_COWS_URL, https://cows.infiniterra.live by
default) and its answers come back unchanged, so every Cows update — cams,
failover, posters, names — shows here at once. The video plays from wherever
Cows points; nothing is relayed through InfiniTerra. A slow or broken Cows
never holds up InfiniTerra's own results."""
from __future__ import annotations

import logging
import re
from urllib.parse import quote

import httpx

from .cache import TTLCache
from .settings import get_settings
from .urlvalidate import bounded_get

log = logging.getLogger("infiniterra.cows")

TIMEOUT = 6.0
_MANIFEST = TTLCache(ttl=3600, maxsize=4)
_ANSWERS = TTLCache(ttl=60, maxsize=256)
_PART = re.compile(r"^[A-Za-z0-9._:%=&+-]{1,200}$")

# what Cows serves today, used until its manifest has been read once
_FALLBACK = {"idPrefixes": ["cows-247"], "types": ["movie"],
             "catalogs": [{"type": "movie", "id": "cows", "name": "24/7 Cows",
                           "extra": [{"name": "search"}]}]}


def base() -> str:
    return get_settings().cows_url.rstrip("/")


async def _get(path: str) -> dict | None:
    url = f"{base()}/{path}"
    hit = _ANSWERS.get(url)
    if hit is not None:
        return hit
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await bounded_get(client, url, max_bytes=2_000_000, allow_private=True,
                                  headers={"User-Agent": "InfiniTerra"})
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except Exception as e:
        log.warning("cows: %s failed: %s", path, e)
        return None
    _ANSWERS.put(url, data)
    return data


async def manifest() -> dict:
    """The parts of Cows' manifest InfiniTerra's manifest takes on."""
    hit = _MANIFEST.get("m")
    if hit is not None:
        return hit
    m = await _get("manifest.json")
    if not m:
        return _FALLBACK
    out = {"idPrefixes": [p for p in m.get("idPrefixes") or [] if isinstance(p, str)]
           or _FALLBACK["idPrefixes"],
           "types": [t for t in m.get("types") or [] if isinstance(t, str)] or ["movie"],
           "catalogs": [c for c in m.get("catalogs") or [] if isinstance(c, dict)]}
    _MANIFEST.put("m", out)
    return out


def known_manifest() -> dict:
    """Without waiting: the last manifest read, or the fallback."""
    return _MANIFEST.get("m") or _FALLBACK


def is_cows(video_id: str) -> bool:
    return any(video_id.startswith(p) for p in known_manifest()["idPrefixes"])


def _safe(*parts: str) -> bool:
    return all(p and _PART.match(p) for p in parts)


async def catalog(kind: str, cid: str, extra: str | None) -> dict:
    extra = quote(extra, safe="=&") if extra else None
    if not _safe(kind, cid, *([extra] if extra else [])):
        return {"metas": []}
    path = f"catalog/{kind}/{cid}" + (f"/{extra}" if extra else "") + ".json"
    return await _get(path) or {"metas": []}


async def meta(kind: str, vid: str) -> dict:
    if not _safe(kind, vid):
        return {"meta": None}
    return await _get(f"meta/{kind}/{vid}.json") or {"meta": None}


async def streams(kind: str, vid: str) -> list:
    if not _safe(kind, vid):
        return []
    got = await _get(f"stream/{kind}/{vid}.json") or {}
    return [s for s in got.get("streams") or [] if isinstance(s, dict)]


# ---------------------------------------------------------------- status
# Read from the landing page's status (infiniterra.live/api/status), which
# already checks Cows and its three cams every minute — no probe of our own.
_STATUS = TTLCache(ttl=30, maxsize=2)
CAMS = ("main", "backup", "third")


def _state(v) -> str:
    return v if v in ("up", "slow", "down") else "unknown"


async def status() -> dict:
    hit = _STATUS.get("s")
    if hit is not None:
        return hit
    out = {"cows": "unknown", "cams": [{"state": "unknown", "playing": False} for _ in CAMS]}
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await bounded_get(client, get_settings().status_url, max_bytes=64_000,
                                  allow_private=True, headers={"User-Agent": "InfiniTerra"})
        r.raise_for_status()
        d = r.json()
        out["cows"] = _state(((d.get("services") or {}).get("cows") or {}).get("state"))
        cams = d.get("cams") or {}
        out["cams"] = [{"state": _state((cams.get(c) or {}).get("state")),
                        "playing": (cams.get(c) or {}).get("playing") is True} for c in CAMS]
        _STATUS.put("s", out)
    except Exception as e:
        log.warning("cows: status unavailable: %s", e)
        _STATUS.put("s", out, 10)
    return out
