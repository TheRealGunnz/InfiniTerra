"""DMM hashlist ingest — downloads debridmediamanager/hashlists, decodes the
lz-string payloads, stores torrent metadata in SQLite (data/dmm.db).
This is the same dataset Comet's dmm_entries and Zilean's DMM source use."""

import asyncio
import json
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import httpx
from lzstring import LZString

log = logging.getLogger("dmm")

ZIP_URL = "https://github.com/debridmediamanager/hashlists/zipball/main/"
REPO_URL = "https://github.com/debridmediamanager/hashlists"
REPO_DIR = Path("data/dmm-repo")
DB_PATH = Path("data/dmm.db")
STAMP_PATH = Path("data/dmm.imported")
SHA_PATH = Path("data/dmm.sha")
BLOB_PATH = Path("data/dmm.blobs")
# DMM's lists change many times a day; a sync pulls and decodes only the
# files that changed, so it is cheap to do often (settings.dmm_max_age_hours)
MAX_AGE_HOURS = 6
_FRAG = re.compile(r'hashlist#([^"<]+)')


def _norm(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS dmm_fts USING fts5(
    norm, content='dmm', content_rowid='rowid', detail=none);
CREATE TRIGGER IF NOT EXISTS dmm_fts_add AFTER INSERT ON dmm BEGIN
    INSERT INTO dmm_fts(rowid, norm) VALUES (new.rowid, new.norm); END;
CREATE TRIGGER IF NOT EXISTS dmm_fts_del AFTER DELETE ON dmm BEGIN
    INSERT INTO dmm_fts(dmm_fts, rowid, norm) VALUES ('delete', old.rowid, old.norm); END;
CREATE TRIGGER IF NOT EXISTS dmm_fts_upd AFTER UPDATE OF norm ON dmm BEGIN
    INSERT INTO dmm_fts(dmm_fts, rowid, norm) VALUES ('delete', old.rowid, old.norm);
    INSERT INTO dmm_fts(rowid, norm) VALUES (new.rowid, new.norm); END;
"""
_fts_ready = False
_local = threading.local()


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=60)
    # readers go on while a sync writes; REPLACE fires the delete trigger
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA recursive_triggers=ON")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS dmm ("
        "hash TEXT PRIMARY KEY, title TEXT, norm TEXT, size INTEGER)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dmm)")}
    if "file" not in cols:
        conn.execute("ALTER TABLE dmm ADD COLUMN file TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dmm_norm ON dmm(norm)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dmm_file ON dmm(file)")
    if _fts_ready or _has_fts(conn):
        conn.executescript(_FTS)
    return conn


def _has_fts(conn) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='dmm_fts_upd'").fetchone())


def build_index() -> None:
    """The word index searches use (once, about a minute for 3 million rows);
    triggers keep it current from then on."""
    global _fts_ready
    conn = _db()
    try:
        if not _has_fts(conn):
            t0 = time.time()
            with conn:
                conn.executescript(_FTS)
                conn.execute("INSERT INTO dmm_fts(dmm_fts) VALUES ('rebuild')")
            log.info("dmm: word index built in %.0fs", time.time() - t0)
        _fts_ready = True
    finally:
        conn.close()


def decode_fragment(frag: str) -> list[dict]:
    out = LZString.decompressFromEncodedURIComponent(frag.replace(" ", "+"))
    if not out:
        return []
    try:
        return json.loads(out)
    except ValueError:
        return []


def _iter_zip_entries(zip_path: str):
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            if not name.endswith(".html"):
                continue
            try:
                src = z.read(name).decode("utf-8", "replace")
            except Exception:
                continue
            m = _FRAG.search(src)
            if m:
                yield m.group(1)


def upsert_rows(rows: list[tuple]) -> int:
    """INSERT OR IGNORE (hash, title, size) rows — differential by hash PK.
    Used to fold CometNet-gossiped torrents into the permanent store."""
    if not rows:
        return 0
    conn = _db()
    try:
        before = conn.total_changes
        # tagged, to tell them from DMM's own (whose file is the hashlist's
        # name); rows from before 2026-12-24 have no tag
        conn.executemany(
            "INSERT OR IGNORE INTO dmm (hash, title, norm, size, file) VALUES (?,?,?,?,?)",
            [(h, t, _norm(t), s, "cometnet") for h, t, s in rows])
        conn.commit()
        return conn.total_changes - before
    finally:
        conn.close()


def import_hashlists(zip_path: str | None = None) -> int:
    """Blocking download+decode+insert. Returns inserted count.
    If zip_path is a local file, it is used instead of downloading."""
    from .settings import get_settings
    src = zip_path or get_settings().dmm_zip
    local = bool(src and Path(src).exists())
    if local:
        tmp_path = src
        log.info("dmm: importing local zip %s", tmp_path)
    else:
        log.info("dmm: downloading hashlists zipball")
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp_path = tmp.name
    try:
        if not local:
            with httpx.stream("GET", ZIP_URL,
                              timeout=httpx.Timeout(600.0, connect=15),
                              follow_redirects=True,
                              headers={"User-Agent": "curl/7.54"}) as r:
                r.raise_for_status()
                with open(tmp_path, "wb") as f:
                    written = 0
                    for chunk in r.iter_bytes(1 << 20):
                        written += len(chunk)
                        if written > 4 * 1024**3:
                            raise RuntimeError("dmm zipball over 4GB")
                        f.write(chunk)
        conn = _db()
        conn.execute("DELETE FROM dmm")
        batch, total = [], 0
        for frag in _iter_zip_entries(tmp_path):
            try:
                for t in decode_fragment(frag):
                    title = (t.get("filename") or "").strip()
                    h = (t.get("hash") or "").strip().lower()
                    size = int(t.get("bytes") or 0)
                    if title and len(h) == 40 and size > 0:
                        batch.append((h, title, _norm(title), size))
            except Exception:
                continue
            if len(batch) >= 2000:
                conn.executemany(
                    "INSERT OR REPLACE INTO dmm (hash,title,norm,size) VALUES (?,?,?,?)",
                    batch)
                total += len(batch)
                batch.clear()
        if batch:
            conn.executemany(
                "INSERT OR REPLACE INTO dmm (hash,title,norm,size) VALUES (?,?,?,?)",
                batch)
            total += len(batch)
        conn.commit()
        conn.close()
        STAMP_PATH.write_text(str(time.time()))
        log.info("dmm: imported %d torrents", total)
        return total
    finally:
        if not local:
            os.unlink(tmp_path)


def stale() -> bool:
    from .settings import get_settings
    hours = get_settings().dmm_max_age_hours or MAX_AGE_HOURS
    try:
        return time.time() - float(STAMP_PATH.read_text()) > hours * 3600
    except Exception:
        return True


def count() -> int:
    try:
        conn = _db()
        try:
            return conn.execute("SELECT COUNT(*) FROM dmm").fetchone()[0]
        finally:
            conn.close()
    except Exception:
        return 0


def _filled() -> bool:
    try:
        conn = _db()
        try:
            return conn.execute("SELECT 1 FROM dmm LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except Exception:
        return False


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(REPO_DIR), *args],
        capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr[:200]}")
    return out.stdout.strip()


def _ensure_repo() -> None:
    if (REPO_DIR / ".git").exists():
        return
    REPO_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(REPO_DIR)], check=True)
    _git("remote", "add", "origin", REPO_URL)


def _decode_file(path: Path) -> list[tuple]:
    """Decode one hashlist html file -> [(hash,title,norm,size)]."""
    try:
        src = path.read_text("utf-8", "replace")
        m = _FRAG.search(src)
        if not m:
            return []
        out = []
        for t in decode_fragment(m.group(1)):
            title = (t.get("filename") or "").strip()
            h = (t.get("hash") or "").strip().lower()
            size = int(t.get("bytes") or 0)
            if title and len(h) == 40 and size > 0:
                out.append((h, title, _norm(title), size))
        return out
    except Exception:
        return []


def _import_files(conn: sqlite3.Connection, names: list[str]) -> int:
    """Replace rows for the given repo-relative filenames."""
    total = 0
    for name in names:
        conn.execute("DELETE FROM dmm WHERE file=?", (name,))
        rows = [(h, t, n, s, name)
                for h, t, n, s in _decode_file(REPO_DIR / name)]
        if rows:
            conn.executemany(
                "INSERT OR REPLACE INTO dmm (hash,title,norm,size,file) "
                "VALUES (?,?,?,?,?)", rows)
            total += len(rows)
    return total


def import_git() -> dict:
    """Incremental import via shallow git clone: pull only deltas, decode only
    changed hashlist files. Full path: fetch → sha diff → patch db."""
    _ensure_repo()
    _git("fetch", "--depth", "1", "origin", "main")
    head = _git("rev-parse", "FETCH_HEAD")
    prev = SHA_PATH.read_text().strip() if SHA_PATH.exists() else ""

    if prev == head and _filled():
        log.info("dmm: repo unchanged at %s", head[:12])
        STAMP_PATH.write_text(str(time.time()))
        return {"changed": 0, "files": 0, "sha": head}

    _git("reset", "--hard", "-q", "FETCH_HEAD")
    tree = _git("ls-tree", "HEAD")
    blobs: dict[str, str] = {}
    for line in tree.splitlines():
        meta, _, name = line.partition("\t")
        if not name.endswith(".html"):
            continue
        blobs[name] = meta.split()[2] if len(meta.split()) >= 3 else ""

    old_blobs: dict[str, str] = {}
    if BLOB_PATH.exists():
        try:
            old_blobs = json.loads(BLOB_PATH.read_text())
        except Exception:
            old_blobs = {}

    if old_blobs and _filled():
        changed = [n for n, s in blobs.items() if old_blobs.get(n) != s]
        deleted = [n for n in old_blobs if n not in blobs]
    else:
        changed, deleted = list(blobs), []

    conn = _db()
    try:
        total = _import_files(conn, changed)
        for fn in deleted:
            conn.execute("DELETE FROM dmm WHERE file=?", (fn,))
        conn.commit()
        log.info("dmm: git sync %s — %d files updated, %d removed, %d torrents",
                 head[:12], len(changed), len(deleted), total)
        SHA_PATH.write_text(head)
        STAMP_PATH.write_text(str(time.time()))
        BLOB_PATH.write_text(json.dumps(blobs))
        return {"changed": len(changed), "deleted": len(deleted),
                "torrents": total, "sha": head}
    finally:
        conn.close()


def _reader() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA cache_size=-32768")
        _local.conn = c
    return c


def search(title: str, limit: int = 60) -> list[tuple]:
    """Blocking: call it in a thread (search_async)."""
    words = [w for w in _norm(title).split() if len(w) > 1]
    if not words:
        return []
    try:
        conn = _reader()
        if _fts_ready:
            # every word, as a word or the start of one ("spider" finds
            # "spiderman"), straight from the index
            match = " AND ".join(f'"{w}"*' for w in words)
            return conn.execute(
                "SELECT d.hash, d.title, d.size FROM dmm_fts f "
                "JOIN dmm d ON d.rowid = f.rowid WHERE dmm_fts MATCH ? LIMIT ?",
                (match, limit)).fetchall()
        clause = " AND ".join("norm LIKE ?" for _ in words)
        params = [f"%{w}%" for w in words]
        return conn.execute(
            f"SELECT hash, title, size FROM dmm WHERE {clause} LIMIT ?",
            (*params, limit)).fetchall()
    except Exception:
        _local.conn = None
        return []


async def search_async(title: str, limit: int = 60) -> list[tuple]:
    return await asyncio.to_thread(search, title, limit)


def _sync() -> None:
    from .settings import get_settings
    s = get_settings()
    filled = _filled()
    if filled and not _fts_ready:
        build_index()
    if filled and not stale():
        return
    if s.dmm_zip and Path(s.dmm_zip).exists():
        import_hashlists()
    else:
        import_git()
    if not _fts_ready:
        build_index()


async def ensure_fresh() -> None:
    """Pull DMM's changes when the last pull is old enough (in a thread).
    Local zip (INFINITERRA_DMM_ZIP) → full re-import; otherwise the git
    incremental path (delta pull + changed-file decode only)."""
    await asyncio.to_thread(_sync)
