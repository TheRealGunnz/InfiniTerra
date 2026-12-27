"""Every source's answer to every search, shared by all users (2026-12-24).

One search for "Oppenheimer" asks some 40 sites; the next user who searches it
gets their answers from here instead of asking the sites again. Answers live
in a database file (settings.search_cache_path, on the Samsung drive) for up
to a day, and when the file reaches its cap (search_cache_max_gb) the oldest
go first. The most used are also kept in memory.

How fresh an answer must be depends on the title: see pipeline._freshness.
A fresh answer is used as it is. A stale one (still under a day old) is used
too, and the pipeline asks the site again in the background when the site's
pace allows. A failure is remembered for a few minutes so that a site that
is down or refusing isn't asked the same thing by every user at once.

Reads and writes run in threads, writes in batches, so the event loop never
waits on the disk. If the file can't be opened, the cache runs in memory."""

import asyncio
import collections
import copy
import dataclasses
import hashlib
import json
import logging
import sqlite3
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .scrapers.base import Torrent

log = logging.getLogger("infiniterra.searchcache")

MAX_AGE = 24 * 3600          # nothing older than a day is used
FAILED_FOR = 5 * 60          # a failure is remembered this long
_HOT = 30_000                # answers kept in memory
_FLUSH_EVERY = 0.5           # seconds between batched writes
_PRUNE_EVERY = 10 * 60
_FIELDS = [f.name for f in dataclasses.fields(Torrent)]
_ROW = 160                   # a row's own bytes and its share of the indexes

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    stored REAL NOT NULL,
    fresh REAL NOT NULL,
    ok INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    payload BLOB
);
CREATE INDEX IF NOT EXISTS answers_stored ON answers(stored);
"""


@dataclasses.dataclass
class Hit:
    results: list[Torrent]
    fresh: bool          # young enough to use without asking again
    ok: bool             # False: the site failed, recently


def key_for(sc, query: str, media_type: str, imdb_id, season, episode,
            query_only: bool, by_id: bool) -> str:
    """What makes two searches the same. Everything that sets the scraper up
    (its address, a key) is part of it, so sources a user added themselves, or
    keyed ones, never share answers with others."""
    setup = sorted((k, v) for k, v in vars(sc).items()
                   if not k.startswith("_") and isinstance(v, (str, int, float, bool)))
    ident = hashlib.sha1(repr((type(sc).__name__, setup)).encode()).hexdigest()[:16]
    q = " ".join(query.lower().split())
    if query_only:
        parts = (q,)
    elif by_id:
        parts = (imdb_id, season, episode)
    else:
        parts = (q, imdb_id, season, episode)
    return json.dumps([sc.name, ident, media_type, *parts], separators=(",", ":"))


def _rows(results: list[Torrent]) -> list[dict]:
    rows = []
    for t in results:
        d = {k: getattr(t, k) for k in _FIELDS}
        if d.get("posted") is not None:
            d.pop("age", None)          # worked out again from the date
        rows.append(d)
    return rows


def _pack(rows: list[dict]) -> bytes:
    return zlib.compress(json.dumps(rows, default=str, separators=(",", ":")).encode(), 6)


def _unpack(blob: bytes | None) -> list[dict]:
    if not blob:
        return []
    try:
        rows = json.loads(zlib.decompress(blob))
    except (zlib.error, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)]


def _torrents(rows: list[dict]) -> list[Torrent]:
    out = []
    for r in rows:
        try:
            out.append(Torrent(**{k: v for k, v in r.items() if k in _FIELDS}))
        except (TypeError, ValueError):
            continue
    return out


class _Entry:
    __slots__ = ("stored", "fresh", "ok", "rows")

    def __init__(self, stored, fresh, ok, rows):
        self.stored, self.fresh, self.ok, self.rows = stored, fresh, ok, rows


class SearchCache:
    def __init__(self, path: str | None, max_bytes: int):
        self.path = path
        self.max_bytes = max_bytes
        self.hot: collections.OrderedDict[str, _Entry] = collections.OrderedDict()
        self.pending: dict[str, tuple] = {}
        self.total = 0
        self.ok = False
        self._local = threading.local()
        self._reader = ThreadPoolExecutor(4, thread_name_prefix="cache-read")
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="cache-write")
        self._flusher: asyncio.Task | None = None
        self._last_prune = 0.0
        self.hits = self.misses = 0
        if path:
            try:
                self._writer.submit(self._open).result()
                self.ok = True
            except (sqlite3.Error, OSError) as e:
                log.warning("search cache: %s; keeping answers in memory only", e)

    # ---------------------------------------------------------------- disk
    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA cache_size=-65536")
            c.execute("PRAGMA temp_store=MEMORY")
            self._local.conn = c
        return c

    def _open(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        try:
            c = self._conn()
            c.execute("PRAGMA page_size=8192")
            c.executescript(_SCHEMA)
            self.total = c.execute("SELECT COALESCE(SUM(bytes),0) FROM answers").fetchone()[0]
        except sqlite3.DatabaseError as e:
            # a damaged file is thrown away: the cache can always start over
            log.warning("search cache: %s; starting a new file", e)
            self._local.conn = None
            for suffix in ("", "-wal", "-shm"):
                Path(self.path + suffix).unlink(missing_ok=True)
            c = self._conn()
            c.execute("PRAGMA page_size=8192")
            c.executescript(_SCHEMA)
            self.total = 0

    def _read(self, keys: list[str]) -> dict[str, tuple]:
        c = self._conn()
        out = {}
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            marks = ",".join("?" * len(part))
            for row in c.execute(
                    f"SELECT key, stored, fresh, ok, payload FROM answers WHERE key IN ({marks})",
                    part):
                out[row[0]] = row[1:]
        return out

    def _write(self, batch: dict[str, tuple]) -> None:
        c = self._conn()
        now = time.time()
        with c:
            keys = list(batch)
            old = {}
            for i in range(0, len(keys), 500):
                part = keys[i:i + 500]
                marks = ",".join("?" * len(part))
                old.update(c.execute(
                    f"SELECT key, bytes FROM answers WHERE key IN ({marks})", part).fetchall())
            c.executemany(
                "INSERT INTO answers (key, source, stored, fresh, ok, bytes, payload) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "source=excluded.source, stored=excluded.stored, fresh=excluded.fresh, "
                "ok=excluded.ok, bytes=excluded.bytes, payload=excluded.payload",
                [(k, *v) for k, v in batch.items()])
            self.total += sum(v[4] for v in batch.values()) - sum(old.values())
            if now - self._last_prune > _PRUNE_EVERY or self.total > self.max_bytes:
                self._prune(c, now)

    def _prune(self, c: sqlite3.Connection, now: float) -> None:
        """Past a day, or over the cap (oldest first, to 95% of it)."""
        self._last_prune = now
        log.info("search cache: %.2f GB, %d in memory, hit rate %s",
                 self.total / 1024 ** 3, len(self.hot), self.stats()["hitRate"])
        gone = c.execute("SELECT COALESCE(SUM(bytes),0) FROM answers WHERE stored < ?",
                         (now - MAX_AGE,)).fetchone()[0]
        c.execute("DELETE FROM answers WHERE stored < ?", (now - MAX_AGE,))
        self.total -= gone
        target = self.max_bytes * 0.95
        while self.total > target:
            rows = c.execute("SELECT id, bytes FROM answers ORDER BY stored LIMIT 5000").fetchall()
            if not rows:
                self.total = 0
                break
            drop, freed = [], 0
            for i, b in rows:
                if self.total - freed <= target:
                    break
                drop.append((i,))
                freed += b
            c.executemany("DELETE FROM answers WHERE id=?", drop)
            self.total -= freed

    # ------------------------------------------------------------- memory
    def _remember(self, key: str, e: _Entry) -> None:
        self.hot[key] = e
        self.hot.move_to_end(key)
        while len(self.hot) > _HOT:
            self.hot.popitem(last=False)

    def _hit(self, e: _Entry, now: float) -> Hit | None:
        if not e.ok:
            return Hit([], True, False) if now < e.fresh else None
        if now - e.stored > MAX_AGE:
            return None
        return Hit(_torrents(e.rows), now < e.fresh, True)

    # ---------------------------------------------------------------- api
    async def get_many(self, keys: list[str]) -> dict[str, Hit]:
        """The answers there are for these searches, from memory, else in one
        read of the file."""
        now = time.time()
        out, missing = {}, []
        for k in dict.fromkeys(keys):
            e = self.hot.get(k)
            if e is not None:
                self.hot.move_to_end(k)
                h = self._hit(e, now)
                if h:
                    out[k] = h
            else:
                missing.append(k)
        if missing and self.ok:
            try:
                rows = await asyncio.get_running_loop().run_in_executor(
                    self._reader, self._read, missing)
            except sqlite3.Error as e:
                log.warning("search cache read: %s", e)
                rows = {}
            for k, (stored, fresh, ok, payload) in rows.items():
                e = _Entry(stored, fresh, bool(ok), _unpack(payload))
                self._remember(k, e)
                h = self._hit(e, now)
                if h:
                    out[k] = h
        self.hits += len(out)
        self.misses += len(keys) - len(out)
        return out

    async def get(self, key: str) -> Hit | None:
        return (await self.get_many([key])).get(key)

    def put(self, key: str, source: str, results: list[Torrent], fresh_for: float) -> None:
        now = time.time()
        rows = _rows(results)
        self._remember(key, _Entry(now, now + fresh_for, True, rows))
        blob = _pack(rows)
        self.pending[key] = (source, now, now + fresh_for, 1, _ROW + len(key) + len(blob), blob)
        self._kick()

    def failed(self, key: str, source: str, for_seconds: float = FAILED_FOR) -> None:
        now = time.time()
        self._remember(key, _Entry(now, now + for_seconds, False, []))
        self.pending[key] = (source, now, now + for_seconds, 0, _ROW + len(key), None)
        self._kick()

    def _kick(self) -> None:
        if not self.ok:
            self.pending.clear()
            return
        if self._flusher is None or self._flusher.done():
            try:
                self._flusher = asyncio.get_running_loop().create_task(self._flush_soon())
            except RuntimeError:
                pass

    async def _flush_soon(self) -> None:
        await asyncio.sleep(_FLUSH_EVERY)
        await self.flush()

    async def flush(self) -> None:
        while self.pending and self.ok:
            batch, self.pending = self.pending, {}
            try:
                await asyncio.get_running_loop().run_in_executor(self._writer, self._write, batch)
            except sqlite3.Error as e:
                log.warning("search cache write: %s", e)

    def stats(self) -> dict:
        asked = self.hits + self.misses
        return {"onDisk": self.ok, "bytes": self.total, "inMemory": len(self.hot),
                "hitRate": round(self.hits / asked, 3) if asked else None}


_cache: SearchCache | None = None


def cache() -> SearchCache:
    global _cache
    if _cache is None:
        from .settings import get_settings
        s = get_settings()
        _cache = SearchCache(s.search_cache_path or None,
                             int(s.search_cache_max_gb * 1024 ** 3))
    return _cache


def copies(results: list[Torrent]) -> list[Torrent]:
    """Each request gets its own objects: the pipeline sets fields on them."""
    return [copy.copy(t) for t in results]
