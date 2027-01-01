"""Stream pipeline: id -> meta -> scrape -> parse -> match -> dedupe -> emit."""

import asyncio
import time
import base64
import copy
import json
import logging
import re

from urllib.parse import urlsplit

import httpx

from .config_model import DEFAULT_PRECACHE_SELECTOR, DEFAULT_PRELOAD_SELECTOR, UserConfig
from .metadata import MetaInfo, get_meta
from .metadata.kitsu import get_kitsu_meta
from .metadata.anilist import get_anilist_meta
from .parsing import parse_title
from .parsing.anime import parse_anime
from .parsing.release_score import release_score
from .formatting import build_value, render as frender
from .parsing.adult import adult_request, block, blocked, is_adult
from .parsing.matching import (NAME_SEARCHED, episode_matches, movie_matches,
                               same_show, starts_with_title, title_matches)
from .filtering import engine, lookups, sync
from .filtering.attrs import parse_file
from .filtering.config import FilterConfig
from .filtering.stream import Stream
from .cache import TTLCache, stream_cache
from . import febbox, pacing, pixeldrain, playmode
from . import searchcache
from .crypto import cache_key
from .debrid import build_service
from .debrid.base import base_name, lacks_episode, only_archives, pick_file
from .debrid.library import library, wanted
from .nzb_services import build_nzb_service
from .usenet import EasynewsSource, UsenetRefused, usenet_query
from .scrapers.newznab import NewznabScraper
from .scrapers import Torrent
from .scrapers.addon import (AddonScraper, DirectAddonScraper, HdHubScraper, MediaFusionScraper,
                             MirroredAddonScraper, cauldron_url,
                             comet_url, hdhub_url, orion_url,
                             stremthru_torz_url)
from .scrapers.tsukihime import TsukiHimeScraper
from .scrapers.animetosho import AnimeToshoScraper
from .scrapers.eztv import EZTVScraper
from .scrapers.kimcartoon import KimCartoonScraper
from .scrapers.wcotv import WCOTvScraper
from .scrapers.anipm import AniPMScraper
from .scrapers.atlantic import AtlanticScraper
from .scrapers.miruro import MiruroScraper, headers_of as miruro_headers
from .scrapers.knaben import KnabenScraper
from .scrapers.nekobt import NekoBTScraper
from .scrapers.nyaa import NyaaScraper
from .scrapers.regional import (ExtremlymScraper, SkTorrentScraper, TamilMVScraper,
                                TorrentsCsvScraper)
from .scrapers.chinese import OneLouScraper
from .scrapers.french import PepetorrentScraper
from .scrapers.russian import (AniLibertyScraper, BitruScraper, MegaPeerScraper,
                               NnmClubScraper, RutrackerScraper)
from .scrapers.spanish import CinecalidadScraper, MejorTorrentScraper, LaMovieScraper, PelisPandaScraper
from .scrapers.publicindex import (BT4GScraper, BitsearchScraper,
                                   ExtToScraper, LimeTorrentsScraper, RutorScraper,
                                   TorLockScraper, TorrentDownloadsScraper,
                                   KickassScraper, TorrentClawScraper,
                                   TorrentGalaxyScraper,
                                   TorrentzScraper, UIndexScraper)
from .scrapers.seadex import SeaDexScraper
from .scrapers.subsplease import SubsPleaseScraper
from .scrapers.therarbg import TheRarBgScraper
from .scrapers.tokyotosho import TokyoToshoScraper
from .scrapers.torznab import TorznabScraper
from .scrapers.tpb import TPBScraper
from .scrapers.x1337x import X1337xScraper
from .scrapers.yts import YTSScraper
from .scrapers.zilean import ZileanScraper
from .settings import get_settings

_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
]

log = logging.getLogger("infiniterra.pipeline")

_RE_VIDEO_ID = re.compile(
    r"^(tt\d+|kitsu:\d+|anilist:\d+)(?::(\d+)(?::(\d+))?)?$")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_SEASON_HINT = re.compile(
    r"\b(?:season|cour|part|s\d+|\d+(?:st|nd|rd|th)|ii|iii|iv|v|vi)\b|\s\d+$",
    re.IGNORECASE)
_LONG_ENTRY = 30
# Torrents whose state is asked of the debrid services for one request, in
# batches side by side. A service shows only what was asked about: at 200, a
# popular film's cached 1080p releases were missing (2026-12-29)
_MAX_CHECKED = 1500
_NAMED_FILE = re.compile(r"📄\s*([^\n📦🏷]+?\.(?:mkv|mp4|avi))", re.I)
_CHECK_BATCH = 200
# direct sources: there is one copy of an episode, with no release name to judge
_EXEMPT = ("kimcartoon", "wcotv", "anipm", "miruro")
from .parsing.editions import version_label  # noqa: E402
from .parsing.matching import another_heading, another_show, filed_film, other_file, other_series  # noqa: E402
from .debrid.base import is_video  # noqa: E402
from .metadata.alltitles import all_titles  # noqa: E402
from .parsing.trailers import is_trailer
from .browserplay import sort_out  # noqa: E402
from .scrapers.plex import free_link as plex_free_link  # noqa: E402
from .parsing.unsafe import is_bait, mark_unsafe, unsafe  # noqa: E402
from .scrapers.runner import RUNNER, runner_scraper  # noqa: E402
from .scrapers.sitereaders import READERS, reader as site_reader  # noqa: E402
from .scrapers.streamhub import STREAMHUB, StreamHubScraper  # noqa: E402
_DIRECT = (*_EXEMPT, "hdhub", *RUNNER, *STREAMHUB)


def _build_scrapers(config: UserConfig):
    s = get_settings()
    pool = {
        "knaben": KnabenScraper(s.knaben_url),
        "tpb": TPBScraper(s.tpb_url),
        "x1337x": X1337xScraper(),
        "yts": YTSScraper(s.yts_url),
        "eztv": EZTVScraper(s.eztv_url),
        "nyaa": NyaaScraper(s.nyaa_url),
        "animetosho": AnimeToshoScraper(s.animetosho_url),
        "tokyotosho": TokyoToshoScraper(s.tokyotosho_url),
        "subsplease": SubsPleaseScraper(s.subsplease_url),
        "nekobt": NekoBTScraper(s.nekobt_url),
        "torrentclaw": TorrentClawScraper(
            s.torrentclaw_url, config.torrentclawApiKey or s.torrentclaw_api_key),
        "seadex": SeaDexScraper(),
        "therarbg": TheRarBgScraper(s.therarbg_url),
        "zilean": ZileanScraper((config.zileanUrl or s.zilean_url)),
        "tgx": TorrentGalaxyScraper(s.tgx_url),
        "bitsearch": BitsearchScraper(s.bitsearch_url),
        "limetorrents": LimeTorrentsScraper(s.limetorrents_url),
        "uindex": UIndexScraper(s.uindex_url),
        "bt4g": BT4GScraper(s.bt4g_url),
        "rutor": RutorScraper(s.rutor_url),
        "torrentdownloads": TorrentDownloadsScraper(s.torrentdownloads_url),
        "torlock": TorLockScraper(s.torlock_url),
        "extto": ExtToScraper(s.extto_url),
        "torrentz": TorrentzScraper(s.torrentz_url),
        "kickass": KickassScraper(s.kickass_url),
        "torrentcsv": TorrentsCsvScraper(s.torrentcsv_url),
        "extremlym": ExtremlymScraper(s.extremlym_url, s.extremlym_user, s.extremlym_pass),
        "sktorrent": SkTorrentScraper(s.sktorrent_url),
        "tamilmv": TamilMVScraper(s.tamilmv_url),
        "onelou": OneLouScraper(s.onelou_url),
        "pepetorrent": PepetorrentScraper(s.pepetorrent_url, s.pepetorrent_api_key),
        "nnmclub": NnmClubScraper(s.nnmclub_url),
        "rutracker": RutrackerScraper(s.rutracker_url, s.rutracker_user, s.rutracker_pass,
                                      s.flaresolverr_url),
        "megapeer": MegaPeerScraper(s.megapeer_url),
        "bitru": BitruScraper(s.bitru_url),
        "aniliberty": AniLibertyScraper(s.aniliberty_url),
        "pelispanda": PelisPandaScraper(s.pelispanda_url),
        "lamovie": LaMovieScraper(s.lamovie_url),
        "cinecalidad": CinecalidadScraper(s.cinecalidad_url),
        "mejortorrent": MejorTorrentScraper(s.mejortorrent_url),
        "torrentio": AddonScraper("torrentio", s.torrentio_url),
        "peerflix": AddonScraper("peerflix", s.peerflix_url, reads_kitsu=False),
        "ilcorsaroviola": AddonScraper("ilcorsaroviola", s.ilcorsaroviola_url),
        "mediafusion": MediaFusionScraper("mediafusion", s.mediafusion_url, reads_kitsu=False),
        "meteor": AddonScraper("meteor", s.meteor_url),
        "comet": AddonScraper("comet", comet_url(s.comet_url), reads_kitsu=False),
        "stremthru_torz": AddonScraper("stremthru_torz", stremthru_torz_url(s.stremthru_torz_url)),
        "cauldron": AddonScraper("cauldron", cauldron_url(s.cauldron_url)),
        "tsukihime": TsukiHimeScraper(s.tsukihime_url),
    }
    if config.orionApiKey:
        pool["orion"] = AddonScraper(
            "orion", orion_url(s.orion_url, config.orionApiKey), reads_kitsu=False)
    # Torrentio: one source, asked at strem.fun first and at its mirrors
    # (same answers) when that fails. The mirrors were sources of their own
    # until 2026-12-28; a config that still names one means Torrentio.
    pool["torrentio"] = MirroredAddonScraper(
        "torrentio", [s.torrentio_url, s.torrentio_np_url, s.torrentio_ru_url])
    tio = {"torrentio", "torrentio_np", "torrentio_ru"} & set(config.providers)
    chosen = set(config.providers) | ({"torrentio"} if tio else set())
    scrapers = [p for name, p in pool.items() if name in chosen]
    for name, p in pool.items():
        if p in scrapers:
            p.provider = name
    for src in config.addonSources:
        if src.get("name") and src.get("url"):
            a = AddonScraper(src["name"], src["url"])
            a.provider = src["name"]
            scrapers.append(a)
    im = config.indexerManager
    if im and im.url:
        scrapers.append(TorznabScraper(im.type, im.url, im.apiKey))
    if s.cometnet_enabled and "cometnet" in config.providers:
        from .scrapers.cometnet import CometNetScraper
        cn = CometNetScraper(); cn.provider = "cometnet"
        scrapers.append(cn)
    if s.dmm_enabled and "dmm" in config.providers:
        from .scrapers.dmm import DmmScraper
        d = DmmScraper(); d.provider = "dmm"
        scrapers.append(d)
    return scrapers


def _queries(meta: MetaInfo, season: int | None, episode: int | None) -> list[str]:
    if meta.type == "movie":
        qs = [meta.name]
        if meta.year:
            qs.insert(0, f"{meta.name} {meta.year}")
        return qs
    qs = [meta.name]
    if season is not None and episode is not None:
        qs.insert(0, f"{meta.name} S{season:02d}E{episode:02d}")
        qs.insert(1, f"{meta.name} S{season:02d}")
    return qs


_BATCH_WAIT = 1.0       # the longest a batch is waited for before the next starts


def _search_order(fc: FilterConfig, names: list[str]) -> list[str]:
    """The user's source order; sources it doesn't name come after, as ranked
    by the latest status checks (all of them, when there is no order)."""
    from .filtering.builds import source_lineup
    from .source_status import statuses
    lineup = source_lineup(statuses())[0]
    place = {n: (1, i) for i, n in enumerate(lineup)}
    place.update({n: (0, i) for i, n in enumerate(fc.sourceOrder)})
    return sorted(dict.fromkeys(names), key=lambda n: place.get(n, (2, 0)))


def _enough(fc: FilterConfig, kept: list, asked_batches: int) -> bool:
    """Whether the sources asked so far can fill the list: a few times the
    limit in each of the resolutions it is filled from, as some won't be
    cached. After three batches, a resolution nothing has at all (an old
    title's 2160p) no longer holds the search open."""
    limits = fc.resultLimits
    found: dict[str, set] = {}
    for t, p in kept:
        found.setdefault((p.resolution or "unknown").lower(), set()).add(t.info_hash)
    total = len(set().union(*found.values())) if found else 0
    if not limits.resolution:
        return total >= _needed_candidates(fc)
    top = [r.lower() for r in fc.preferredResolutions if r.lower() != "unknown"] \
        or ["2160p", "1080p", "720p"]
    top = top[:max(1, -(-limits.global_ // limits.resolution))]
    return all(len(found.get(r, ())) >= 4 * limits.resolution for r in top) \
        or asked_batches >= 3 and total >= 60 \
        and all(not found.get(r) or len(found[r]) >= 4 * limits.resolution
                for r in top)


def _one_each(fc: FilterConfig, kept: list, order: list[str]) -> list:
    """One entry for each torrent, however many sources reported it: every
    copy would be processed for every service, only to be dropped as a
    duplicate at the end. Left alone when the user keeps duplicates."""
    dd = fc.deduplicator
    if not dd.enabled or dd.excludeAddons or "infoHash" not in dd.keys \
            or {dd.cached, dd.uncached, dd.p2p} - {"single_result"}:
        return kept
    place = {n: i for i, n in enumerate(order)}
    groups: dict[tuple, list] = {}
    for t, p in kept:
        groups.setdefault((t.info_hash, t.file_idx), []).append((t, p))
    out = []
    for copies in groups.values():
        copies.sort(key=lambda tp: (not tp[1].resolution or tp[1].resolution == "unknown",
                                    place.get(tp[0].provider, len(place)),
                                    -(tp[0].seeders or 0)))
        best, parsed = copies[0]
        if len(copies) > 1:
            best = copy.copy(best)      # the original is shared with the cache
            every = [t for t, _ in copies]
            best.seeders = max((t.seeders for t in every if t.seeders is not None), default=None)
            best.languages = list(dict.fromkeys(x for t in every for x in t.languages))
            best.trusted = any(t.trusted for t in every)
            best.official = any(t.official for t in every)
            for name in ("size", "filename", "folder", "age"):
                if getattr(best, name) is None:
                    setattr(best, name, next(
                        (v for t in every if (v := getattr(t, name)) is not None), None))
        out.append((best, parsed))
    return out


def _needed_candidates(fc: FilterConfig) -> int:
    """How many results that pass the simple filters are enough to stop
    searching early: what the limits can show, within bounds."""
    if not fc.resultLimits.resolution and not fc.resultLimits.global_:
        return 300          # nothing cuts the list, so more is better
    per_res = fc.resultLimits.resolution or 5
    need = per_res * max(1, len(fc.requiredResolutions) or 7)
    if fc.resultLimits.global_:
        need = min(need, fc.resultLimits.global_ + 10)
    if fc.excludeUncached:
        # many will turn out uncached and go, so look for more; the fastest
        # sources are asked first, so this costs little time
        need *= 4
    return max(8, min(need, 80))


_NO_STATE = {
    "excludeUncached": False, "excludeCached": False, "excludeUncachedFromAddons": [],
    "excludeUncachedFromServices": [], "excludeUncachedFromStreamTypes": [],
    "excludeCachedFromAddons": [], "excludeCachedFromServices": [],
    "excludeCachedFromStreamTypes": [], "excludedStreamTypes": [], "requiredStreamTypes": [],
    "excludedServices": [], "requiredServices": [],
}


def _matched(s: Stream) -> dict:
    """What the filters found out about a result, for the user's templates."""
    return {
        "folderName": s.folder, "age": s.age, "bitrate": s.bitrate, "duration": s.duration,
        "library": s.library, "private": s.private, "network": s.file.network,
        "editions": s.file.editions, "episodeTitle": s.file.episode_title,
        "keywordMatched": s.keyword_matched, "regexScore": s.regex_score,
        "regexMatched": s.regex_matched[1] if s.regex_matched else None,
        "rankedRegexMatched": s.ranked_regexes, "seScore": s.expr_score,
        "seMatched": s.expr_matched[1] if s.expr_matched else None,
        "rseMatched": s.ranked_exprs, "seadex": bool(s.seadex),
        "seadexBest": bool(s.seadex and s.seadex[0]),
    }


class _Prefilter:
    """The filters that can be judged by a torrent's name alone, run before
    the debrid services are asked about it."""

    def __init__(self, fc: FilterConfig, req):
        off = {k: getattr(fc, k).model_copy(update={"enabled": False})
               for k in ("titleMatching", "episodeTitleMatching", "digitalReleaseFilter")}
        ranges = {k: None for k in ("requiredSeederRange", "excludeSeederRange")
                  if fc.seederRangeTypes}
        # an expression, a list of wanted services or a look inside the file
        # may still save anything
        self.all = fc.enableMediaInfo or any(e.enabled for e in fc.includedStreamExpressions) \
            or bool(fc.includedServices or fc.includedStreamTypes) \
            or bool(fc.includeSeederRange and fc.seederRangeTypes)
        # the file inside may turn out smaller than the torrent
        self.test = engine.Filterer(fc.model_copy(update={
            **_NO_STATE, **off, **ranges, "size": fc.size.__class__(),
            "bitrate": fc.bitrate.__class__()}), req)
        self.seen: dict[tuple, bool] = {}

    def ok(self, t: Torrent) -> bool:
        if self.all:
            return True
        key = (t.provider, t.info_hash, t.file_idx, t.title)
        if key not in self.seen:
            s = _candidate(t, "x", "debrid")
            self.test._tag([s])
            self.seen[key] = self.test._keep(s, None)
        return self.seen[key]


def _candidate(t: Torrent, sid: str, kind: str, service: str | None = None,
               cached: bool | None = None, inside=None, payload=None) -> Stream:
    """A torrent, NZB or link as the filters see it. `inside` is the file that
    would play, when the debrid service has told."""
    name, folder, size, folder_size = t.filename or t.title, t.folder, t.size, None
    if t.filename and t.title != t.filename:
        folder = folder or t.title
    if inside and inside.name:
        real = base_name(inside.name)
        if real != name:
            name, folder = real, folder or t.title
        if inside.size:
            size, folder_size = inside.size, t.size if t.size != inside.size else None
    indexer = (t.tracker or "").split("|")[-1].strip() or None
    return Stream(
        id=sid, type=kind, addon_id=t.provider or t.tracker or "", addon=t.provider or "",
        service=service, cached=cached, filename=name, folder=folder, size=size,
        folder_size=folder_size, age=t.age, seeders=t.seeders,
        info_hash=t.info_hash if kind in ("debrid", "p2p") else None, file_idx=t.file_idx,
        indexer=indexer, id_matched=t.trusted,
        # a release the site's own staff posted ranks with the middle tier at least
        release_score=max(release_score(t.title), 40) if t.official else release_score(t.title),
        exempt=t.tracker in _EXEMPT,
        file=parse_file(name, folder, size, folder_size, t.languages), payload=payload)


def _fmt_size(size: int | None) -> str:
    if not size:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{size} B"
        size /= 1024
    return f"{size} B"


# searches running at once across all users; each site's own pace is in
# pacing.py, and most searches are answered by searchcache without one
_SCRAPE_SEM = asyncio.Semaphore(64)

_PARSE_CACHE: dict[str, object] = {}
# sources whose answer depends only on the words asked (and films/series):
# "Breaking Bad" asked for one episode serves every other episode too
_QUERY_ONLY = {
    "knaben", "tpb", "x1337x", "tgx", "bitsearch", "limetorrents", "uindex", "bt4g",
    "rutor", "torrentdownloads", "extto", "torrentz", "kickass", "torrentcsv", "extremlym",
    "sktorrent", "tamilmv", "pepetorrent", "nnmclub", "rutracker", "megapeer", "bitru", "aniliberty",
    "pelispanda", "cinecalidad", "mejortorrent", "nyaa", "animetosho", "tokyotosho",
    "nekobt", "subsplease", "zilean"}
# searches being made now, by cache key: a second user asking the same waits
# for the same answer instead of asking the site again
_INFLIGHT: dict[str, asyncio.Task] = {}


def _freshness(meta, season, episode) -> float:
    """How long an answer stays fresh, by the age of what was asked for: new
    releases and episodes gain torrents by the hour, old ones rarely."""
    from datetime import date, datetime
    when = None
    if season is not None and episode is not None:
        when = (getattr(meta, "episode_info", {}) or {}).get((season, episode), (None, None))[1]
    when = when or getattr(meta, "released", None) or getattr(meta, "dvd_release", None)
    days = None
    if when:
        try:
            d = datetime.fromisoformat(str(when).replace("Z", "+00:00")).date()
            days = (date.today() - d).days
        except ValueError:
            days = None
    if days is None:
        year = getattr(meta, "year", None)
        return 3 * 3600 if year and year >= date.today().year - 1 else 12 * 3600
    if days < 7:
        return 30 * 60
    if days < 90:
        return 3 * 3600
    return 12 * 3600


# hash lists, not trackers: they know a torrent existed (someone had it on a
# debrid service) but not whether anyone still seeds it
_LISTS = {"dmm", "cometnet", "zilean"}


def _listed_only(torrents: list[Torrent]) -> set[str]:
    """Hashes that only the hash lists returned. Shown only when the user's
    debrid service has them cached, never as uncached or plain torrents,
    because a dead one would never finish (2026-12-24)."""
    def listed(t):
        return t.provider in _LISTS or (t.tracker or "") == "dmm" \
            or (t.tracker or "").startswith("cometnet:")
    seeded = {t.info_hash for t in torrents if not listed(t)}
    return {t.info_hash for t in torrents if listed(t)} - seeded


_CLIENT: tuple | None = None


def _shared_client() -> httpx.AsyncClient:
    """One connection pool for every source search, kept open between users
    (no new TLS handshake for each search)."""
    global _CLIENT
    loop = asyncio.get_running_loop()
    if _CLIENT is None or _CLIENT[0] is not loop or _CLIENT[1].is_closed:
        s = get_settings()
        _CLIENT = (loop, httpx.AsyncClient(
            timeout=httpx.Timeout(s.http_timeout),
            headers={"User-Agent": s.http_user_agent},
            follow_redirects=False,
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=60,
                                keepalive_expiry=30)))
    return _CLIENT[1]


def _fetch(key: str, sc, name: str, q: str, media_type: str, imdb_id, season, episode,
           fresh_for: float, empty_for: float) -> asyncio.Task:
    """One search of one source, saved for everyone. It has its own client
    and runs to the end even when the request that started it stops waiting,
    so its answer serves the next user."""
    task = _INFLIGHT.get(key)
    if task is not None:
        return task
    store = searchcache.cache()

    async def run():
        s = get_settings()
        try:
            async with _SCRAPE_SEM:
                res = await asyncio.wait_for(
                    sc.search(_shared_client(), q, media_type, imdb_id, season, episode),
                    timeout=s.http_timeout)
        except asyncio.TimeoutError:
            # slow, maybe a Cloudflare solve still going: try again soon
            store.failed(key, name, 60)
            raise
        except Exception:
            store.failed(key, name)
            raise
        finally:
            _INFLIGHT.pop(key, None)
        res = res if isinstance(res, list) else []
        for t in res:
            t.provider = t.provider or getattr(sc, "provider", "") or sc.name
        # sources answer [] when they fail, too: an empty answer is kept briefly
        store.put(key, name, res, fresh_for if res else empty_for)
        return res

    task = _INFLIGHT[key] = asyncio.ensure_future(run())
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return task


class _SourceFailed(Exception):
    """The source failed this search a moment ago (remembered in the cache)."""


def _parse_cached(kind: str, title: str):
    key = f"{kind}:{title[:300]}"
    hit = _PARSE_CACHE.get(key)
    if hit is not None:
        return hit
    if kind == "anime":
        out = parse_anime(title)
    else:
        out = parse_title(title)
    if len(_PARSE_CACHE) > 20000:
        _PARSE_CACHE.clear()
    _PARSE_CACHE[key] = out
    return out


async def _filter_available(client, config, nzb_kept, usenet_urls, kept_usenet):
    """Probe filtered NZB candidates across NNTP providers in preference
    order — first provider holding first+last segments wins and gets recorded
    in usenet_urls so playback streams from it. Drops posts no provider
    carries instead of emitting dead ⚡NZB streams."""
    from .nntp import fetch_nzb, pick_video
    from .nntp.pool import get_pool
    from .urlvalidate import host_allowed
    pools = [(i, await get_pool(p))
             for i, p in enumerate(config.nntpProviders)
             if await host_allowed(p.get("host"))]

    async def probe(pair):
        t, parsed = pair
        nzb_url = usenet_urls.get(t.info_hash, ("", "", -1))[1]
        try:
            files = await fetch_nzb(client, nzb_url)
            v = pick_video(files)
            if not v or not v.segments:
                return pair, -1
            mids = (v.segments[0].msg_id, v.segments[-1].msg_id)
            for orig_idx, pool in pools:
                if all((await pool.stat(m)) is not False for m in mids):
                    return pair, orig_idx
            return pair, -1
        except (httpx.HTTPError, RuntimeError, ValueError):
            return pair, -1

    async def _bprobe(pair):
        async with _SCRAPE_SEM:
            return await probe(pair)
    results = await asyncio.gather(
        *(_bprobe(pair) for pair in nzb_kept), return_exceptions=True)
    dead = set()
    for r in results:
        if not isinstance(r, tuple):
            continue
        (t, parsed), pidx = r
        if pidx < 0:
            dead.add(t.info_hash)
        else:
            badge, link, _ = usenet_urls[t.info_hash]
            usenet_urls[t.info_hash] = (badge, link, pidx)
    if dead:
        kept_usenet[:] = [(t, p) for t, p in kept_usenet
                          if t.info_hash not in dead]


def _result_key(config: UserConfig, media_type: str, video_id: str, secret: str) -> str:
    # the settings are part of the key: a saved change shows at once
    return cache_key(secret or "default", media_type, video_id, config.model_dump_json(
        exclude={"prepareNextEpisode", "forceCacheNextEpisode"}))


# what each answer was made of, for picking the next episode's result to cache
_RUNS = TTLCache(ttl=15 * 60, maxsize=512)
_FORCED = TTLCache(ttl=3600, maxsize=4096)


_DIRECT_MAKERS = {
    "kimcartoon": (lambda s: KimCartoonScraper(s.kimcartoon_url), "KC"),
    "wcotv": (lambda s: WCOTvScraper(s.wcotv_url), "WCO"),
    "anipm": (lambda s: AniPMScraper(s.anipm_url), "APM"),
    "miruro": (lambda s: MiruroScraper(s.miruro_url), "MIR"),
    "atlantic": (lambda s: AtlanticScraper(), "ATL"),
    "hdhub": (lambda s: HdHubScraper("hdhub", hdhub_url(s.hdhub_url), reads_kitsu=False),
              "HDH"),
    **{n: ((lambda s, n=n: runner_scraper(n, s.providers_url)), short)
       for n, (_, short) in RUNNER.items()},
    **{n: ((lambda s, n=n: StreamHubScraper(n)), badge)
       for n, (_, badge, _lang) in STREAMHUB.items()},
    # these StreamHub returns nothing for: read directly
    **{n: ((lambda s, n=n: site_reader(n)), STREAMHUB[n][1]) for n in READERS},
}
_DIRECT_SOURCES = tuple(_DIRECT_MAKERS)
# asked even when torrents already fill the list
_ALWAYS_ASKED = {*STREAMHUB, "atlantic", "cinejoy", "hdhub"}
# direct sources whose links come with the headers they need
_HEADER_SOURCES = {"HDH", "ATL", *(short for _, short in RUNNER.values()),
                   *(badge for _, badge, _lang in STREAMHUB.values())}
_SOON = 2.0         # seconds of searching before "enough to fill the list" will do
_DIRECT_TASKS = TTLCache(ttl=600, maxsize=512)


def _direct_search(src_key, make, query, media_type, imdb_id, season, episode,
                   timeout, headers) -> asyncio.Task:
    """One direct-link source's search, shared by both passes of a request
    (and by repeats within ten minutes). It has its own client, as it can
    outlive the request that started it."""
    key = (src_key, query, media_type, imdb_id, season, episode)
    task = _DIRECT_TASKS.get(key)
    if task is None or (task.done() and (task.cancelled() or task.exception()
                                         # CineJoy's helper fails often: ask again
                                         or src_key in ("cinejoy", "hdhub") and not task.result())):
        async def run():
            async with httpx.AsyncClient(timeout=timeout, headers=headers,
                                         follow_redirects=False) as c:
                # the runner's sources can need 15s; the list doesn't wait that
                # long, but the next opening finds what they brought
                return await asyncio.wait_for(make(get_settings()).search(
                    c, query, media_type, imdb_id, season, episode),
                    30.0 if src_key in RUNNER or src_key == "hdhub" else 8.0)
        task = asyncio.ensure_future(run())
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        _DIRECT_TASKS.put(key, task)
    return task


def _hold(task: asyncio.Task) -> asyncio.Task:
    """Marks that a request may still want this search's answer."""
    task.wanted = getattr(task, "wanted", 0) + 1
    return task


def _let_go(tasks: list[asyncio.Task]) -> None:
    """The list is full without them: stop the searches nobody else wants."""
    for task in tasks:
        task.wanted -= 1
        if task.wanted <= 0 and not task.done():
            task.cancel()


def _with_origin(headers: dict) -> dict:
    """Origin beside Referer, for the same site."""
    names = {k.lower(): k for k in headers}
    if "referer" not in names or "origin" in names:
        return headers
    u = urlsplit(str(headers[names["referer"]]))
    return {**headers, "Origin": f"{u.scheme}://{u.netloc}"} \
        if u.scheme in ("http", "https") and u.netloc else headers


async def _plex_stream(media_type: str, video_id: str) -> dict | None:
    """A link to the title on Plex, when it is free there."""
    parts = video_id.split(":")
    if not re.fullmatch(r"tt\d+", parts[0]) or media_type not in ("movie", "series"):
        return None
    meta = await get_meta(_shared_client(), media_type, parts[0])
    if not meta or adult_request(meta.genres):
        return None
    numbers = [int(x) for x in parts[1:3] if x.isdigit()]
    if media_type == "series" and len(numbers) != 2:
        return None
    url = await plex_free_link(media_type, [meta.name, *meta.aliases[:2]], meta.year,
                               *(numbers if media_type == "series" else ()))
    return url and {"name": "InfiniTerra\nPlex free DS",
                    "title": "▶ Watch free on Plex (with ads)\nOpens Plex's own player",
                    "externalUrl": url}


def _ds_name(name: str) -> str:
    """Every direct stream's label ends in DS, whatever else it says."""
    name = name.rstrip()
    return name if re.search(r"(?:^|\s)DS$", name) else f"{name} DS"


_CARTOON_SITES = ("wcotv", "kimcartoon")


def _wrong_kind(source: str, meta, is_anime: bool) -> bool:
    """A cartoon site asked for a live-action show answers with a cartoon of
    the same name (C.O.P.S. for Cops)."""
    genres = [g.lower() for g in getattr(meta, "genres", None) or []]
    return source in _CARTOON_SITES and not is_anime and bool(genres) \
        and "animation" not in genres


async def get_streams(config: UserConfig, media_type: str, video_id: str,
                      secret: str = "", ttl: float | None = None,
                      direct: bool = False) -> list[dict]:
    plex = asyncio.ensure_future(_plex_stream(media_type, video_id)) \
        if "plex" in config.providers and not direct else None
    # the user's own files: looked up outside every shared cache
    own = asyncio.ensure_future(febbox.streams(config, media_type, video_id, secret)) \
        if "febbox" in config.providers and not direct else None
    streams = await _get_streams(config, media_type, video_id, secret, ttl, direct)
    if plex:        # a full list takes no direct streams, Plex's link included
        limit = config.filter_config().resultLimits.global_
        if limit and sum("url" in s or "infoHash" in s for s in streams) >= limit:
            plex.cancel()
            plex = None
    if not direct:      # the outer call: mark (or keep) what a browser plays
        streams = await sort_out(streams, config.directOnly and not config.emitRawStreams)
    if plex:
        try:
            entry = await asyncio.wait_for(plex, 5.0)
        except Exception:       # an extra: never costs the other results
            entry = None
        if entry:
            playable = any("url" in s or "infoHash" in s for s in streams)
            streams = [*streams, entry] if playable else [entry, *streams]
    if own:
        try:
            mine = await asyncio.wait_for(own, 10.0)
        except Exception as e:      # never costs the other results
            log.warning("FebBox: %s", type(e).__name__)
            mine = []
        streams = [*mine, *streams]
    return streams


async def _get_streams(config: UserConfig, media_type: str, video_id: str,
                       secret: str = "", ttl: float | None = None,
                       direct: bool = False) -> list[dict]:
    """The results for one title. `direct` also asks the direct-link sources,
    which are otherwise asked only when the torrents fall short."""
    only_direct = config.directOnly and not config.emitRawStreams
    if only_direct:     # nothing that needs an account, and no torrents
        config = config.model_copy(update={
            "debridServices": [], "usenetServices": [], "nntpProviders": [],
            "newznabIndexers": [], "addonSources": [], "indexerManager": None,
            "enableTorrent": False, "p2pFallback": None})
    ck = _result_key(config, media_type, video_id, secret)
    cached = stream_cache.get(ck)
    if cached is not None:
        return cached
    t_start = time.monotonic()
    problems: list[tuple[str, str]] = []
    src_time: dict[str, float] = {}
    src_failed: set[str] = set()
    src_cut: set[str] = set()
    stop_reason = ""
    direct_ran = False
    found_hashes: set = set()
    unmatched = 0
    early = None

    m = _RE_VIDEO_ID.match(video_id)
    if not m:
        return []
    raw_id = m.group(1)
    is_anime = ":" in raw_id
    anime_num = None
    if is_anime:
        anime_num = int(raw_id.split(":")[1])
        imdb_id = raw_id
        season = None
        episode = int(m.group(2)) if m.group(2) else None
    else:
        imdb_id = raw_id
        season = int(m.group(2)) if m.group(2) else None
        episode = int(m.group(3)) if m.group(3) else None

    timeout = httpx.Timeout(get_settings().http_timeout)
    headers = {"User-Agent": get_settings().http_user_agent}
    async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=False) as client:
        if raw_id.startswith("anilist:"):
            meta = await get_anilist_meta(client, anime_num)
        elif is_anime:
            meta = await get_kitsu_meta(client, anime_num)
        else:
            meta = await get_meta(client, media_type, imdb_id)
        if not meta or adult_request(meta.genres):
            return []           # adult titles are not searched at all

        scrapers = [] if only_direct else \
            [s for s in _build_scrapers(config) if media_type in s.supports]
        if is_anime:
            queries = [meta.name] + meta.aliases[1:2]
        else:
            queries = _queries(meta, season, episode)
        names = [meta.name] + meta.aliases
        # regional sources are also asked in their own language (TMDB titles),
        # and results under those titles count as this film or show
        match_names = [meta.name]
        local_task = None
        # every language's title of a film, to judge what addons file under it
        titles_task = asyncio.ensure_future(all_titles(client, str(imdb_id or ""))) \
            if media_type in ("movie", "series") and not is_anime else None
        film_titles: list[str] = []
        if not is_anime and str(imdb_id or "").startswith("tt"):
            from .metadata.localized import SOURCE_LANGS, local_names
            regional = [n for n in config.providers if n in SOURCE_LANGS]
            if regional:
                local_task = asyncio.ensure_future(
                    local_names(client, imdb_id, media_type, meta.name, regional))
        entry_is_long = not meta.episodes or len(meta.episodes) > _LONG_ENTRY
        entry_names_season = any(_SEASON_HINT.search(n) for n in names)

        fc = await sync.resolve(client, config.filter_config())
        req = lookups.basic_request(meta, media_type, season, episode, is_anime)
        looking = asyncio.ensure_future(lookups.complete(
            client, fc, meta, lookups.basic_request(meta, media_type, season, episode, is_anime)))
        probing = asyncio.ensure_future(
            lookups.media_versions(client, meta, season, episode)) if fc.enableMediaInfo else None
        early = _Prefilter(fc, req)
        year = fc.yearMatching
        year_tolerance = max(1, year.tolerance if year.enabled else 1)

        # what was asked for, so a title or episode name is not read as adult
        def _asked() -> list:
            return [*match_names, *(names if is_anime else []),
                    (getattr(meta, "episode_info", {}) or {}).get((season, episode), ("",))[0]]

        trailers: set[str] = set()      # torrents that are not the thing itself

        def _filter(torrents: list[Torrent]) -> list[tuple[Torrent, object]]:
            dedup: dict[tuple, Torrent] = {}
            for t in torrents:
                if not t.info_hash:
                    continue
                key = (t.provider, t.info_hash, t.file_idx)
                cur = dedup.get(key)
                if not cur or (t.seeders or 0) > (cur.seeders or 0):
                    dedup[key] = t
            # porn by the source's own label, or by name under any source
            block(t.info_hash for t in dedup.values() if t.adult)
            # one source naming the bait condemns the torrent for all of them
            mark_unsafe({t.info_hash for t in torrents
                         if any(map(is_bait, (t.title, t.filename, t.folder)))})
            # likewise one source saying these are trailers
            if not is_trailer(meta.name):
                trailers.update(t.info_hash for t in torrents
                                if any(map(is_trailer, (t.title, t.filename))))
            names_adult = {t.info_hash for t in dedup.values()
                           if is_adult((t.title, t.folder, t.filename), _asked())}
            kept: list[tuple[Torrent, object]] = []
            for t in dedup.values():
                if t.info_hash in names_adult or t.info_hash in trailers or blocked(t.info_hash):
                    continue
                if unsafe(t.info_hash):
                    continue
                if t.tracker in NAME_SEARCHED:
                    p = _parse_cached('anime' if is_anime else 'title', t.title)
                    # a kitsu or anilist entry is one season already
                    ok = same_show(t.title, names if is_anime else match_names,
                                   None if is_anime else season)
                elif is_anime:
                    p = _parse_cached('anime', t.title)
                    ok = t.trusted or any(
                        title_matches(p.title or t.title, n)
                        and starts_with_title(p.title or t.title, n) for n in names)
                    if ok and episode is not None and not t.trusted:
                        ok = p.has_episode(episode)
                    if ok and episode is not None and not t.trusted \
                            and (p.season or 0) > 1 and entry_is_long \
                            and not entry_names_season:
                        ok = False
                    if ok and meta.year:
                        ym = _YEAR.search(t.title)
                        if ym and abs(int(ym.group(0)) - meta.year) > 1:
                            ok = False
                else:
                    p = _parse_cached('title', t.title)
                    ok = t.trusted or any(
                        movie_matches(p, n, meta.year, tol=year_tolerance)
                        if media_type == "movie"
                        else episode_matches(p, n, season or 1, episode or 1)
                        for n in match_names)
                    if ok and media_type != "movie" and meta.year and p.year \
                            and not (p.seasons or p.episodes) \
                            and abs(p.year - meta.year) > 1:
                        ok = False
                if ok and t.trusted and media_type == "movie" and t.tracker not in _DIRECT:
                    ok = filed_film(t.title, t.filename, t.file_idx,
                                    [*names, *match_names, *film_titles], meta.year)
                # a direct source naming its file: that has to be this film too
                named = _NAMED_FILE.search(t.title) if ok and t.tracker in _DIRECT else None
                if named and media_type == "movie":
                    ok = filed_film(named[1], named[1], None,
                                    [*names, *match_names, *film_titles], meta.year)
                elif named and not is_anime:
                    ok = not another_show(named[1], [*names, *match_names])
                # a TV episode: the show's exact name, whoever found it
                if ok and media_type == "series" and not is_anime:
                    file = t.filename if t.tracker not in _DIRECT \
                        else (named[1] if named else None)
                    ok = not other_series(
                        t.title, file, [*names, *match_names, *film_titles],
                        meta.year, getattr(meta, "country", None), season)
                # and the file a relay link really plays, whatever it is called
                if ok and media_type == "series" and not is_anime and t.tracker in _DIRECT:
                    ok = not other_file(t.magnet or "", [*names, *match_names, *film_titles])
                if ok and not is_anime and "hdhub" in (t.tracker or ""):
                    ok = not another_heading(t.title, [*names, *match_names])
                if not ok:
                    continue
                kept.append((t, p))
            return kept

        if titles_task:
            film_titles.extend(await titles_task)
        need = _needed_candidates(fc)
        _t_meta_done = time.monotonic()

        per_scraper_timeout = get_settings().http_timeout
        overall_deadline = get_settings().scrape_deadline
        if direct:
            # the fallback pass: the torrent sources already answered (cached)
            overall_deadline = min(overall_deadline, 0.5)

        async def _bounded(sc, q):
            name = getattr(sc, "provider", "") or sc.name
            began = time.monotonic()
            try:
                return await _search(sc, q)
            except asyncio.CancelledError:
                src_cut.add(name)
                raise
            except Exception:
                src_failed.add(name)
                raise
            finally:
                src_time[name] = max(src_time.get(name, 0.0), time.monotonic() - began)

        fresh_for = _freshness(meta, season, episode)
        empty_for = 10 * 60 if fresh_for <= 30 * 60 else 30 * 60

        def _key(sc, q):
            name = getattr(sc, "provider", "") or sc.name
            by = getattr(sc, "by_id", False)
            return searchcache.key_for(
                sc, q, media_type, imdb_id, season, episode,
                query_only=name in _QUERY_ONLY,
                by_id=by is True or (by == "imdb" and bool(imdb_id)))

        async def _search(sc, q):
            name = getattr(sc, "provider", "") or sc.name
            if name in pacing.LOCAL:
                # answered on this host, nothing to save
                async with _SCRAPE_SEM:
                    res = await asyncio.wait_for(
                        sc.search(client, q, media_type, imdb_id, season, episode),
                        timeout=per_scraper_timeout)
                for t in res if isinstance(res, list) else ():
                    t.provider = t.provider or name
                return res
            key = _key(sc, q)
            hit = known.get(key) if key in asked else await searchcache.cache().get(key)
            if hit is not None:
                if not hit.ok:
                    raise _SourceFailed(name)
                if not hit.fresh and key not in _INFLIGHT and pacing.spare(name):
                    _fetch(key, sc, name, q, media_type, imdb_id, season, episode,
                           fresh_for, empty_for)
                return searchcache.copies(hit.results)
            task = _INFLIGHT.get(key)
            if task is None:
                if not await pacing.take(name):
                    src_cut.add(name)
                    return []
                task = _fetch(key, sc, name, q, media_type, imdb_id, season, episode,
                              fresh_for, empty_for)
            return searchcache.copies(await asyncio.wait_for(
                asyncio.shield(task), timeout=per_scraper_timeout))

        # every source's first query first, fastest sources first (the latest
        # status checks), so the quick ones never wait behind slow ones; sources
        # that look up by ID are asked once, not once per query
        from .source_status import statuses as _statuses
        took = {r["id"]: r.get("took") or 9999 for r in _statuses()}
        local: dict[str, list[str]] = {}
        if local_task is not None:
            try:    # a week's cache answers most; a slow TMDB never holds a search up
                local = await asyncio.wait_for(asyncio.shield(local_task), 2.5)
            except Exception:
                local = {}
        for ns in local.values():
            match_names.extend(n for n in ns if n not in match_names)
        jobs = []
        for sc in scrapers:
            name = getattr(sc, "provider", "") or sc.name
            by = getattr(sc, "by_id", False)
            qs = queries[:1] if by is True or by == "imdb" and imdb_id else queries
            if local.get(name):
                from dataclasses import replace as _replace
                qs = qs + [q for n in local[name]
                           for q in _queries(_replace(meta, name=n), season, episode)
                           if q not in qs]
            jobs += [(i, took.get(name, 5000), n, sc, q) for i, q in enumerate(qs)
                     for n in [len(jobs) + i]]
        jobs.sort(key=lambda j: j[:3])
        # every answer already saved for these searches, in one read
        asked = {_key(sc, q) for *_, sc, q in jobs
                 if (getattr(sc, "provider", "") or sc.name) not in pacing.LOCAL}
        known = await searchcache.cache().get_many(list(asked))
        early_direct: list[asyncio.Task] = []
        if fc.resultLimits.global_ and not config.emitRawStreams and not direct:
            # the direct-link sources are the last fallback; when the list has a
            # size to fill, start them now in the background, so a fallback
            # pass finds their answers ready. A list that fills without them
            # stops them
            for src_key, (mk, _badge) in _DIRECT_MAKERS.items():
                if src_key in config.providers and not _wrong_kind(src_key, meta, is_anime):
                    early_direct.append(_hold(_direct_search(
                        src_key, mk, queries[-1], media_type, imdb_id,
                        season, episode, timeout, headers)))
        # with a size to fill, sources are asked a few at a time in the user's
        # order, stopping once there is enough; otherwise all at once
        by_source: dict[str, list] = {}
        for *_, sc, q in jobs:
            by_source.setdefault(getattr(sc, "provider", "") or sc.name, []).append((sc, q))
        order = _search_order(fc, list(by_source))
        batched = bool(fc.resultLimits.global_) and not config.emitRawStreams and not direct
        size = max(1, get_settings().source_batch) if batched else max(1, len(order))
        queue = [order[i:i + size] for i in range(0, len(order), size)]
        pending: set = set()
        current: set = set()        # the latest batch's searches
        asked_batches, batch_began = 0, 0.0

        def _next_batch(everything: bool = False) -> None:
            nonlocal current, asked_batches, batch_began
            names = queue.pop(0)
            while everything and queue:
                names += queue.pop(0)
            current = {asyncio.ensure_future(_bounded(sc, q))
                       for n in names for sc, q in by_source[n]}
            pending.update(current)
            asked_batches += 1
            batch_began = time.monotonic()

        if queue:
            _next_batch()
        torrents: list[Torrent] = []
        kept: list[tuple[Torrent, object]] = []
        t0 = time.monotonic()
        # after a moment, enough to fill the list is enough: the bigger budget
        # above is only worth the first seconds
        soon_at, enough_soon = _SOON, min(need, max(8, fc.resultLimits.global_ or need // 4))
        seen_count, seen_kept = -1, []      # the last filtering, to reuse

        def _kept_now() -> list:
            nonlocal seen_count, seen_kept
            if seen_count != len(torrents):
                seen_count, seen_kept = len(torrents), _filter(torrents)
            return seen_kept

        while pending or queue:
            elapsed = time.monotonic() - t0
            remaining = overall_deadline - elapsed
            if remaining <= 0:
                stop_reason = "no answer in time"
                for p in pending:
                    p.cancel()
                break
            if batched:
                # every source left still gets a turn before the deadline
                gap = min(_BATCH_WAIT, max(0.2, remaining / (len(queue) + 1)))
                waited = time.monotonic() - batch_began
                if not current & pending or waited >= gap:
                    if _enough(fc, kept, asked_batches):
                        stop_reason = "not needed, enough found"
                        for p in pending:
                            p.cancel()
                        break
                    if queue:
                        # hardly anything after three batches: a rare title, so
                        # the rest are asked together while there is time
                        _next_batch(asked_batches >= 3
                                    and len({t.info_hash for t, _ in kept}) < enough_soon * 3)
                        continue
                    if elapsed >= soon_at and len({t.info_hash for t, _ in kept}) >= enough_soon:
                        stop_reason = "not needed, enough found"
                        for p in pending:
                            p.cancel()
                        break
            elif elapsed >= soon_at and len({t.info_hash for t, _ in kept}) >= enough_soon:
                stop_reason = "not needed, enough found"
                for p in pending:
                    p.cancel()
                break
            if batched:
                if queue:
                    wait = min(remaining, max(0.02, gap - (time.monotonic() - batch_began)))
                else:
                    wait = remaining if elapsed >= soon_at else min(remaining, soon_at - elapsed)
            else:
                wait = remaining if elapsed >= soon_at else min(remaining, soon_at - elapsed)
            done, pending = await asyncio.wait(
                pending, timeout=wait,
                return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                continue
            for d in done:
                if d.cancelled():
                    continue
                res = d.result() if not d.exception() else []
                if isinstance(res, list):
                    torrents += res
            kept = [tp for tp in _kept_now() if early.ok(tp[0])]
            if not batched and len({t.info_hash for t, _ in kept}) >= need:
                stop_reason = "not needed, enough found"
                for p in pending:
                    p.cancel()
                break

        # the likeliest first, as only so many can be looked up
        place = {r.lower(): i for i, r in enumerate(fc.preferredResolutions)}
        kept.sort(key=lambda tp: (place.get(tp[1].resolution, 99),
                                  -release_score(tp[0].title),
                                  -(tp[0].seeders or 0)))
        found_enough = len(kept) >= need
        kept = _one_each(fc, kept, order)

        if kept:
            from .cometnet import get_node, remote
            if remote.remote_url():
                remote.share(imdb_id, kept, season, episode)
            node = get_node()
            if node and node.mode in ("full", "source") and node.connections:
                from .cometnet.messages import TorrentMetadata
                batch = []
                for t, _p in kept[:200]:
                    m = TorrentMetadata(
                        info_hash=t.info_hash, title=t.title,
                        size=t.size or 1, seeders=t.seeders,
                        tracker=t.tracker or "infiniterra",
                        imdb_id=imdb_id or raw_id,
                        file_index=t.file_idx, season=season, episode=episode,
                        sources=[f"dht:{t.info_hash}"],
                        contributor_id=node.identity.node_id,
                        contributor_public_key=node.identity.public_key_hex)
                    m.contributor_signature = node.identity.sign_hex(
                        m.to_signable_bytes())
                    batch.append(m)
                asyncio.create_task(node.announce(batch))

        _t_scrape_done = time.monotonic()
        found_hashes = {t.info_hash or t.title for t in torrents}
        unmatched = len(found_hashes - {t.info_hash or t.title for t, _ in _kept_now()})

        use_debrid = bool(config.debridServices) and not config.emitRawStreams
        check_seconds = 0.0
        cache_hits: dict[str, dict[str, list | None]] = {}
        svc_objs: list = []
        owned: dict[str, set[str]] = {}
        if use_debrid:
            hashes = list(dict.fromkeys(t.info_hash for t, _ in kept))[:_MAX_CHECKED]
            for entry in config.debridServices:
                try:
                    svc = build_service(entry.service, entry.apiKey, entry)
                except Exception:
                    continue
                if svc is not None:
                    svc_objs.append((entry.service, svc))

            async def _check(name, svc):
                _tcc = time.monotonic()
                gate = asyncio.Semaphore(4)

                async def batch(part):
                    async with gate:
                        try:
                            return await asyncio.wait_for(
                                svc.check_cached(client, part),
                                timeout=min(per_scraper_timeout, 5.0))
                        except Exception:
                            return {}
                res = {}
                for found in await asyncio.gather(*(
                        batch(hashes[i:i + _CHECK_BATCH])
                        for i in range(0, len(hashes), _CHECK_BATCH))):
                    res.update(found)
                if not res and getattr(svc, "cache_optional", False):
                    svc.supports_cache_check = False
                logging.getLogger("infiniterra.perf").warning(
                    "perf cachecheck %s: %.1fs hashes=%d",
                    name, time.monotonic() - _tcc, len(hashes))
                return name, res

            owning = asyncio.ensure_future(library(client, svc_objs)) if wanted(fc) else None
            keys = asyncio.ensure_future(playmode.key_problems(client, config, build_service))
            _t_check = time.monotonic()
            checks = await asyncio.gather(*(
                _check(n, s) for n, s in svc_objs if s.supports_cache_check))
            check_seconds = time.monotonic() - _t_check
            problems += await keys
            if owning:
                owned = await owning
            for name, res in checks:
                for h, files in res.items():
                    cache_hits.setdefault(h, {})[name] = files
            # a service showing its files can tell what the name didn't
            mark_unsafe(h for h, found in cache_hits.items()
                        if any(is_bait(f.name) for files in found.values() for f in files or []))
            for h, found in cache_hits.items():
                videos = [f.name for files in found.values() for f in files or []
                          if f.name and is_video(f.name)]
                if videos and all(map(is_trailer, videos)) and not is_trailer(meta.name):
                    trailers.add(h)
            kept = [(t, p) for t, p in kept
                    if not unsafe(t.info_hash) and t.info_hash not in trailers]

        usenet_urls: dict[str, tuple[str, str, int]] = {}
        direct_headers: dict[str, dict] = {}
        direct_subtitles: dict[str, list] = {}
        kept_usenet: list[tuple[Torrent, object]] = []
        nzb_services: list = []
        nzb_cached: dict[str, set[str]] = {}
        native_dead: set[str] = set()
        if not config.emitRawStreams:
            uitems: dict[str, object] = {}
            usrc: list = []
            # usenet searches find nothing when the name has a colon or the like
            uqueries = list(dict.fromkeys(q for q in map(usenet_query, queries) if q))
            for e in config.usenetServices:
                if e.service != "easynews" or not e.username or not e.password:
                    continue
                src = EasynewsSource(e.username, e.password)
                usrc += [src.search(client, q) for q in uqueries]
            for e in config.usenetServices:
                try:
                    nsvc = build_nzb_service(e)
                except ValueError as err:
                    problems.append((e.service, str(err)))
                    continue
                if nsvc is not None:
                    nzb_services.append(nsvc)
            for idx in config.newznabIndexers:
                if not idx.get("url") or not idx.get("apiKey"):
                    continue
                src = NewznabScraper(idx.get("name"), idx["url"], idx["apiKey"])
                usrc += [src.search(client, q, media_type, imdb_id)
                         for q in uqueries]
            async def _b(f):
                async with _SCRAPE_SEM:
                    return await f
            kc_results = []
            ds_tasks = []  # (badge, coro) — all providers in parallel, not serial
            # StreamHub's sites are ticked for what only they have (another
            # language), so they are asked however many torrents there are
            # with a size to fill they aren't waited for here: only once the
            # list turns out short (the second pass, below) are they asked
            ds_needed = direct or only_direct \
                or not (fc.resultLimits.global_ or found_enough)
            direct_ran = ds_needed and any(k in config.providers for k in _DIRECT_SOURCES)
            for src_key, (mk, badge) in _DIRECT_MAKERS.items():
                if src_key not in config.providers \
                        or _wrong_kind(src_key, meta, is_anime) \
                        or not (ds_needed or src_key in _ALWAYS_ASKED
                                and not fc.resultLimits.global_):
                    continue
                # these find a show by its plain name, then the episode in it
                task = _hold(_direct_search(src_key, mk, queries[-1], media_type, imdb_id,
                                            season, episode, timeout, headers))
                # with nothing else to show, worth waiting longer for them
                patience = 12.0 if only_direct else 7.0 if src_key in READERS or src_key == "hdhub" else 4.0 if src_key in _ALWAYS_ASKED else 3.0
                ds_tasks.append((badge, asyncio.wait_for(asyncio.shield(task), patience)
                                 if src_key in _ALWAYS_ASKED
                                 else _b(asyncio.wait_for(asyncio.shield(task), patience))))
            ds_results = await asyncio.gather(
                *(c for _, c in ds_tasks), return_exceptions=True)
            # PixelDrain links: dead ones out, the rest named by their file
            checked = await asyncio.gather(
                *(pixeldrain.check(client, r) for r in ds_results if isinstance(r, list)))
            checked = iter(checked)
            ds_results = [next(checked) if isinstance(r, list) else r for r in ds_results]
            for (badge, _c), res in zip(ds_tasks, ds_results):
                for res in [res]:
                    if isinstance(res, list):
                        for t in res:
                            t.provider = t.provider or t.tracker
                            if t.magnet:
                                h = t.info_hash
                                usenet_urls[h] = (badge, t.magnet, 0)
                                if getattr(t, "proxy_headers", None):
                                    direct_headers[h] = t.proxy_headers
                                if getattr(t, "subtitles", None):
                                    direct_subtitles[h] = t.subtitles
                                kc_results.append(t)
            refused: dict[str, str] = {}
            for res in await asyncio.gather(*(_b(f) for f in usrc),
                                            return_exceptions=True):
                if isinstance(res, UsenetRefused):
                    refused.setdefault(res.source, res.message)
                for it in res if isinstance(res, list) else []:
                    uitems[(it.source, it.title)] = it
            if uitems:
                import hashlib
                pseudo = []
                for it in uitems.values():
                    h = hashlib.sha1(it.url.encode()).hexdigest()
                    badge = "EN" if it.source == "easynews" else "NZB"
                    usenet_urls[h] = (badge, it.url, 0)
                    pseudo.append(Torrent(info_hash=h, title=it.title,
                                          size=it.size, seeders=None,
                                          tracker=it.source, provider=it.source,
                                          posted=it.posted))
                pseudo = [t for t in pseudo if t.info_hash]
                kept_usenet = _filter(pseudo + kc_results)
            elif kc_results:
                kept_usenet = _filter(kc_results)
            problems += list(refused.items())
            # usenet and direct-link results that were another title or episode
            looked_at = (pseudo if uitems else []) + kc_results
            unmatched += len({t.info_hash for t in looked_at if t.info_hash}
                             - {t.info_hash for t, _ in kept_usenet})
            if config.nntpProviders and kept_usenet:
                nzb_kept = [(t, p) for t, p in kept_usenet
                            if usenet_urls.get(t.info_hash, ("", "", 0))[0] == "NZB"]
                everything = list(kept_usenet)
                await _filter_available(client, config, nzb_kept, usenet_urls,
                                        kept_usenet)
                if nzb_services:
                    # missing on the user's own providers says nothing about
                    # what a service can fetch
                    native_dead = {t.info_hash for t, _ in everything} - {
                        t.info_hash for t, _ in kept_usenet}
                    kept_usenet = everything
            nzb_links = [usenet_urls[t.info_hash][1] for t, _ in kept_usenet
                         if usenet_urls[t.info_hash][0] == "NZB"]

            async def _nzb_check(nsvc):
                try:
                    return await asyncio.wait_for(
                        nsvc.cached(client, nzb_links), timeout=5.0)
                except Exception:
                    return set()
            if nzb_links and nzb_services:
                for nsvc, hit in zip(nzb_services, await asyncio.gather(
                        *(_nzb_check(x) for x in nzb_services))):
                    nzb_cached[nsvc.name] = hit

    base = get_settings().base_url.rstrip("/")
    qp = []
    if season is not None:
        qp.append(f"s={season}")
    if episode is not None:
        qp.append(f"e={episode}")
    qp.append(f"v={video_id}")
    qs = "?" + "&".join(qp)

    from .crypto import sig as _csig

    def sigv(svc_name, h, idx, s, e, v):
        return _csig(cache_key(secret)[:16], svc_name, h,
                     str(idx), str(s), str(e), str(v))

    def _meta(t, p):
        d = f"👤 {t.seeders if t.seeders is not None else 'Unknown'} 💾 {_fmt_size(t.size)} ⚙️ {t.tracker}"
        h = {
            "bingeGroup": f"infiniterra-{p.resolution}",
            "filename": t.title,
            **({"videoSize": t.size} if t.size else {}),
        }
        return d, h

    top = {}

    def fmt(t, p, stype, svc_short="", svc_name="", cached=False, s=None):
        """User formatter templates — returns (name, title) or None."""
        if not (config.formatName or config.formatTitle):
            return None
        if s is None:
            s = _candidate(t, "x", stype)
        over = {"addon": {"name": "InfiniTerra"},
                **({"stream": {"preloading": True}} if s.id in preload_ids else {})}
        # direct-stream sources carry no resolution concept — present as "DS"
        if not s.file.resolution and t.tracker in _DIRECT:
            over["stream"] = {**over.get("stream", {}), "resolution": "DS"}
        sid = s.service or (svc_name if svc_name not in ("", "usenet") else None)
        pv = build_value(s, req=req, cfg=fc, overrides=over,
                         service={"id": sid, "shortName": svc_short, "name": svc_name,
                                  "cached": cached} if sid else None,
                         max_regex=top.get("regex"), max_se=top.get("se"))
        return (frender(config.formatName, pv),
                frender(config.formatTitle, pv))

    def _nzb_service_stream(nsvc, t, p, link, ready, s):
        from .crypto import encrypt_config
        tok = base64.urlsafe_b64encode(json.dumps({
            "eu": encrypt_config(link), "n": nsvc.name, "t": t.title,
            "s": season, "e": episode,
            "sig": _csig(cache_key(secret)[:16], "nzbsvc", nsvc.name, link,
                         t.title, season, episode),
        }).encode()).decode().rstrip("=")
        detail, hints = _meta(t, p)
        f = fmt(t, p, "usenet", nsvc.short, nsvc.name, ready, s) or (None, None)
        mark = "⚡" if ready else "⏳"
        return {
            "name": f[0] or f"InfiniTerra\n[{mark}{nsvc.short} NZB] {p.resolution}",
            "title": f[1] or f"{t.title}\n{detail}",
            "url": f"{base}/{secret}/playback/nzbsvc/{tok}",
            "behaviorHints": hints,
        }

    candidates: list[Stream] = []

    def add(t, p, kind, service=None, cached=None, inside=None, **payload):
        candidates.append(_candidate(
            t, f"{len(candidates)}", kind, service, cached, inside,
            {"t": t, "p": p, "inside": inside, **payload}))

    checked = set(hashes) if use_debrid else set()
    listed_only = _listed_only(torrents)
    for svc_name, svc in svc_objs:
        for t, p in kept:
            hits = cache_hits.get(t.info_hash) or {}
            if svc.supports_cache_check and t.info_hash not in checked:
                continue
            ready = svc_name in hits
            if t.info_hash in listed_only and not (
                    (ready and svc.supports_cache_check)
                    or t.info_hash in owned.get(svc_name, ())):
                continue
            if ready and only_archives(hits[svc_name]):
                continue        # cached only as a zip: it would never play
            inside = None
            if ready and hits[svc_name]:
                inside = pick_file(hits[svc_name], t.file_idx, season, episode)
                if inside is None and lacks_episode(hits[svc_name], season, episode, t.title):
                    continue        # a pack without the episode that was asked for
            mine = t.info_hash in owned.get(svc_name, ())
            add(t, p, "debrid", svc_name,
                ready or mine if svc.supports_cache_check else mine or None, inside, svc=svc)
            candidates[-1].library = mine
    for t, p in kept_usenet:
        source, link, _ = usenet_urls[t.info_hash]
        if source == "NZB":
            for nsvc in nzb_services:
                add(t, p, "usenet", nsvc.name, link in nzb_cached.get(nsvc.name, ()), nsvc=nsvc)
            if config.nntpProviders and t.info_hash not in native_dead:
                add(t, p, "usenet", "nntp", True)
            elif not config.nntpProviders and not nzb_services:
                add(t, p, "stremio-usenet")
        elif source == "EN":
            add(t, p, "usenet", "easynews", True)
        else:
            add(t, p, "http")
        for s in candidates[-len(nzb_services) - 1:]:
            if s.payload["t"] is t and source == "NZB":
                s.nzb_url = link
    paid = use_debrid or bool(config.usenetServices or config.nntpProviders
                              or config.newznabIndexers)
    if config.p2pFallback is None:
        want_p2p = config.emitRawStreams or config.enableTorrent or not use_debrid
    else:
        want_p2p = (config.emitRawStreams or not paid or config.enableTorrent
                    or config.p2pFallback)
    # P2P only for searches where nothing paid is left after filtering
    p2p_fallback = (config.p2pFallback is True and paid and not config.emitRawStreams
                    and not config.enableTorrent)
    if want_p2p and not only_direct:
        for t, p in kept:
            if t.info_hash not in listed_only:
                add(t, p, "p2p")

    # again on the finished list: a debrid service can name the file inside
    asked_titles = _asked()
    candidates = [c for c in candidates
                  if not is_adult((c.filename, c.folder), asked_titles)]

    req = await looking
    if probing:
        lookups.apply_media_info(candidates, await probing)
    service_order = [e.service for e in config.debridServices] + [
        e.service for e in config.usenetServices if e.service != "easynews"] + [
        "nntp", "easynews"]
    source_order = [*fc.sourceOrder, *config.providers, *(a.get("name") for a in config.addonSources),
                    *([config.indexerManager.type] if config.indexerManager else []),
                    *(i.get("name") or "newznab" for i in config.newznabIndexers), "easynews"]
    from .source_status import statuses
    health = {r["id"]: bool(r.get("ok")) for r in statuses()}
    _t_engine = time.monotonic()
    if p2p_fallback:
        chosen, judge = await asyncio.to_thread(
            engine.run, fc, req, [c for c in candidates if c.type != "p2p"],
            service_order, source_order, health)
        if not any(c.type != "http" for c in chosen):
            chosen, judge = await asyncio.to_thread(
                engine.run, fc, req, candidates, service_order, source_order, health)
    else:
        chosen, judge = await asyncio.to_thread(
            engine.run, fc, req, candidates, service_order, source_order, health)
    engine_seconds = time.monotonic() - _t_engine
    # direct links are the last fallback: when the list still isn't full and
    # they weren't asked, ask them too (the other sources answer from cache)
    if not direct and not direct_ran and not config.emitRawStreams \
            and fc.resultLimits.global_ and len(chosen) < fc.resultLimits.global_ \
            and any(k in config.providers for k in _DIRECT_SOURCES):
        return await get_streams(config, media_type, video_id, secret, ttl, direct=True)
    full = bool(fc.resultLimits.global_) and len(chosen) >= fc.resultLimits.global_
    if full and not direct:
        _let_go(early_direct)

    # results to resolve in the background now, so they start at once
    preloading: list[Stream] = []
    pre = config.preloadStreams
    if pre.enabled and chosen:
        try:
            picked = judge.selector().select(chosen, pre.selector or DEFAULT_PRELOAD_SELECTOR)
        except Exception as err:
            picked = []
            problems.append(("Preload", f"the selector didn't work: {err}"))
        preloading = [x for x in picked if x.type == "debrid" and x.service][
            :1 if pre.singleStream else 5]
    preload_ids = {x.id for x in preloading}

    def _debrid_stream(s: Stream, t, p, svc, inside) -> dict:
        idx = "auto"
        if t.file_idx is not None:
            idx = str(t.file_idx)
        elif s.cached and inside and inside.file_id is not None:
            idx = str(inside.file_id)
        detail, hints = _meta(t, p)
        mark, suffix = ("⚡", "+") if s.cached else ("⏳", "")
        f = fmt(t, p, "debrid", svc.short, s.service, bool(s.cached), s) or (None, None)
        return {
            "name": f[0] or f"InfiniTerra\n[{mark}{svc.short}{suffix}] {p.resolution}",
            "title": f[1] or f"{t.title}\n{detail}",
            "url": f"{base}/{secret}/playback/{s.service}/{t.info_hash}/{idx}{qs}"
                   f"&sig={sigv(s.service, t.info_hash, idx, season, episode, video_id)}",
            "behaviorHints": hints,
        }

    def _token(**values) -> str:
        return base64.urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip("=")

    def _direct_stream(s: Stream, t, p) -> dict:
        """Easynews, our own usenet playback, raw NZBs and plain video links."""
        from .crypto import encrypt_config
        source, link, pidx = usenet_urls[t.info_hash]
        detail, hints = _meta(t, p)
        url = link
        if s.service == "nntp":
            url = f"{base}/{secret}/playback/nzb/" + _token(
                eu=encrypt_config(link), p=pidx, f=None, s=season, e=episode,
                sig=sigv("nzb", link, pidx, season, episode, None))
        elif source in ("KC", "WCO", "APM", "MIR") or t.tracker in READERS:
            url = f"{base}/{secret}/playback/direct/" + _token(
                eu=encrypt_config(link), sig=_csig(cache_key(secret)[:16], "direct", link))
        elif source == "EN":
            url = f"{base}/{secret}/playback/easy/" + _token(
                eu=encrypt_config(link), sig=_csig(cache_key(secret)[:16], "easy", link))
        f = fmt(t, p, "usenet", source, "usenet", True, s) or (None, None)
        res = "DS" if p.resolution == "unknown" and s.type == "http" else p.resolution
        out = {"name": f[0] or f"InfiniTerra\n[⚡{source}] {res}",
               "title": f[1] or f"{t.title}\n{detail}", "url": url, "behaviorHints": hints}
        if source == "NZB":
            out["nzbUrl"] = link
        if s.type == "http":
            out["name"] = _ds_name(out["name"])
        # the headers a direct link needs (Referer and such), from the addon
        headers = direct_headers.get(t.info_hash) if source in _HEADER_SOURCES else None
        if source == "WCO":
            # none: its video link is made for the player's own name at play
            # time (resolve_wco), so the player opens it itself, unproxied
            headers = None
        if source == "KC":
            # APM's player addresses must be opened directly: going through
            # Stremio's own server trips Cloudflare there
            headers = {"Referer": "https://megaplay.buzz/",
                       "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
        if source == "MIR":
            # the headers its stream servers need ride in the link itself
            headers = {**miruro_headers(link),
                       "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        if headers:
            if url.startswith(f"{base}/"):
                # a link through this server: the player opens it directly
                out["behaviorHints"] = {**hints, "proxyHeaders": {"request": headers}}
            else:
                # Stremio sends these through its own local proxy, which it
                # only does for a stream marked notWebReady
                out["behaviorHints"] = {**hints, "notWebReady": True,
                                        "proxyHeaders": {"request": _with_origin(headers)}}
        if direct_subtitles.get(t.info_hash):
            out["subtitles"] = direct_subtitles[t.info_hash]
        return out

    def _p2p_stream(s: Stream, t, p) -> dict:
        detail, hints = _meta(t, p)
        f = fmt(t, p, "p2p", s=s) or (None, None)
        return {
            "name": f[0] or f"InfiniTerra\n{p.resolution}",
            "title": f[1] or f"{t.title}\n{detail}",
            "infoHash": t.info_hash,
            **({"fileIdx": t.file_idx} if t.file_idx is not None else {}),
            "sources": [f"dht:{t.info_hash}"] + [f"tracker:{tr}" for tr in _TRACKERS],
            "behaviorHints": {**hints, "notWebReady": True, "seeders": t.seeders,
                              "indexer": t.tracker or ""},
        }

    streams = []
    if judge.blocked and fc.digitalReleaseFilter.showInfoOnFilter:
        streams.append({"name": "InfiniTerra\nNot out yet", "title": judge.blocked,
                        "externalUrl": base})
    top["regex"] = max((x.regex_score for x in chosen if x.regex_score is not None), default=None)
    top["se"] = max((x.expr_score for x in chosen if x.expr_score is not None), default=None)
    shown = 0
    for s in chosen:
        t, p = s.payload["t"], s.payload["p"]
        if s.type == "debrid":
            st = _debrid_stream(s, t, p, s.payload["svc"], s.payload["inside"])
        elif "nsvc" in s.payload:
            st = _nzb_service_stream(
                s.payload["nsvc"], t, p, usenet_urls[t.info_hash][1], s.cached, s)
        elif s.type == "p2p":
            st = _p2p_stream(s, t, p)
        else:
            st = _direct_stream(s, t, p)
        # say which version this is, unless the user's formatter already does
        if "stream.edition" not in f"{config.formatName}{config.formatTitle}":
            version = version_label((t.title, s.filename, s.folder), _asked())
            if version:
                st["title"] = f"🎬 {version}\n{st.get('title') or ''}"
        hints = st.setdefault("behaviorHints", {})
        group = playmode.binge_group(s, shown, config.autoPlay)
        if group:
            hints["bingeGroup"] = group
        else:
            hints.pop("bingeGroup", None)
        streams.append(st)
        shown += 1
        if config.externalDownloads:
            dl = playmode.download_stream(st)
            if dl:
                streams.append(dl)

    # what found what, what removed what, and how long it took
    sources: dict[str, dict] = {}
    seen_found: set[tuple] = set()
    for c in candidates:
        key = (c.addon_id, c.info_hash or c.filename)
        if key not in seen_found:
            seen_found.add(key)
            sources.setdefault(c.addon_id or "?", {})["found"] = \
                sources.get(c.addon_id or "?", {}).get("found", 0) + 1
    for c in chosen:
        v = sources.setdefault(c.addon_id or "?", {})
        v["shown"] = v.get("shown", 0) + 1
    for name in set(src_time) | src_failed | src_cut:
        v = sources.setdefault(name, {})
        v["seconds"] = src_time.get(name)
        v["failed"] = name in src_failed
        v["late"] = name in src_cut and stop_reason == "no answer in time"
    removed = dict(judge.removed)
    if early is not None:       # the ones judged by name before the debrid check
        for k, n in early.test.removed.items():
            removed[k] = removed.get(k, 0) + n
    finished = time.monotonic()
    timing = {"📝 Title details": _t_meta_done - t_start,
              "📥 Sources": _t_scrape_done - _t_meta_done,
              "⚡ Debrid cache check": check_seconds,
              "🔍 Filter, sort and limit": engine_seconds,
              "Total": finished - t_start}
    stats, forced = playmode.statistics(
        config.statistics, kept=len(chosen), removed=removed, sources=sources,
        timing=timing, unmatched=unmatched)
    stat_streams = [playmode.info_stream(title, text, f"{base}/configure") for title, text in stats]
    if not found_hashes and not candidates and config.statistics.showFilterStatsOnNoStreams:
        stat_streams.append(playmode.info_stream(
            "🔍 No results", "None of your sources found anything for this title."
            + (f"\nSome sources gave {stop_reason}." if stop_reason == "no answer in time" else ""),
            f"{base}/configure"))
    if config.statistics.position == "top":
        streams[:0] = stat_streams
    else:
        streams += stat_streams
    if problems and not config.hideErrors:
        streams += [playmode.error_stream(name, text, f"{base}/configure") for name, text in problems]

    if preloading:
        asyncio.create_task(playmode.preload(config, secret, [
            (x.service, x.payload["t"].info_hash,
             x.payload["t"].file_idx if x.payload["t"].file_idx is not None else None,
             season, episode) for x in preloading]))
    logging.getLogger("infiniterra.perf").info(
        "perf %s %s: scrape=%.1fs rest=%.1fs candidates=%d streams=%d", media_type, video_id,
        _t_scrape_done - _t_meta_done, time.monotonic() - _t_scrape_done, len(candidates),
        len(streams))
    # CineJoy can finish after the list has gone out: don't keep a list without
    # it, so opening the title again shows what it brought
    for slow in () if full else ("cinejoy", "hdhub"):
        late = _DIRECT_TASKS.get((slow, queries[-1], media_type, imdb_id, season, episode))
        if late is not None and (not late.done() or late.cancelled() or late.exception()
                                 or not late.result()):
            ttl = 20
    stream_cache.put(ck, streams, ttl)
    _RUNS.put(ck, (chosen, fc, req), ttl)

    if media_type == "series" and config.prepareNextEpisode:
        nxt = _next_video_id(meta, imdb_id, season, episode, is_anime)
        if nxt:
            cfg = config.model_copy(
                update={"prepareNextEpisode": False, "forceCacheNextEpisode": False}
            )
            # kept for three hours, so it is still there when the episode ends
            asyncio.create_task(get_streams(cfg, media_type, nxt, secret, ttl=3 * 3600))

    return streams


def _next_video_id(meta: MetaInfo, raw_id: str, season, episode, is_anime) -> str | None:
    """Compute the next episode's Stremio video id from meta.episodes."""
    if is_anime:
        if episode is not None and (1, episode + 1) in meta.episodes:
            return f"{raw_id}:{episode + 1}"
        return None
    if season is None or episode is None or not meta.episodes:
        return None
    try:
        idx = meta.episodes.index((season, episode))
    except ValueError:
        return None
    if idx + 1 >= len(meta.episodes):
        return None
    ns, ne = meta.episodes[idx + 1]
    return f"{raw_id}:{ns}:{ne}"


async def force_next_episode(client, config: UserConfig, media_type: str,
                             video_id: str, secret: str):
    """At play time, add the next episode's chosen result to the debrid
    service, so it is ready by the time the person reaches it. Which result
    is the person's pre-cache selector's choice (AIOStreams' default: the
    uncached ones, when none is cached). The search for it ignores "exclude
    uncached", as AIOStreams' does. Fire-and-forget — never raises."""
    try:
        m = _RE_VIDEO_ID.match(video_id)
        if not m:
            return
        raw_id = m.group(1)
        is_anime = not raw_id.startswith("tt")
        if raw_id.startswith("anilist:"):
            meta = await get_anilist_meta(client, int(raw_id.split(":")[1]))
        elif is_anime:
            meta = await get_kitsu_meta(client, int(raw_id.split(":")[1]))
        else:
            meta = await get_meta(client, media_type, raw_id)
        if is_anime:
            season, episode = None, int(m.group(2)) if m.group(2) else None
        else:
            season = int(m.group(2)) if m.group(2) else None
            episode = int(m.group(3)) if m.group(3) else None
        if not meta:
            return
        nxt = _next_video_id(meta, raw_id, season, episode, is_anime)
        if not nxt or _FORCED.get((secret, nxt)):
            return
        _FORCED[(secret, nxt)] = True
        fc = config.filter_config().model_copy(update={
            "excludeUncached": False, "excludeUncachedFromAddons": [],
            "excludeUncachedFromServices": [], "excludeUncachedFromStreamTypes": []})
        cfg = config.model_copy(update={"prepareNextEpisode": False,
                                        "forceCacheNextEpisode": False, "filtering": fc})
        await get_streams(cfg, media_type, nxt, secret, ttl=3 * 3600)
        run = _RUNS.get(_result_key(cfg, media_type, nxt, secret))
        if not run:
            return
        chosen, rfc, rreq = run
        picked = engine.Filterer(rfc, rreq).selector().select(
            chosen, config.precacheSelector or DEFAULT_PRECACHE_SELECTOR)
        picked = [x for x in picked if x.type == "debrid" and x.service and not x.cached]
        nm = _RE_VIDEO_ID.match(nxt)
        if is_anime:
            ns, ne = None, int(nm.group(2)) if nm and nm.group(2) else None
        else:
            ns = int(nm.group(2)) if nm and nm.group(2) else None
            ne = int(nm.group(3)) if nm and nm.group(3) else None
        for x in picked[:1 if config.precacheSingleStream else 3]:
            entry = next((e for e in config.debridServices if e.service == x.service), None)
            svc = build_service(x.service, entry.apiKey, entry) if entry else None
            if svc:
                t = x.payload["t"]
                log.info("caching the next episode %s on %s", nxt, x.service)
                await svc.resolve(client, t.info_hash, t.file_idx, ns, ne)
    except Exception as e:
        log.debug("force next episode: %s", e)
        return


