import asyncio
import re
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from ..config_model import load_config
from ..crypto import cache_key
from ..debrid import build_service
from ..pipeline import force_next_episode
from ..settings import get_settings

router = APIRouter()

from ..cache import TTLCache as _TTL

_RESOLVED = _TTL(ttl=55 * 60, maxsize=4096)
_LOCKS = _TTL(ttl=3600, maxsize=4096)
_DEAD = _TTL(ttl=600, maxsize=256)
_DEAD_TTL = 10 * 60


_HASH_OK = re.compile(r"^[a-fA-F0-9]{40}$|^[a-zA-Z2-7]{32}$")


async def resolve_link(config, service: str, info_hash: str, idx: int | None,
                       s: int | None, e: int | None) -> str | None:
    """The playable link for a debrid result, trying the person's other
    services when this one fails; kept for 55 minutes. Used by playback and
    by preloading."""
    entry = next((d for d in config.debridServices if d.service == service), None)
    if entry is None:
        return None
    keyh = cache_key(entry.apiKey)[:16]
    ck = f"{service}:{keyh}:{info_hash}:{idx}:{s}:{e}"
    hit = _RESOLVED.get(ck)
    if hit:
        return hit
    lock = _LOCKS.setdefault(ck, asyncio.Lock())
    async with lock:
        hit = _RESOLVED.get(ck)
        if hit:
            return hit
        ordered = sorted(config.debridServices, key=lambda d: d.service != service)
        url = None
        timeout = httpx.Timeout(get_settings().http_timeout * 2)
        async with httpx.AsyncClient(timeout=timeout) as client:
            for ent in ordered:
                dk = f"{ent.service}:{cache_key(ent.apiKey)[:16]}"
                if _DEAD.get(dk, 0) > time.time():
                    continue
                svc = build_service(ent.service, ent.apiKey, ent)
                if svc is None:
                    continue
                try:
                    url = await svc.resolve(client, info_hash, idx, s, e)
                except Exception:
                    # service-level failure (network/auth/timeout) — back off
                    url = None
                    _DEAD[dk] = time.time() + _DEAD_TTL
                if url:
                    break
                # content miss (uncached/not-ready torrent) is NOT a service
                # failure — the next request must be allowed to retry
        if url:
            _RESOLVED[ck] = url
        return url


@router.get("/{secret}/playback/{service}/{info_hash}/{file_idx}")
async def playback(secret: str, service: str, info_hash: str, file_idx: str,
                   s: int | None = None, e: int | None = None,
                   v: str | None = None, sig: str | None = None,
                   request: Request = None):
    from .stremio import _throttle
    _throttle(request.client.host if request and request.client else "?", rpm=120)
    config = load_config(secret)
    if config is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    if not _HASH_OK.match(info_hash):
        raise HTTPException(status_code=400, detail="invalid info_hash")
    from ..crypto import sig_ok
    if not sig or not sig_ok(sig, cache_key(secret)[:16], service, info_hash,
                             "auto" if file_idx in ("auto", "n", "") else file_idx,
                             str(s), str(e), str(v)):
        raise HTTPException(status_code=403, detail="bad signature")

    entry = next((d for d in config.debridServices if d.service == service), None)
    if entry is None:
        raise HTTPException(status_code=400, detail="debrid service not in config")

    try:
        idx = None if file_idx in ("auto", "n", "") else int(file_idx)
    except ValueError:
        raise HTTPException(status_code=400, detail="bad file_idx")
    url = await resolve_link(config, service, info_hash, idx, s, e)
    if not url:
        raise HTTPException(status_code=502, detail="debrid resolve failed")

    if config.forceCacheNextEpisode and v and e is not None:
        media_type = "series"
        asyncio.create_task(
            _force_next(media_type, v, config, secret)
        )

    return RedirectResponse(url, status_code=302)


async def _force_next(media_type: str, video_id: str, config, secret: str):
    timeout = httpx.Timeout(get_settings().http_timeout * 2)
    async with httpx.AsyncClient(timeout=timeout) as client:
        await force_next_episode(client, config, media_type, video_id, secret)
