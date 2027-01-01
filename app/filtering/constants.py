"""Every value a filter can name, spelled as AIOStreams spells it."""

RESOLUTIONS = ["2160p", "1440p", "1080p", "720p", "576p", "480p", "360p", "240p", "144p",
               "Unknown"]
QUALITIES = ["BluRay REMUX", "BluRay", "WEB-DL", "WEBRip", "DCPRip", "HDRip", "HC HD-Rip", "DVD REMUX",
             "DVDRip", "HDTV", "CAM", "TS", "TC", "SCR", "Unknown"]
ENCODES = ["AV1", "HEVC", "AVC", "VC-1", "XviD", "DivX", "MPEG-4", "Unknown"]
VISUAL_TAGS = ["HDR+DV", "DV Only", "HDR Only", "HDR10+", "HDR10", "DV", "HDR", "HLG", "10bit",
               "3D", "IMAX", "AI", "Upscaled", "SDR", "H-OU", "H-SBS", "Unknown"]
AUDIO_TAGS = ["Atmos", "DD+", "DD", "DTS:X", "DTS-HD MA", "DTS-HD", "DTS-ES", "DTS", "TrueHD",
              "PCM", "OPUS", "FLAC", "AAC", "Unknown"]
AUDIO_CHANNELS = ["2.0", "5.1", "6.1", "7.1", "Unknown"]
STREAM_TYPES = ["p2p", "live", "stremio-usenet", "archive", "usenet", "debrid", "http",
                "external", "youtube", "error", "statistic", "info"]
PASSTHROUGH_STAGES = ["filter", "language", "subtitle", "dedup", "limit", "excluded", "required",
                      "title", "year", "episode", "digitalRelease"]
# the last four are InfiniTerra's own; releaseScore rates the release group by a
# built-in community list
SORT_KEYS = ["quality", "resolution", "language", "subtitle", "visualTag", "audioTag",
             "audioChannel", "streamType", "encode", "size", "service", "seeders", "private",
             "age", "addon", "regexPatterns", "cached", "library", "keyword",
             "streamExpressionMatched", "streamExpressionScore", "regexScore", "seadex",
             "bitrate", "releaseGroup", "indexer", "network", "edition", "releaseScore"]
SMART_ATTRIBUTES = ["size", "bitrate", "resolution", "quality", "encode", "releaseGroup",
                    "edition", "remastered", "network", "container", "visualTags", "audioTags",
                    "audioChannels", "languages", "repack", "proper", "country"]
DEFAULT_SMART_ATTRIBUTES = ["size", "resolution", "quality", "visualTags", "audioTags",
                            "audioChannels", "languages", "encode", "edition", "network",
                            "remastered", "releaseGroup"]
MERGE_FIELDS = ["languages", "subtitles", "library", "seadex", "sizes", "idMatched"]

# a range's end at one of these means "no limit" (size in bytes, bitrate in
# bits a second, age in hours)
MAX_SEEDERS = 1000
MAX_AGE = 6480 * 24
MAX_SIZE = 100_000_000_000
MAX_BITRATE = 250_000_000

# every service id an expression may name: AIOStreams' and InfiniTerra's own
SERVICES = ["realdebrid", "debridlink", "premiumize", "alldebrid", "torbox", "easydebrid",
            "debrider", "putio", "pikpak", "offcloud", "seedr", "easynews", "nzbdav", "altmount",
            "nntp", "stremthru_newz", "aiostreams", "torrin", "qbittorrent", "stremthru",
            "deepbrid"]

# endings some usenet indexers add to a name; "*" stands for any ending
REPOST_SUFFIXES = [
    "RP", "1", "NZBGeek", "[N-Z-B]", "Obfuscated", "Obfuscation", "Scrambled", "sample",
    "Pre", "postbot", "xpost", "Rakuv*", "WhiteRev", "BUYMORE", "AsRequested",
    "AlternativeToRequested", "GEROV", "Z0iDS3N", "Chamele0n", "4P", "4Planet", "AlteZachen",
    "RePACKPOST", "FTP", "xpo"]

NETWORKS = ["Netflix", "Prime Video", "Disney+", "HBO Max", "Hulu", "Apple TV", "Paramount+",
            "Peacock", "Showtime", "SkyShowtime", "Crunchyroll", "AMC", "Adult Swim",
            "Animal Planet", "Cartoon Network", "CBS", "Crave", "Criterion Channel",
            "DC Universe", "Google TV", "Hallmark", "iTunes", "MGM+", "Movies Anywhere", "NBC",
            "Nickelodeon", "PBS", "Sony", "Sony Pictures Core", "Stan", "SYFY",
            "The Roku Channel", "VICE", "Unknown"]
EDITIONS = ["Anniversary Edition", "Collector's Edition", "Color Corrected",
            "Criterion Collection", "Diamond Edition", "Director's Cut", "Dragon Box",
            "Encore Edition", "Extended Edition", "Final Cut", "IMAX", "Remastered",
            "Special Edition", "Superfan Edition",
            "Theatrical", "Ultimate Edition", "Uncut",
            "Unrated", "Proper", "Repack", "None", "Unknown"]
