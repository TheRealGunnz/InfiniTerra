from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request

from .. import __version__
from ..config_model import UserConfig, load_config
from ..pipeline import get_streams

router = APIRouter()

_ADDON_ID = "com.infiniterra.stremio"

def _manifest(configured: bool, cows: bool = False) -> dict:
    return {
        "id": _ADDON_ID,
        "name": "InfiniTerra",
        "description": "Self-hosted torrent-scraping addon with debrid resolution — the streams they don't want you to find.",
        "version": __version__,
        "logo": "",
        "resources": ([{"name": "stream", "types": ["movie", "series", "anime"],
                       "idPrefixes": ["tt", "kitsu", "infiniterra-cows"]}] + ([
            {"name": "meta", "types": ["movie"], "idPrefixes": ["infiniterra-cows"]},
        ] if cows else [])),
        "types": ["movie", "series", "anime"],
        "catalogs": ([{
            "type": "movie",
            "id": "infiniterra_cows",
            "name": "24/7 Cows",
            "extra": [{"name": "search"}, {"name": "skip"}],
        }] if cows else []),
        "idPrefixes": ["tt", "kitsu"],
        "behaviorHints": {
            "configurable": True,
            "configurationRequired": not configured,
            "adult": False,
        },
    }

@lru_cache(maxsize=1)
def _default_config() -> UserConfig:
    return UserConfig(enableTorrent=True, disableUncached=False, emitRawStreams=True)

@router.get("/manifest.json")
async def manifest_bare():
    return _manifest(configured=True)

@router.get("/{secret}/manifest.json")
async def manifest_configured(secret: str):
    cfg = load_config(secret)
    if cfg is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    return _manifest(configured=True, cows=bool(getattr(cfg, "enableCows247", False)))

_STREAM_BUCKET: dict[str, list] = {}
_STREAM_RPM = 60

def _throttle(ip: str, rpm: int = _STREAM_RPM):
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
    if video_id.startswith("infiniterra-cows"):
        return {"streams": await _cows_streams(request)}
    streams = await get_streams(_default_config(), "series" if media_type == "anime" else media_type, video_id)
    return {"streams": streams}

@router.get("/{secret}/stream/{media_type}/{video_id}.json")
async def stream(secret: str, media_type: str, video_id: str, request: Request):
    _throttle(request.client.host if request.client else "?")
    if media_type not in ("movie", "series", "anime"):
        return {"streams": []}
    config = load_config(secret)
    if config is None:
        raise HTTPException(status_code=400, detail="invalid config token")
    if video_id.startswith("infiniterra-cows"):
        if not getattr(config, "enableCows247", False):
            return {"streams": []}
        return {"streams": await _cows_streams(request)}
    streams = await get_streams(
        config, "series" if media_type == "anime" else media_type, video_id, secret
    )
    return {"streams": streams}

async def _cows_streams(request: Request) -> list:
    from ..scrapers.cows import cows_stream_object, get_cow_url
    data = await get_cow_url()
    if not data:
        return []
    base = str(request.base_url).rstrip("/")
    return [cows_stream_object(f"{base}/cows.m3u8")]

def _cows_enabled(secret: str) -> bool:
    cfg = load_config(secret)
    return bool(cfg and getattr(cfg, "enableCows247", False))

def _cows_meta(request: Request) -> dict:
    from ..scrapers.cows import COWS_META
    base = str(request.base_url).rstrip("/")
    return dict(COWS_META, poster=f"{base}/cows_poster.jpg")

@router.get("/cows_poster.jpg", include_in_schema=False)
async def cows_poster():
    from pathlib import Path
    from fastapi.responses import FileResponse
    return FileResponse(
        Path(__file__).resolve().parent.parent / "webapp" / "static" / "cows_poster.jpg",
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )

@router.get("/{secret}/catalog/movie/infiniterra_cows.json")
@router.get("/{secret}/catalog/movie/infiniterra_cows/{extra}.json")
async def cows_catalog(secret: str, request: Request, extra: str | None = None):
    if not _cows_enabled(secret):
        raise HTTPException(status_code=400, detail="invalid config token")
    if extra and "search=" in extra:
        q = extra.split("search=", 1)[1].split("&")[0].lower()
        if "cow" not in q:
            return {"metas": []}
    return {"metas": [_cows_meta(request)]}

@router.get("/{secret}/meta/movie/infiniterra-cows.json")
async def cows_meta(secret: str, request: Request):
    if not _cows_enabled(secret):
        raise HTTPException(status_code=400, detail="invalid config token")
    return {"meta": dict(_cows_meta(request), videos=[])}

@router.get("/cows.m3u8", include_in_schema=False)
async def cows_flat_playlist():
    from fastapi.responses import PlainTextResponse
    from ..scrapers.cows import get_cow_url, flat_master
    data = await get_cow_url()
    if not data:
        raise HTTPException(404, "cows unavailable")
    text = flat_master(data)
    if not text:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(data["variant"])
    return PlainTextResponse(text, media_type="application/vnd.apple.mpegurl",
                             headers={"Cache-Control": "no-cache"})
