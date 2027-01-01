import json
import re
from functools import lru_cache
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace

import httpx
from ..parsing.trailers import is_trailer
from ..parsing.unsafe import is_bait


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


_ARCHIVES = (".zip", ".rar", ".7z", ".tar", ".iso")


def only_archives(files) -> bool:
    """The service holds it as an archive (TorBox zips some huge packs into one
    file): nothing in it can be streamed."""
    names = [f.name.lower() for f in files or [] if f.name]
    return bool(names) and not any(map(is_video, names)) \
        and any(n.endswith(_ARCHIVES) for n in names)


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

    async def progress(self, client: httpx.AsyncClient, info_hash: str) -> dict | None:
        """{state: "downloading"|"queued", percent, eta (seconds)} for a torrent
        this account is still fetching; None when it isn't, or can't be told."""
        return None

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


_DASHED = re.compile(r"^(\d{1,2})-(\d{2})(?=[ ._])")


def _numbered(files: list[CachedFile]) -> list[tuple[CachedFile, CachedFile]]:
    """A pack that names its files "2-01 Title" means season 2 episode 1.
    Only when most of its videos are named so (one "1-23 ..." may be anything).
    Returns (file with that written as S02E01, the real file) pairs."""
    videos = [f for f in files if f.name and is_video(f.name)]
    dashed = [f for f in videos if _DASHED.match(base_name(f.name))]
    if len(dashed) < 3 or len(dashed) * 2 <= len(videos):
        return [(f, f) for f in files]
    out = []
    for f in files:
        name = f.name
        if f in dashed:
            name = _DASHED.sub(lambda m: f"S{int(m[1]):02d}E{m[2]}", base_name(name))
        out.append((f if name == f.name else replace(f, name=name), f))
    return out


def _as_numbered(files):
    """(files with their numbering readable, renamed id -> the real file)"""
    if not files:
        return files, {}
    pairs = _numbered(files)
    return [new for new, _ in pairs], pairs


def lacks_episode(files: list[CachedFile], season: int | None,
                  episode: int | None, title: str | None = None) -> bool:
    """The files are numbered by season and episode, and the one asked for is
    not among them. A lone file may be numbered oddly, so it stands when the
    release's own title names this episode, or, without a title to go by,
    when the file is at least from the right season."""
    if season is None or episode is None:
        return False
    files = _as_numbered(files)[0]
    pool = [f for f in files if f.name and is_video(f.name)] \
        or [f for f in files if f.name]
    numbers = [_numbers(base_name(f.name)) for f in pool]
    if not any(e and s for e, s in numbers) or _episode_files(pool, season, episode):
        return False
    if len(pool) > 1:
        return True
    if title is None:
        return season not in numbers[0][1]
    episodes, seasons = _numbers(title)
    return not (episode in episodes and season in seasons)


def pick_file(
    files: list[CachedFile],
    file_idx: int | None,
    season: int | None,
    episode: int | None,
) -> CachedFile | None:
    """The file to play; see _pick."""
    renamed, pairs = _as_numbered(files)
    got = _pick(renamed, file_idx, season, episode)
    return next((real for new, real in pairs if new is got), None) if files else None


def _pick(
    files: list[CachedFile],
    file_idx: int | None,
    season: int | None,
    episode: int | None,
) -> CachedFile | None:
    """Season/episode filename match -> file with that torrent index ->
    largest video. file_idx is the file's index in the torrent, so it is
    compared with file_id where the service has ids, and otherwise used as a
    position in the full file list (never in the video-only subset)."""
    # a torrent with a program or its bait in it is not played at all: the
    # "video" beside one is part of the trap
    if any(is_bait(f.name) for f in files or []) or only_archives(files):
        return None
    if not files or lacks_episode(files, season, episode):
        return None     # never another episode in place of the one asked for
    pool = [f for f in files if f.name and is_video(f.name)] or files
    pool = [f for f in pool if not is_trailer(f.name)]      # nothing but trailers: nothing
    if not pool:
        return None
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
