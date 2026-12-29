"""Torrent release-name parsing. Minimal regex implementation for M1 —
interface-compatible with swapping in PTT (parse-torrent-title) later."""

import re
from dataclasses import dataclass, field

_RES_PATTERNS = [
    ("2160p", re.compile(r"\b(?:2160p|4k|uhd)\b|ultra[ .\-_]?hd", re.I)),
    ("1440p", re.compile(r"\b(?:1440p|2k)\b", re.I)),
    ("1080p", re.compile(r"\b1080[pi]\b", re.I)),
    ("720p", re.compile(r"\b720[pi]\b", re.I)),
    ("576p", re.compile(r"\b576p\b", re.I)),
    ("480p", re.compile(r"\b480p\b", re.I)),
    ("360p", re.compile(r"\b360p\b", re.I)),
]

_TRASH = ["r5", "cam", "hdcam", "ts", "telesync", "tc", "telecine", "scr", "screener", "dvdscr", "workprint"]
_TRASH_TAG = {"cam": "cam", "hdcam": "cam", "workprint": "cam",
              "ts": "ts", "telesync": "ts", "tc": "ts", "telecine": "ts",
              "scr": "scr", "screener": "scr", "dvdscr": "scr", "r5": "r5"}
_RE_QUALITY = re.compile(
    r"\b(remux|blu[-. ]?ray|brrip|bdrip|web[-. ]?dl|webrip|web|hdtv|hdrip|dvdrip|dvd|uhdrip)\b",
    re.I,
)

_RE_SE = re.compile(r"[Ss](\d{1,2})[Ee](\d{1,3})\b")
_RE_SEASON_ONLY = re.compile(r"\b[Ss](\d{1,2})\b|\b[Ss]eason[ ._]?(\d{1,2})\b")
_RE_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
_RE_NXN = re.compile(r"\b(\d{1,2})x(\d{1,3})\b")

_VISUAL = [
    ("hdr10+", re.compile(r"hdr10\+", re.I)),
    ("hdr10", re.compile(r"\bhdr10\b", re.I)),
    ("dv", re.compile(r"\b(?:dv|dovi|dolby[ .\-_]?vision)\b", re.I)),
    ("hdr", re.compile(r"\bhdr\b", re.I)),
    ("sdr", re.compile(r"\bsdr\b", re.I)),
    ("imax", re.compile(r"\bimax\b", re.I)),
    ("10bit", re.compile(r"\b10[ .\-_]?bit\b", re.I)),
    ("3d", re.compile(r"\b3d\b|sbs|half[ .\-_]?sbs", re.I)),
    ("ai", re.compile(r"\b(?:ai[ .\-_]?(?:upscale|enhanced?)|upscaled)\b", re.I)),
]
_NETWORK = [
    ("netflix", re.compile(r"\b(?:nf|netflix)\b", re.I)),
    ("amzn", re.compile(r"\b(?:amzn|amazon)\b", re.I)),
    ("hulu", re.compile(r"\bhulu\b", re.I)),
    ("disney+", re.compile(r"\b(?:dsnp|disney\+?|disneyplus)\b", re.I)),
    ("hbo", re.compile(r"\b(?:hbo|hbomax|hmax)\b", re.I)),
    ("atvp", re.compile(r"\b(?:atvp|apple[ .\-_]?tv\+?)\b", re.I)),
    ("paramount+", re.compile(r"\b(?:pcok|paramount\+?|pplus)\b", re.I)),
    ("peacock", re.compile(r"\bpeacock\b", re.I)),
]
_EDITIONS = [
    ("proper", re.compile(r"\bproper\b", re.I)),
    ("repack", re.compile(r"\brepack\b", re.I)),
    ("remastered", re.compile(r"\bremastered\b", re.I)),
    ("theatrical", re.compile(r"\btheatrical\b", re.I)),
    ("directors.cut", re.compile(r"\b(?:directors?\.?cut|dc)\b", re.I)),
    ("extended", re.compile(r"\bextended\b", re.I)),
    ("open.matte", re.compile(r"\bopen[ .\-_]?matte\b", re.I)),
    ("unrated", re.compile(r"\bunrated\b", re.I)),
    ("final.cut", re.compile(r"\bfinal[ .\-_]?cut\b", re.I)),
    ("special.edition", re.compile(r"\bspecial[ .\-_]?edition\b", re.I)),
]
_AUDIO = [
    ("atmos", re.compile(r"\batmos\b", re.I)),
    ("dd+", re.compile(r"\b(?:dd\+|ddp|dd[ .\-_]?plus|e-?ac-?3)\b", re.I)),
    ("dd", re.compile(r"\bdd\b", re.I)),
    ("truehd", re.compile(r"\btruehd\b", re.I)),
    ("dts-hd", re.compile(r"\bdts[ .\-_]?hd\b", re.I)),
    ("dts", re.compile(r"\bdts\b", re.I)),
    ("flac", re.compile(r"\bflac\b", re.I)),
    ("aac", re.compile(r"\baac(?:[ .\-_]?\d\.\d)?\b", re.I)),
    ("opus", re.compile(r"\bopus\b", re.I)),
    ("lpcm", re.compile(r"\blpcm\b", re.I)),
]
_RE_CHANNELS = re.compile(r"\b(7\.1|5\.1|2\.0|1\.0)\b")
_RE_GROUP = re.compile(r"-([A-Za-z0-9_]+)(?:\.(?:mkv|mp4|m4v|avi|mov|webm|torrent))?$", re.I)
_LANG = [
    ("multi", re.compile(r"\bmulti(?:\d|lang|audio)?\b", re.I)),
    ("dual", re.compile(r"\bdual\b", re.I)),
    ("en", re.compile(r"\beng(?:lish)?\b", re.I)),
    ("fr", re.compile(r"\b(?:french|francais)\b", re.I)),
    ("de", re.compile(r"\b(?:german|deutsch)\b", re.I)),
    ("es", re.compile(r"\b(?:spanish|espanol|castellano)\b", re.I)),
    ("it", re.compile(r"\bitalian\b", re.I)),
    ("pt", re.compile(r"\bportuguese\b", re.I)),
    ("ja", re.compile(r"\bjapanese\b", re.I)),
    ("ko", re.compile(r"\bkorean\b", re.I)),
    ("hi", re.compile(r"\b(?:hindi|indian)\b", re.I)),
    ("pl", re.compile(r"\bpolish\b", re.I)),
    ("ru", re.compile(r"\brussian\b", re.I)),
]
_SUB_MULTI = re.compile(r"\b(?:multi[\s._-]*subs?|subpack|all[\s._-]*subs?)\b", re.I)
_SUB_LANG = re.compile(r"\b([a-z]{2})[\s._-]*subs?\b", re.I)


from .timelimit import time_limit

@dataclass
class ParsedTitle:
    raw: str
    resolution: str = "unknown"
    quality: str | None = None
    is_trash: bool = False
    trash_tag: str | None = None
    seasons: list[int] = field(default_factory=list)
    episodes: list[int] = field(default_factory=list)
    year: int | None = None
    codec: str | None = None
    visual: list[str] = field(default_factory=list)
    audio: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    group: str | None = None
    languages: list[str] = field(default_factory=list)
    subtitles: list[str] = field(default_factory=list)
    network: str | None = None
    editions: list[str] = field(default_factory=list)


def _tokens(raw: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", raw.lower())


def parse_title(raw: str) -> ParsedTitle:
    with time_limit(raw):
        return _parse_title(raw)
    return ParsedTitle(raw=raw)  # timed out: nothing known about this name


def _parse_title(raw: str) -> ParsedTitle:
    t = ParsedTitle(raw=raw)
    tokens = set(_tokens(raw))

    for canonical, pattern in _RES_PATTERNS:
        if pattern.search(raw):
            t.resolution = canonical
            break

    qm = _RE_QUALITY.search(raw)
    if qm:
        t.quality = qm.group(1).lower().replace(" ", "").replace("-", "")

    t.is_trash = any(tok in tokens for tok in _TRASH) or t.quality in _TRASH
    if t.is_trash:
        for tok in _TRASH:
            if tok in tokens or t.quality == tok:
                t.trash_tag = _TRASH_TAG.get(tok, "cam")
                break

    if "x265" in tokens or "hevc" in tokens or "h265" in tokens:
        t.codec = "hevc"
    elif "x264" in tokens or "h264" in tokens or "avc" in tokens:
        t.codec = "avc"
    elif "av1" in tokens:
        t.codec = "av1"

    for m in _RE_SE.finditer(raw):
        s, e = int(m.group(1)), int(m.group(2))
        if s not in t.seasons:
            t.seasons.append(s)
        t.episodes.append(e)
    if not t.seasons:
        for m in _RE_SEASON_ONLY.finditer(raw):
            t.seasons.append(int(m.group(1) or m.group(2)))
    if not t.episodes:
        for m in _RE_NXN.finditer(raw):
            t.seasons.append(int(m.group(1)))
            t.episodes.append(int(m.group(2)))

    for y in _RE_YEAR.finditer(raw):
        yr = int(y.group(1))
        if 1900 <= yr <= 2100:
            t.year = yr
            break

    for tag, pat in _VISUAL:
        if pat.search(raw):
            t.visual.append(tag)
    for tag, pat in _AUDIO:
        if pat.search(raw):
            t.audio.append(tag)
    t.channels = sorted(set(_RE_CHANNELS.findall(raw)), reverse=True)
    gm = _RE_GROUP.search(raw)
    if gm:
        t.group = gm.group(1)
    for tag, pat in _LANG:
        if pat.search(raw):
            t.languages.append(tag)
    if _SUB_MULTI.search(raw):
        t.subtitles.append("multi")
    for m in _SUB_LANG.finditer(raw):
        if m.group(1) not in t.subtitles:
            t.subtitles.append(m.group(1))
    for tag, pat in _NETWORK:
        if pat.search(raw):
            t.network = tag
            break
    for tag, pat in _EDITIONS:
        if pat.search(raw):
            t.editions.append(tag)

    return t
