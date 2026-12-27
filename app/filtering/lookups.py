"""Collects what the filters need to know about the film or episode asked for.
Everything here is optional: a source that is slow or down only means the
filters that needed it have less to go by."""

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from ..cache import TTLCache
from ..metadata import MetaInfo, anime_map
from ..metadata.anilist import get_anilist_meta
from ..scrapers import seadex
from ..settings import get_settings
from ..urlvalidate import bounded_get
from .attrs import language_name
from .config import FilterConfig
from .names import normalise
from .request import Request, to_date
from .stream import Stream

log = logging.getLogger("infiniterra.filters")
_cache = TTLCache(ttl=12 * 3600, maxsize=4000)
_short = TTLCache(ttl=60, maxsize=2000)
TIMEOUT = 4.0

_TMDB = "https://api.themoviedb.org/3"
_WIKIDATA = "https://www.wikidata.org/w/api.php"
_SKYHOOK = "https://skyhook.sonarr.tv/v1/tvdb/search/en/"
_REMUXDB = "https://remuxdb.1632022.xyz/api/media"
_COUNTRIES = {"united states": "US", "usa": "US", "united kingdom": "GB", "uk": "GB",
              "canada": "CA", "australia": "AU", "new zealand": "NZ", "ireland": "IE",
              "japan": "JP", "south korea": "KR", "china": "CN", "taiwan": "TW", "hong kong": "HK",
              "india": "IN", "france": "FR", "germany": "DE", "spain": "ES", "italy": "IT",
              "denmark": "DK", "sweden": "SE", "norway": "NO", "finland": "FI",
              "netherlands": "NL", "belgium": "BE", "mexico": "MX", "brazil": "BR",
              "argentina": "AR", "turkey": "TR", "poland": "PL", "russia": "RU", "israel": "IL"}


async def _json(client, url: str, **kw):
    """The answer, cached. None when it could not be had; failures are
    remembered for a minute."""
    key = url + str(sorted((kw.get("params") or {}).items()))
    hit = _cache.get(key)
    if hit is not None or _short.get(key):
        return hit
    try:
        r = await bounded_get(client, url, max_bytes=8_000_000, timeout=TIMEOUT, **kw)
        r.raise_for_status()
        out = r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.info("lookup at %s failed: %s", httpx.URL(url).host, type(e).__name__)
        _short[key] = True
        return None
    _cache[key] = out
    return out


# ------------------------------------------------------------------- sources

async def _tmdb(client, key: str, path: str, **params):
    headers = {}
    if len(key) > 60:       # the newer "read access token"
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    out = await _json(client, _TMDB + path, params=params, headers=headers)
    return out if isinstance(out, dict) else {}


async def _tmdb_id(client, key: str, meta: MetaInfo) -> int | None:
    if meta.tmdb_id or not meta.imdb_id.startswith("tt"):
        return meta.tmdb_id
    found = await _tmdb(client, key, f"/find/{meta.imdb_id}", external_source="imdb_id")
    hits = found.get("movie_results" if meta.type == "movie" else "tv_results") or []
    return hits[0].get("id") if hits else None


async def _from_tmdb(client, key: str, meta: MetaInfo, req: Request, names: bool,
                     episode_names: bool) -> bool:
    tid = await _tmdb_id(client, key, meta)
    if not tid:
        return False
    movie = meta.type == "movie"
    extra = "alternative_titles,translations" + (",release_dates" if movie else "")
    path = f"/{'movie' if movie else 'tv'}/{tid}"
    d, e = await asyncio.gather(
        _tmdb(client, key, path, append_to_response=extra),
        _tmdb(client, key, f"{path}/season/{req.season}/episode/{req.episode}/translations")
        if episode_names and not movie and req.season is not None else _nothing())
    if not d:
        return False
    field = "title" if movie else "name"
    lang = d.get("original_language")
    req.original_language = language_name(lang) or req.original_language
    if names:
        req.titles += [(d.get(field), "en"), (d.get(f"original_{field}"), lang)]
        req.titles += [((t.get("data") or {}).get(field), t.get("iso_639_1"))
                       for t in (d.get("translations") or {}).get("translations") or []]
        other = d.get("alternative_titles") or {}
        req.titles += [(t.get("title"), None)
                       for t in other.get("titles") or other.get("results") or []]
    if movie:
        dates = [r for c in (d.get("release_dates") or {}).get("results") or []
                 for r in c.get("release_dates") or []]
        req.any_release_dates = bool(dates)
        req.digital_dates = [x for r in dates if r.get("type") in (4, 5, 6)
                             if (x := to_date(r.get("release_date")))]
    req.episode_titles += [((t.get("data") or {}).get("name"), t.get("iso_639_1"))
                           for t in (e or {}).get("translations") or []]
    return True


async def _nothing():
    return None


async def _from_wikidata(client, meta: MetaInfo, req: Request, names: bool) -> None:
    """Titles in other languages and the original language, without a key."""
    contact = get_settings().lookup_contact
    if not contact or not meta.imdb_id.startswith("tt"):
        return
    headers = {"User-Agent": f"StremioAddon/1.0 ({contact})"}
    found = await _json(client, _WIKIDATA, headers=headers, params={
        "action": "query", "list": "search", "format": "json", "srlimit": 1,
        "srsearch": f"haswbstatement:P345={meta.imdb_id}"})
    hits = ((found or {}).get("query") or {}).get("search") or []
    if not hits:
        return
    item = hits[0]["title"]
    got = await _json(client, _WIKIDATA, headers=headers, params={
        "action": "wbgetentities", "ids": item, "props": "labels|aliases|claims",
        "format": "json"})
    e = ((got or {}).get("entities") or {}).get(item) or {}
    if names:
        for code, label in (e.get("labels") or {}).items():
            req.titles.append((label.get("value"), code.split("-")[0]))
        for code, others in (e.get("aliases") or {}).items():
            req.titles += [(a.get("value"), code.split("-")[0]) for a in others]
    try:
        spoken = e["claims"]["P364"][0]["mainsnak"]["datavalue"]["value"]["id"]
    except (KeyError, IndexError, TypeError):
        return
    got = await _json(client, _WIKIDATA, headers=headers, params={
        "action": "wbgetentities", "ids": spoken, "props": "claims", "format": "json"})
    try:
        code = got["entities"][spoken]["claims"]["P218"][0]["mainsnak"]["datavalue"]["value"]
        req.original_language = language_name(code) or req.original_language
    except (KeyError, IndexError, TypeError):
        pass


async def _from_skyhook(client, meta: MetaInfo, req: Request, conflicts: bool) -> None:
    """The original language of a show, and other shows with the same name."""
    def bare(t):
        return normalise(re.sub(r"\s*\((?:[A-Z]{2}|\d{4})\)", "", t or ""))
    found = await _json(client, _SKYHOOK, params={"term": meta.name})
    for s in found if isinstance(found, list) else []:
        year = int(str(s.get("firstAired") or "0")[:4] or 0) or None
        if bare(s.get("title")) != bare(meta.name):
            continue
        if s.get("tvdbId") == meta.tvdb_id if meta.tvdb_id else year == meta.year:
            req.original_language = req.original_language or language_name(
                s.get("originalLanguage"))
        elif conflicts and year and year != meta.year:
            req.conflicts.append((year, s.get("originalCountry")))


async def _from_anilist(client, meta: MetaInfo, req: Request) -> None:
    """The Japanese names an anime goes by."""
    aid = await seadex.anilist_id(client, meta.imdb_id, req.season, req.episode)
    other = await get_anilist_meta(client, aid) if aid else None
    if other:
        req.titles += [(t, None) for t in _anime_names(other.aliases)]


async def _seadex(client, meta: MetaInfo, req: Request) -> None:
    for tr in await seadex.releases(client, meta.imdb_id, req.season, req.episode):
        h, g = str(tr.get("infoHash") or "").lower(), str(tr.get("releaseGroup") or "").lower()
        best = bool(tr.get("isBest"))
        if re.fullmatch(r"[0-9a-f]{40}", h):
            req.all_hashes.add(h)
            if best:
                req.best_hashes.add(h)
        if g:
            req.all_groups.add(g)
            if best:
                req.best_groups.add(g)


# ------------------------------------------------------------------- request

_SEASON = re.compile(r"(?i)[\s:\-]*\b(?:season\s*\d+|\d+(?:st|nd|rd|th)\s+season|part\s*\d+|"
                     r"cour\s*\d+|the final season)\b.*$")


def _anime_names(names: list[str]) -> list[str]:
    """Also without "Season 3 Part 2", which releases write as S03."""
    short = [_SEASON.sub("", n).strip() for n in names]
    return list(dict.fromkeys([*names, *(s for s in short if len(s) > 3)]))


def _country(v: str | None) -> str | None:
    first = (v or "").split(",")[0].strip()
    return _COUNTRIES.get(first.lower(), first if len(first) in (2, 3) else None)


def _air_dates(meta: MetaInfo) -> dict[tuple[int, int], str]:
    """Some shows have one made-up date on every episode; that is no date."""
    out = {k: d for k, (_t, d) in meta.episode_info.items()
           if d and (not meta.year or int(d[:4]) >= meta.year - 1)}
    return {} if len(out) > 5 and len(set(out.values())) == 1 else out


def basic_request(meta: MetaInfo, media_type: str, season: int | None, episode: int | None,
                  is_anime: bool) -> Request:
    """What the metadata already says, without asking anyone."""
    # Kitsu and AniList number each season from 1 and do not say which it is
    dates = _air_dates(meta)
    name, aired_at = (meta.episode_info.get((season, episode)) or (None,))[0], \
        dates.get((season, episode))
    japanese = "Animation" in meta.genres and (meta.country or "").startswith(("Japan", "JP"))
    req = Request(
        type="movie" if media_type == "movie" else "series",
        is_anime=is_anime or japanese or anime_map.is_known_imdb(meta.imdb_id),
        season=season, episode=episode, title=meta.name,
        titles=[(meta.name, "en"), *((a, None) for a in _anime_names(meta.aliases))], year=meta.year,
        year_end=meta.year_end, country=_country(meta.country), genres=list(meta.genres),
        runtime=meta.runtime, release_date=to_date(meta.released),
        episode_date=to_date(aired_at))
    if name and not re.fullmatch(r"(?i)(episode|ep\.?|tba|tbd)?\s*#?\d*", name):
        req.episode_titles = [(name, "en")]
    if aired_at:
        req.episode_dates = [aired_at[:10]]
        if aired_at[11:13] < "11":      # still the evening before in America
            req.episode_dates.append((req.episode_date - timedelta(days=1)).isoformat())
    for s, _e in meta.episodes:
        if s:
            req.seasons[s] = req.seasons.get(s, 0) + 1
    if req.type == "series" and dates:
        firsts = [d for (s, _e), d in dates.items() if s == season]
        years = {int(x[:4]) for x in (min(firsts, default=None), aired_at) if x}
        if years:
            req.release_years = sorted({*years, *([meta.year] if meta.year else [])})
        if firsts:
            req.season_year = int(min(firsts)[:4])
        aired = sorted(x for (s, _e), d in dates.items() if s and (x := to_date(d)))
        today = datetime.now(timezone.utc).date()
        if aired:
            req.first_aired = aired[0]
            req.last_aired = max((d for d in aired if d <= today), default=None)
            req.next_air_date = min((d for d in aired if d > today), default=None)
    if req.is_anime and season and episode and season > 1:
        before = [req.seasons.get(i) for i in range(1, season)]
        if all(before):
            req.absolute_episode = sum(before) + episode
    if "JP" == req.country:
        req.original_language = "Japanese"
    dvd = to_date(meta.dvd_release)
    if dvd:
        req.any_release_dates, req.digital_dates = True, [dvd]
    return req


def _words(cfg: FilterConfig) -> str:
    """Every expression in use, to see what they ask about."""
    return " ".join(e.expression for k in ("excluded", "included", "required", "preferred",
                                           "ranked")
                    for e in getattr(cfg, f"{k}StreamExpressions") if e.enabled)


async def complete(client, cfg: FilterConfig, meta: MetaInfo, req: Request) -> Request:
    """Looks up what the settings in use need on top of that."""
    text = _words(cfg)
    names = cfg.titleMatching.enabled
    episode_names = cfg.episodeTitleMatching.enabled or \
        names and cfg.titleMatching.ambiguousResults == "discard"
    original = "originalLanguage" in text or "Original" in text or any(
        "Original" in getattr(cfg, k + "Languages")
        for k in ("excluded", "included", "required", "preferred"))
    dates = cfg.digitalReleaseFilter.enabled and req.type == "movie"
    jobs = []
    key = cfg.tmdbApiKey or get_settings().tmdb_api_key

    async def titles():
        if not (key and await _from_tmdb(client, key, meta, req, names, episode_names)) \
                and (names or original):
            await _from_wikidata(client, meta, req, names)
    if names or original or dates or episode_names:
        jobs.append(titles())
    conflicts = names and cfg.titleMatching.ambiguousResults == "discard"
    if req.type == "series" and not req.is_anime and (
            conflicts or original and not req.original_language):
        jobs.append(_from_skyhook(client, meta, req, conflicts))
    if names and req.is_anime and meta.imdb_id.startswith("tt"):
        jobs.append(_from_anilist(client, meta, req))
    if req.is_anime and cfg.enableSeadex:
        jobs.append(_seadex(client, meta, req))
    if jobs:
        tasks = [asyncio.ensure_future(j) for j in jobs]
        done, late = await asyncio.wait(tasks, timeout=TIMEOUT + 1)
        for t in late:
            t.cancel()
        for t in done:
            if t.exception():
                log.warning("a lookup failed", exc_info=t.exception())
    req.titles = list(dict.fromkeys((t.strip(), lang) for t, lang in req.titles
                                    if t and t.strip()))
    req.episode_titles = list(dict.fromkeys((t.strip(), lang) for t, lang in req.episode_titles
                                            if t and t.strip()))
    return req


# ------------------------------------------------- media info from real files

def _install_id() -> str:
    """RemuxDB wants each installation to call itself something; a random name."""
    f = Path("data") / "remuxdb-client-id"
    try:
        return f.read_text().strip() or str(uuid.uuid4())
    except OSError:
        new = str(uuid.uuid4())
        try:
            f.write_text(new)
        except OSError:
            pass
        return new


async def media_versions(client, meta: MetaInfo, season, episode) -> list[dict]:
    if not meta.imdb_id.startswith("tt"):
        return []
    vid = meta.imdb_id if season is None else f"{meta.imdb_id}:{season}:{episode}"
    try:
        found = await asyncio.wait_for(_json(
            client, f"{_REMUXDB}/{vid}/versions", headers={"x-client-id": _install_id()}), 2.5)
    except TimeoutError:
        return []
    return [v for v in found if isinstance(v, dict)] if isinstance(found, list) else []


_CODEC = {"h264": "AVC", "hevc": "HEVC", "av1": "AV1", "vc1": "VC-1", "mpeg4": "MPEG-4"}
_AUDIO = {"truehd": "TrueHD", "eac3": "DD+", "ac3": "DD", "flac": "FLAC", "aac": "AAC",
          "opus": "OPUS", "dts": "DTS"}


def _match(versions: list[dict], s: Stream) -> dict | None:
    def base(n):
        return (n or "").split("/")[-1].lower()
    own = [(v, src) for v in versions for src in v.get("sources") or []
           if str(src.get("torrent_info_hash") or "").lower() == s.info_hash]
    for v, src in own:
        if base(src.get("filename")) == base(s.filename):
            return v
    for v, src in own:
        if s.file_idx is not None:
            if src.get("torrent_file_idx") == s.file_idx:
                return v
        elif s.size and v.get("size") and abs(v["size"] - s.size) <= s.size * 0.01:
            return v
    return None


def _first(*values):
    return next((v for v in values if v), None)


def apply_media_info(streams: list[Stream], versions: list[dict]) -> int:
    """Replaces what a name claims with what is in the file, where known."""
    found = 0
    for s in streams:
        v = _match(versions, s) if s.info_hash else None
        if not v:
            continue
        found += 1
        f, tracks = s.file, [t for t in v.get("tracks") or [] if isinstance(t, dict)]
        video = next((t for t in tracks if t.get("kind") == "video"), {})
        audio = [t for t in tracks if t.get("kind") == "audio"]
        subs = [t for t in tracks if t.get("kind") == "subtitle" and not t.get("is_external")]
        s.duration, s.bitrate = v.get("duration") or s.duration, v.get("bitrate") or s.bitrate
        s.size = v.get("size") or s.size
        f.encode = _CODEC.get(video.get("codec"), f.encode)
        f.container = v.get("container") or f.container
        f.dv_profile = video.get("dv_profile")
        width = video.get("width") or 0
        for least, name in ((3200, "2160p"), (2200, "1440p"), (1500, "1080p"), (1100, "720p"),
                            (900, "576p"), (640, "480p"), (1, "360p")):
            if width >= least:
                f.resolution = name
                break
        tags = [t for t in f.visual if t in ("3D", "IMAX", "AI", "Upscaled", "H-OU", "H-SBS")]
        transfer = video.get("color_transfer") or ""
        tags += ["DV"] if f.dv_profile else []
        tags += ["HDR10+"] if video.get("hdr10_plus_present") else \
            ["HDR10"] if transfer == "smpte2084" and f.dv_profile != 5 else []
        tags += ["HLG"] if transfer == "arib-std-b67" else []
        tags += ["10bit"] if (video.get("bit_depth") or 0) == 10 else []
        if video:
            f.visual = tags
        if audio:
            names, channels, langs = [], [], []
            for t in audio:
                profile = f"{t.get('profile') or ''} {t.get('title') or ''}"
                name = _AUDIO.get(t.get("codec"), "PCM" if str(t.get("codec")).startswith("pcm")
                                  else None)
                if name == "DTS":
                    name = "DTS:X" if "DTS:X" in profile else "DTS-HD MA" if "MA" in profile \
                        else "DTS-HD" if "HD" in profile else "DTS-ES" if "ES" in profile \
                        else "DTS"
                names += ["Atmos"] if "atmos" in profile.lower() else []
                names += [name] if name else []
                channels += [{2: "2.0", 6: "5.1", 7: "6.1", 8: "7.1"}.get(t.get("channels"))]
                langs += [language_name(t.get("language"))]
            f.audio = list(dict.fromkeys(names)) or f.audio
            f.channels = list(dict.fromkeys(c for c in channels if c)) or f.channels
            f.languages = list(dict.fromkeys(x for x in langs if x)) or f.languages
        f.subtitles = list(dict.fromkeys(
            x for t in subs if (x := language_name(t.get("language"))))) or f.subtitles

        def track(t, kind):
            return {k: x for k, x in {
                "type": kind, "index": t.get("idx"), "codec": t.get("codec"),
                "profile": t.get("profile"), "language": t.get("language"),
                "title": t.get("title"), "bitrate": t.get("bit_rate"),
                "channels": t.get("channels"), "default": t.get("is_default"),
                "forced": t.get("is_forced"),
                "hearingImpaired": t.get("is_hearing_impaired")}.items() if x is not None}
        f.audio_tracks = [track(t, "audio") for t in audio]
        f.subtitle_tracks = [track(t, "subtitle") for t in subs]
        f.media_quality, f.media_source = "probe", "remuxdb"
    return found
