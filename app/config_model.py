from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, field_serializer, field_validator, model_validator

from . import cfgstore
from .crypto import decrypt_config
from .filtering.config import FilterConfig, migrate


class DebridServiceEntry(BaseModel):
    service: str
    apiKey: str
    storeName: str | None = None
    url: str | None = None
    cacheViaStremThru: bool | None = None


class UsenetServiceEntry(BaseModel):
    service: str = "easynews"
    username: str = ""
    password: str = ""
    apiKey: str = ""
    url: str | None = None
    publicUrl: str | None = None


class IndexerManager(BaseModel):
    type: str = "jackett"
    url: str = ""
    apiKey: str = ""


AUTO_PLAY_ATTRIBUTES = ("service", "cached", "addon", "proxied", "resolution", "quality",
                        "encode", "audioTags", "visualTags", "languages", "releaseGroup",
                        "type", "infoHash", "size")
DEFAULT_PRECACHE_SELECTOR = "count(cached(streams)) == 0 ? uncached(streams) : []"
DEFAULT_PRELOAD_SELECTOR = "slice(streams, 0, 2)"


class AutoPlay(BaseModel):
    enabled: bool = True
    method: Literal["matchingFile", "matchingIndex", "firstFile"] = "matchingFile"
    attributes: list[str] = Field(default_factory=lambda: ["resolution", "quality", "releaseGroup"])

    @field_validator("attributes")
    @classmethod
    def _known(cls, v):
        return [a for a in dict.fromkeys(v) if a in AUTO_PLAY_ATTRIBUTES]


class StillThere(BaseModel):
    enabled: bool = False
    episodesBeforeCheck: int = Field(3, ge=1, le=50)
    cooldownMinutes: int = Field(60, ge=1, le=1440)


class Statistics(BaseModel):
    enabled: bool = False
    position: Literal["top", "bottom"] = "bottom"
    statsToShow: list[Literal["addon", "filter", "timing"]] = Field(
        default_factory=lambda: ["addon", "filter", "timing"])
    showFilterStatsOnNoStreams: bool = True


class Preload(BaseModel):
    enabled: bool = False
    selector: str | None = Field(None, max_length=2000)
    singleStream: bool = True


class UserConfig(BaseModel):

    debridServices: list[DebridServiceEntry] = Field(default_factory=list)
    enableTorrent: bool = False
    directOnly: bool = False
    torrentsOnly: bool = False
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
    providersAll: bool = False
    languages: list[str] = Field(default_factory=lambda: ["en"])
    sort: str = "cached-resolution-seeders"
    indexerManager: IndexerManager | None = None
    zileanUrl: str | None = None
    torrentclawApiKey: str | None = None
    orionApiKey: str | None = None
    febboxClientId: str | None = Field(None, max_length=200)
    febboxClientSecret: str | None = Field(None, max_length=200)
    febboxCookie: str | None = Field(None, max_length=4100)
    stremyUrl: str | None = Field(None, max_length=500)
    searchLibrary: bool = False
    prepareNextEpisode: bool = False
    enableCows247: bool = False
    forceCacheNextEpisode: bool = False
    p2pFallback: bool | None = None
    addonSources: list[dict] = Field(default_factory=list, max_length=50)
    usenetServices: list[UsenetServiceEntry] = Field(default_factory=list)
    newznabIndexers: list[dict] = Field(default_factory=list, max_length=50)
    nntpProviders: list[dict] = Field(default_factory=list, max_length=20)

    @field_validator("newznabIndexers")
    @classmethod
    def _plain_keys(cls, v):
        from .usenet import newznab_key
        for idx in v:
            if isinstance(idx, dict) and isinstance(idx.get("apiKey"), str):
                idx["apiKey"] = newznab_key(idx["apiKey"])
        return v

    filters: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    ranges: dict[str, dict[str, float | None]] = Field(default_factory=dict)
    matching: dict[str, object] = Field(default_factory=dict)
    dedup: dict[str, object] = Field(default_factory=dict)
    limitsBy: dict[str, int] = Field(default_factory=dict, max_length=32)
    sortKeys: list[str] = Field(
        default_factory=lambda: ["cached", "service", "quality", "group",
                                 "seeders", "preferred", "size"])
    filtering: FilterConfig | None = None
    formatName: str | None = Field(None, max_length=15000)
    formatTitle: str | None = Field(None, max_length=15000)
    autoPlay: AutoPlay = Field(default_factory=AutoPlay)
    areYouStillThere: StillThere = Field(default_factory=StillThere)
    externalDownloads: bool = False
    hideErrors: bool = False
    statistics: Statistics = Field(default_factory=Statistics)
    precacheSelector: str | None = Field(None, max_length=2000)
    precacheSingleStream: bool = True
    preloadStreams: Preload = Field(default_factory=Preload)

    @model_validator(mode="after")
    def _every_provider(self):
        if self.providersAll:
            from .source_status import NEEDS_KEY, every_provider
            self.providers = every_provider() + [n for n in dict.fromkeys(self.providers)
                                                 if n in NEEDS_KEY]
            if self.directOnly and not self.emitRawStreams:
                from .source_status import SOURCES, A, T
                self.providers = [n for n in self.providers
                                  if n in SOURCES and SOURCES[n][1] not in (T, A)]
        if self.torrentsOnly and not self.directOnly:
            from .source_status import SOURCES, A, T
            self.providers = [n for n in self.providers
                              if n in SOURCES and SOURCES[n][1] in (T, A)]
        return self

    @field_serializer("filtering")
    def _dump_filtering(self, v: FilterConfig | None):
        return v and v.dump()

    def filter_config(self) -> FilterConfig:
        return self.filtering or migrate(self)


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
