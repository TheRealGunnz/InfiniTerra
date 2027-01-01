"""StreamHub (streamhub.treamz.me): one addon serving many direct-stream sites.
Each site is asked on its own, by IMDb or Kitsu id, so each can be ticked and
checked like any other source. Its results carry no release name, only a line
about the voice or server, so one is made from the title asked for."""

import asyncio
import hashlib
from urllib.parse import parse_qs, urljoin, urlsplit
import re

import httpx

from ..cache import TTLCache
from ..filtering.attrs import languages_from_flags
from ..urlvalidate import url_allowed
from .addon import DirectAddonScraper
from .base import Torrent

BASE = "https://streamhub.treamz.me/sources%3D"

# StreamHub's own grouping: heading -> (id, name, tag on results, language)
GROUPS = {
    "Ukrainian": [
        ("animeon", "AnimeON", "AON", "Ukrainian"), ("uakino", "UAKino", "UAK", "Ukrainian"),
        ("uaserials", "UASerials", "UAS", "Ukrainian"), ("uaflix", "UAFlix", "UAF", "Ukrainian"),
        ("eneyida", "Eneyida", "ENE", "Ukrainian"), ("uafilm", "UAFilm", "UFM", "Ukrainian"),
        ("kinotron", "Kinotron", "KNT", "Ukrainian"), ("anitube", "AniTube", "ATB", "Ukrainian"),
        ("animeua", "AnimeUA", "AUA", "Ukrainian")],
    "HDRezka / Kodik": [("rezka", "HDRezka", "RZK", "Russian"),
                        ("kodik", "Kodik", "KDK", "Russian")],
    "RU balancers": [("collaps", "Collaps", "CLP", "Russian"), ("hdvb", "HDVB", "HVB", "Russian"),
                     ("vkvideo", "VK Видео", "VKV", "Russian")],
    "HUHU.TO": [("huhu", "HUHU.TO", "HUH", "German"), ("flemmix", "Flemmix", "FLX", "French")],
    "CloudStream": [
        ("cs-aflaam", "Aflaam", "AFL", "Arabic"), ("cs-akwam", "Akwam", "AKW", "Arabic"),
        ("cs-animeav1", "AnimeAV1", "AV1", "Spanish"),
        ("cs-animewitcher", "AnimeWitcher", "AWT", "Arabic"),
        ("cs-cat-logo-general", "Catálogo General", "CAT", "Spanish"),
        ("cs-egywatch", "EgyWatch", "EGY", "Arabic"), ("cs-gnulahd", "GnulaHD", "GNU", "Spanish"),
        ("cs-latanime", "LatAnime", "LAT", "Latino"),
        ("cs-pelisplushd", "PelisplusHD", "PPH", "Spanish"),
        ("cs-poseidonhd2", "PoseidonHD2", "PSD", "Spanish"),
        ("cs-retrotve", "RetroTVE", "RTV", "Spanish"),
        ("cs-rtvcplay", "RTVCPlay", "RTC", "Latino"),
        ("cs-seriesflix", "Seriesflix", "SFX", "Spanish"),
        ("cs-serieskao", "SeriesKao", "SKO", "Spanish"),
        ("cs-tioanime", "TioAnime", "TIO", "Spanish"), ("cs-we-cima", "We Cima", "WEC", "Arabic"),
        ("cs-witanime", "WitAnime", "WIT", "Arabic")],
    "English": [("sweetfox", "SweetFox", "SWF", "English"), ("vidup", "VidUp", "VUP", "English")],
}
STREAMHUB = {sid: (name, badge, language)
             for rows in GROUPS.values() for sid, name, badge, language in rows}
ANIME = {"animeon", "anitube", "animeua", "cs-animeav1", "cs-animewitcher", "cs-latanime",
         "cs-tioanime", "cs-witanime"}

_RESOLUTION = re.compile(r"\b(?:2160p|1440p|1080p|720p|576p|480p|360p|4K)\b", re.I)
_SIZE_PAIR = re.compile(r"\b\d{3,4}x(\d{3,4})\b")


def about(stream: dict) -> str:
    return str(stream.get("description") or stream.get("title") or "")


def release_name(query: str, season, episode, stream: dict, label: str) -> str:
    """"Name S01E02 1080p <label>": only what we know is so; the source's own
    words (other seasons, voice lists) would be read as episode numbers."""
    text = f"{about(stream)} {stream.get('name') or ''}"
    found = _RESOLUTION.findall(text)    # the last: "... 4K · 1080p" plays 1080p
    pair = _SIZE_PAIR.search(text)
    resolution = found[-1] if found else f"{pair.group(1)}p" if pair else ""
    number = f"S{season or 1:02d}E{episode:02d}" if episode is not None else ""
    latino = "Latino" if re.search(r"\blatino\b", text, re.I) else ""
    return " ".join(p for p in (query, number, resolution, latino, label) if p)


def _stand_in(url: str) -> bool:
    """atlantic.st "official" links are one 30-minute filler file, whatever the
    title (measured 2027-01-01); the atlantic source has the real playlist."""
    u = urlsplit(url)
    return u.hostname == "atlantic.st" and "/official/" in u.path


_LIMIT = re.compile(rb"(?i)error(?:\s+code:?)?(?:\s|<[^>]*>)*1027\b")
_SPENT = TTLCache(ttl=600, maxsize=256)     # host -> over its daily allowance


def _refuses(status: int, body: bytes) -> bool:
    """The proxy turns everything away: over its daily allowance (Cloudflare
    says so as a line of text or a whole page), or a flat "nope"."""
    if status == 429:
        return bool(_LIMIT.search(body))
    return status == 403 and body.strip().lower() == b"nope"


async def _spent(client, url: str, headers: dict | None) -> bool:
    """A stream proxy that is refusing its links just now. Asked once per host,
    and again after ten minutes, so its results come back when it recovers."""
    host = urlsplit(url).netloc
    hit = _SPENT.get(host)
    if hit is None:
        try:
            async with client.stream("GET", url, timeout=2.5, headers={
                    "User-Agent": "Mozilla/5.0", **(headers or {}), "Range": "bytes=0-0"}) as r:
                hit = _refuses(r.status_code, (await r.aread())[:20000]) \
                    if r.status_code in (403, 429) else False
        except httpx.HTTPError:
            return False
        _SPENT.put(host, hit)
    return hit


_DOOD = re.compile(r"(?:^|\.)(?:dood[a-z]*|d0{2,}d|ds2play|playmogo)\.[a-z]+$")
# Cloudflare challenges a bare "Mozilla/5.0" there
_BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:153.0) Gecko/20100101 Firefox/153.0",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5"}
_DELETED = TTLCache(ttl=6 * 3600, maxsize=4096)     # video page -> it's gone


async def _deleted(client, url: str) -> bool:
    """A relay link to a DoodStream video that has been taken down: the relay
    would only give up after 30 seconds, but the video's own page says so."""
    page = (parse_qs(urlsplit(url).query).get("e") or [""])[0]
    u = urlsplit(page)
    if u.scheme != "https" or not _DOOD.search(u.hostname or ""):
        return False
    gone = _DELETED.get(page)
    if gone is None:
        try:
            for _ in range(3):
                r = await client.get(page, timeout=3, headers=_BROWSER)
                if not (r.is_redirect and r.headers.get("location")):
                    break
                page_now = urljoin(str(r.url), r.headers["location"])
                if not _DOOD.search(urlsplit(page_now).hostname or ""):
                    return False
                r = await client.get(page_now, timeout=3, headers=_BROWSER)
                if not r.is_redirect:
                    break
        except (httpx.HTTPError, ValueError):
            return False
        gone = r.status_code == 404 or "<title>File not found" in r.text[:3000]
        _DELETED.put(page, gone)
    return gone


class StreamHubScraper(DirectAddonScraper):
    def __init__(self, name: str):
        super().__init__(name, BASE + name)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        label, _, language = STREAMHUB[self.name]
        out = []
        for s in await self.fetch_streams(client, "movie" if media_type == "movie" else "series",
                                          imdb_id, season, episode):
            url = s.get("url")
            if not isinstance(url, str) or not url.startswith("https://") \
                    or _stand_in(url) or not await url_allowed(url):
                continue
            hints = s.get("behaviorHints") or {}
            t = Torrent(
                info_hash=hashlib.sha1(url.encode()).hexdigest(),
                title=release_name(query, season, episode, s, label),
                size=hints.get("videoSize"), seeders=None, tracker=self.name, magnet=url,
                trusted=True,
                languages=languages_from_flags(about(s)) or [language])
            t.proxy_headers = (hints.get("proxyHeaders") or {}).get("request")
            t.subtitles = [x for x in s.get("subtitles") or []
                           if isinstance(x, dict) and str(x.get("url")).startswith("https://")]
            out.append(t)
        first: dict[str, Torrent] = {}
        for t in out:
            first.setdefault(urlsplit(t.magnet).netloc, t)
        over = dict(zip(first, await asyncio.gather(
            *(_spent(client, t.magnet, t.proxy_headers) for t in first.values()))))
        out = [t for t in out if not over[urlsplit(t.magnet).netloc]]
        gone = await asyncio.gather(*(_deleted(client, t.magnet) for t in out))
        return [t for t, g in zip(out, gone) if not g]
