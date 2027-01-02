from __future__ import annotations

from .config import FilterConfig
from .constants import EDITIONS, MAX_BITRATE

MBPS = 1_000_000
SOURCE_SLOW_MS = 3000

_BROAD = {"torrentio", "comet", "mediafusion", "meteor",
          "stremthru_torz", "peerflix", "ilcorsaroviola", "zilean", "dmm", "cometnet", "knaben",
          "bitsearch", "therarbg", "tpb", "extto", "torrentz", "tgx", "bt4g", "torlock",
          "torrentdownloads", "x1337x", "uindex", "cauldron", "torrentclaw", "orion",
          "limetorrents", "kickass", "torrentcsv", "extremlym"}
_SECTOR = {"yts": "movies", "eztv": "TV", "rutor": "Russian", "sktorrent": "Czech/Slovak",
           "tamilmv": "Indian", "onelou": "Chinese", "pepetorrent": "French", "nnmclub": "Russian", "rutracker": "Russian",
           "megapeer": "Russian", "bitru": "Russian", "aniliberty": "Russian anime",
           "pelispanda": "Spanish", "cinecalidad": "Latin American Spanish",
           "lamovie": "Latin American Spanish",
           "mejortorrent": "Spanish", "seadex": "anime",
           "animetosho": "anime", "subsplease": "anime", "nekobt": "anime", "tsukihime": "anime",
           "tokyotosho": "anime", "nyaa": "anime"}
from ..scrapers.runner import RUNNER
from ..scrapers.streamhub import STREAMHUB
_DIRECT = {"kimcartoon", "wcotv", "anipm", "miruro", "atlantic", "hdhub", *RUNNER, *STREAMHUB}


def source_lineup(statuses: list[dict]) -> tuple[list[str], list[str]]:
    def place(s):
        sid, took, ok = s["id"], s.get("took"), s.get("ok")
        if ok is False:
            tier = 5
        elif sid in _DIRECT:
            tier = 4
        elif ok is None or took is None or took >= SOURCE_SLOW_MS or s.get("slow"):
            tier = 3
        elif sid in _BROAD:
            tier = 1
        else:
            tier = 2
        return tier, took if took is not None else 10 ** 9, sid
    ordered = sorted(statuses, key=place)
    slow = [s.get("label") or s["id"] for s in ordered if place(s)[0] in (3, 5)
            and s["id"] not in _DIRECT and s.get("ok") is not None]
    return [s["id"] for s in ordered], slow


_RES = ["2160p", "1080p", "720p", "576p", "480p", "360p", "240p", "144p", "Unknown", "1440p"]


def _bitrate(lo_mbps: float) -> dict:
    r = [lo_mbps * MBPS, MAX_BITRATE]
    return {"movies": r, "series": r, "anime": r}


_LAST_EDITIONS = ["Proper", "IMAX", "Repack", "None", "Unknown"]
_EDITIONS = sorted(set(EDITIONS) - set(_LAST_EDITIONS)) + _LAST_EDITIONS


def _sort(*extra: str) -> list[dict]:
    keys = ["cached", "resolution", "edition", "streamType", "language", *extra, "quality", "encode",
            "visualTag", "audioTag", "releaseScore", "seeders", "addon"]
    return [{"key": k, "direction": "desc"} for k in keys]


def gunnz_filters(lineup: list[str]) -> dict:
    return {
        "tvPreset": "webos26_all",
        "preferredResolutions": _RES,
        "preferredQualities": ["WEB-DL", "BluRay REMUX", "BluRay", "WEBRip", "DCPRip", "HDTV", "HDRip", "DVD REMUX",
                               "DVDRip", "HC HD-Rip", "Unknown"],
        "excludedVisualTags": ["3D", "H-OU", "H-SBS"],
        "preferredEditions": _EDITIONS,
        "preferredEncodes": ["HEVC", "AV1", "AVC", "Unknown"],
        "preferredVisualTags": ["HDR+DV", "DV", "HDR10+", "HDR10", "HDR", "HLG", "10bit", "SDR",
                                "DV Only", "Unknown", "AI", "Upscaled", "IMAX"],
        "preferredAudioTags": ["Atmos", "DD+", "DD", "AAC", "OPUS", "PCM", "TrueHD", "DTS:X",
                               "DTS-HD MA", "DTS-HD", "DTS-ES", "DTS", "Unknown"],
        "preferredStreamTypes": ["debrid", "usenet", "stremio-usenet", "p2p", "http"],
        "excludedRegexPatterns": ["/\\b(sample|trailer|teaser|featurettes?|soundtrack|OST|song collection)\\b/i",
                                  "/\\bS\\d{1,2}\\b.*\\b(extras|bonus|behind the scenes)\\b/i"],
        "excludeUncached": False,
        "requiredSeederRange": [5, 100000], "seederRangeTypes": ["p2p"],
        "titleMatching": {"enabled": True, "mode": "exact", "similarityThreshold": 0.85,
                          "ambiguousResults": "keep"},
        "yearMatching": {"enabled": True, "tolerance": 1, "strict": True, "strictTypes": ["movie"]},
        "seasonEpisodeMatching": {"enabled": True, "strict": True},
        "digitalReleaseFilter": {"enabled": False, "tolerance": 0, "showInfoOnFilter": False},
        "enableMediaInfo": True,
        "enableSeadex": True,
        "excludeSeasonPacks": False,
        "bitrate": {"useMetadataRuntime": True, "resolution": {
            "2160p": _bitrate(6), "1440p": _bitrate(4), "1080p": _bitrate(1.5),
            "720p": _bitrate(0.8)}},
        "resultLimits": {"mode": "independent", "resolution": 3, "global": 9},
        "deduplicator": {"enabled": True, "keys": ["filename", "infoHash", "smartDetect"],
                         "multiGroupBehaviour": "aggressive", "cached": "single_result",
                         "uncached": "single_result", "p2p": "single_result",
                         "http": "single_result"},
        "sortCriteria": {"global": _sort(), "anime": _sort("seadex")},
        "sourceOrder": lineup,
    }


GUNNZ_MODE = {
    "autoPlay": {"enabled": True, "method": "matchingFile",
                 "attributes": ["resolution", "quality", "releaseGroup"]},
    "areYouStillThere": {"enabled": True, "episodesBeforeCheck": 6, "cooldownMinutes": 60},
    "prepareNextEpisode": True,
    "forceCacheNextEpisode": True,
    "precacheSelector": None,
    "precacheSingleStream": True,
    "preloadStreams": {"enabled": True, "selector": None, "singleStream": True},
    "externalDownloads": False,
    "hideErrors": True,
    "statistics": {"enabled": False, "position": "bottom",
                   "statsToShow": ["addon", "filter", "timing"],
                   "showFilterStatsOnNoStreams": True},
}

LANGUAGES = ["English", "Multi", "Dual Audio", "Unknown"]

PERSONAL = ("tmdbApiKey",) + tuple(f"{lst}{cat}" for lst in
                                    ("excluded", "required", "included", "preferred")
                                    for cat in ("Languages", "Subtitles"))


def gunnz(statuses: list[dict]) -> dict:
    lineup, slow = source_lineup(statuses)
    return {
        "id": "gunnz", "label": "Gunnz Preferred Build",
        "filters": FilterConfig.model_validate(gunnz_filters(lineup)).dump(),
        "mode": GUNNZ_MODE, "keep": list(PERSONAL), "slowSources": slow,
        "languages": LANGUAGES,
    }
