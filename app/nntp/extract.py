"""Compressed-RAR staging — Phase 3b.
The store-path handles uncompressed RAR entries; for compressed ones we
debrid-style stage the volumes to disk via NNTP, then `unar` extracts the
video entry. Slow on cold start (full download), instant on replay."""

import asyncio
import hashlib
import logging
import os
import re
import shutil
import tempfile

from ..nntp.rar import VIDEO_EXT
from .stream import stream_file

log = logging.getLogger(__name__)

from ..settings import get_settings
STAGE_DIR = get_settings().staging_dir or \
    os.path.join(tempfile.gettempdir(), "infiniterra-rar")
from ..cache import TTLCache as _TTL
_STAGE_LOCKS = _TTL(ttl=3600, maxsize=64)
_MAX_AGE = 6 * 3600


def _stage_key(nzb_url: str) -> str:
    return hashlib.sha1(nzb_url.encode()).hexdigest()[:16]


async def stage_and_extract(pools: list, vols: list, nzb_url: str,
                            par_files: list | None = None,
                            season: int | None = None,
                            episode: int | None = None) -> str | None:
    """Download volumes (and PAR2 sets), repair via par2repair if available,
    extract via unar, return path to the video file. Cached per nzb_url."""
    _MAX_STAGE = 10 * 1024**3
    if sum(v.enc_total for v in vols) > _MAX_STAGE:
        return None
    key = _stage_key(nzb_url)
    lock = _STAGE_LOCKS.setdefault(key, asyncio.Lock())
    _sweep_old(key)
    async with lock:
        out_dir = os.path.join(STAGE_DIR, key)
        if os.path.isdir(out_dir):
            vid = _find_video(out_dir, season, episode)
            if vid:
                return vid

        os.makedirs(out_dir, exist_ok=True)
        written = 0
        part = bool(re.search(r"part\d+", (vols[0].name or ""), re.I))
        names = []
        for i in range(len(vols)):
            names.append(f"movie.part{i+1:03d}.rar" if part
                         else ("movie.rar" if i == 0 else f"movie.r{i-1:02d}"))
        for v, fname in zip(vols, names):
            path = os.path.join(out_dir, fname)
            if os.path.exists(path):
                continue
            try:
                fs = await stream_file(pools[0], v, pools=pools)
            except Exception as e:
                log.warning("vol stage failed for %s: %s", v.name, e)
                return None
            with open(path, "wb") as fh:
                async for chunk in fs.range_gen(0, None):
                    written += len(chunk)
                    if written > _MAX_STAGE:
                        return None
                    fh.write(chunk)

        par_names = []
        if par_files:
            for pf in par_files:
                pname = (pf.name or "rec.par2")
                pname = re.sub(r"[^a-zA-Z0-9._-]", "_", pname)
                ppath = os.path.join(out_dir, pname)
                if not os.path.exists(ppath):
                    try:
                        fs = await stream_file(pools[0], pf, pools=pools)
                    except Exception:
                        continue
                    with open(ppath, "wb") as fh:
                        async for chunk in fs.range_gen(0, None):
                            fh.write(chunk)
                par_names.append(ppath)

        if par_names and shutil.which("par2"):
            proc = await asyncio.create_subprocess_exec(
                "par2", "r", "-q", "-B", out_dir, par_names[0],
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
            out, _ = await proc.communicate()
            log.info("par2 rc=%s: %s", proc.returncode,
                     out.decode(errors="replace")[-200:])
        elif par_names:
            log.info("par2 binary missing — skipping repair pass")

        first = os.path.join(out_dir, names[0])
        proc = await asyncio.create_subprocess_exec(
            "unar", "-f", "-o", out_dir, first,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            log.warning("unar failed rc=%s: %s", proc.returncode,
                        out.decode(errors="replace")[:300])
            return None
        vid = _find_video(out_dir, season, episode)
        if vid:
            _sweep_old(key)
        return vid


def _find_video(root: str, season: int | None = None,
                episode: int | None = None) -> str | None:
    """Largest video file; when s/e given, prefer the matching episode in
    multi-episode archives."""
    cands = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            p = os.path.join(dirpath, n)
            if VIDEO_EXT.search(n) and "sample" not in n.lower():
                cands.append((n, p))
    if season is not None and episode is not None and len(cands) > 1:
        from ..parsing.titles import parse_title
        from .nzb import ep_match
        for n, p in cands:
            pr = parse_title(n)
            if episode in pr.episodes and (not pr.seasons or season in pr.seasons):
                return p
        for n, p in cands:
            if ep_match(n, episode):
                return p
    return max((p for _, p in cands),
               key=lambda p: os.path.getsize(p), default=None)


def _sweep_old(keep_key: str):
    if not os.path.isdir(STAGE_DIR):
        return
    import time
    now = time.time()
    dirs = []
    total = 0
    for d in os.listdir(STAGE_DIR):
        if d == keep_key:
            continue
        p = os.path.join(STAGE_DIR, d)
        try:
            mtime = os.path.getmtime(p)
            size = sum(os.path.getsize(os.path.join(dp, f))
                       for dp, _, fs in os.walk(p) for f in fs)
            if now - mtime > _MAX_AGE:
                shutil.rmtree(p, ignore_errors=True)
                continue
            dirs.append((mtime, p, size))
            total += size
        except OSError:
            pass
    _GLOBAL_CAP = 40 * 1024**3
    for _, p, size in sorted(dirs):
        if total <= _GLOBAL_CAP:
            break
        shutil.rmtree(p, ignore_errors=True)
        total -= size
