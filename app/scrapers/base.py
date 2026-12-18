import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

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

    def __post_init__(self):
        self.title = "".join(c for c in str(self.title)[:512] if ord(c) >= 32)
        import re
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
