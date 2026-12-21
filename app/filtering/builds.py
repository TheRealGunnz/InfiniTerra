from __future__ import annotations

from .config import FilterConfig

MBPS = 1_000_000
SOURCE_SLOW_MS = 3000

_BROAD = {"torrentio", "torrentio_np", "torrentio_ru", "comet", "mediafusion", "meteor",
          "stremthru_torz", "peerflix", "torrentsdb", "zilean", "dmm", "cometnet", "knaben",
          "bitsearch", "therarbg", "tpb", "extto", "torrentz", "tgx", "bt4g", "torlock",
          "torrentdownloads", "x1337x", "uindex", "cauldron", "torrentclaw", "orion",
          "limetorrents", "kickass"}
_SECTOR = {"yts": "movies", "eztv": "TV", "rutor": "Russian", "seadex": "anime",
           "animetosho": "anime", "subsplease": "anime", "nekobt": "anime", "tsukihime": "anime",
           "tokyotosho": "anime", "nyaa": "anime"}
_DIRECT = {"kimcartoon", "wcotv", "anipm", "hdhub"}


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


def _bitrate(lo_mbps: float, hi_mbps: float) -> dict:
    r = [lo_mbps * MBPS, hi_mbps * MBPS]
    return {"movies": r, "series": r, "anime": r}


def _sort(*extra: str) -> list[dict]:
    keys = ["resolution", "cached", "streamType", "language", *extra, "quality", "encode",
            "visualTag", "audioTag", "releaseScore", "seeders", "addon"]
    return [{"key": k, "direction": "desc"} for k in keys]


def gunnz_filters(lineup: list[str]) -> dict:
    return {
        "tvPreset": "webos26",
        "preferredResolutions": _RES,
        "excludedQualities": ["CAM", "TS", "TC", "SCR", "BluRay REMUX"],
        "preferredQualities": ["WEB-DL", "BluRay", "WEBRip", "HDTV", "HDRip", "DVD REMUX",
                               "DVDRip", "HC HD-Rip", "Unknown"],
        "excludedVisualTags": ["3D", "H-OU", "H-SBS", "AI", "Upscaled"],
        "preferredEncodes": ["HEVC", "AV1", "AVC", "Unknown"],
        "preferredVisualTags": ["HDR+DV", "DV", "HDR10+", "HDR10", "HDR", "HLG", "10bit", "SDR",
                                "DV Only", "Unknown"],
        "preferredAudioTags": ["Atmos", "DD+", "DD", "AAC", "OPUS", "PCM", "Unknown"],
        "preferredStreamTypes": ["debrid", "usenet", "stremio-usenet", "p2p", "http"],
        "excludedRegexPatterns": ["/\\b(sample|trailer|teaser|featurettes?|soundtrack|OST|song collection)\\b/i",
                                  "/\\bS\\d{1,2}\\b.*\\b(extras|bonus|behind the scenes)\\b/i"],
        "excludeUncached": True,
        "requiredSeederRange": [5, 100000], "seederRangeTypes": ["p2p"],
        "titleMatching": {"enabled": True, "mode": "exact", "similarityThreshold": 0.85,
                          "ambiguousResults": "keep"},
        "yearMatching": {"enabled": True, "tolerance": 1, "strict": True, "strictTypes": ["movie"]},
        "seasonEpisodeMatching": {"enabled": True, "strict": True},
        "digitalReleaseFilter": {"enabled": True, "tolerance": 0, "showInfoOnFilter": False},
        "enableSeadex": True,
        "excludeSeasonPacks": False,
        "bitrate": {"useMetadataRuntime": True, "resolution": {
            "2160p": _bitrate(6, 45), "1440p": _bitrate(4, 30), "1080p": _bitrate(1.5, 25),
            "720p": _bitrate(0.8, 12)}},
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
    "areYouStillThere": {"enabled": False, "episodesBeforeCheck": 3, "cooldownMinutes": 60},
    "prepareNextEpisode": True,
    "forceCacheNextEpisode": True,
    "precacheSelector": None,
    "precacheSingleStream": True,
    "preloadStreams": {"enabled": True, "selector": None, "singleStream": True},
    "externalDownloads": False,
    "hideErrors": True,
    "statistics": {"enabled": False, "position": "bottom",
                   "statsToShow": ["addon", "filter", "timing"],
                   "showFilterStatsOnNoStreams": False},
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
