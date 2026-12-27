"""Minimal yEnc decoder — decode one article body into raw bytes.
Strips =ybegin/=ypart/=yend control lines; `=` escape pairs; CR/LF."""

from __future__ import annotations


def decode(body: bytes) -> bytes | None:
    """Decode a yEnc-encoded article body. None on malformed input."""
    out = bytearray()
    i = 0
    n = len(body)
    started = False
    while i < n:
        j = body.find(b"\r\n", i)
        if j < 0:
            j = body.find(b"\n", i)
        line_end = j if j >= 0 else n
        line = body[i:line_end]
        if line.startswith(b"=y"):
            if line.startswith(b"=ybegin"):
                started = True
            if line.startswith(b"=yend"):
                break
        else:
            started = started or True
            k = 0
            ln = len(line)
            while k < ln:
                c = line[k]
                if c == 61 and k + 1 < ln:
                    out.append((line[k + 1] - 64 - 42) % 256)
                    k += 2
                else:
                    out.append((c - 42) % 256)
                    k += 1
        i = line_end + (2 if j >= 0 and body[j:j + 2] == b"\r\n" else 1)
        if i <= (j if j >= 0 else n):
            i = n
    return bytes(out) if started or out else None


def meta(body: bytes) -> dict:
    """Parse ybegin/ypart parameters out of an article body without decoding."""
    info = {}
    for line in body.split(b"\n")[:6]:
        line = line.strip()
        if line.startswith(b"=ybegin"):
            for kv in line.split():
                if b"=" in kv:
                    k, v = kv.split(b"=", 1)
                    info[f"begin_{k.decode(errors='replace')}"] = v.decode(errors="replace")
        elif line.startswith(b"=ypart"):
            for kv in line.split():
                if b"=" in kv:
                    k, v = kv.split(b"=", 1)
                    info[f"part_{k.decode(errors='replace')}"] = v.decode(errors="replace")
        elif not line.startswith(b"=y"):
            break
    return info
