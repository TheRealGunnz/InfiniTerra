import math
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

_SIZE_UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
               "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}


def parse_size(s: str | int | float | None) -> int | None:
    """'1.4 GiB' / '6.9 GB' / 7421234567 -> bytes"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    m = re.search(r"([\d.,]+)\s*([kmgt]?i?b)", s.strip().lower())
    if not m:
        if re.fullmatch(r"\d+", s.strip()):
            return int(s.strip())
        return None
    try:
        num = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return int(num * _SIZE_UNITS.get(m.group(2), 1))


def hash_from_magnet(magnet: str | None) -> str | None:
    if not magnet:
        return None
    m = re.search(r"xt=urn:btih:([a-zA-Z0-9]+)", magnet)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 40:
        return h.lower()
    try:
        import base64
        return base64.b32decode(h.upper()).hex()
    except Exception:
        return None


def hash_from_torrent(data: bytes | None) -> str | None:
    """The info hash of a .torrent file: the SHA-1 of its bencoded "info"
    dictionary, exactly as stored. None for anything that isn't one."""
    import hashlib

    def skip(i: int, depth: int = 0) -> int:
        if depth > 64:
            raise ValueError("too deep")
        c = data[i:i + 1]
        if c == b"i":
            return data.index(b"e", i) + 1
        if c in (b"l", b"d"):
            i += 1
            while data[i:i + 1] != b"e":
                i = skip(i, depth + 1)
            return i + 1
        if c.isdigit():
            colon = data.index(b":", i)
            return colon + 1 + int(data[i:colon])
        raise ValueError("not bencode")

    if not data or data[:1] != b"d":
        return None
    try:
        i = 1
        while data[i:i + 1] != b"e":
            colon = data.index(b":", i)
            key_end = colon + 1 + int(data[i:colon])
            key = data[colon + 1:key_end]
            end = skip(key_end)
            if key == b"info" and data[key_end:key_end + 1] == b"d":
                return hashlib.sha1(data[key_end:end]).hexdigest()
            i = end
    except (ValueError, IndexError):
        return None
    return None


def age_hours(posted) -> float | None:
    """Hours since a date given as a unix time, ISO 8601 or a mail-style date."""
    if posted in (None, "", 0, "0"):
        return None
    try:
        try:
            at = float(posted)
            at = at / 1000 if at > 1e11 else at
        except ValueError:
            text = str(posted).strip()
            try:
                d = datetime.fromisoformat(text)
            except ValueError:
                d = parsedate_to_datetime(text)
            at = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    # usenet and BitTorrent are no older than this; anything else is no date
    return max(0.0, (time.time() - at) / 3600) if math.isfinite(at) and at > 3e8 else None


@dataclass
class Torrent:
    info_hash: str
    title: str
    size: int | None
    seeders: int | None
    tracker: str
    magnet: str | None = None
    file_idx: int | None = None
    trusted: bool = False
    official: bool = False              # the site's own staff posted it (1TamilMV): ranked up
    posted: object = None               # when, in any form age_hours() reads
    filename: str | None = None         # the file inside, when a source says so
    folder: str | None = None           # and the name of the torrent around it
    languages: list[str] = field(default_factory=list)
    provider: str = ""                  # the source that found it
    age: float | None = None            # hours
    adult: bool = False                 # the source filed it as porn

    def __post_init__(self):
        self.title = "".join(c for c in str(self.title)[:512] if ord(c) >= 32)
        if self.age is None:
            self.age = age_hours(self.posted)
        if self.info_hash and not re.fullmatch(
                r"[0-9a-fA-F]{40}|[a-zA-Z2-7]{32}", str(self.info_hash)):
            self.info_hash = ""


class Scraper(ABC):
    name: str = "base"
    supports: set[str] = {"movie", "series"}

    @abstractmethod
    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        media_type: str,
        imdb_id: str | None = None,
        season: int | None = None,
        episode: int | None = None,
    ) -> list[Torrent]:
        """Return raw torrents matching the query. Never raise — return [] on failure."""
