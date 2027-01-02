import asyncio
import base64
import json
import re

import hashlib

import httpx

from ..cache import TTLCache
from ..filtering.attrs import languages_from_flags
from .base import Scraper, Torrent, parse_size

_SEEDERS = re.compile(r"[👤👥]\s*(\d+)")
_SIZE = re.compile(r"💾\s*([\d.,]+\s*[KMGT]?i?B)", re.IGNORECASE)
_TRACKER = re.compile(r"(?:⚙️|🔍|🔎)\s*([^\n|•]+)")
_FILE_LINE = re.compile(r"^(?:📄|📁|📂)\s*(.+)$", re.MULTILINE)
_LEADING_ICONS = re.compile(r"^[^\w\[(]+")


def b64_config(config: dict, url_safe: bool = False) -> str:
    raw = json.dumps(config, separators=(",", ":")).encode()
    if url_safe:
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return base64.b64encode(raw).decode()


def comet_url(base: str) -> str:
    return f"{base.rstrip('/')}/" + b64_config({
        "maxResultsPerResolution": 0, "maxSize": 0, "cachedOnly": False,
        "removeTrash": False, "resultFormat": ["all"], "debridServices": [],
        "enableTorrent": False, "scrapeDebridAccountTorrents": False,
        "debridStreamProxyPassword": "",
        "languages": {"required": [], "exclude": [], "preferred": []},
        "resolutions": {},
        "options": {"remove_ranks_under": -10000000000,
                    "allow_english_in_languages": False,
                    "remove_unknown_languages": False},
    })


def stremthru_torz_url(base: str) -> str:
    base = base.rstrip("/")
    if not base.endswith("/stremio/torz"):
        base += "/stremio/torz"
    return f"{base}/" + b64_config({"stores": [{"c": "p2p", "t": ""}]})


def cauldron_url(base: str) -> str:
    return f"{base.rstrip('/')}/" + b64_config(
        {"providers": [], "stream_mode": "all"}, url_safe=True)


def orion_url(base: str, api_key: str, link_limit: int = 10) -> str:
    return f"{base.rstrip('/')}/" + b64_config({
        "api": api_key, "linkLimit": str(link_limit), "sortValue": "best",
        "audiochannels": "1,2,6,8",
        "videoquality": "hd8k,hd6k,hd4k,hd2k,hd1080,hd720,sd,scr1080,scr720,scr,cam1080,cam720,cam",
        "listOpt": "torrent", "debridservices": [], "audiolanguages": [],
        "additionalParameters": "",
    })


def hdhub_url(base: str) -> str:
    return f"{base.rstrip('/')}/" + b64_config({
        "torbox": "unset", "qualities": "2160p,1080p,720p,480p",
        "sort": "desc", "tb_only": False}, url_safe=True)


def stream_title(s: dict) -> str:
    hints = s.get("behaviorHints") or {}
    text = s.get("title") or s.get("description") or ""
    m = _FILE_LINE.search(text)
    first = text.split("\n")[0].strip()
    plain_first = first if first and not _LEADING_ICONS.match(first) else None
    for candidate in (hints.get("folderName"), m.group(1) if m else None,
                      plain_first, hints.get("filename")):
        if candidate and str(candidate).strip():
            return str(candidate).strip()
    return _LEADING_ICONS.sub("", first).strip()


def addon_video_id(imdb_id: str | None, media_type: str, season, episode,
                   reads_kitsu: bool) -> str | None:
    if not imdb_id:
        return None
    if imdb_id.startswith("kitsu:"):
        if not reads_kitsu:
            return None
        return f"{imdb_id}:{episode}" if episode is not None else imdb_id
    if imdb_id.startswith("anilist:"):
        return None
    if media_type == "series" and season is not None:
        return f"{imdb_id}:{season}:{episode or 1}"
    return imdb_id


def _rest_429(name: str, r) -> None:
    from .. import pacing
    try:
        asked = float(r.headers.get("retry-after") or 0)
    except ValueError:
        asked = 0.0
    pacing.rest(name, asked)


_UA = {"User-Agent": "Mozilla/5.0 (compatible; InfiniTerra)"}

class AddonScraper(Scraper):
    by_id = True
    def __init__(self, name: str, base_url: str, reads_kitsu: bool = True,
                 local: bool = False):
        self.name = name
        self.local = local
        self.base_url = re.sub(r"^stremio://", "https://", base_url.strip()) \
            .removesuffix("/manifest.json").rstrip("/")
        self.reads_kitsu = reads_kitsu
        self._pending: dict[str, asyncio.Future] = {}

    async def fetch_streams(self, client, media_type, imdb_id, season, episode) -> list[dict]:
        from ..urlvalidate import revalidated_get, url_allowed
        vid = addon_video_id(imdb_id, media_type, season, episode, self.reads_kitsu)
        if vid is None or not (self.local or await url_allowed(self.base_url)):
            return []
        url = f"{self.base_url}/stream/{media_type}/{vid}.json"
        task = self._pending.get(url)
        if task is None:
            async def get():
                try:
                    r = await (client.get(url, timeout=50) if self.local
                               else revalidated_get(client, url, headers=_UA))
                    if r.status_code == 429:
                        _rest_429(self.name, r)
                    r.raise_for_status()
                    data = r.json()
                except (httpx.HTTPError, ValueError):
                    return []
                streams = data.get("streams") if isinstance(data, dict) else None
                return [s for s in streams if isinstance(s, dict)] \
                    if isinstance(streams, list) else []
            task = self._pending[url] = asyncio.ensure_future(get())
        return await asyncio.shield(task)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        out = []
        for s in await self.fetch_streams(client, media_type, imdb_id, season, episode):
            h = s.get("infoHash")
            title = stream_title(s)
            if not h or not title:
                continue
            text = f"{s.get('name') or ''}\n{s.get('title') or s.get('description') or ''}"
            hints = s.get("behaviorHints") or {}
            seeders = _SEEDERS.search(text)
            size = _SIZE.search(text)
            tracker = _TRACKER.search(text)
            out.append(Torrent(
                info_hash=str(h).lower(),
                title=title,
                size=hints.get("videoSize") or (parse_size(size.group(1)) if size else s.get("sizebytes")),
                seeders=int(seeders.group(1)) if seeders else s.get("seed"),
                tracker=f"{self.name}|{tracker.group(1).strip()}" if tracker else self.name,
                file_idx=s.get("fileIdx"),
                trusted=True,
                filename=_text(hints.get("filename")),
                folder=_text(hints.get("folderName")),
                languages=languages_from_flags(text),
            ))
        return out


def _text(v) -> str | None:
    return v.strip()[:512] or None if isinstance(v, str) else None


async def _is_dead(client, url: str, headers: dict | None) -> bool:
    try:
        r = await client.get(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {}),
                                           "Range": "bytes=0-0"},
                             timeout=3.0, follow_redirects=True)
    except httpx.HTTPError:
        return False
    page = r.headers.get("content-type", "").lower().startswith("text/html")
    if 200 <= r.status_code < 300:
        return page
    if r.status_code == 403 and page and _GONE.search(r.text[:600]):
        return True
    return r.status_code in (400, 401, 404, 410) or (r.status_code == 403 and not page)


_GONE = re.compile(r"download quota for this file|File not found:|"
                   r'"reason":\s*"(downloadQuotaExceeded|notFound)"', re.I)


_CINEJOY_HEADERS = {
    "Referer": "https://cinejoy.pk/", "Origin": "https://cinejoy.pk",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"}
_CJ_MASTER = TTLCache(ttl=6 * 3600, maxsize=4096)
_CJ_VARIANT = re.compile(r"^(https://\S+/hls/[\w-]+)/\d+p/playlist\.\w+$", re.M)


async def _from_cinejoy(client, t: Torrent) -> None:
    from ..urlvalidate import url_allowed
    t.proxy_headers = dict(_CINEJOY_HEADERS)
    key = t.magnet.rsplit("/", 1)[0]
    master = _CJ_MASTER.get(key)
    for _ in range(0 if master else 3):
        try:
            r = await client.get(t.magnet, timeout=4, headers=_CINEJOY_HEADERS)
        except httpx.HTTPError:
            continue
        m = _CJ_VARIANT.search(r.text) if r.status_code == 200 else None
        if m and await url_allowed(f"{m[1]}/master.m3u8"):
            master = f"{m[1]}/master.m3u8"
            _CJ_MASTER.put(key, master)
            break
        if r.status_code == 200:
            break
    if master:
        t.magnet = master
        t.info_hash = hashlib.sha1(master.encode()).hexdigest()


_CJ_PICTURE = re.compile(r"^(https://\S+/hls/[\w-]+(?:/\d+)?)/(\d+)p/playlist\.m3u8$")


def _picture_quality(s: dict) -> int:
    m = _CJ_PICTURE.match(str(s.get("url") or ""))
    return int(m[2]) if m else 0


async def _with_sound(client, t: Torrent) -> None:
    from ..urlvalidate import url_allowed
    m = _CJ_PICTURE.match(t.magnet)
    if not m:
        return
    master = f"{m[1]}/master.m3u8"
    if _CJ_MASTER.get(master) is None:
        try:
            r = await client.get(master, timeout=4, headers=t.proxy_headers or _CINEJOY_HEADERS)
        except httpx.HTTPError:
            return
        if r.status_code != 200 or "TYPE=AUDIO" not in r.text or not await url_allowed(master):
            return
        _CJ_MASTER.put(master, master)
    t.magnet = master
    t.info_hash = hashlib.sha1(master.encode()).hexdigest()


class DirectAddonScraper(AddonScraper):

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        import hashlib
        from ..urlvalidate import url_allowed
        out = []
        streams = await self.fetch_streams(client, media_type, imdb_id, season, episode)
        if self.name == "cinejoy":
            streams = sorted(streams, key=_picture_quality, reverse=True)
        for s in streams:
            url = s.get("url")
            if s.get("infoHash") or not isinstance(url, str) \
                    or not url.startswith(("http://", "https://")):
                continue
            if not await url_allowed(url):
                continue
            hints = s.get("behaviorHints") or {}
            name = " ".join(str(s.get("name") or "").split())
            title = hints.get("filename") or stream_title(s)
            if name and name.lower() not in title.lower():
                title = f"{title} {name}"
            t = Torrent(
                info_hash=hashlib.sha1(url.encode()).hexdigest(),
                title=title,
                size=hints.get("videoSize"),
                seeders=None,
                tracker=self.name,
                magnet=url,
            )
            t.proxy_headers = (hints.get("proxyHeaders") or {}).get("request")
            t.subtitles = [x for x in s.get("subtitles") or []
                           if isinstance(x, dict) and str(x.get("url")).startswith(("http://", "https://"))]
            if self.name == "cinejoy":
                await _with_sound(client, t)
                if any(o.magnet == t.magnet for o in out):
                    continue
            if "/resolve/cj/" in url:
                await _from_cinejoy(client, t)
                if any(o.magnet == t.magnet for o in out):
                    continue
            out.append(t)
        dead = await asyncio.gather(*(_is_dead(client, t.magnet, t.proxy_headers) for t in out))
        return [t for t, d in zip(out, dead) if not d]


_CJ_FOUND = TTLCache(ttl=6 * 3600, maxsize=4096)


class HdHubScraper(DirectAddonScraper):
    _TRIES = 10

    async def fetch_streams(self, client, media_type, imdb_id, season, episode) -> list[dict]:
        key = (media_type, imdb_id, season, episode)
        out: list[dict] = []
        for _ in range(self._TRIES):
            got = await super().fetch_streams(client, media_type, imdb_id, season, episode)
            self._pending.clear()
            cj = [s for s in got if "/resolve/cj/" in str(s.get("url"))]
            if cj:
                _CJ_FOUND.put(key, cj)
                return got
            out = got or out
            if _CJ_FOUND.get(key) or not got:
                break
        have = {s.get("url") for s in out}
        return out + [s for s in _CJ_FOUND.get(key) or [] if s.get("url") not in have]


class MirroredAddonScraper(AddonScraper):
    _down: dict[str, float] = {}
    _EACH = 8.0

    def __init__(self, name: str, base_urls: list[str], reads_kitsu: bool = True):
        super().__init__(name, base_urls[0], reads_kitsu)
        self.bases = list(dict.fromkeys(
            AddonScraper(name, b, reads_kitsu).base_url for b in base_urls))

    def _mark_down(self, base: str, seconds: float) -> None:
        import time
        self._down[base] = time.monotonic() + seconds

    async def fetch_streams(self, client, media_type, imdb_id, season, episode) -> list[dict]:
        import time
        from ..urlvalidate import revalidated_get, url_allowed
        vid = addon_video_id(imdb_id, media_type, season, episode, self.reads_kitsu)
        if vid is None:
            return []
        key = f"{media_type}/{vid}"
        task = self._pending.get(key)
        if task is None:
            now = time.monotonic()
            order = sorted(self.bases, key=lambda b: self._down.get(b, 0) > now)

            async def get():
                for base in order:
                    if not await url_allowed(base):
                        continue
                    try:
                        r = await asyncio.wait_for(revalidated_get(
                            client, f"{base}/stream/{media_type}/{vid}.json", headers=_UA),
                            self._EACH)
                    except (httpx.HTTPError, asyncio.TimeoutError):
                        self._mark_down(base, 300)
                        continue
                    if r.status_code != 200:
                        self._mark_down(base, 900 if r.status_code == 429 else 300)
                        continue
                    try:
                        data = r.json()
                    except ValueError:
                        self._mark_down(base, 300)
                        continue
                    streams = data.get("streams") if isinstance(data, dict) else None
                    if not isinstance(streams, list):
                        self._mark_down(base, 300)
                        continue
                    return [s for s in streams if isinstance(s, dict)]
                return []
            task = self._pending[key] = asyncio.ensure_future(get())
        return await asyncio.shield(task)


class MediaFusionScraper(AddonScraper):
    CONFIG = {"max_streams": 100, "max_streams_per_resolution": 34}
    _REFRESH = 86400
    _RETRY = 600
    _made: dict[str, tuple[float, str]] = {}
    _tried: dict[str, float] = {}
    _lock: asyncio.Lock | None = None

    def __init__(self, name: str, base_url: str, **kw):
        super().__init__(name, base_url, **kw)
        self.plain_url = self.base_url

    async def _configured(self, client) -> str:
        import time
        cls, plain = type(self), self.plain_url
        made = cls._made.get(plain)
        now = time.monotonic()
        if (made and now - made[0] < self._REFRESH) or now - cls._tried.get(plain, -1e9) < self._RETRY:
            return made[1] if made else plain
        if cls._lock is None:
            cls._lock = asyncio.Lock()
        async with cls._lock:
            made = cls._made.get(plain)
            if (made and time.monotonic() - made[0] < self._REFRESH) \
                    or time.monotonic() - cls._tried.get(plain, -1e9) < self._RETRY:
                return made[1] if made else plain
            cls._tried[plain] = time.monotonic()
            try:
                r = await client.post(f"{plain}/encrypt-user-data", json=self.CONFIG, timeout=20)
                secret = r.json().get("encrypted_str") if r.status_code == 200 else None
            except (httpx.HTTPError, ValueError, AttributeError):
                secret = None
            if isinstance(secret, str) and re.fullmatch(r"[A-Za-z0-9_\-=.]+", secret):
                made = cls._made[plain] = (time.monotonic(), f"{plain}/{secret}")
            return made[1] if made else plain

    async def fetch_streams(self, client, media_type, imdb_id, season, episode) -> list[dict]:
        self.base_url = await self._configured(client)
        return await super().fetch_streams(client, media_type, imdb_id, season, episode)
