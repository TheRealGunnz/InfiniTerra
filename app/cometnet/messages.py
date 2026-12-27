"""CometNet wire protocol — MsgPack messages, canonical signing.
Mirrors comet.cometnet.protocol (v1.0)."""

import time
from enum import Enum
from typing import Literal

import msgpack
from pydantic import BaseModel, ConfigDict, Field, field_validator

PROTOCOL_VERSION = "1.0"


def canonicalize(data):
    if isinstance(data, dict):
        try:
            return {k: canonicalize(v) for k, v in sorted(data.items())}
        except TypeError:
            return {k: canonicalize(v)
                    for k, v in sorted(data.items(), key=lambda x: str(x[0]))}
    if isinstance(data, list):
        return [canonicalize(i) for i in data]
    return data


class MessageType(str, Enum):
    HANDSHAKE = "handshake"
    PING = "ping"
    PONG = "pong"
    PEER_REQUEST = "peer_request"
    PEER_RESPONSE = "peer_response"
    TORRENT_ANNOUNCE = "torrent_announce"
    TORRENT_QUERY = "torrent_query"
    TORRENT_RESPONSE = "torrent_response"
    SYNC_REQUEST = "sync_request"
    SYNC_RESPONSE = "sync_response"
    POOL_MANIFEST = "pool_manifest"
    POOL_JOIN_REQUEST = "pool_join"
    POOL_MEMBER_UPDATE = "pool_member_update"
    POOL_DELETE = "pool_delete"


class BaseMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(default=PROTOCOL_VERSION)
    type: MessageType
    timestamp: float = Field(default_factory=time.time)
    sender_id: str = ""
    signature: str = ""

    def to_signable_bytes(self) -> bytes:
        return msgpack.packb(canonicalize(
            self.model_dump(exclude={"signature"})))

    def to_bytes(self) -> bytes:
        return msgpack.packb(self.model_dump())


class HandshakeMessage(BaseMessage):
    type: Literal[MessageType.HANDSHAKE] = MessageType.HANDSHAKE
    public_key: str = ""
    listen_port: int = 0
    public_url: str | None = None
    alias: str | None = None
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    network_token: str | None = None


class PingMessage(BaseMessage):
    type: Literal[MessageType.PING] = MessageType.PING
    nonce: str = ""


class PongMessage(BaseMessage):
    type: Literal[MessageType.PONG] = MessageType.PONG
    nonce: str = ""


class PeerInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str
    address: str
    last_seen: float = 0.0
    reputation: float = 50.0


class PeerRequest(BaseMessage):
    type: Literal[MessageType.PEER_REQUEST] = MessageType.PEER_REQUEST
    max_peers: int = 20


class PeerResponse(BaseMessage):
    type: Literal[MessageType.PEER_RESPONSE] = MessageType.PEER_RESPONSE
    peers: list[PeerInfo] = Field(default_factory=list, max_length=100)


class TorrentMetadata(BaseModel):

    info_hash: str
    title: str
    size: int
    seeders: int | None = None
    tracker: str
    imdb_id: str
    file_index: int | None = None
    season: int | None = None
    episode: int | None = None
    sources: list[str] = Field(default_factory=list, max_length=50)
    parsed: dict | None = None
    updated_at: float = Field(default_factory=time.time)
    contributor_id: str = ""
    contributor_public_key: str = ""
    contributor_signature: str = ""
    pool_id: str | None = None

    @field_validator("info_hash")
    @classmethod
    def _hash(cls, v: str) -> str:
        v = v.lower().strip()
        if len(v) != 40 or not all(c in "0123456789abcdef" for c in v):
            raise ValueError("bad info_hash")
        return v

    def to_signable_bytes(self) -> bytes:
        return msgpack.packb(canonicalize(
            self.model_dump(exclude={"contributor_signature"})))


class TorrentAnnounce(BaseMessage):
    type: Literal[MessageType.TORRENT_ANNOUNCE] = MessageType.TORRENT_ANNOUNCE
    torrents: list[TorrentMetadata] = Field(default_factory=list, max_length=1000)
    ttl: int = 5
    visited_nodes: list[str] = Field(default_factory=list, max_length=100)


class TorrentQuery(BaseMessage):
    type: Literal[MessageType.TORRENT_QUERY] = MessageType.TORRENT_QUERY
    info_hashes: list[str] = Field(default_factory=list, max_length=500)
    imdb_id: str | None = None
    limit: int = 50


class TorrentResponse(BaseMessage):
    type: Literal[MessageType.TORRENT_RESPONSE] = MessageType.TORRENT_RESPONSE
    torrents: list[TorrentMetadata] = Field(default_factory=list, max_length=1000)
    query_id: str = ""


class PoolManifestMessage(BaseMessage):
    type: Literal[MessageType.POOL_MANIFEST] = MessageType.POOL_MANIFEST
    pool_id: str
    display_name: str = ""
    description: str = ""
    creator_key: str = ""
    members: list = Field(default_factory=list, max_length=10000)
    join_mode: str = "invite"
    manifest_version: int = 1
    created_at: float = 0.0
    updated_at: float = 0.0
    manifest_signatures: dict = Field(default_factory=dict)


class PoolJoinRequest(BaseMessage):
    type: Literal[MessageType.POOL_JOIN_REQUEST] = MessageType.POOL_JOIN_REQUEST
    pool_id: str
    invite_code: str | None = None
    requester_key: str = ""
    alias: str | None = None


class PoolMemberUpdate(BaseMessage):
    type: Literal[MessageType.POOL_MEMBER_UPDATE] = MessageType.POOL_MEMBER_UPDATE
    pool_id: str
    action: str = "add"
    member_key: str = ""
    new_role: str | None = None
    updated_by: str = ""
    manifest_signatures: dict = Field(default_factory=dict)


class PoolDeleteMessage(BaseMessage):
    type: Literal[MessageType.POOL_DELETE] = MessageType.POOL_DELETE
    pool_id: str
    deleted_by: str = ""


_TYPE_MAP = {
    "handshake": HandshakeMessage,
    "ping": PingMessage,
    "pong": PongMessage,
    "peer_request": PeerRequest,
    "peer_response": PeerResponse,
    "torrent_announce": TorrentAnnounce,
    "torrent_query": TorrentQuery,
    "torrent_response": TorrentResponse,
    "pool_manifest": PoolManifestMessage,
    "pool_join": PoolJoinRequest,
    "pool_member_update": PoolMemberUpdate,
    "pool_delete": PoolDeleteMessage,
}


def parse_message(data) -> BaseMessage | None:
    try:
        payload = msgpack.unpackb(
            data, raw=False, strict_map_key=False,
            max_str_len=65536, max_bin_len=1 << 20,
            max_array_len=4096, max_map_len=512, max_ext_len=256)
        if not isinstance(payload, dict):
            return None
        cls = _TYPE_MAP.get(payload.get("type"))
        return cls.model_validate(payload) if cls else None
    except (msgpack.exceptions.UnpackException, TypeError, ValueError, AttributeError):
        return None


def validate_security(msg: BaseMessage, sender_id: str,
                      public_key_hex: str,
                      future_tol: float = 60.0,
                      past_tol: float = 300.0) -> bool:
    """Sender match + timestamp window + signature check."""
    if not sender_id or msg.sender_id != sender_id or not public_key_hex:
        return False
    now = time.time()
    if msg.timestamp > now + future_tol or msg.timestamp < now - past_tol:
        return False
    from .identity import verify_hex
    return verify_hex(msg.to_signable_bytes(), msg.signature, public_key_hex)


def verify_torrent_sig(t: TorrentMetadata) -> bool:
    if not (t.contributor_id and t.contributor_signature
            and t.contributor_public_key):
        return False
    from .identity import node_id_from_public_key, verify_hex
    if node_id_from_public_key(t.contributor_public_key) != t.contributor_id:
        return False
    return verify_hex(t.to_signable_bytes(), t.contributor_signature,
                      t.contributor_public_key)
