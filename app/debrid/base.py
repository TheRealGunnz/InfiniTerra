import json
from functools import lru_cache
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx


@dataclass
class CachedFile:
    """A file inside a cached torrent, as reported by instant-availability."""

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
        """hash -> file list if cached (may be None/unknown), absent key = not cached.
        Never raise — return {} on failure."""

    @abstractmethod
    async def resolve(
        self,
        client: httpx.AsyncClient,
        info_hash: str,
        file_idx: int | None,
        season: int | None,
        episode: int | None,
    ) -> str | None:
        """Full resolve at click time: ensure torrent exists on the service,
        pick the target file, unrestrict -> direct CDN URL. None on failure."""

    async def validate_key(self, client: httpx.AsyncClient) -> bool:
        """Cheap auth probe for the configure page."""
        return False


def magnet_of(info_hash: str) -> str:
    return f"magnet:?xt=urn:btih:{info_hash}"


def jdict(r: httpx.Response) -> dict:
    """The JSON object of a response, {} when it is anything else."""
    d = r.json()
    return d if isinstance(d, dict) else {}


def base_name(path) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


async def api_json(client, method: str, url: str,
                   max_bytes: int = 25_000_000, **kw) -> tuple[int, object]:
    """One provider API call -> (status, parsed JSON or None). Redirects are
    not followed (an API key must not travel to another host) and the body is
    capped. Network errors come back as (0, None)."""
    try:
        async with client.stream(method, url, follow_redirects=False, **kw) as r:
            body = b""
            async for chunk in r.aiter_bytes(64 * 1024):
                body += chunk
                if len(body) > max_bytes:
                    return 0, None
            status = r.status_code
    except httpx.HTTPError:
        return 0, None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


def _size(f: CachedFile) -> int:
    try:
        return int(f.size or 0)
    except (TypeError, ValueError):
        return 0


@lru_cache(maxsize=65536)
def _numbers(name: str) -> tuple[frozenset, frozenset]:
    """A file name's episodes and seasons. Season packs list hundreds of files
    and the same packs come up again and again, so each name is read once."""
    from ..parsing import parse_title
    p = parse_title(name)
    return frozenset(p.episodes), frozenset(p.seasons)


def _episode_files(pool, season, episode) -> list[CachedFile]:
    if season is not None:
        def hit(name):
            episodes, seasons = _numbers(name)
            return episode in episodes and (not seasons or season in seasons)
    else:
        from ..parsing.anime import parse_anime

        def hit(name):
            return parse_anime(name).has_episode(episode)
    for view in (base_name, str):
        found = [f for f in pool if f.name and hit(view(f.name))]
        if found:
            return found
    return []


def pick_file(
    files: list[CachedFile],
    file_idx: int | None,
    season: int | None,
    episode: int | None,
) -> CachedFile | None:
    """Season/episode filename match -> file with that torrent index ->
    largest video. file_idx is the file's index in the torrent, so it is
    compared with file_id where the service has ids, and otherwise used as a
    position in the full file list (never in the video-only subset)."""
    if not files:
        return None
    pool = [f for f in files if f.name and is_video(f.name)] or files
    if len(pool) == 1:
        return pool[0]

    if episode is not None:
        found = _episode_files(pool, season, episode)
        if found:
            return next((f for f in found if file_idx is not None
                         and f.file_id == file_idx), max(found, key=_size))

    if file_idx is not None:
        if any(f.file_id is not None for f in files):
            hit = next((f for f in pool if f.file_id == file_idx), None)
        else:
            hit = files[file_idx] if 0 <= file_idx < len(files) else None
            hit = hit if any(hit is f for f in pool) else None
        if hit:
            return hit

    return max(pool, key=_size)
