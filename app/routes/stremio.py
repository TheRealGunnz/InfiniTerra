from fastapi import APIRouter, HTTPException, Request

from .. import __version__
from .. import playmode
from .. import cows as cowsaddon
from ..config_model import load_config
from ..pipeline import get_streams
from ..settings import get_settings

router = APIRouter()

_ADDON_ID = "com.infiniterra.stremio"


async def _manifest(configured: bool, cows: bool = False) -> dict:
    fan = await cowsaddon.manifest() if cows else None
    s = get_settings()
    listing = {"stremioAddonsConfig": {"issuer": s.stremio_addons_issuer,
                                       "signature": s.stremio_addons_signature}} \
        if s.stremio_addons_issuer and s.stremio_addons_signature else {}
    return {**listing,
        "id": _ADDON_ID,
        "name": "InfiniTerra",
        "description": "All-in-One scraper — the streams they don't want you to find.",
        "version": __version__,
        "logo": get_settings().base_url.rstrip("/") + "/assets/logo-animated-256.png",
        # Fan Favorite: whatever the live Cows addon offers, passed through
        "resources": [{"name": "stream", "types": ["movie", "series", "anime"],
                       "idPrefixes": ["tt", "kitsu", *(fan["idPrefixes"] if fan else [])]}] + ([
            {"name": "meta", "types": fan["types"], "idPrefixes": fan["idPrefixes"]},
        ] if fan else []),
        "types": ["movie", "series", "anime"],
        "catalogs": fan["catalogs"] if fan else [],
        "idPrefixes": ["tt", "kitsu"],
        "behaviorHints": {
            "configurable": True,
            "configurationRequired": not configured,
            "adult": False,
        },
    }


@router.get("/manifest.json")
async def manifest_bare():
    """Reachable for Stremio's probe, but Stremio only offers Configure."""
    return await _manifest(configured=False)


@router.get("/{secret}/manifest.json")
async def manifest_configured(secret: str):
    cfg = load_config(secret)
    if cfg is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    return await _manifest(configured=True, cows=cfg.enableCows247)



_STREAM_BUCKET: dict[str, list] = {}
_STREAM_RPM = 60


def _throttle(ip: str, rpm: int = _STREAM_RPM):
    """Per-IP token bucket — 60 stream requests/min. Public /stream routes
    fan out to ~24 scrapers per cache miss; this is the only throttle."""
    import time
    now = time.monotonic()
    t, w = _STREAM_BUCKET.get(ip, [rpm, now])
    if now - w >= 60:
        t, w = rpm, now
    if t <= 0:
        raise HTTPException(429, "rate limited — slow down")
    _STREAM_BUCKET[ip] = [t - 1, w]
    if len(_STREAM_BUCKET) > 10000:
        for old in sorted(_STREAM_BUCKET, key=lambda k: _STREAM_BUCKET[k][1])[:2000]:
            _STREAM_BUCKET.pop(old, None)

@router.get("/stream/{media_type}/{video_id}.json")
async def stream_default(media_type: str, video_id: str, request: Request):
    _throttle(request.client.host if request.client else "?")
    if media_type not in ("movie", "series", "anime"):
        return {"streams": []}
    # a configuration is required: point anyone without one at the configure page
    return {"streams": [{
        "name": "InfiniTerra",
        "description": "Set up InfiniTerra first.\nOpen this to configure it, then install your own link.",
        "externalUrl": get_settings().base_url.rstrip("/") + "/configure",
    }]}


@router.get("/{secret}/stream/{media_type}/{video_id}.json")
async def stream(secret: str, media_type: str, video_id: str, request: Request):
    _throttle(request.client.host if request.client else "?")
    if media_type not in ("movie", "series", "anime"):
        return {"streams": []}
    config = load_config(secret)
    if config is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    if cowsaddon.is_cows(video_id):
        if not config.enableCows247:
            return {"streams": []}
        return {"streams": await cowsaddon.streams(media_type, video_id)}
    kind = "series" if media_type == "anime" else media_type
    streams = await get_streams(config, kind, video_id, secret)
    # after so many episodes in a row, the next one waits for a click
    if kind == "series" and playmode.still_there(secret, video_id, config.areYouStillThere):
        streams = playmode.without_autoplay(streams)
    return {"streams": streams}


def _cows_config(secret: str) -> None:
    cfg = load_config(secret)
    if cfg is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    if not cfg.enableCows247:
        raise HTTPException(status_code=404, detail="Fan Favorite is off")


@router.get("/{secret}/catalog/{kind}/{cid}.json")
@router.get("/{secret}/catalog/{kind}/{cid}/{extra}.json")
async def cows_catalog(secret: str, kind: str, cid: str, extra: str | None = None):
    _cows_config(secret)
    return await cowsaddon.catalog(kind, cid, extra)


@router.get("/{secret}/meta/{kind}/{vid}.json")
async def cows_meta(secret: str, kind: str, vid: str):
    _cows_config(secret)
    if not cowsaddon.is_cows(vid):
        return {"meta": None}
    return await cowsaddon.meta(kind, vid)
