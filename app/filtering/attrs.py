"""What a file name says about a release: resolution, quality, tags, languages
and the rest, in AIOStreams' terms. The patterns come from AIOStreams' parser
and are kept in app/data/parse_tables.json."""

import re
import json
from ..parsing.editions import version_editions
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import regex

from .constants import REPOST_SUFFIXES, RESOLUTIONS
from .release import parse_release, rx

_TABLES = json.loads((Path(__file__).parent.parent / "data" / "parse_tables.json").read_text())
_LANG = _TABLES["languages"]
LANGUAGES: list[str] = _LANG["names"]


@lru_cache(maxsize=1)
def _patterns() -> dict[str, list[tuple[str, regex.Pattern]]]:
    return {k: [(n, rx(src, "i")) for n, src in v.items()]
            for k, v in _TABLES["patterns"].items()}


_REPOST = rx("(?:-(?:" + "|".join(
    regex.escape(s[:-1]) + "[a-z0-9]*" if s.endswith("*") else regex.escape(s)
    for s in REPOST_SUFFIXES) + r"))+(?=(?:\.[a-z0-9]{2,4})?$)", "i")


def strip_repost(name: str) -> str:
    return _REPOST.sub("", name, count=1)


@dataclass
class File:
    title: str | None = None
    year: str | None = None
    country: str | None = None
    episode_title: str | None = None
    date: str | None = None
    seasons: list[int] = field(default_factory=list)
    episodes: list[int] = field(default_factory=list)
    season_pack: bool = False
    resolution: str | None = None
    quality: str | None = None
    encode: str | None = None
    group: str | None = None
    visual: list[str] = field(default_factory=list)
    audio: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    subtitles: list[str] = field(default_factory=list)
    editions: list[str] = field(default_factory=list)
    network: str | None = None
    container: str | None = None
    extension: str | None = None
    repack: bool = False
    proper: bool = False
    upscaled: bool = False
    subbed: bool = False
    dubbed: bool = False
    # from a media probe, when one is known
    media_quality: str | None = None
    media_source: str | None = None
    audio_tracks: list[dict] = field(default_factory=list)
    subtitle_tracks: list[dict] = field(default_factory=list)
    dv_profile: int | None = None
    dv_compatibility: int | None = None


def _first(text, kind):
    return next((n for n, p in _patterns()[kind] if p.search(text)), None)


def _every(text, kind):
    return [n for n, p in _patterns()[kind] if p.search(text)]


def _resolution(r: str | None) -> str | None:
    if not r:
        return None
    r = r.lower()
    if r == "4k":
        return "2160p"
    if r in RESOLUTIONS:
        return r
    m = regex.fullmatch(r"(\d+)p", r)
    if m:
        n = int(m[1])
        return min(RESOLUTIONS[:-1], key=lambda x: abs(int(x[:-1]) - n))
    return None


def language_name(value: str | None) -> str | None:
    """A language's name in our list, from a code or a name; None if unknown."""
    if not value:
        return None
    v = value.strip().lower()
    return _LANG["norm"].get(v) or next((x for x in LANGUAGES if x.lower() == v), None) \
        or (_LANG["norm"].get(v.split("-")[0]) if "-" in v else None)


def language_code(name: str) -> str | None:
    return _LANG["toCode"].get(name)


def languages_from_flags(text: str | None) -> list[str]:
    flags = dict.fromkeys(regex.findall("[\U0001F1E6-\U0001F1FF]{2}", text or ""))
    return list(dict.fromkeys(x for x in map(_LANG["flags"].get, flags) if x))


def country_code(value: str | None) -> str | None:
    v = (value or "").strip().upper()
    if len(v) == 2:
        return "GB" if v == "UK" else v
    return _TABLES["countries"].get(v) if len(v) == 3 else None


_PARSED_LANG = {"multi audio": "Multi", "dual audio": "Dual Audio", "multi subs": None}


@lru_cache(maxsize=20000)
def _parse(name: str) -> File:
    r = parse_release(strip_repost(name))
    title = r.get("title") or ""
    text = name
    if len(title) > 4:
        t = rx("[._ ]".join(map(regex.escape, title.split(" "))), "i")
        text = t.sub("", text, count=1).strip()
        text = regex.sub(r"\s+", ".", text).strip(".")
    lang_text = text
    if (r.get("group") or "").lower() == "ind":
        lang_text = regex.sub("ind", "", text, count=1, flags=regex.I)
    langs = _every(lang_text, "languages")
    for x in r.get("languages") or ():
        n = _PARSED_LANG[x] if x in _PARSED_LANG else _LANG["code"].get(x.lower())
        if n:
            langs.append(n)
    editions = list(r.get("editions") or [])
    # Encore and Superfan come first, for formatters that show one edition
    found = version_editions(name)
    own = [e for e in ("Encore Edition", "Superfan Edition") if e in found]
    if own and "Extended Edition" not in found:
        found.append("Extended Edition")
    editions = list(dict.fromkeys(own + editions + found))
    return File(
        title=title or None, year=r.get("year") or None, country=r.get("country"),
        episode_title=r.get("episodeTitle"), date=r.get("date") or None,
        seasons=r.get("seasons") or [], episodes=r.get("episodes") or [],
        season_pack=bool(r.get("seasons") and not r.get("episodes")),
        resolution=_resolution(r.get("resolution")) or _first(text, "resolutions"),
        quality=_first(text, "qualities"), encode=_first(text, "encodes"),
        group=r.get("group") or None, visual=_every(text, "visualTags"),
        audio=_every(text, "audioTags"), channels=_every(text, "audioChannels"),
        languages=list(dict.fromkeys(langs)), editions=editions,
        network=r.get("network"), container=r.get("container"),
        extension=r.get("extension"), repack=bool(r.get("repack")),
        proper=bool(r.get("proper")), upscaled=bool(r.get("upscaled")),
        subbed=bool(r.get("subbed")), dubbed=bool(r.get("dubbed")))


_LISTS = ("seasons", "episodes", "visual", "audio", "channels", "languages", "subtitles",
          "editions", "audio_tracks", "subtitle_tracks")


def _copy(f: File) -> File:
    return File(**{**f.__dict__, **{k: list(getattr(f, k)) for k in _LISTS}})


def parse_file(filename: str | None, folder: str | None = None, size: int | None = None,
               folder_size: int | None = None, languages=()) -> File:
    """Read a file name and the name of the torrent or folder it is in; the
    file's own name wins where both say something."""
    a = _parse(filename) if filename else None
    b = _parse(folder) if folder and folder != filename else None
    if a is None or b is None:
        out = _copy(a or b or File())
    else:
        def rich(f):
            return sum(v not in (None, "", False) for v in f.__dict__.values())
        out = _copy(a)
        for k, v in b.__dict__.items():
            if k in ("seasons", "episodes"):
                setattr(out, k, list(getattr(a, k) or v))
            elif isinstance(v, list):
                setattr(out, k, list(dict.fromkeys([*v, *getattr(a, k)])))
            elif not getattr(a, k):
                setattr(out, k, v)
        out.title = (a if rich(a) >= rich(b) else b).title or b.title or a.title
        out.season_pack = a.season_pack or b.season_pack
    if languages:
        out.languages = list(dict.fromkeys([*out.languages, *languages]))
    if out.episodes and not out.season_pack and (
            (folder_size and size and folder_size > size * 2) or len(out.episodes) > 5):
        out.season_pack = True
    return out
