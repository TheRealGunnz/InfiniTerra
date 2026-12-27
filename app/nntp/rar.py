"""RAR volume handling — Phase 3.
Scene posts pack video into .rar/.r00.. or .partNN.rar volumes. When the
video entry is stored uncompressed (pack_size == file_size — the common
case for already-compressed video), its raw bytes sit contiguously across
the concatenated volumes and stream exactly like a plain file.

This module: orders volumes, merges their segment tables with per-volume
base offsets, and parses RAR4/RAR5 headers to locate the video entry."""

import re
from dataclasses import dataclass

from .nzb import NzbFile

RAR4_MARK = b"\x52\x61\x72\x21\x1a\x07\x00"
RAR5_MARK = b"\x52\x61\x72\x21\x1a\x07\x01\x00"
VIDEO_EXT = re.compile(r"\.(mkv|mp4|m4v|avi|mov|webm)$", re.I)


@dataclass
class RarEntry:
    name: str
    data_off: int
    data_size: int
    file_size: int
    stored: bool


def volume_sort_key(name: str) -> tuple:
    """rar < r00 < r01… or part01.rar < part02.rar…
    Names are often truncated mid-extension (…part001.r) — match loosely."""
    n = name.lower()
    m = re.search(r"\.part(\d+)\.r", n)
    if m:
        return (0, int(m.group(1)))
    if n.endswith(".rar") or n.endswith(".r"):
        return (0, 0)
    m = re.search(r"\.r(\d+)$", n)
    if m:
        return (1, int(m.group(1)))
    m = re.search(r"\.(\d{3})$", n)
    if m:
        return (2, int(m.group(1)))
    return (9, 0)


def rar_volumes(files: list[NzbFile]) -> list[NzbFile] | None:
    """Return the ordered volume list if this post is RAR-packed, else None."""
    vols = [f for f in files
            if re.search(r"(\.part\d+\.r|\.r(ar|\d+)?$|\.\d{3}$)",
                         (f.name or "").lower())
            and ".par2" not in (f.name or "").lower()
            and not (f.name or "").lower().endswith(".par")
            and not (f.name or "").lower().endswith(
                (".nfo", ".sfv", ".srr", ".srs"))]
    vols.sort(key=lambda f: volume_sort_key(f.name))
    return vols if len(vols) >= 1 else None


def merge_volumes(vols: list[NzbFile]) -> tuple[NzbFile, list[int]]:
    """Concat volumes into one pseudo-NzbFile; returns (file, vol_of_segment).
    vol_of_segment[i] = volume index for segments[i]."""
    merged = NzbFile(name=vols[0].name, subject="merged-volumes")
    vol_idx = []
    for vi, f in enumerate(vols):
        for s in f.segments:
            merged.segments.append(s)
            vol_idx.append(vi)
    return merged, vol_idx


def parse_rar_heads(data: bytes) -> tuple[str, list[RarEntry]]:
    """Parse RAR headers from the start of the concatenated stream.
    Returns ("rar4"|"rar5", entries) — entries in header order."""
    if data[:7] == RAR4_MARK:
        return "rar4", _parse_rar4(data)
    if data[:8] == RAR5_MARK:
        return "rar5", _parse_rar5(data)
    return "", []


def _parse_rar4(data: bytes) -> list[RarEntry]:
    out = []
    pos = 7
    for _ in range(1000):
        if pos + 7 > len(data):
            break
        head_type = data[pos + 2]
        if head_type != 0x74:
            hflags = int.from_bytes(data[pos + 3:pos + 5], "little")
            hsize = int.from_bytes(data[pos + 5:pos + 7], "little")
            add = 0
            if hflags & 0x8000:
                add = int.from_bytes(data[pos + 7:pos + 11], "little")
            nxt = pos + hsize + add
            if hsize < 7 or nxt <= pos:
                break
            pos = nxt
            continue
        if pos + 32 > len(data):
            break
        hflags = int.from_bytes(data[pos + 3:pos + 5], "little")
        hsize = int.from_bytes(data[pos + 5:pos + 7], "little")
        pack_lo = int.from_bytes(data[pos + 7:pos + 11], "little")
        file_lo = int.from_bytes(data[pos + 11:pos + 15], "little")
        name_sz = int.from_bytes(data[pos + 26:pos + 28], "little")
        pack_hi = file_hi = 0
        name_off = pos + 32
        if hflags & 0x100:
            pack_hi = int.from_bytes(data[pos + 32:pos + 36], "little")
            file_hi = int.from_bytes(data[pos + 36:pos + 40], "little")
            name_off = pos + 40
        pack_size = (pack_hi << 32) | pack_lo
        file_size = (file_hi << 32) | file_lo
        name = data[name_off:name_off + name_sz].split(b"\x00")[0].decode(
            errors="replace")
        out.append(RarEntry(
            name=name, data_off=pos + hsize, data_size=pack_size,
            file_size=file_size, stored=(pack_size == file_size)))
        pos = pos + hsize + pack_size
        if pos >= len(data):
            break
    return out


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    val = shift = 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return val, pos


def _parse_rar5(data: bytes) -> list[RarEntry]:
    out = []
    pos = 8
    while pos + 5 < len(data):
        pos += 4
        hsize, pos = _varint(data, pos)
        head_start = pos
        htype, pos = _varint(data, pos)
        if htype != 2:
            if htype == 5:
                break
            pos = head_start + hsize
            continue
        _flags, pos = _varint(data, pos)
        flags = _flags
        if flags & 0x02:
            _extra_sz, pos = _varint(data, pos)
        else:
            pass
        if flags & 0x01:
            data_sz, pos = _varint(data, pos)
        else:
            data_sz = 0
        _attr, pos = _varint(data, pos)
        _os, pos = _varint(data, pos)
        file_sz, pos = _varint(data, pos)
        name_sz, pos = _varint(data, pos)
        name = data[pos:pos + name_sz].decode(errors="replace")
        data_off = head_start + hsize
        out.append(RarEntry(
            name=name, data_off=data_off, data_size=data_sz,
            file_size=file_sz, stored=(data_sz == file_sz)))
        pos = data_off + data_sz
    return out


def pick_rar_video(entries: list[RarEntry],
                   season: int | None = None,
                   episode: int | None = None) -> RarEntry | None:
    """Video entry for the requested episode inside a multi-entry archive.
    S/E-aware: prefers an entry whose filename matches sNNeNN; falls back to
    the largest stored video entry (movies / single-episode posts)."""
    vids = [e for e in entries
            if e.stored and VIDEO_EXT.search(e.name or "")
            and "sample" not in e.name.lower()]
    if not vids:
        return None
    if season is not None and episode is not None and len(vids) > 1:
        from ..parsing.titles import parse_title
        for e in vids:
            p = parse_title(e.name)
            if episode in p.episodes and (not p.seasons or season in p.seasons):
                return e
        from .nzb import ep_match
        for e in vids:
            if ep_match(e.name, episode):
                return e
    return max(vids, key=lambda e: e.file_size)
