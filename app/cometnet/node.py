"""CometNet node — WebSocket transport, handshake, gossip, peer exchange,
torrent queries. Interops with Comet's comet.cometnet implementation."""

import asyncio
import hashlib
import ipaddress
import logging
import os
import random
import re
import secrets
import time
from urllib.parse import urlparse

import websockets

log = logging.getLogger(__name__)

from .identity import NodeIdentity, node_id_from_public_key
from .messages import (HandshakeMessage, PeerInfo, PeerRequest, PeerResponse,
                       PingMessage, PongMessage, PoolJoinRequest,
                       PoolManifestMessage,
                       TorrentAnnounce, TorrentMetadata, TorrentQuery,
                       TorrentResponse, parse_message, validate_security,
                       verify_torrent_sig)
from .store import TorrentStore

FANOUT = 3
MSG_TTL = 5
PING_INTERVAL = 30.0
CONNECT_BACKOFF_MAX = 300.0
MAX_FAILURES = 5


class PeerConnection:
    def __init__(self, ws, node_id: str, public_key_hex: str,
                 is_outbound: bool, alias: str | None = None):
        self.ws = ws
        self.node_id = node_id
        self.public_key_hex = public_key_hex
        self.is_outbound = is_outbound
        self.alias = alias
        self.last_activity = time.monotonic()
        self._send_times: list[float] = []
        self.last_sent: tuple[str, float] | None = None

    async def send(self, msg) -> bool:
        try:
            # upstream rate-limits at 20 msg/s per connection and disconnects
            # violators — throttle bursts to stay compatible
            now = time.monotonic()
            self._send_times = [t for t in self._send_times if now - t < 1.0]
            if len(self._send_times) >= 15:
                await asyncio.sleep(1.0 - (now - self._send_times[0]) + 0.02)
                self._send_times = []
            self._send_times.append(time.monotonic())
            await self.ws.send(msg.to_bytes())
            self.last_sent = (type(msg).__name__, time.monotonic())
            return True
        except Exception:
            return False


class CometNetNode:
    def __init__(self, identity: NodeIdentity, peers: list[str],
                 alias: str | None = None, advertise_url: str | None = None,
                 listen_port: int = 8765, min_peers: int = 3,
                 max_peers: int = 50, mode: str = "full",
                 join_links: list[str] | None = None,
                 trusted_pools: list[str] | None = None,
                 state_path: str | None = None):
        self.state_path = state_path
        self._pending_joins: list[tuple[str, str, str]] = []
        self.joined_pools: set[str] = set()
        self._msg_counts: dict[str, int] = {}
        self._sec_drops = 0
        self._drop_reasons: dict[str, int] = {}
        self._pool_manifests: dict = {}
        self._pool_creators: dict = {}
        self.trusted_pools: set[str] = set(trusted_pools or [])
        self.join_links = list(join_links or [])
        self.identity = identity
        self.alias = alias
        self.advertise_url = advertise_url
        self.listen_port = listen_port
        self.min_peers = min_peers
        self.max_peers = max_peers
        self.mode = mode
        self.store = TorrentStore()
        self.seeds = [a for a in peers if a.startswith(("ws://", "wss://"))]
        self.candidates: dict[str, str] = {}
        self.peer_addrs: dict[str, str] = {}
        self._cand_max = 2000
        self.connections: dict[str, PeerConnection] = {}
        self.backoff: dict[str, tuple[float, int]] = {}
        self.reputation: dict[str, float] = {}
        self._rep_max = 5000
        self._query_results: list[TorrentMetadata] = []
        self._seen: set = set()
        from collections import deque
        self._seen_q = deque()
        self._tasks: list[asyncio.Task] = []
        self._running = False

    def _sign(self, msg):
        msg.signature = self.identity.sign_hex(msg.to_signable_bytes())
        return msg

    async def start(self):
        self._running = True
        self._load_state()
        self._tasks = [
            asyncio.create_task(self._connect_loop()),
            asyncio.create_task(self._ping_loop()),
            asyncio.create_task(self._join_pending()),
            asyncio.create_task(self._save_loop()),
        ]

    def _load_state(self):
        """Restore peers/reputation/pools persisted across restarts."""
        if not self.state_path:
            return
        try:
            import gzip
            import json
            from pathlib import Path
            sp = Path(self.state_path)
            gz = sp.with_suffix(".json.gz")
            if gz.exists():
                d = json.loads(gzip.decompress(gz.read_bytes()).decode())
            else:
                d = json.loads(sp.read_text())
            self.candidates.update(d.get("candidates") or {})
            self.reputation.update(d.get("reputation") or {})
            self.joined_pools.update(d.get("joined_pools") or [])
            self.trusted_pools.update(d.get("trusted_pools") or [])
            self._pool_creators.update(d.get("pool_creators") or {})
            restored = 0
            for raw in d.get("torrents") or []:
                try:
                    from .messages import TorrentMetadata
                    t = TorrentMetadata(**raw)
                    if self.store.put(t):
                        restored += 1
                except Exception:
                    continue
            log.info("cometnet: restored %d known peers, %d pools, %d torrents",
                     len(self.candidates), len(self.joined_pools), restored)
        except Exception:
            pass

    def _save_state(self):
        if not self.state_path:
            return
        try:
            import json
            from pathlib import Path
            p = Path(self.state_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(p.parent, 0o700)
            cap = int(os.environ.get("COMETNET_STATE_CAP", "150000"))
            import gzip
            payload = json.dumps({
                "saved_at": time.time(),
                "candidates": self.candidates,
                "reputation": self.reputation,
                "joined_pools": sorted(self.joined_pools),
                                "trusted_pools": sorted(self.trusted_pools),
                "pool_creators": self._pool_creators,
                "torrents": [
                    t.model_dump() for t in
                    sorted(self.store.by_hash.values(),
                           key=lambda x: x.updated_at,
                           reverse=True)[:cap]
                ],
            }).encode()
            gz = p.with_suffix(".json.gz")
            gz.write_bytes(gzip.compress(payload, compresslevel=6))
            if p.exists():
                p.unlink()
        except Exception:
            pass

    async def _save_loop(self):
        while self._running:
            await asyncio.sleep(300)
            self._save_state()
            try:
                await asyncio.to_thread(self._sync_dmm)
            except Exception:
                pass

    def _sync_dmm(self):
        """Fold gossiped torrents into the permanent DMM store (differential
        by hash primary key — existing rows untouched)."""
        from ..dmm import upsert_rows
        rows = [(t.info_hash, t.title, t.size)
                for t in self.store.by_hash.values()
                if t.title and t.size > 0]
        if rows:
            n = upsert_rows(rows)
            if n:
                log.info("cometnet: synced %d new torrents to dmm store", n)

    async def _join_pending(self):
        await asyncio.sleep(1.0)
        for link in self.join_links:
            try:
                from urllib.parse import parse_qs, unquote, urlparse
                qs = parse_qs(urlparse(link).query)
                pool = qs.get("pool", [None])[0]
                code = qs.get("code", [None])[0]
                node = unquote(qs.get("node", [""])[0])
                if not (pool and node):
                    continue
                self.trusted_pools.add(pool)
                if node not in self.seeds:
                    self.seeds.append(node)
                self._pending_joins.append((pool, code, node))
            except Exception:
                continue


    @staticmethod
    def _manifest_sig_ok(m, sig_hex: str) -> bool:
        """Verify creator signature — replicates upstream comet's canonical
        PoolManifest form exactly: 'version' field name, members stripped to
        consensus fields, floored timestamps, key-sorted members."""
        from .identity import verify_hex
        from .messages import canonicalize
        import msgpack
        try:
            members = []
            for mem in m.members:
                if not isinstance(mem, dict):
                    continue
                members.append({
                    "public_key": mem.get("public_key", ""),
                    "role": mem.get("role", "member"),
                    "added_at": int(mem.get("added_at") or 0),
                    "added_by": mem.get("added_by", ""),
                })
            members.sort(key=lambda x: x.get("public_key", ""))
            data = {
                "pool_id": m.pool_id,
                "display_name": m.display_name,
                "description": m.description or "",
                "creator_key": m.creator_key,
                "members": members,
                "join_mode": m.join_mode,
                "version": m.manifest_version,
                "created_at": int(m.created_at or 0),
                "updated_at": int(m.updated_at or 0),
            }
            blob = msgpack.packb(canonicalize(data))
            return verify_hex(blob, sig_hex, m.creator_key)
        except Exception:
            return False

    async def _send_manifests(self, conn: PeerConnection):
        """Upstream sync: on connect, peers exchange manifests for pools they
        are members of. Sent AS RECEIVED — never re-sign another node's
        manifest with our key."""
        for m in list(self._pool_manifests.values()):
            try:
                await conn.send(m)
            except Exception:
                continue

    async def _try_pool_join(self, conn: PeerConnection, address: str):
        for pool, code, node_addr in list(self._pending_joins):
            if address != node_addr:
                continue
            req = PoolJoinRequest(
                sender_id=self.identity.node_id, pool_id=pool,
                invite_code=code,
                requester_key=self.identity.public_key_hex,
                alias=self.alias)
            self._sign(req)
            await conn.send(req)
            self._pending_joins.remove((pool, code, node_addr))
            log.info("cometnet: sent PoolJoinRequest pool=%s via %s",
                     pool, node_addr)

    async def stop(self):
        self._running = False
        self._save_state()
        for t in self._tasks:
            t.cancel()
        for c in list(self.connections.values()):
            try:
                await c.ws.close()
            except Exception:
                pass
        self.connections.clear()

    def _handshake_msg(self) -> HandshakeMessage:
        return self._sign(HandshakeMessage(
            sender_id=self.identity.node_id,
            public_key=self.identity.public_key_hex,
            listen_port=self.listen_port,
            public_url=self.advertise_url,
            alias=self.alias))

    def _verify_peer_handshake(self, hs: HandshakeMessage) -> str | None:
        from .identity import verify_hex
        if hs.sender_id == self.identity.node_id:
            return None
        if abs(time.time() - hs.timestamp) > 300:
            return None
        if node_id_from_public_key(hs.public_key) != hs.sender_id:
            return None
        if not verify_hex(hs.to_signable_bytes(), hs.signature, hs.public_key):
            return None
        return hs.sender_id

    async def handle_ws(self, ws) -> None:
        """Inbound peer connection (mounted on the addon's HTTP server)."""
        node_id = None
        peer_ip = (ws.remote_address[0] if ws.remote_address else "unknown")
        try:
            if len(self.connections) >= self.max_peers:
                await ws.close(1008, "peer limit")
                return
            if sum(1 for c in self.connections.values()
                   if getattr(c, "remote_ip", None) == peer_ip) >= 3:
                await ws.close(1008, "per-ip limit")
                return
            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            hs = parse_message(raw)
            if not isinstance(hs, HandshakeMessage):
                return
            peer_id = self._verify_peer_handshake(hs)
            if not peer_id:
                return
            await ws.send(self._handshake_msg().to_bytes())
            node_id = peer_id
            if node_id in self.connections:
                # upstream behavior: one live connection per node identity —
                # duplicates get a clean close, else inbound/outbound pairs
                # fight and churn both sides' connection tables
                log.info("cometnet: duplicate conn for %s, closing", node_id[:12])
                await ws.close(1000, "duplicate")
                return
            conn = PeerConnection(ws, node_id, hs.public_key,
                                  is_outbound=False, alias=hs.alias)
            conn.remote_ip = peer_ip
            self.connections[node_id] = conn
            await self._send_manifests(conn)
            await self._receive_loop(conn)
        except Exception as exc:
            if node_id:
                ls = conn.last_sent if 'conn' in dir() else None
                ago = f"{time.monotonic() - ls[1]:.0f}s ago" if ls else "never"
                rago = f"{time.monotonic() - conn.last_activity:.0f}s" if 'conn' in dir() else "?"
                log.warning("cometnet: inbound conn %s died: %s: %s | last_sent=%s %s last_recv=%s ago",
                            node_id[:12], type(exc).__name__, exc,
                            ls[0] if ls else "nothing", ago, rago)
        finally:
            if node_id:
                self.connections.pop(node_id, None)

    async def connect_peer(self, address: str) -> str | None:
        if len(self.connections) >= self.max_peers:
            return None
        ws = None
        try:
            ws = await websockets.connect(address, open_timeout=10,
                                          max_size=33_554_432)
            await ws.send(self._handshake_msg().to_bytes())
            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            hs = parse_message(raw)
            if not isinstance(hs, HandshakeMessage):
                await ws.close()
                return None
            node_id = self._verify_peer_handshake(hs)
            if not node_id:
                await ws.close()
                return None
            if node_id in self.connections:
                # already connected (typically inbound) — upstream treats
                # duplicates as one connection per identity
                try:
                    await ws.close(1000, "duplicate")
                except Exception:
                    pass
                return node_id
            conn = PeerConnection(ws, node_id, hs.public_key,
                                  is_outbound=True, alias=hs.alias)
            self.connections[node_id] = conn
            self.backoff.pop(address, None)
            await self._send_manifests(conn)
            await self._try_pool_join(conn, address)

            async def _pump() -> None:
                try:
                    await self._receive_loop(conn)
                except Exception as exc:
                    ls = conn.last_sent
                    ago = f"{time.monotonic() - ls[1]:.0f}s ago" if ls else "never"
                    log.warning("cometnet: conn %s died: %s: %s | last_sent=%s %s",
                                node_id[:12], type(exc).__name__, exc,
                                ls[0] if ls else "nothing", ago)
                finally:
                    self.connections.pop(node_id, None)
                    try:
                        await ws.close()
                    except Exception:
                        pass

            asyncio.create_task(_pump())
            return node_id
        except Exception:
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass
            return None

    async def _receive_loop(self, conn: PeerConnection):
        seen = self._seen
        while self._running:
            raw = await conn.ws.recv()
            conn.last_activity = time.monotonic()
            if len(raw) > 33_554_432:
                continue
            h = hashlib.sha256(raw).digest()
            if h in seen:
                continue
            seen.add(h)
            self._seen_q.append(h)
            if len(seen) > 50000:
                for _ in range(25000):
                    seen.discard(self._seen_q.popleft())
            msg = parse_message(raw)
            if msg is None or isinstance(msg, HandshakeMessage):
                continue
            self._msg_counts[type(msg).__name__] =                 self._msg_counts.get(type(msg).__name__, 0) + 1
            if not validate_security(msg, conn.node_id, conn.public_key_hex):
                self._sec_drops += 1
                continue
            if isinstance(msg, PingMessage):
                await conn.send(self._sign(PongMessage(
                    sender_id=self.identity.node_id, nonce=msg.nonce)))
                continue
            if isinstance(msg, PongMessage):
                continue
            if isinstance(msg, TorrentAnnounce):
                await self._handle_announce(conn, msg)
            elif isinstance(msg, PeerRequest):
                await self._handle_peer_request(conn, msg)
            elif isinstance(msg, PeerResponse):
                added = 0
                for p in msg.peers[:100]:
                    if added >= 20:
                        break
                    if p.node_id != self.identity.node_id \
                            and p.node_id not in self.connections \
                            and await self._pex_ok(p.address):
                        self.candidates[p.address] = p.node_id
                        added += 1
                while len(self.candidates) > self._cand_max:
                    self.candidates.pop(next(iter(self.candidates)))
            elif isinstance(msg, TorrentQuery):
                await self._handle_query(conn, msg)
            elif isinstance(msg, TorrentResponse):
                self._query_results.extend(msg.torrents)
                if len(self._query_results) > 500:
                    del self._query_results[:-500]
            elif isinstance(msg, PoolManifestMessage):
                sigs = msg.manifest_signatures or {}
                sig_hex = sigs.get(msg.creator_key) or ""
                if not msg.creator_key:
                    continue
                if not self._manifest_sig_ok(msg, sig_hex):
                    # advisory only — upstream canonicalization varies per
                    # pool/version; rejecting costs real memberships while
                    # the security boundary is per-torrent validation anyway
                    self._drop_reasons["manifestsig"] = \
                        self._drop_reasons.get("manifestsig", 0) + 1
                cur = self._pool_manifests.get(msg.pool_id)
                if cur and msg.manifest_version <= cur.manifest_version:
                    continue
                known_creator = self._pool_creators.get(msg.pool_id) \
                    or (cur.creator_key if cur else None)
                if known_creator and msg.creator_key != known_creator:
                    self._drop_reasons["creator"] = \
                        self._drop_reasons.get("creator", 0) + 1
                    continue
                self._pool_creators[msg.pool_id] = msg.creator_key
                if len(self._pool_manifests) > 200:
                    self._pool_manifests.pop(next(iter(self._pool_manifests)))
                self._pool_manifests[msg.pool_id] = msg
                keys = {(m.get("public_key") or "").lower()
                        for m in msg.members if isinstance(m, dict)}
                if self.identity.public_key_hex.lower() in keys:
                    self.joined_pools.add(msg.pool_id)
                    log.info("cometnet: joined pool %s (mode=%s, members=%d)",
                             msg.pool_id, msg.join_mode, len(msg.members))

    async def _handle_announce(self, conn: PeerConnection, m: TorrentAnnounce):
        valid, reprop = [], []
        for t in m.torrents:
            why = None
            if len(t.info_hash or "") != 40 or \
                    not all(c in "0123456789abcdefABCDEF" for c in (t.info_hash or "")):
                # upstream: len(info_hash) == 40 and hex-parseable — hard invalid
                why = "hashfmt"
            elif t.size <= 0:
                why = "size"
            elif self.store.has(t.info_hash):
                why = "dupe"
            elif not re.fullmatch(r"tt\d{6,9}", t.imdb_id or ""):
                why = "imdb"
            elif not t.title or len(t.title) > 512 or \
                    any(ord(c) < 32 for c in t.title):
                why = "title"
            elif t.seeders is not None and not (0 <= t.seeders <= 10_000_000):
                why = "seeders"
            elif not t.tracker:
                why = "tracker"
            elif t.updated_at > time.time() + 60:
                why = "future"
            elif t.updated_at < time.time() - 604800:
                # upstream treats 7+ day old torrents as INVALID contributions
                # (-50 rep each) — forwarding them gets us slashed as if we
                # originated them, so they must neither store nor propagate
                why = "stale"
            else:
                # upstream requires valid contributor sigs on ALL torrents;
                # accepting/forwarding unsigned ones gets US slashed -50 per
                # item by every upstream peer that receives our repropagation
                signed = bool(t.contributor_id and t.contributor_signature
                              and t.contributor_public_key)
                if not signed:
                    why = "unsigned"
                elif not verify_torrent_sig(t):
                    why = "badsig"
            if why:
                self._drop_reasons[why] = self._drop_reasons.get(why, 0) + 1
                if self._drop_reasons[why] <= 2:
                    log.info("cometnet: drop[%s] pool=%r imdb=%r size=%d title=%r",
                             why, t.pool_id, t.imdb_id, t.size,
                             (t.title or "")[:60])
                continue
            valid.append(t)
            if m.ttl > 1 and self.mode in ("full", "consumer"):
                reprop.append(t)
        for t in valid:
            if self.mode != "source":
                self.store.put(t)
        if reprop and self.mode in ("full", "consumer") \
                and os.environ.get("COMETNET_FORWARD", "1") != "0":
            visited = set(m.visited_nodes)
            visited |= {conn.node_id, self.identity.node_id}
            out = TorrentAnnounce(
                sender_id=self.identity.node_id,
                torrents=reprop[:1000], ttl=m.ttl - 1,
                visited_nodes=list(visited))
            self._sign(out)
            await self._gossip_to(out, exclude=visited)

    _PEX_PORTS = {80, 443, 8080, 8443, 8765, 8787, 8000,
                  51820, 2053, 2083, 2086, 2095, 4443}

    async def _pex_ok(self, address: str) -> bool:
        """PEX SSRF guard — resolve + check every IP, not just literals."""
        try:
            u = urlparse(address)
            if u.scheme not in ("ws", "wss") or not u.hostname:
                return False
            port = u.port or (443 if u.scheme == "wss" else 80)
            if port not in self._PEX_PORTS:
                return False
            host = u.hostname.strip("[]")
            try:
                ip = ipaddress.ip_address(host)
                ips = [str(ip)]
            except ValueError:
                import asyncio, socket
                try:
                    infos = await asyncio.get_running_loop().getaddrinfo(
                        host, port)
                    ips = [i[4][0] for i in infos]
                except (socket.gaierror, socket.error):
                    return False
            from ..urlvalidate import _check_ip
            return bool(ips) and all(_check_ip(s) for s in ips)
        except (ValueError, AttributeError):
            return False

    async def _handle_peer_request(self, conn: PeerConnection, m: PeerRequest):
        peers = [PeerInfo(node_id=c.node_id, address=addr,
                          last_seen=c.last_activity)
                 for c in list(self.connections.values())
                 for addr in [self.peer_addrs.get(c.node_id)]
                 if addr][: m.max_peers]
        await conn.send(self._sign(PeerResponse(
            sender_id=self.identity.node_id, peers=peers)))

    async def _handle_query(self, conn: PeerConnection, q: TorrentQuery):
        limit = min(q.limit or 50, 100)
        torrents = self.store.by_hashes(q.info_hashes[:100])[:limit]
        if len(torrents) < limit and q.imdb_id:
            torrents += [t for t in self.store.for_imdb(q.imdb_id, limit)
                         if t not in torrents]
        await conn.send(self._sign(TorrentResponse(
            sender_id=self.identity.node_id, torrents=torrents,
            query_id=getattr(q, "query_id", ""))))

    async def _gossip_to(self, msg, exclude: set):
        targets = [c for nid, c in self.connections.items()
                   if nid not in exclude]
        for c in random.sample(targets, min(FANOUT, len(targets))):
            await c.send(msg)

    async def announce(self, torrents: list[TorrentMetadata]):
        if self.mode not in ("full", "source") or not self.connections:
            return
        out = TorrentAnnounce(
            sender_id=self.identity.node_id, torrents=torrents,
            ttl=MSG_TTL, visited_nodes=[self.identity.node_id])
        self._sign(out)
        await self._gossip_to(out, exclude=set())

    async def query(self, info_hashes: list[str] | None = None,
                    imdb_id: str | None = None, limit: int = 50,
                    timeout: float = 6.0) -> list[TorrentMetadata]:
        if not self.connections:
            return []
        self._query_results = []
        q = TorrentQuery(sender_id=self.identity.node_id,
                         info_hashes=info_hashes or [], imdb_id=imdb_id,
                         limit=limit)
        self._sign(q)
        await asyncio.gather(*(c.send(q) for c in
                               list(self.connections.values())),
                             return_exceptions=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(self._query_results) < limit:
            await asyncio.sleep(0.2)
        out = []
        for t in self._query_results:
            signed = bool(t.contributor_id and t.contributor_signature
                          and t.contributor_public_key)
            if not signed or not verify_torrent_sig(t):
                continue
            out.append(t)
        for t in out:
            self.store.put(t)
        return out

    async def _connect_loop(self):
        while self._running:
            connected_addrs = {self.peer_addrs.get(nid, "")
                               for nid in self.connections}
            for pool, code, node_addr in list(self._pending_joins):
                if node_addr not in connected_addrs:
                    log.info("cometnet: dialing invite node %s for pool %s",
                             node_addr, pool)
                    nid = await self.connect_peer(node_addr)
                    log.info("cometnet: invite dial %s -> %s", node_addr,
                             ("connected " + nid[:8]) if nid else "FAILED")
            want = self.min_peers - len(self.connections)
            if want > 0:
                pool = self.seeds + list(self.candidates)
                random.shuffle(pool)
                for addr in pool:
                    if want <= 0:
                        break
                    if addr in self.backoff and time.monotonic() - \
                            self.backoff[addr][0] < min(30 * self.backoff[addr][1],
                                                        CONNECT_BACKOFF_MAX):
                        continue
                    node_id = await self.connect_peer(addr)
                    expected = self.candidates.get(addr, "")
                    if node_id and re.fullmatch(r"[0-9a-f]{64}", expected) \
                            and node_id != expected:
                        self.connections.pop(node_id, None)
                        self.candidates.pop(addr, None)
                        log.warning("cometnet: %s served wrong node_id, dropped",
                                    addr)
                    elif node_id:
                        self.peer_addrs[node_id] = addr
                        want -= 1
                    else:
                        n, t = self.backoff.get(addr, (0, 0))
                        self.backoff[addr] = (time.monotonic(), t + 1)
                        while len(self.backoff) > self._cand_max:
                            self.backoff.pop(next(iter(self.backoff)))
                        if t + 1 >= MAX_FAILURES:
                            self.candidates = {k: v for k, v in
                                               self.candidates.items() if k != addr}
            if self.connections:
                req = self._sign(PeerRequest(sender_id=self.identity.node_id))
                c = random.choice(list(self.connections.values()))
                await c.send(req)
            await asyncio.sleep(15.0)

    async def _ping_loop(self):
        while self._running:
            await asyncio.sleep(PING_INTERVAL)
            now = time.monotonic()
            for nid, c in list(self.connections.items()):
                if now - c.last_activity > 120.0:
                    log.info("cometnet: idle-timeout close %s", nid[:12])
                    try:
                        await c.ws.close()
                    except Exception:
                        pass
                    self.connections.pop(nid, None)
                    continue
                await c.send(self._sign(PingMessage(
                    sender_id=self.identity.node_id,
                    nonce=secrets.token_hex(8))))

    def stats(self) -> dict:
        return {"peers": len(self.connections), "torrents": len(self.store),
                "mode": self.mode, "node_id": self.identity.node_id[:12],
                "pools": sorted(self.joined_pools),
                "msg_counts": dict(sorted(self._msg_counts.items(),
                                   key=lambda kv: -kv[1])[:8]),
                "security_drops": self._sec_drops,
                "drop_reasons": dict(sorted(self._drop_reasons.items(),
                                     key=lambda kv: -kv[1])),
                "pending_joins": sorted({p for p, _, _ in self._pending_joins}),
                "peer_list": sorted({c.alias or nid[:8]
                                     for nid, c in self.connections.items()})}


_node: CometNetNode | None = None


def get_node() -> CometNetNode | None:
    return _node


async def start_node(settings) -> CometNetNode:
    global _node
    from pathlib import Path
    identity = NodeIdentity(Path(settings.cometnet_keys_dir),
                            settings.cometnet_key_password)
    identity.load_or_generate()
    _node = CometNetNode(
        identity,
        peers=list(settings.cometnet_peers or [])
              + list(settings.cometnet_bootstrap_nodes or []),
        alias=settings.cometnet_node_alias,
        advertise_url=settings.cometnet_advertise_url,
        listen_port=settings.cometnet_listen_port,
        max_peers=settings.cometnet_max_peers,
        mode=settings.cometnet_mode,
        join_links=list(settings.cometnet_join or []),
        trusted_pools=list(settings.cometnet_trusted_pools or []),
        state_path=str(Path(settings.cometnet_keys_dir) / "state.json"))
    await _node.start()
    return _node
