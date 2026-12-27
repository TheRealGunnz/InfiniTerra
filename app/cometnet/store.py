"""In-memory CometNet torrent store — hash-indexed, title-indexed, TTL."""

import re
import time
from collections import defaultdict

from .messages import TorrentMetadata

MAX_AGE = 604800.0


def _norm(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


class TorrentStore:
    def __init__(self, maxsize: int = 200_000):
        self.by_hash: dict[str, TorrentMetadata] = {}
        self.by_imdb: dict[str, set[str]] = defaultdict(set)
        self._norm_title: dict[str, str] = {}
        self.maxsize = maxsize

    def has(self, info_hash: str) -> bool:
        return info_hash in self.by_hash

    def put(self, t: TorrentMetadata) -> bool:
        if len(self.by_hash) >= self.maxsize:
            self._evict()
        if t.info_hash in self.by_hash:
            return False
        self.by_hash[t.info_hash] = t
        if t.imdb_id:
            self.by_imdb[t.imdb_id].add(t.info_hash)
        self._norm_title[t.info_hash] = _norm(t.title)
        return True

    def for_imdb(self, imdb_id: str, limit: int = 200) -> list[TorrentMetadata]:
        out = []
        for h in self.by_imdb.get(imdb_id, ()):
            if len(out) >= limit:
                break
            t = self.by_hash.get(h)
            if t:
                out.append(t)
        return out

    def by_hashes(self, hashes: list[str]) -> list[TorrentMetadata]:
        return [t for h in hashes if (t := self.by_hash.get(h))]

    def search_title(self, title: str, limit: int = 50) -> list[TorrentMetadata]:
        words = set(_norm(title).split())
        if not words:
            return []
        out = []
        for h, norm in self._norm_title.items():
            if len(out) >= limit:
                break
            if words <= set(norm.split()):
                out.append(self.by_hash[h])
        return out

    def _evict(self) -> None:
        now = time.time()
        dead = [h for h, t in self.by_hash.items()
                if now - t.updated_at > MAX_AGE]
        for h in dead[: max(len(dead), self.maxsize // 20)]:
            t = self.by_hash.pop(h, None)
            self._norm_title.pop(h, None)
            if t and t.imdb_id and h in self.by_imdb[t.imdb_id]:
                self.by_imdb[t.imdb_id].discard(h)
        if not dead:
            old = sorted(self.by_hash.items(),
                         key=lambda kv: kv[1].updated_at)[: self.maxsize // 10]
            for h, t in old:
                self.by_hash.pop(h, None)
                self._norm_title.pop(h, None)
                if t.imdb_id:
                    self.by_imdb[t.imdb_id].discard(h)

    def __len__(self):
        return len(self.by_hash)
