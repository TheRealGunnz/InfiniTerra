from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

@dataclass
class CachedFile:

    file_id: int | str | None
    name: str
    size: int | None
    link: str | None = None

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".webm", ".mpg", ".mpeg"}

def is_video(name: str) -> bool:
    return any(name.lower().endswith(e) for e in VIDEO_EXT)

class DebridService(ABC):
    name: str = "base"
    short: str = "??"
    cache_chunk: int = 100
    supports_cache_check: bool = True

    def __init__(self, api_key: str):
        self.api_key = api_key

    @abstractmethod
    async def check_cached(
        self, client: httpx.AsyncClient, hashes: list[str]
    ) -> dict[str, list[CachedFile] | None]:
        pass

    @abstractmethod
    async def resolve(
        self,
        client: httpx.AsyncClient,
        info_hash: str,
        file_idx: int | None,
        season: int | None,
        episode: int | None,
    ) -> str | None:
        pass

    async def validate_key(self, client: httpx.AsyncClient) -> bool:
        return False

def pick_file(
    files: list[CachedFile],
    file_idx: int | None,
    season: int | None,
    episode: int | None,
) -> CachedFile | None:
    if not files:
        return None
    video = [f for f in files if f.name and is_video(f.name)]
    pool = video or files

    if file_idx is not None and 0 <= file_idx < len(pool):
        return pool[file_idx]

    if episode is not None:
        if season is not None:
            from ..parsing import parse_title
            for f in pool:
                p = parse_title(f.name)
                if episode in p.episodes and (not p.seasons or season in p.seasons):
                    return f
        else:
            from ..parsing.anime import parse_anime
            for f in pool:
                if parse_anime(f.name).has_episode(episode):
                    return f

    return max(pool, key=lambda f: f.size or 0)
