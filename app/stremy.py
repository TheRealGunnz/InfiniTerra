import asyncio
import hashlib
import logging
import re
from urllib.parse import urlsplit

import httpx

from .cache import TTLCache
from .filtering import engine, lookups
from .filtering.attrs import languages_from_flags
from .metadata import get_meta
from .scrapers.base import Torrent, parse_size

log = logging.getLogger(__name__)

_UA = {"User-Agent": "Mozilla/5.0 (compatible; InfiniTerra)"}
_FOUND = TTLCache(ttl=5 * 60, maxsize=2000)
_MAX_RESULTS = 10
_LANGUAGES = {"DE": "German", "EN": "English", "FR": "French", "ES": "Spanish",
              "IT": "Italian", "TR": "Turkish", "RU": "Russian", "PL": "Polish",
              "JA": "Japanese", "KO": "Korean"}
_SIZE = re.compile(r"💾\s*([\d.,]+\s*[KMGT]i?B)", re.I)
_SPOKEN = re.compile(r"🔊\s*([A-Z]{2}(?:\s*·\s*[A-Z]{2}(?![0-9A-Za-z]))*)")


class StremyError(Exception):
    pass


def base_of(link: str | None) -> str | None:
    u = urlsplit(re.sub(r"^stremio://", "https://", (link or "").strip()))
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not (host == "stremy.eu" or host.endswith(".stremy.eu")) \
            or u.username or u.port:
        return None
    path = u.path.removesuffix("/manifest.json").rstrip("/")
    return f"https://{host}{path}" if re.fullmatch(r"/u/[\w-]+", path) else None


async def _ask(client, url: str) -> dict:
    try:
        r = await client.get(url, headers=_UA)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        raise StremyError("Stremy didn't answer")
    if not isinstance(data, dict):
        raise StremyError("Stremy didn't answer")
    return data


def _playable(data: dict) -> list[dict]:
    return [s for s in data.get("streams") or [] if isinstance(s, dict)
            and str(s.get("url") or "").startswith("https://")]


async def _found(link: str, media_type: str, video_id: str) -> list[dict]:
    base = base_of(link)
    if not base or media_type not in ("movie", "series") \
            or not re.fullmatch(r"tt\d+(:\d+:\d+)?", video_id):
        return []
    key = hashlib.sha256(f"{base}\0{media_type}\0{video_id}".encode()).hexdigest()
    if (hit := _FOUND.get(key)) is not None:
        return hit
    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        out = _playable(await _ask(client, f"{base}/stream/{media_type}/{video_id}.json"))
    out = out[:_MAX_RESULTS]
    if out:
        _FOUND.put(key, out)
    return out


def _torrent(s: dict) -> Torrent:
    hints = s.get("behaviorHints") or {}
    text = str(s.get("title") or s.get("description") or "")
    name = str(hints.get("filename") or text.split("\n")[0])
    size = _SIZE.search(text)
    spoken = _SPOKEN.search(text)
    languages = [_LANGUAGES[c] for c in re.findall(r"[A-Z]{2}", spoken.group(1))
                 if c in _LANGUAGES] if spoken else languages_from_flags(text)
    res = re.search(r"2160p|1440p|1080p|720p|480p", f"{s.get('name')} {name}")
    if res and res.group(0) not in name:
        name = f"{name} {res.group(0)}"
    return Torrent(
        info_hash=hashlib.sha1(str(s["url"]).encode()).hexdigest(), title=name,
        size=hints.get("videoSize") or (parse_size(size.group(1)) if size else None),
        seeders=None, tracker="Stremy", provider="stremy", trusted=True,
        languages=languages)


async def streams(config, media_type: str, video_id: str, room: int | None) -> list[dict]:
    from .formatting import build_value, render
    from .pipeline import _candidate, _ds_name, _shared_client
    try:
        found = await _found(config.stremyUrl, media_type, video_id)
    except StremyError as e:
        log.warning("Stremy: %s", e)
        return []
    if not found:
        return []
    parts = video_id.split(":")
    season, episode = (int(parts[1]), int(parts[2])) if len(parts) == 3 else (None, None)
    meta = await get_meta(_shared_client(), media_type, parts[0])
    if not meta:
        return []
    fc = config.filter_config()
    req = lookups.basic_request(meta, media_type, season, episode, False)
    candidates = [_candidate(_torrent(s), str(i), "http", payload={"s": s})
                  for i, s in enumerate(found)]
    chosen, _judge = await asyncio.to_thread(
        engine.run, fc, req, candidates, [], ["stremy"], {})
    out = []
    for c in chosen[:room]:
        s = c.payload["s"]
        name, title = s.get("name"), s.get("title") or s.get("description")
        if config.formatName or config.formatTitle:
            pv = build_value(c, req=req, cfg=fc, overrides={"addon": {"name": "InfiniTerra"}})
            name = render(config.formatName, pv) or name
            title = render(config.formatTitle, pv) or title
        else:
            name = f"InfiniTerra\n[⚡ Stremy] {c.file.resolution or ''}".rstrip()
        out.append({"name": _ds_name(str(name)), "title": str(title or ""), "url": s["url"],
                    "behaviorHints": dict(s.get("behaviorHints") or {})})
    return out


async def check(client, link: str) -> str:
    base = base_of(link)
    if not base:
        raise StremyError("That isn't a Stremy link: paste the whole "
                          "https://stremy.eu/u/…/manifest.json address")
    n = len(_playable(await _ask(client, f"{base}/stream/movie/tt0468569.json")))
    if not n:
        raise StremyError("It answered, but gave nothing to play: your trial or pass "
                          "may have ended")
    return f"Your link works ({n} result{'' if n == 1 else 's'} for the test movie). " \
           "Stremy doesn't say when it expires"
