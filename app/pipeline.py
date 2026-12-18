
import asyncio
import time
import base64
import json
import re

import httpx

from .config_model import UserConfig
from .metadata import MetaInfo, get_meta
from .metadata.kitsu import get_kitsu_meta
from .metadata.anilist import get_anilist_meta
from .parsing import parse_title
from .parsing.anime import parse_anime
from .parsing.release_score import release_score
from .formatting import render as frender
from .parsing.matching import episode_matches, movie_matches, title_matches
from .cache import stream_cache
from .crypto import cache_key
from .debrid import build_service
from .debrid.base import pick_file
from .usenet import EasynewsSource
from .scrapers.newznab import NewznabScraper
from .scrapers import Torrent
from .scrapers.addon import (AddonScraper, DirectAddonScraper, cauldron_url,
                             comet_url, hdhub_url, orion_url,
                             stremthru_torz_url)
from .scrapers.tsukihime import TsukiHimeScraper
from .scrapers.animetosho import AnimeToshoScraper
from .scrapers.eztv import EZTVScraper
from .scrapers.kimcartoon import KimCartoonScraper
from .scrapers.wcotv import WCOTvScraper
from .scrapers.anipm import AniPMScraper
from .scrapers.knaben import KnabenScraper
from .scrapers.nekobt import NekoBTScraper
from .scrapers.nyaa import NyaaScraper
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

_RES_ORDER = {"2160p": 0, "1440p": 1, "1080p": 2, "720p": 3, "576p": 4, "480p": 5, "360p": 6, "unknown": 7}

_RE_VIDEO_ID = re.compile(
    r"^(tt\d+|kitsu:\d+|anilist:\d+)(?::(\d+)(?::(\d+))?)?$")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_SEASON_HINT = re.compile(
    r"\b(?:season|cour|part|s\d+|\d+(?:st|nd|rd|th)|ii|iii|iv|v|vi)\b|\s\d+$",
    re.IGNORECASE)
_LONG_ENTRY = 30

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
        "torrentio": AddonScraper("torrentio", s.torrentio_url),
        "torrentsdb": AddonScraper("torrentsdb", s.torrentsdb_url),
        "peerflix": AddonScraper("peerflix", s.peerflix_url, reads_kitsu=False),
        "mediafusion": AddonScraper("mediafusion", s.mediafusion_url, reads_kitsu=False),
        "torrentio_np": AddonScraper("torrentio_np", s.torrentio_np_url),
        "torrentio_ru": AddonScraper("torrentio_ru", s.torrentio_ru_url),
        "meteor": AddonScraper("meteor", s.meteor_url),
        "comet": AddonScraper("comet", comet_url(s.comet_url), reads_kitsu=False),
        "stremthru_torz": AddonScraper("stremthru_torz", stremthru_torz_url(s.stremthru_torz_url)),
        "cauldron": AddonScraper("cauldron", cauldron_url(s.cauldron_url)),
        "tsukihime": TsukiHimeScraper(s.tsukihime_url),
    }
    if config.orionApiKey:
        pool["orion"] = AddonScraper(
            "orion", orion_url(s.orion_url, config.orionApiKey), reads_kitsu=False)
    scrapers = [p for name, p in pool.items() if name in config.providers]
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

def _needed_candidates(config: UserConfig) -> int:
    per_res = config.maxReturnPerQuality or 5
    need = per_res * max(1, len(config.resolutions))
    if config.totalResults:
        need = min(need, config.totalResults + 10)
    return max(8, min(need, 80))

def _fmt_size(size: int | None) -> str:
    if not size:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{size} B"
        size /= 1024
    return f"{size} B"

_SCRAPE_SEM = asyncio.Semaphore(24)

_PARSE_CACHE: dict[str, object] = {}
_INDEX_CACHE: dict[tuple, tuple] = {}
_INDEX_TTL = 600.0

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

def _rx_search(pattern: str, text: str) -> bool:
    if len(pattern) > 200:
        return False
    try:
        import regex as _rx
        return bool(_rx.search(pattern, text[:512], timeout=0.05))
    except Exception:
        return False

def _cat_values(cat: str, t, p) -> set[str]:
    match cat:
        case "resolution":   return {p.resolution}
        case "quality":
            q = getattr(p, "quality", None) or getattr(p, "trash_tag", None)
            return {q} if q else set()
        case "encode":       return {p.codec} if getattr(p, "codec", None) else set()
        case "visualTags":
            v = set(getattr(p, "visual", []) or [])
            if "dv" in v and "hdr" not in v and not {"hdr10", "hdr10+"} & v:
                v.add("dv only")
            elif "hdr" in v and "dv" not in v:
                v.add("hdr only")
            if {"hdr", "hdr10", "hdr10+"} & v and "dv" in v:
                v.add("hdr+dv")
            return v
        case "audioTags":    return set(getattr(p, "audio", []) or [])
        case "audioChannels": return set(getattr(p, "channels", []) or [])
        case "language":     return set(getattr(p, "languages", []) or [])
        case "subtitles":    return set(getattr(p, "subtitles", []) or [])
        case "releaseGroup": return {p.group.lower()} if getattr(p, "group", None) else set()
        case "indexer":      return {t.tracker.lower()} if t.tracker else set()
        case "network":      return {p.network} if getattr(p, "network", None) else set()
        case "editions":     return set(getattr(p, "editions", []) or [])
    return set()

def _apply_filters(kept: list, config) -> tuple[list, dict]:
    F = config.filters or {}
    if not kept:
        return kept, {}

    def included_hit(t, p) -> bool:
        for cat, lists in F.items():
            if cat == "resolution":
                continue
            inc = {v.lower() for v in lists.get("included", [])}
            if inc and _cat_values(cat, t, p) & inc:
                return True
        for kw in (F.get("keyword", {}).get("included", []) or []):
            if kw.lower() in t.title.lower():
                return True
        for rx in (F.get("regex", {}).get("included", []) or []):
            try:
                if _rx_search(rx, t.title):
                    return True
            except re.error:
                continue
        return False

    survivors, pref = [], {}
    for t, p in kept:
        if not included_hit(t, p):
            drop = False
            for cat, lists in F.items():
                vals = _cat_values(cat, t, p)
                exc = {v.lower() for v in lists.get("excluded", [])}
                if vals & exc:
                    drop = True
                    break
                req = {v.lower() for v in lists.get("required", [])}
                if req:
                    if not (vals & req) and not (not vals and "unknown" in req):
                        drop = True
                        break
            if not drop:
                for kw in (F.get("keyword", {}).get("excluded", []) or []):
                    if kw.lower() in t.title.lower():
                        drop = True
                        break
            if not drop:
                req_kw = {k.lower() for k in
                          (F.get("keyword", {}).get("required", []) or [])}
                if req_kw and not any(k in t.title.lower() for k in req_kw):
                    drop = True
            if not drop:
                for rx in (F.get("regex", {}).get("excluded", []) or []):
                    try:
                        if _rx_search(rx, t.title):
                            drop = True
                            break
                    except re.error:
                        continue
            if not drop:
                req_rx = (F.get("regex", {}).get("required", []) or [])
                if req_rx:
                    ok = False
                    for rx in req_rx:
                        try:
                            if _rx_search(rx, t.title):
                                ok = True
                                break
                        except re.error:
                            continue
                    if not ok:
                        drop = True
            if not drop:
                sr = (config.ranges or {}).get("seeders") or {}
                lo, hi = sr.get("min"), sr.get("max")
                s = t.seeders if t.seeders is not None else 0
                if lo is not None and s < lo or hi is not None and s > hi:
                    drop = True
                gz = (config.ranges or {}).get("sizeGB") or {}
                lo, hi = gz.get("min"), gz.get("max")
                if t.size is not None:
                    g = t.size / 1e9
                    if lo is not None and g < lo or hi is not None and g > hi:
                        drop = True
            if drop:
                continue
        survivors.append((t, p))
        score = 0
        for cat, lists in F.items():
            pf = [v.lower() for v in lists.get("preferred", [])]
            vals = _cat_values(cat, t, p)
            score += sum(len(pf) - i for i, v in enumerate(pf) if v in vals)
        score += sum(1 for kw in
                     (F.get("keyword", {}).get("preferred", []) or [])
                     if kw.lower() in t.title.lower())
        pref[t.info_hash] = score

    dd = config.dedup or {}
    if dd.get("mode") == "single" or dd.get("enabled") is not False and \
            dd.get("mode") != "per-provider":
        seen_keys: set = set()
        deduped = []
        prov_rank = {n: i for i, n in enumerate(config.providers or [])}
        for t, p in survivors:
            if dd.get("smart") and t.size:
                sizeb = round(t.size / max(t.size * 0.05, 1))
            else:
                sizeb = t.size or 0
            sig = (p.resolution, getattr(p, "codec", None), getattr(p, "quality", None),
                   (getattr(p, "group", None) or "").lower(), sizeb, t.file_idx)
            if sig in seen_keys and t.tracker in prov_rank:
                continue
            seen_keys.add(sig)
            deduped.append((t, p))
        survivors = deduped

    L = config.limitsBy or {}
    if any(L.get(k) for k in ("indexer", "group", "quality", "language")):
        cnt_idx: dict[str, int] = {}
        cnt_grp: dict[str, int] = {}
        cnt_q: dict[str, int] = {}
        cnt_l: dict[str, int] = {}
        out = []
        for t, p in survivors:
            idx = (t.tracker or "").lower()
            grp = (getattr(p, "group", None) or "").lower()
            ql = (getattr(p, "quality", None) or "").lower()
            langs = set(getattr(p, "languages", []) or []) or {"unknown"}
            if L.get("indexer") and idx and cnt_idx.get(idx, 0) >= L["indexer"]:
                continue
            if L.get("group") and grp and cnt_grp.get(grp, 0) >= L["group"]:
                continue
            if L.get("quality") and ql and cnt_q.get(ql, 0) >= L["quality"]:
                continue
            if L.get("language") and all(cnt_l.get(l, 0) >= L["language"] for l in langs):
                continue
            out.append((t, p))
            cnt_idx[idx] = cnt_idx.get(idx, 0) + 1
            cnt_grp[grp] = cnt_grp.get(grp, 0) + 1
            cnt_q[ql] = cnt_q.get(ql, 0) + 1
            for l in langs:
                cnt_l[l] = cnt_l.get(l, 0) + 1
        survivors = out

    return survivors, pref

async def _filter_available(client, config, nzb_kept, usenet_urls, kept_usenet):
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

async def get_streams(config: UserConfig, media_type: str, video_id: str,
                      secret: str = "") -> list[dict]:
    ck = cache_key(secret or "default", media_type, video_id)
    cached = stream_cache.get(ck)
    if cached is not None:
        return cached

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
        if not meta:
            return []

        scrapers = [s for s in _build_scrapers(config) if media_type in s.supports]
        if is_anime:
            queries = [meta.name] + meta.aliases[1:2]
        else:
            queries = _queries(meta, season, episode)
        names = [meta.name] + meta.aliases
        entry_is_long = not meta.episodes or len(meta.episodes) > _LONG_ENTRY
        entry_names_season = any(_SEASON_HINT.search(n) for n in names)

        def _filter(torrents: list[Torrent]) -> list[tuple[Torrent, object]]:
            dedup: dict[str, Torrent] = {}
            for t in torrents:
                if not t.info_hash:
                    continue
                key = f"{t.info_hash}:{t.file_idx}" if t.file_idx is not None else t.info_hash
                cur = dedup.get(key)
                if not cur or (t.seeders or 0) > (cur.seeders or 0):
                    dedup[key] = t
            kept: list[tuple[Torrent, object]] = []
            for t in dedup.values():
                if is_anime:
                    p = _parse_cached('anime', t.title)
                    ok = t.trusted or any(title_matches(p.title or t.title, n) for n in names)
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
                    m = config.matching or {}
                    ok = t.trusted or (
                        movie_matches(p, meta.name, meta.year,
                                      tol=int(m.get("yearTolerance") or 1),
                                      drop_no_year=bool(m.get("dropNoYear")))
                        if media_type == "movie"
                        else episode_matches(p, meta.name, season or 1, episode or 1)
                    )
                    if ok and media_type != "movie" and m.get("strictEpisode") \
                            and not (p.seasons or p.episodes):
                        ok = False
                    if ok and media_type != "movie" and meta.year and p.year \
                            and not (p.seasons or p.episodes) \
                            and abs(p.year - meta.year) > 1:
                        ok = False
                if not ok:
                    continue
                if p.resolution not in config.resolutions \
                        and t.tracker not in ("kimcartoon", "wcotv", "anipm"):
                    continue
                if getattr(p, "is_trash", False) and any(
                    q in t.title.lower() for q in config.excludedQualities
                ):
                    continue
                if config.maxSizeGB and t.size and t.size > config.maxSizeGB * 1024**3:
                    continue
                kept.append((t, p))
            return kept

        need = _needed_candidates(config)
        import logging as _log
        _t_meta_done = time.monotonic()

        per_scraper_timeout = get_settings().http_timeout
        overall_deadline = get_settings().scrape_deadline

        async def _bounded(sc, q):
            ck = (sc.name, q, media_type, imdb_id, season, episode)
            hit = _INDEX_CACHE.get(ck)
            if hit is not None and time.monotonic() - hit[0] < _INDEX_TTL:
                return hit[1]
            async with _SCRAPE_SEM:
                res = await asyncio.wait_for(
                    sc.search(client, q, media_type, imdb_id, season, episode),
                    timeout=per_scraper_timeout)
            if isinstance(res, list):
                if len(_INDEX_CACHE) > 4000:
                    _INDEX_CACHE.clear()
                _INDEX_CACHE[ck] = (time.monotonic(), res)
            return res

        pending = {
            asyncio.ensure_future(_bounded(sc, q))
            for sc in scrapers for q in queries
        }
        torrents: list[Torrent] = []
        kept: list[tuple[Torrent, object]] = []
        t0 = time.monotonic()
        seen_hashes: set[str] = set()
        while pending:
            remaining = overall_deadline - (time.monotonic() - t0)
            if remaining <= 0:
                for p in pending:
                    p.cancel()
                break
            done, pending = await asyncio.wait(
                pending, timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED
            )
            if not done:
                for p in pending:
                    p.cancel()
                break
            for d in done:
                if d.cancelled():
                    continue
                res = d.result() if not d.exception() else []
                if isinstance(res, list):
                    torrents += res
            kept = _filter(torrents)
            if len(kept) >= need:
                for p in pending:
                    p.cancel()
                break

        res_order = config.resolutionOrder or list(_RES_ORDER)
        res_rank = {r: i for i, r in enumerate(res_order)}
        kept.sort(key=lambda tp: (res_rank.get(tp[1].resolution, 99),
                                  -release_score(tp[0].title),
                                  -(tp[0].seeders or 0)))
        pretrim_count = len(kept)
        if config.maxReturnPerQuality:
            per_res: dict[str, int] = {}
            trimmed = []
            for t, p in kept:
                c = per_res.get(p.resolution, 0)
                if c >= config.maxReturnPerQuality:
                    continue
                per_res[p.resolution] = c + 1
                trimmed.append((t, p))
            kept = trimmed

        kept, pref_score = _apply_filters(kept, config)

        if kept:
            from .cometnet import get_node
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

        use_debrid = bool(config.debridServices) and not config.emitRawStreams
        cache_hits: dict[str, dict[str, list | None]] = {}
        svc_objs: list = []
        if use_debrid:
            hashes = [t.info_hash for t, _ in kept]
            for entry in config.debridServices:
                try:
                    svc = build_service(entry.service, entry.apiKey, entry)
                except Exception:
                    continue
                if svc is not None:
                    svc_objs.append((entry.service, svc))

            async def _check(name, svc):
                _tcc = time.monotonic()
                try:
                    res = await asyncio.wait_for(
                        svc.check_cached(client, hashes),
                        timeout=min(per_scraper_timeout, 5.0)
                    )
                except Exception:
                    res = {}
                import logging
                logging.getLogger("infiniterra.perf").warning(
                    "perf cachecheck %s: %.1fs hashes=%d",
                    name, time.monotonic() - _tcc, len(hashes))
                return name, res

            checks = await asyncio.gather(*(
                _check(n, s) for n, s in svc_objs if s.supports_cache_check))
            for name, res in checks:
                for h, files in res.items():
                    cache_hits.setdefault(h, {})[name] = files

        usenet_urls: dict[str, tuple[str, str, int]] = {}
        direct_headers: dict[str, dict] = {}
        kept_usenet: list[tuple[Torrent, object]] = []
        if not config.emitRawStreams:
            uitems: dict[str, object] = {}
            usrc: list = []
            for e in config.usenetServices:
                if e.service != "easynews" or not e.username or not e.password:
                    continue
                src = EasynewsSource(e.username, e.password)
                usrc += [src.search(client, q) for q in queries]
            for idx in config.newznabIndexers:
                if not idx.get("url") or not idx.get("apiKey"):
                    continue
                src = NewznabScraper(idx.get("name"), idx["url"], idx["apiKey"])
                usrc += [src.search(client, q, media_type, imdb_id)
                         for q in queries]
            async def _b(f):
                async with _SCRAPE_SEM:
                    return await f
            kc_results = []
            ds_tasks = []
            ds_needed = pretrim_count < need
            for src_key, mk, badge in (
                    ("kimcartoon",
                     lambda s: KimCartoonScraper(s.kimcartoon_url), "KC"),
                    ("wcotv",
                     lambda s: WCOTvScraper(s.wcotv_url), "WCO"),
                    ("anipm",
                     lambda s: AniPMScraper(s.anipm_url), "APM"),
                    ("hdhub",
                     lambda s: DirectAddonScraper(
                         "hdhub", hdhub_url(s.hdhub_url), reads_kitsu=False),
                     "HDH")):
                if src_key not in config.providers or not ds_needed:
                    continue
                dcs = mk(get_settings())
                for q in queries:
                    ds_tasks.append((badge, _b(dcs.search(
                        client, q, media_type, imdb_id, season, episode))))
            ds_results = await asyncio.gather(
                *(c for _, c in ds_tasks), return_exceptions=True)
            for (badge, _c), res in zip(ds_tasks, ds_results):
                for res in [res]:
                    if isinstance(res, list):
                        for t in res:
                            if t.magnet:
                                h = t.info_hash
                                usenet_urls[h] = (badge, t.magnet, 0)
                                if getattr(t, "proxy_headers", None):
                                    direct_headers[h] = t.proxy_headers
                                kc_results.append(t)
            for res in await asyncio.gather(*(_b(f) for f in usrc),
                                            return_exceptions=True):
                for it in res if isinstance(res, list) else []:
                    uitems[it.title] = it
            if uitems:
                import hashlib
                pseudo = []
                for it in uitems.values():
                    h = hashlib.sha1(it.url.encode()).hexdigest()
                    badge = "EN" if it.source == "easynews" else "NZB"
                    usenet_urls[h] = (badge, it.url, 0)
                    pseudo.append(Torrent(info_hash=h, title=it.title,
                                          size=it.size, seeders=None,
                                          tracker=it.source))
                pseudo = [t for t in pseudo if t.info_hash]
                kept_usenet = _filter(pseudo + kc_results)
            elif kc_results:
                kept_usenet = _filter(kc_results)
            if config.nntpProviders and kept_usenet:
                nzb_kept = [(t, p) for t, p in kept_usenet
                            if usenet_urls.get(t.info_hash, ("", "", 0))[0] == "NZB"]
                await _filter_available(client, config, nzb_kept, usenet_urls,
                                        kept_usenet)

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
    streams = []
    total = 0

    def _meta(t, p):
        d = f"👤 {t.seeders if t.seeders is not None else 'Unknown'} 💾 {_fmt_size(t.size)} ⚙️ {t.tracker}"
        h = {
            "bingeGroup": f"infiniterra-{p.resolution}",
            "filename": t.title,
            **({"videoSize": t.size} if t.size else {}),
        }
        return d, h

    def fmt(t, p, stype, svc_short="", svc_name="", cached=False):
        if not (config.formatName or config.formatTitle):
            return None
        res = p.resolution
        if res == "unknown" and t.tracker in ("kimcartoon", "wcotv", "anipm", "hdhub"):
            res = "DS"
        ctx = {"stream": {
            "type": stype, "title": t.title, "filename": t.title,
            "resolution": res, "quality": getattr(p, "quality", None),
            "encode": getattr(p, "codec", None), "year": getattr(p, "year", None),
            "releaseGroup": getattr(p, "group", None),
            "visualTags": getattr(p, "visual", []) or [],
            "audioTags": getattr(p, "audio", []) or [],
            "audioChannels": getattr(p, "channels", []) or [],
            "languages": getattr(p, "languages", []) or [],
            "seeders": t.seeders, "size": t.size, "indexer": t.tracker,
            "seasonEpisode": ([f"S{season:02d}E{episode:02d}"]
                              if season and episode else []),
        }, "service": {"shortName": svc_short, "name": svc_name,
                       "id": svc_name or None, "cached": cached},
           "addon": {"name": "InfiniTerra", "id": "infiniterra"},
           "metadata": {"queryType": media_type},
           "user": {"languages": config.languages or [],
                    "subtitles": []}}
        return (frender(config.formatName, ctx),
                frender(config.formatTitle, ctx))

    buckets: dict[str, list] = {}
    for tp in kept:
        buckets.setdefault(tp[1].resolution, []).append(tp)

    _QR = {"remux": 0, "bluray": 1, "bdrip": 1, "brrip": 1, "uhdrip": 1,
           "webdl": 2, "web": 2, "webrip": 3, "hdtv": 4, "hdrip": 4,
           "dvdrip": 5, "dvd": 5, "cam": 8, "ts": 8, "scr": 8, "r5": 8}
    _ENC = {"av1": 0, "hevc": 1, "avc": 2, "vc-1": 3, "mpeg2": 4}
    svc_rank = {e.service: i for i, e in enumerate(config.debridServices or [])}
    prov_rank = {n: i for i, n in enumerate(config.providers or [])}

    def _sort_key(tp):
        t, p = tp
        hits = cache_hits.get(t.info_hash) or {}
        out = []
        for k in (config.sortKeys or []):
            if k == "cached":      out.append(-len(hits))
            elif k == "service":   out.append(min((svc_rank.get(s, 99) for s in hits), default=99))
            elif k == "provider":  out.append(prov_rank.get(t.tracker, 99))
            elif k == "resolution": out.append(res_rank.get(p.resolution, 99))
            elif k == "quality":   out.append(_QR.get(getattr(p, "quality", None), 9))
            elif k == "encode":    out.append(_ENC.get(getattr(p, "codec", None), 9))
            elif k == "group":     out.append(-release_score(t.title))
            elif k == "seeders":   out.append(-(t.seeders or 0))
            elif k == "size":      out.append(-(t.size or 0))
            elif k == "preferred": out.append(-pref_score.get(t.info_hash, 0))
        return out

    for b in buckets.values():
        b.sort(key=_sort_key)

    def _emit_ok(stype: str, svc_name: str = "") -> bool:
        for cat, val in (("streamTypes", stype), ("service", svc_name)):
            lists = (config.filters or {}).get(cat) or {}
            exc = {v.lower() for v in lists.get("excluded", [])}
            if val and val in exc:
                return False
            req = {v.lower() for v in lists.get("required", [])}
            if req and val not in req:
                return False
        return True

    _t_emit_start = time.monotonic()
    for res_name in res_order + [r for r in buckets if r not in res_rank]:
        bucket = buckets.get(res_name) or []
        if not bucket and not any(x[1].resolution == res_name for x in kept_usenet):
            continue
        res_count = 0
        fam: dict[str, list[dict]] = {"debrid": [], "usenet": [], "p2p": []}

        if use_debrid:
            for svc_name, svc in svc_objs:
                svc_count = 0
                for t, p in bucket:
                    if config.totalResults and total >= config.totalResults:
                        break
                    if config.maxReturnPerQuality and res_count >= config.maxReturnPerQuality:
                        break
                    if config.resultsPerProvider and svc_count >= config.resultsPerProvider:
                        break
                    svc_hits = cache_hits.get(t.info_hash) or {}
                    cached = svc_name in svc_hits
                    if not cached and svc.supports_cache_check and config.disableUncached:
                        continue
                    if not _emit_ok("debrid", svc_name):
                        continue

                    idx = "auto"
                    if t.file_idx is not None:
                        idx = str(t.file_idx)
                    elif cached and svc_hits[svc_name]:
                        target = pick_file(svc_hits[svc_name], None, season, episode)
                        if target and target.file_id is not None:
                            idx = str(target.file_id)
                    detail, hints = _meta(t, p)
                    mark = "⚡" if cached else "⏳"
                    suffix = "+" if cached else ""
                    f = fmt(t, p, "debrid", svc.short, svc_name, cached)
                    fam["debrid"].append({
                        "name": (f[0] or f"InfiniTerra\n[{mark}{svc.short}{suffix}] {p.resolution}") if f else f"InfiniTerra\n[{mark}{svc.short}{suffix}] {p.resolution}",
                        "title": (f[1] or f"{t.title}\n{detail}") if f else f"{t.title}\n{detail}",
                        "url": f"{base}/{secret}/playback/{svc_name}/{t.info_hash}/{idx}{qs}"
                               f"&sig={sigv(svc_name, t.info_hash, idx, season, episode, video_id)}",
                        "behaviorHints": hints,
                    })
                    svc_count += 1
                    res_count += 1
                    total += 1
                if (config.totalResults and total >= config.totalResults) or (
                    config.maxReturnPerQuality and res_count >= config.maxReturnPerQuality
                ):
                    break

        for ut, up in (x for x in kept_usenet if x[1].resolution == res_name):
            if config.totalResults and total >= config.totalResults:
                break
            if config.maxReturnPerQuality and res_count >= config.maxReturnPerQuality:
                break
            src_name, link, pidx = usenet_urls[ut.info_hash]
            if not _emit_ok("usenet", src_name.lower()):
                continue
            detail, hints = _meta(ut, up)
            url = link
            if src_name == "NZB" and config.nntpProviders:
                from .crypto import encrypt_config
                tok = base64.urlsafe_b64encode(json.dumps(
                    {"eu": encrypt_config(link), "p": pidx, "f": None,
                     "s": season, "e": episode,
                     "sig": sigv("nzb", link, pidx, season, episode,
                                 None)}).encode()).decode().rstrip("=")
                url = f"{base}/{secret}/playback/nzb/{tok}"
            elif src_name in ("KC", "WCO", "APM"):
                from .crypto import encrypt_config
                tok = base64.urlsafe_b64encode(json.dumps(
                    {"eu": encrypt_config(link),
                     "sig": _csig(cache_key(secret)[:16], "direct",
                                 link)}).encode()).decode().rstrip("=")
                url = f"{base}/{secret}/playback/direct/{tok}"
            elif src_name == "HDH":
                url = link
            elif src_name in ("EN", "easynews"):
                from .crypto import encrypt_config
                tok = base64.urlsafe_b64encode(json.dumps(
                    {"eu": encrypt_config(link),
                     "sig": _csig(cache_key(secret)[:16], "easy",
                                 link)}).encode()).decode().rstrip("=")
                url = f"{base}/{secret}/playback/easy/{tok}"
            fu = fmt(ut, up, "usenet", src_name, "usenet", True)
            upres = "DS" if (up.resolution == "unknown"
                             and src_name in ("KC", "WCO", "APM", "HDH")) else up.resolution
            stream = {
                "name": (fu[0] or f"InfiniTerra\n[⚡{src_name}] {upres}") if fu else f"InfiniTerra\n[⚡{src_name}] {upres}",
                "title": (fu[1] or f"{ut.title}\n{detail}") if fu else f"{ut.title}\n{detail}",
                "url": url,
                "behaviorHints": hints,
            }
            if src_name == "NZB":
                stream["nzbUrl"] = link
            if src_name == "HDH" and direct_headers.get(ut.info_hash):
                stream["behaviorHints"] = {**hints,
                    "proxyHeaders": {"request": direct_headers[ut.info_hash]}}
            if src_name in ("KC", "WCO", "APM"):
                ref = ("https://embed.wcostream.com/" if src_name == "WCO"
                       else "https://embed.settlar.io/" if src_name == "APM"
                       else "https://megaplay.buzz/")
                if src_name != "APM":
                    ph = {"Referer": ref,
                          "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
                    stream["behaviorHints"] = {**hints,
                        "proxyHeaders": {"request": ph}}
            fam["usenet"].append(stream)
            res_count += 1
            total += 1

        if config.emitRawStreams or config.enableTorrent or not use_debrid:
            for t, p in bucket:
                if config.totalResults and total >= config.totalResults:
                    break
                if config.maxReturnPerQuality and res_count >= config.maxReturnPerQuality:
                    break
                if not _emit_ok("p2p"):
                    continue
                detail, hints = _meta(t, p)
                fr = fmt(t, p, "p2p")
                fam["p2p"].append({
                    "name": (fr[0] or f"InfiniTerra\n{p.resolution}") if fr else f"InfiniTerra\n{p.resolution}",
                    "title": (fr[1] or f"{t.title}\n{detail}") if fr else f"{t.title}\n{detail}",
                    "infoHash": t.info_hash,
                    "sources": [f"dht:{t.info_hash}"] + [f"tracker:{tr}" for tr in _TRACKERS],
                    "behaviorHints": {**hints, "notWebReady": True,
                                      "seeders": t.seeders,
                                      "indexer": t.tracker or ""},
                })
                res_count += 1
                total += 1

        for f in config.modeOrder or ["debrid", "usenet", "p2p"]:
            streams.extend(fam.get(f) or [])

        if config.totalResults and total >= config.totalResults:
            break
    try:
        import logging
        logging.getLogger("infiniterra.perf").info(
            "perf %s %s: scrape=%.1fs cachecheck+fmt=%.1fs streams=%d",
            media_type, video_id,
            _t_scrape_done - _t_meta_done,
            time.monotonic() - _t_scrape_done, len(streams))
        logging.getLogger("infiniterra.perf").warning(
            "perf-emit %s: pre-emit=%.1fs emitloop=%.1fs",
            video_id, _t_emit_start - _t_scrape_done,
            time.monotonic() - _t_emit_start)
    except Exception:
        pass
    stream_cache[ck] = streams

    if media_type == "series" and config.prepareNextEpisode:
        nxt = _next_video_id(meta, imdb_id, season, episode, is_anime)
        if nxt:
            cfg = config.model_copy(
                update={"prepareNextEpisode": False, "forceCacheNextEpisode": False}
            )
            asyncio.create_task(get_streams(cfg, media_type, nxt, secret))

    return streams

def _next_video_id(meta: MetaInfo, raw_id: str, season, episode, is_anime) -> str | None:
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
    try:
        m = _RE_VIDEO_ID.match(video_id)
        if not m:
            return
        raw_id = m.group(1)
        is_anime = raw_id.startswith("kitsu:")
        if is_anime:
            meta = await get_kitsu_meta(client, int(raw_id.split(":")[1]))
            season, episode = None, int(m.group(2)) if m.group(2) else None
        else:
            meta = await get_meta(client, media_type, raw_id)
            season = int(m.group(2)) if m.group(2) else None
            episode = int(m.group(3)) if m.group(3) else None
        if not meta:
            return
        nxt = _next_video_id(meta, raw_id, season, episode, is_anime)
        if not nxt:
            return
        cfg = config.model_copy(
            update={"prepareNextEpisode": False, "forceCacheNextEpisode": False}
        )
        streams = await get_streams(cfg, media_type, nxt, secret)
        if any("⚡" in s["name"] for s in streams):
            return
        url = next((s["url"] for s in streams if "url" in s), None)
        if not url:
            return
        parts = url.split("/playback/")[1].split("/") if "/playback/" in url else []
        if len(parts) < 2:
            return
        svc_name, info_hash = parts[0], parts[1]
        entry = next((e for e in config.debridServices if e.service == svc_name), None)
        try:
            svc = build_service(svc_name, entry.apiKey, entry) if entry else None
        except Exception:
            svc = None
        if svc:
            nm = _RE_VIDEO_ID.match(nxt)
            if is_anime:
                await svc.resolve(client, info_hash, None, None,
                                  int(nm.group(2)) if nm else None)
            else:
                await svc.resolve(client, info_hash, None,
                                  int(nm.group(2)) if nm else None,
                                  int(nm.group(3)) if nm else None)
    except Exception:
        return

