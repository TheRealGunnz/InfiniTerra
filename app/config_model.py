from functools import lru_cache

from pydantic import BaseModel, Field

from . import cfgstore
from .crypto import decrypt_config

class DebridServiceEntry(BaseModel):
    service: str
    apiKey: str
    storeName: str | None = None
    url: str | None = None

class UsenetServiceEntry(BaseModel):
    service: str = "easynews"
    username: str = ""
    password: str = ""

class IndexerManager(BaseModel):
    type: str = "jackett"
    url: str = ""
    apiKey: str = ""

class UserConfig(BaseModel):

    debridServices: list[DebridServiceEntry] = Field(default_factory=list)
    enableTorrent: bool = False
    emitRawStreams: bool = False
    disableUncached: bool = True
    resolutions: list[str] = Field(
        default_factory=lambda: ["2160p", "1440p", "1080p", "720p", "480p", "360p", "unknown"]
    )
    excludedQualities: list[str] = Field(default_factory=list)
    maxSizeGB: float | None = None
    maxReturnPerQuality: int = Field(default=5, ge=0, le=500)
    resultsPerProvider: int = Field(default=0, ge=0, le=500)
    modeOrder: list[str] = ["debrid", "usenet", "p2p"]
    totalResults: int = Field(default=0, ge=0, le=2000)
    resolutionOrder: list[str] = Field(
        default_factory=lambda: ["2160p", "1440p", "1080p", "720p", "576p", "480p", "360p", "unknown"]
    )
    providers: list[str] = Field(
        default_factory=lambda: ["knaben", "tpb", "yts", "eztv", "nyaa", "therarbg"]
    )
    languages: list[str] = Field(default_factory=lambda: ["en"])
    sort: str = "cached-resolution-seeders"
    indexerManager: IndexerManager | None = None
    zileanUrl: str | None = None
    torrentclawApiKey: str | None = None
    orionApiKey: str | None = None
    prepareNextEpisode: bool = False
    enableCows247: bool = False
    forceCacheNextEpisode: bool = False
    addonSources: list[dict] = Field(default_factory=list, max_length=50)
    usenetServices: list[UsenetServiceEntry] = Field(default_factory=list)
    newznabIndexers: list[dict] = Field(default_factory=list, max_length=50)
    nntpProviders: list[dict] = Field(default_factory=list, max_length=20)

    filters: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    ranges: dict[str, dict[str, float | None]] = Field(default_factory=dict)
    matching: dict[str, object] = Field(default_factory=dict)
    dedup: dict[str, object] = Field(default_factory=dict)
    limitsBy: dict[str, int] = Field(default_factory=dict, max_length=32)
    sortKeys: list[str] = Field(
        default_factory=lambda: ["cached", "service", "quality", "group",
                                 "seeders", "preferred", "size"])
    formatName: str | None = None
    formatTitle: str | None = None

@lru_cache(maxsize=4096)
def load_config(secret: str) -> "UserConfig | None":
    stored = cfgstore.load(secret)
    if stored is not None:
        try:
            return UserConfig.model_validate(stored)
        except ValueError:
            return None
    raw = decrypt_config(secret)
    if not raw:
        return None
    try:
        return UserConfig.model_validate_json(raw)
    except ValueError:
        return None
