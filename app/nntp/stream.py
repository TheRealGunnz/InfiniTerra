"""Range-aware segment streaming — maps requested byte offsets onto NZB
segments, fetches/decodes them through the NNTP pool, yields raw video bytes.

Phase 1 trade-offs:
- segment offsets are learned lazily: the first fetched segment gives
  ybegin.size (exact total) and its ypart begin/end; subsequent segments are
  assumed uniform (~encoded*ratio) until their own ypart proves otherwise —
  a seek walks ±2 segments max.
- missing articles (430/expired) yield a zero-filled slice so the stream
  doesn't die — visible glitch, better than a broken response.
"""

import asyncio
from dataclasses import dataclass

from .nzb import NzbFile
from .pool import NNTPPool
from . import yenc

PREFETCH = 10
PROBE = 3


@dataclass
class Seg:
    index: int
    begin: int
    end: int
    data: bytes | None = None


class FileStream:
    def __init__(self, pool: NNTPPool, nzb_file: NzbFile,
                 pools: list | None = None,
                 vol_idx: list[int] | None = None,
                 vol_bases: list[int] | None = None):
        self.pools = pools or [pool]
        self.pool = self.pools[0]
        self.f = nzb_file
        self.vol_idx = vol_idx
        self.vol_bases = vol_bases
        self._vol_dec: dict[int, int] = {}
        self.offsets: dict[int, tuple[int, int]] = {}
        self.total: int | None = None
        self._avg = 0

    async def open(self):
        """Fetch the first segments to learn decoded size + offsets."""
        if not self.f.segments:
            raise RuntimeError("empty nzb file")
        if len(self.f.segments) > 1 and not self.vol_idx:
            first, second = await asyncio.gather(
                self._fetch(0), self._fetch(1))
        else:
            first, second = await self._fetch(0), None
        if first is None or first.data is None:
            raise RuntimeError("first article unavailable")
        self._avg = max(1, len(first.data))
        if second is not None and second.data:
            self._avg = max(self._avg, len(second.data))
            self.offsets[1] = (self.offsets.get(0, (0, 0))[1],
                               self.offsets.get(0, (0, 0))[1] + len(second.data))

    def _locate(self, byte: int) -> int:
        """Best-guess segment index containing decoded offset `byte`."""
        if not self.vol_idx:
            idx = byte // max(1, self._avg)
            return max(0, min(idx, len(self.f.segments) - 1))
        for vi in sorted(set(self.vol_idx)):
            base = self.vol_bases[vi]
            size = self._vol_dec.get(vi) or self._est_vol(vi)
            if byte < base + size or vi == max(self.vol_idx):
                local = max(0, byte - base)
                within = local // max(1, self._avg)
                seg_idxs = [i for i, v in enumerate(self.vol_idx) if v == vi]
                if not seg_idxs:
                    break
                return seg_idxs[min(within, len(seg_idxs) - 1)]
        return 0

    async def _fetch(self, idx: int) -> Seg | None:
        seg = self.f.segments[idx]
        body = None
        for pool in self.pools:
            body = await pool.body(seg.msg_id)
            if body is not None:
                if pool is not self.pool:
                    self.pool = pool
                break
        if body is None:
            await asyncio.sleep(1.0)
            for pool in self.pools:
                body = await pool.body(seg.msg_id)
                if body is not None:
                    self.pool = pool
                    break
        if body is None:
            return None
        data = yenc.decode(body)
        meta = yenc.meta(body)
        vi = self.vol_idx[idx] if self.vol_idx else 0
        if meta.get("begin_size"):
            try:
                sz = int(meta["begin_size"])
            except (ValueError, TypeError):
                sz = 0
            if self.vol_idx:
                self._vol_dec[vi] = sz
            else:
                self.total = sz
        if meta.get("part_begin") and meta.get("part_end"):
            try:
                begin = int(meta["part_begin"]) - 1
                end = int(meta["part_end"])
            except (ValueError, TypeError):
                begin = end = -1
            if self.vol_idx:
                base = self.vol_bases[vi]
                self.offsets[idx] = (base + begin, base + end)
                if vi in self._vol_dec and end == self._vol_dec[vi]:
                    self._fix_base(vi)
            else:
                self.offsets[idx] = (begin, end)
        elif idx == 0 and data:
            self.offsets[0] = (0, len(data))
        return Seg(idx, *self.offsets.get(idx, (-1, -1)), data)

    def _fix_base(self, vi: int):
        """Re-derive volume vi's base from the last-seen offset."""
        base = 0
        for v in range(vi):
            base += self._vol_dec.get(v) or self._est_vol(v)
        self.vol_bases[vi] = base

    def _est_vol(self, vi: int) -> int:
        """Estimated decoded size of volume vi before we see its segments."""
        n = sum(1 for i, v in enumerate(self.vol_idx) if v == vi)
        if not n:
            return 0
        enc = sum(s.enc_size for i, s in enumerate(self.f.segments)
                  if self.vol_idx[i] == vi)
        return int(enc * 0.97)

    async def range_gen(self, start: int, end: int | None):
        """Yield decoded bytes covering [start, end)."""
        idx = self._locate(start)
        cursor = start
        pending: dict[int, asyncio.Task] = {}
        try:
            for k in range(PREFETCH):
                if idx + k < len(self.f.segments):
                    pending[idx + k] = asyncio.ensure_future(self._fetch(idx + k))
            while cursor < (end or float("inf")) and idx < len(self.f.segments):
                task = pending.pop(idx, None) or asyncio.ensure_future(self._fetch(idx))
                seg = await task
                nxt = idx + PREFETCH
                if nxt < len(self.f.segments) and nxt not in pending:
                    pending[nxt] = asyncio.ensure_future(self._fetch(nxt))
                if seg is None:
                    chunk = b"\x00" * self._avg
                else:
                    chunk = seg.data or b""
                    if seg.begin >= 0:
                        self._avg = max(self._avg, seg.end - seg.begin)
                        if cursor < seg.begin:
                            yield b"\x00" * min(seg.begin - cursor, 64 * 1024)
                            cursor = seg.begin
                if idx in self.offsets:
                    base = self.offsets[idx]
                elif self.vol_idx:
                    vi = self.vol_idx[idx]
                    seg_idxs = [i for i, v in enumerate(self.vol_idx) if v == vi]
                    within = seg_idxs.index(idx)
                    b = self.vol_bases[vi] + within * self._avg
                    base = (b, b + self._avg)
                else:
                    base = ((idx * self._avg), (idx + 1) * self._avg)
                seg_start = base[0]
                lo = max(0, cursor - seg_start)
                hi = len(chunk) if end is None else min(len(chunk), (end - seg_start))
                if hi > lo:
                    piece = chunk[lo:hi]
                    yield piece
                    cursor = seg_start + lo + len(piece)
                else:
                    cursor = seg_start + len(chunk)
                idx += 1
        finally:
            for t in pending.values():
                t.cancel()


async def stream_file(pool: NNTPPool, nzb_file: NzbFile,
                      pools: list | None = None,
                      vol_idx: list[int] | None = None,
                      vol_bases: list[int] | None = None):
    fs = FileStream(pool, nzb_file, pools=pools, vol_idx=vol_idx,
                    vol_bases=vol_bases)
    await fs.open()
    return fs
