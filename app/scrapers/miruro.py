"""Miruro (miruro.cx; miruro.com lists the official domains, 2026-12-28):
anime by AniList id, HLS in 1080p, subbed and dubbed.

Its search (/search?q=) lists shows under Miruro's own encoded ids, each card
with its AniList cover (…/bx<anilist id>-…), so the show is picked by AniList
id, never by name. An episode page (/watch/<id>/<slug>?ep=N) carries its
streams, server-rendered: tracks "sub" (subtitles burned in), "ssub" (separate
subtitle files) and "dub"; under each, providers whose servers give an .m3u8
and the Origin/Referer headers it needs (403 without them).

The stream addresses carry short-lived tokens, so a result is a pseudo-url,
https://miruro.cx/watch/<id>/<slug>?ep=N&audio=sub&p=sun&hd=<headers>, read
again when it's played (resolve_miruro). The headers ride along in it, so the
player, the playback route and the play check all use the same ones."""

import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, quote, urlsplit

from ..cache import TTLCache
from ..metadata import anime_map
from .base import Scraper, Torrent
from ..urlvalidate import bounded_get

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"}
_CARD = re.compile(r'href="/info/([A-Za-z0-9_-]{16,64})/([a-z0-9-]+)"')
_COVER = re.compile(r'/bx?(\d{1,8})-[A-Za-z0-9]+\.(?:jpg|jpeg|png|webp)')
_TOKEN = re.compile(r'track:"(\w+)"|provider:"(\w+)"|server:"([^"]+)"'
                    r'|headers:(\{[^}]*\}|null|void 0)|url:"([^"]+)",format:"(\w+)"')
# providers whose servers we can play, best first (bun only offers web players)
_PROVIDERS = ("sun", "bee", "hop")
_TRACKS = {"sub": "Subbed", "dub": "Dubbed"}

_ids = TTLCache(ttl=86400, maxsize=4096)       # anilist id -> (encoded id, slug)


async def _get(client, url, **kw):
    try:
        r = await bounded_get(client, url, headers=_UA, **kw)
        return r.text if r.status_code == 200 else None
    except Exception:
        return None


def _cards(page: str) -> list[tuple[int | None, str, str]]:
    """(AniList id, Miruro id, slug) for each search result, in order."""
    out, seen = [], set()
    for m in _CARD.finditer(page):
        if m.group(1) in seen:
            continue
        seen.add(m.group(1))
        # the cover sits in the card, just before its link
        before = list(_COVER.finditer(page, max(0, m.start() - 1500), m.start()))
        after = _COVER.search(page, m.end(), m.end() + 600)
        cover = before[-1] if before else after
        out.append((int(cover.group(1)) if cover else None, m.group(1), m.group(2)))
    return out


def streams(page: str) -> dict[str, dict[str, list[tuple[dict, str]]]]:
    """track -> provider -> [(headers, m3u8 url)], from an episode page."""
    out: dict = {}
    track = provider = None
    headers: dict = {}
    for m in _TOKEN.finditer(page):
        if m.group(1):
            track, provider = m.group(1), None
        elif m.group(2):
            provider = m.group(2)
        elif m.group(3):
            headers = {}
        elif m.group(4) is not None:
            headers = dict(re.findall(r'(\w+):"([^"]*)"', m.group(4)))
        elif m.group(5) and m.group(6) == "hls" and track and provider:
            out.setdefault(track, {}).setdefault(provider, []).append((headers, m.group(5)))
    return out


def _pack(headers: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(headers, separators=(",", ":")).encode()
                                    ).decode().rstrip("=")


def headers_of(url: str) -> dict:
    """The headers a Miruro pseudo-url's streams need."""
    try:
        raw = parse_qs(urlsplit(url).query).get("hd", [""])[0]
        got = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return {k: str(v) for k, v in got.items() if k in ("Origin", "Referer")}
    except (ValueError, TypeError, AttributeError):
        return {}


async def resolve_miruro(client, url: str) -> str | None:
    """Pseudo-url -> a fresh .m3u8 that answers, from the same track and provider."""
    q = parse_qs(urlsplit(url).query)
    track, provider = q.get("audio", ["sub"])[0], q.get("p", ["sun"])[0]
    page_url = url.split("&p=", 1)[0]
    page = await _get(client, page_url)
    if not page:
        return None
    for headers, m3u8 in streams(page).get(track, {}).get(provider, []):
        try:
            r = await bounded_get(client, m3u8, headers={**_UA, **headers}, timeout=10)
        except Exception:
            continue
        if r.status_code == 200 and r.text.lstrip().startswith("#EXTM3U"):
            return m3u8
    return None


class MiruroScraper(Scraper):
    name = "miruro"
    supports = {"series", "anime", "movie"}

    def __init__(self, base_url: str = "https://miruro.cx"):
        self.base_url = base_url.rstrip("/")

    async def _anilist(self, client, imdb_id, season, episode) -> tuple[int, int] | None:
        await anime_map.ensure_loaded(client)
        if not imdb_id:
            return None
        if imdb_id.startswith("anilist:"):
            return int(imdb_id.split(":")[1]), episode or 1
        if imdb_id.startswith("kitsu:"):
            aid = anime_map.kitsu_to_anilist(int(imdb_id.split(":")[1]))
            return (aid, episode or 1) if aid else None
        return anime_map.imdb_to_anilist_episode(imdb_id, season, episode)

    async def _find(self, client, aid: int, names: list[str]) -> tuple[str, str] | None:
        hit = _ids.get(aid)
        if hit is not None:
            return hit or None
        for name in names:
            page = await _get(client, f"{self.base_url}/search", params={"q": name})
            for card_aid, enc, slug in _cards(page or ""):
                if card_aid == aid:
                    _ids[aid] = (enc, slug)
                    return enc, slug
        _ids[aid] = False
        return None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        found = await self._anilist(client, imdb_id, season, episode)
        if not found:
            return []                     # not anime, as far as the map knows
        aid, ep = found
        name = re.sub(r"\s+(s\d+(e\d+)?|\d{4})\b.*$", "", query, flags=re.I).strip()
        names = [n for n in [name] if len(n) >= 2]
        if not await self._find(client, aid, names):
            from ..metadata.anilist import get_anilist_meta
            meta = await get_anilist_meta(client, aid)
            more = [a for a in (meta.aliases if meta else []) if a not in names][:2]
            _ids.pop(aid, None)
            if not more or not await self._find(client, aid, more):
                return []
        enc, slug = _ids[aid]
        page_url = f"{self.base_url}/watch/{enc}/{slug}?ep={ep}"
        page = await _get(client, page_url)
        if not page:
            return []
        out = []
        for track, label in _TRACKS.items():
            offered = streams(page).get(track, {})
            provider = next((p for p in _PROVIDERS if offered.get(p)), None)
            if not provider:
                continue
            headers = offered[provider][0][0]
            play = (f"{page_url}&audio={track}&p={provider}&hd={quote(_pack(headers))}")
            shown = name or slug.replace("-", " ").title()
            if media_type == "movie":
                title = f"{shown} [{label}]"
            else:
                title = f"{shown} S{season or 1:02}E{episode or ep:02} [{label}]"
            out.append(Torrent(
                info_hash=hashlib.sha1(f"{enc}:{ep}:{track}".encode()).hexdigest(),
                title=title, size=None, seeders=None,
                tracker=self.name, magnet=play, trusted=True,
                languages=["Japanese", "English"] if track == "sub" else ["English"]))
        return out
