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


def age_hours(posted) -> float | None:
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
    posted: object = None
    filename: str | None = None
    folder: str | None = None
    languages: list[str] = field(default_factory=list)
    provider: str = ""
    age: float | None = None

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
        pass
