
import asyncio
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("infiniterra.cows")

COWS_YT_ID = "U-ooVZa040Q"
WATCH_URL = f"https://www.youtube.com/watch?v={COWS_YT_ID}"
CACHE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cows_cache.json"
CACHE_TTL = 4 * 3600

_lock = asyncio.Lock()

COWS_META = {
    "id": "infiniterra-cows",
    "type": "movie",
    "name": "24/7 Cows",
    "poster": "https://upload.wikimedia.org/wikipedia/commons/0/0c/Cow_female_black_white.jpg",
    "posterShape": "poster",
    "description": "A 24/7 live cam from a cow farm. They're out there right now. Grazing. Existing. Mooing, occasionally.",
    "genres": ["Fan Favorite"],
    "runtime": "∞",
}

def _read_cache() -> dict | None:
    try:
        d = json.loads(CACHE_PATH.read_text())
        if time.time() - d.get("fetched_at", 0) < CACHE_TTL:
            return d
    except Exception:
        pass
    return None

def _write_cache(data: dict):
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(dict(data, fetched_at=time.time())))
    except Exception as e:
        log.warning("cows: cache write failed: %s", e)

def _extract_sync() -> str | None:
    try:
        import yt_dlp
    except ImportError:
        log.warning("cows: yt-dlp not installed")
        return None
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": False}) as ydl:
            info = ydl.extract_info(WATCH_URL, download=False)
        variant = None
        video = audio = None
        for f in info.get("formats", []):
            mu = f.get("manifest_url") or ""
            if "hls_variant" in mu and not variant:
                variant = mu
            fid = f.get("format_id")
            u = f.get("url") or ""
            if "hls_playlist" not in u:
                continue
            if fid == "232":
                video = u
            elif fid == "234":
                audio = u
        if variant:
            return {"variant": variant, "video": video, "audio": audio}
    except Exception as e:
        log.warning("cows: extraction failed: %s", e)
    return None

async def _refresh() -> dict | None:
    data = await asyncio.to_thread(_extract_sync)
    if data:
        _write_cache(data)
    return data

async def get_cow_url() -> str | None:
    async with _lock:
        cached = _read_cache()
        if cached:
            age = time.time() - cached["fetched_at"]
            if age > CACHE_TTL / 2:
                asyncio.create_task(_refresh_locked())
            return cached
        data = await _refresh()
        if data:
            return data
        try:
            return json.loads(CACHE_PATH.read_text())
        except Exception:
            return None

_refreshing = False

async def _refresh_locked():
    global _refreshing
    if _refreshing:
        return
    _refreshing = True
    try:
        await _refresh()
    finally:
        _refreshing = False

def cows_stream_object(url: str) -> dict:
    return {
        "name": "InfiniTerra 🐄",
        "title": "24/7 Cows — live from the pasture",
        "url": url,
    }

def flat_master(data: dict) -> str | None:
    video, audio = data.get("video"), data.get("audio")
    if not video:
        return None
    lines = ["#EXTM3U", "#EXT-X-INDEPENDENT-SEGMENTS"]
    if audio:
        lines.append(
            f'#EXT-X-MEDIA:URI="{audio}",TYPE=AUDIO,GROUP-ID="a",'
            f'NAME="Default",DEFAULT=YES,AUTOSELECT=YES'
        )
    lines.append(
        '#EXT-X-STREAM-INF:BANDWIDTH=2448000,CODECS="avc1.4D401F,mp4a.40.2",'
        'RESOLUTION=1280x720,FRAME-RATE=30,AUDIO="a",CLOSED-CAPTIONS=NONE'
        if audio else
        '#EXT-X-STREAM-INF:BANDWIDTH=2448000,CODECS="avc1.4D401F",'
        'RESOLUTION=1280x720,FRAME-RATE=30,CLOSED-CAPTIONS=NONE'
    )
    lines.append(video)
    return "\n".join(lines) + "\n"
