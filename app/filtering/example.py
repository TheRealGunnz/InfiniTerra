"""A handful of made-up results, sorted with someone's settings, so the page can
show how their sort order will present real ones."""
from __future__ import annotations

from .attrs import parse_file
from .config import FilterConfig
from .engine import Filterer
from .ranking import _lists, explain, score, sort
from .request import Request
from .stream import Stream
from ..parsing.release_score import release_score

_GB = 1024 ** 3
_DAY = 24.0

# name, kind, service slot (0/1 = the person's first/second service, "u" = usenet),
# cached, size GB, seeders, age days, extra
_MOVIE = [
    ("Example.Film.2024.2160p.UHD.BluRay.REMUX.DV.HDR10.HEVC.TrueHD.7.1.Atmos-FraMeSToR.mkv", "debrid", 0, True, 62, 41, 320, {}),
    ("Example.Film.2024.2160p.WEB-DL.DV.HDR10.DDP5.1.Atmos.H.265-FLUX.mkv", "debrid", 1, False, 18, 260, 30, {}),
    ("Example.Film.2024.1080p.BluRay.DTS-HD.MA.5.1.x264-DON.mkv", "debrid", 0, True, 14, 95, 290, {}),
    ("Example.Film.2024.2160p.WEB-DL.HDR10Plus.DDP5.1.AV1-GRP.mkv", "usenet", "u", True, 9, None, 12, {}),
    ("Example.Film.2024.1080p.WEB-DL.DDP5.1.H.265-NTb.mkv", "p2p", None, None, 3.8, 1450, 25, {}),
    ("Example.Film.2024.1080p.WEBRip.x264.AAC-YTS.mp4", "p2p", None, None, 2.1, 3200, 28, {}),
    ("Example.Film.2024.720p.WEB-DL.DD5.1.x264-GRP.mkv", "debrid", 1, True, 1.6, 30, 27, {}),
    ("Example.Film.2024.HDCAM.x264-NOGRP.mkv", "p2p", None, None, 1.1, 5400, 60, {}),
]
_SERIES = [
    ("Example.Show.S01E03.2160p.WEB-DL.DV.HDR10.DDP5.1.Atmos.H.265-FLUX.mkv", "debrid", 0, True, 7.2, 88, 6, {}),
    ("Example.Show.S01.2160p.BluRay.REMUX.HDR10.HEVC.TrueHD.7.1.Atmos-GRP", "debrid", 1, False, 180, 12, 200, {"pack": True}),
    ("Example.Show.S01E03.1080p.WEB-DL.DDP5.1.H.264-NTb.mkv", "debrid", 1, True, 2.4, 410, 6, {}),
    ("Example.Show.S01E03.1080p.WEB-DL.DDP5.1.H.265-GRP.mkv", "usenet", "u", True, 1.3, None, 6, {}),
    ("Example.Show.S01E03.1080p.WEBRip.x265.10bit.AAC.5.1-PSA.mkv", "p2p", None, None, 0.9, 1900, 5, {}),
    ("Example.Show.S01.1080p.BluRay.x264.DTS-HD.MA.5.1-DON", "debrid", 0, True, 48, 60, 220, {"pack": True}),
    ("Example.Show.S01E03.720p.HDTV.x264-GRP.mkv", "p2p", None, None, 0.6, 700, 6, {}),
    ("Example.Show.S01E03.480p.WEBRip.x264-GRP.mkv", "debrid", 0, False, 0.3, 5, 7, {}),
]
_ANIME = [
    ("[SubsPlease] Example Anime - 03 (1080p) [ABCD1234].mkv", "debrid", 0, True, 1.4, 900, 3, {}),
    ("[Vodes] Example Anime - 03 (BD 1080p HEVC FLAC) [Dual Audio].mkv", "debrid", 1, True, 3.1, 120, 90, {"seadex": (True, "group")}),
    ("[Erai-raws] Example Anime - 03 [1080p][Multiple Subtitle].mkv", "p2p", None, None, 1.4, 450, 3, {}),
    ("Example.Anime.S01E03.1080p.CR.WEB-DL.AAC2.0.H.264-VARYG.mkv", "debrid", 1, False, 1.3, 60, 3, {}),
    ("[Judas] Example Anime - 03 (2160p HEVC x265 10bit) [Multi-Subs].mkv", "p2p", None, None, 1.0, 300, 4, {}),
    ("[GRP] Example Anime - 03 (BD 1080p HEVC Opus) [Dual Audio].mkv", "debrid", 0, False, 2.2, 40, 80, {"seadex": (False, "group")}),
    ("[SubsPlease] Example Anime - 03 (720p) [ABCD1235].mkv", "usenet", "u", True, 0.7, None, 3, {}),
    ("[GRP] Example Anime - 03 (480p).mkv", "p2p", None, None, 0.3, 80, 5, {}),
]


def _request(kind: str) -> Request:
    if kind == "series":
        return Request(type="series", season=1, episode=3, title="Example Show",
                       titles=[("Example Show", "en")], year=2024, runtime=50)
    if kind == "anime":
        return Request(type="series", is_anime=True, episode=3, title="Example Anime",
                       titles=[("Example Anime", "en")], year=2024, runtime=24)
    return Request(type="movie", title="Example Film", titles=[("Example Film", "en")],
                   year=2024, runtime=120)


def run(settings: dict, kind: str, services: list[str], usenet: list[str],
        sources: list[str]) -> dict:
    cfg = FilterConfig.model_validate(settings)
    req = _request(kind)
    debrid = (services or ["torbox", "realdebrid"])[:2]
    if len(debrid) == 1:
        debrid.append(debrid[0])
    nzb = (usenet or ["easynews"])[0]
    pool = sources or ["knaben", "torrentio", "yts"]
    rows = {"movie": _MOVIE, "series": _SERIES, "anime": _ANIME}[kind]
    streams = []
    for i, (name, typ, slot, cached, gb, seeders, days, extra) in enumerate(rows):
        service = None if slot is None else nzb if slot == "u" else debrid[slot]
        size = int(gb * _GB)
        minutes = req.runtime * (8 if extra.get("pack") else 1)
        streams.append(Stream(
            id=str(i), type=typ, addon_id=pool[i % len(pool)], service=service,
            cached=cached, filename=name, file=parse_file(name), size=size,
            seeders=seeders, age=days * _DAY, indexer=pool[i % len(pool)],
            bitrate=int(size * 8 / (minutes * 60)), seadex=extra.get("seadex")))
    import copy
    try:
        kept = {s.id for s in Filterer(cfg, req).filter(copy.deepcopy(streams))}
    except Exception:           # the example is a help, never a failure
        kept = {s.id for s in streams}
    f = Filterer(cfg, req)
    f._tag(streams)
    score(cfg, streams, f)
    for s in streams:
        s.release_score = release_score(s.filename)
    service_order = [*(services or debrid), *(usenet or [nzb])]
    addons = [*cfg.sourceOrder, *pool]
    order = explain(cfg, req, [s for s in streams if s.id in kept], service_order, addons) + [
        (s, None) for s in sort(cfg, req, [s for s in streams if s.id not in kept],
                                service_order, addons)]
    main, cached_keys, uncached_keys, split = _lists(cfg, req)
    return {
        "split": split,
        "rows": [{
            "name": s.filename, "resolution": s.file.resolution or "?",
            "quality": s.file.quality, "encode": s.file.encode,
            "visual": [v for v in s.file.visual if v not in ("HDR+DV", "DV Only", "HDR Only")],
            "audio": s.file.audio, "type": s.type, "service": s.service,
            "cached": s.cached, "size": s.size, "seeders": s.seeders,
            "age": round(s.age / _DAY), "source": s.addon_id,
            "seadex": s.seadex[0] if s.seadex else None, "pack": "pack" in rows[int(s.id)][7],
            "why": why, "hidden": s.id not in kept,
        } for s, why in order],
    }


# label, row in the kind's list, a different stream type, a message
_SAMPLES = {
    "movie": [("Cached 4K remux", 0, None, None), ("Not cached yet", 1, None, None),
              ("Usenet", 3, None, None), ("Torrent (P2P)", 4, None, None),
              ("Direct link", 6, "http", "Direct link from the source")],
    "series": [("Cached episode", 0, None, None), ("Season pack, not cached", 1, None, None),
               ("Usenet", 3, None, None), ("Torrent (P2P)", 4, None, None)],
    "anime": [("Cached episode", 0, None, None), ("SeaDex best", 1, None, None),
              ("Torrent (P2P)", 2, None, None), ("Usenet", 6, None, None)],
}


def format_samples(settings: dict | None, kind: str, services: list[str], usenet: list[str]):
    """A few made-up results for previewing formatter templates, matched
    against these settings so ranked patterns and expressions show too.
    Returns (label, stream), the request and the config."""
    cfg = FilterConfig.model_validate(settings or {})
    req = _request(kind)
    debrid = [x for x in services if x] or ["torbox", "realdebrid"]
    if len(debrid) == 1:
        debrid.append(debrid[0])
    nzb = ([x for x in usenet if x] or ["easynews"])[0]
    rows = {"movie": _MOVIE, "series": _SERIES, "anime": _ANIME}[kind]
    out = []
    for label, i, typ_override, message in _SAMPLES[kind]:
        name, typ, slot, cached, gb, seeders, days, extra = rows[i]
        typ = typ_override or typ
        service = None if typ in ("p2p", "http") or slot is None else \
            nzb if slot == "u" else debrid[slot]
        size = int(gb * _GB)
        minutes = req.runtime * (8 if extra.get("pack") else 1)
        folder = name.rsplit(".", 1)[0] if extra.get("pack") else None
        out.append((label, Stream(
            id=str(i), type=typ, addon_id="torrentio", addon="InfiniTerra", service=service,
            cached=cached if service else None, filename=name, folder=folder,
            file=parse_file(name, folder), size=size, seeders=seeders if typ == "p2p" or
            typ == "debrid" else None, age=days * _DAY, indexer="knaben" if typ != "http" else None,
            bitrate=int(size * 8 / (minutes * 60)), seadex=extra.get("seadex"),
            duration=minutes * 60_000, message=message,
            info_hash="0123456789abcdef0123456789abcdef01234567" if typ in ("debrid", "p2p") else None)))
    try:
        f = Filterer(cfg, req)
        f._tag([s for _, s in out])
        score(cfg, [s for _, s in out], f)
    except Exception:           # a preview is a help, never a failure
        pass
    return out, req, cfg
