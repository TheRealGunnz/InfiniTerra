"""Async-native NNTP client + pool — stdlib nntplib is gone in 3.13 and was
sync-only anyway. Protocol is simple: TLS socket, AUTHINFO login, then
`BODY <msg-id>` returns a dot-stuffed multiline response ended by `.\r\n`.
One connection = one in-flight command → pool of asyncio streams."""

import asyncio
import re
import ssl as _ssl


class _Conn:
    __slots__ = ("r", "w")

    def __init__(self, r, w):
        self.r = r
        self.w = w


class NNTPPool:
    def __init__(self, host: str, port: int = 563, username: str = "",
                 password: str = "", ssl: bool = True, connections: int = 10):
        self.host = host
        self.port = port
        self.username = username or ""
        self.password = password or ""
        self.ssl = ssl
        self.connections = max(1, min(int(connections), 50))
        self._sem = asyncio.Semaphore(self.connections)
        self._idle: asyncio.Queue = asyncio.Queue()

    async def _connect(self) -> _Conn | None:
        try:
            from ..netguard import guarded, resolve_public
            ctx = _ssl.create_default_context() if self.ssl else None
            addr = self.host
            if guarded(self.host):
                addr = await resolve_public(self.host, self.port)
            r, w = await asyncio.wait_for(
                asyncio.open_connection(
                    addr, self.port, ssl=ctx,
                    server_hostname=self.host if ctx else None), 20)
            conn = _Conn(r, w)
            greet = await self._line(conn)
            if not greet or not greet.startswith(b"20"):
                w.close()
                return None
            if self.username:
                if "\r" in self.username or "\n" in self.username or \
                        "\r" in (self.password or "") or \
                        "\n" in (self.password or ""):
                    w.close()
                    return None
                await self._cmd(conn, f"AUTHINFO USER {self.username}\r\n")
                resp = await self._line(conn)
                if resp.startswith(b"381"):
                    await self._cmd(conn, f"AUTHINFO PASS {self.password}\r\n")
                    resp = await self._line(conn)
                if not resp.startswith(b"281"):
                    w.close()
                    return None
            return conn
        except (OSError, asyncio.TimeoutError, ValueError,
                        asyncio.LimitOverrunError):
            return None

    @staticmethod
    async def _line(conn: _Conn) -> bytes:
        return await asyncio.wait_for(conn.r.readline(), 30)

    @staticmethod
    async def _cmd(conn: _Conn, raw: str):
        conn.w.write(raw.encode())
        await conn.w.drain()

    async def _acquire(self) -> _Conn | None:
        try:
            conn = self._idle.get_nowait()
            return conn
        except asyncio.QueueEmpty:
            return await self._connect()

    def _release(self, conn: _Conn | None, dead=False):
        if conn is None:
            return
        if dead:
            try:
                conn.w.close()
            except Exception:
                pass
            return
        try:
            self._idle.put_nowait(conn)
        except asyncio.QueueFull:
            try:
                conn.w.close()
            except Exception:
                pass

    async def close(self) -> None:
        """Drain idle connections gracefully — QUIT then close each writer."""
        while True:
            try:
                conn = self._idle.get_nowait()
            except asyncio.QueueEmpty:
                break
            try:
                conn.w.write(b"QUIT\r\n")
                await asyncio.wait_for(conn.w.drain(), 3)
            except Exception:
                pass
            try:
                conn.w.close()
            except Exception:
                pass

    async def stat(self, message_id: str) -> bool | None:
        """Cheapest existence probe — STAT <msg-id> -> 223 yes / 430 no /
        None on connection failure or provider lacking STAT-by-id."""
        mid = self._mid(message_id)
        if mid is None:
            return None
        await self._sem.acquire()
        conn = None
        try:
            conn = await self._acquire()
            if conn is None:
                return None
            try:
                await self._cmd(conn, f"STAT {mid}\r\n")
                status = await self._line(conn)
            except (OSError, asyncio.TimeoutError, ValueError,
                        asyncio.LimitOverrunError):
                self._release(conn, dead=True)
                return None
            self._release(conn)
            if status.startswith(b"223"):
                return True
            if status.startswith(b"430"):
                return False
            return None
        finally:
            self._sem.release()

    _MID_OK = re.compile(r"[\x21-\x7e]{1,250}")

    @classmethod
    def _mid(cls, message_id: str) -> str | None:
        """Sanitize a message-id for interpolation into an NNTP command —
        kills CRLF command injection from hostile NZB segment ids."""
        mid = message_id.strip()
        if mid.startswith("<") != mid.endswith(">"):
            return None
        if not (mid.startswith("<") and mid.endswith(">")):
            mid = f"<{mid}>"
        return mid if cls._MID_OK.fullmatch(mid) else None

    async def body(self, message_id: str) -> bytes | None:
        """Fetch one article body by message-id (with or without <>)."""
        mid = self._mid(message_id)
        if mid is None:
            return None
        await self._sem.acquire()
        conn = None
        try:
            conn = await self._acquire()
            if conn is None:
                return None
            try:
                await self._cmd(conn, f"BODY {mid}\r\n")
                status = await self._line(conn)
            except (OSError, asyncio.TimeoutError, ValueError,
                        asyncio.LimitOverrunError):
                self._release(conn, dead=True)
                return None
            if not status.startswith(b"222"):
                self._release(conn)
                return None
            chunks = []
            size = 0
            try:
                while True:
                    line = await self._line(conn)
                    size += len(line)
                    if size > 2_000_000:
                        self._release(conn, dead=True)
                        return None
                    if line in (b".\r\n", b".\n", b"."):
                        break
                    if line.startswith(b".."):
                        line = line[1:]
                    chunks.append(line)
            except (OSError, asyncio.TimeoutError, ValueError,
                        asyncio.LimitOverrunError):
                self._release(conn, dead=True)
                return None
            self._release(conn)
            return b"".join(chunks)
        finally:
            self._sem.release()



_POOLS: dict[tuple, "NNTPPool"] = {}


async def get_pool(prov: dict, maxsize: int = 32) -> "NNTPPool":
    """Shared NNTPPool lookup — one pool per (host,port,user,pw,ssl) across
    the whole process, so availability probes don't burn TLS+AUTH handshakes.
    """
    import hashlib
    from ..cache import TTLCache
    global _POOLS
    if not isinstance(_POOLS, TTLCache):
        _POOLS = TTLCache(ttl=3600, maxsize=maxsize)
    key = (prov.get("host"), int(prov.get("port") or 563),
           prov.get("username"),
           hashlib.sha256((prov.get("password") or "").encode()).hexdigest(),
           bool(prov.get("ssl", True)))
    if key not in _POOLS:
        _POOLS[key] = NNTPPool(
            host=prov.get("host"), port=int(prov.get("port") or 563),
            username=prov.get("username"), password=prov.get("password"),
            ssl=prov.get("ssl", True),
            connections=int(prov.get("connections") or 10))
    return _POOLS[key]
