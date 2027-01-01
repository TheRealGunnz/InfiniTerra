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
    # Real-Debrid: look up what's cached through StremThru, which is sent the
    # key. None (saved before this was offered) means no.
    cacheViaStremThru: bool | None = None


class UsenetServiceEntry(BaseModel):
    service: str = "easynews"
    username: str = ""
    password: str = ""
    apiKey: str = ""
    url: str | None = None
    # address the player uses when it differs from the one this server uses
    publicUrl: str | None = None


class IndexerManager(BaseModel):
    type: str = "jackett"
    url: str = ""
    apiKey: str = ""


# playback extras, with AIOStreams' names and defaults (UserData in db/schemas.ts)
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
    """Everything the configure page can set. Serialized to JSON, encrypted with
    the server SECRET_KEY (Fernet) and embedded in manifest/stream URLs."""

    debridServices: list[DebridServiceEntry] = Field(default_factory=list)
    enableTorrent: bool = False
    # for people with no debrid or usenet who don't want P2P: only results
    # that play straight from a website
    directOnly: bool = False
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
    # every source the server runs, now and later (not those needing the
    # user's own key): providers is filled in again each time the config loads
    providersAll: bool = False
    languages: list[str] = Field(default_factory=lambda: ["en"])
    sort: str = "cached-resolution-seeders"
    indexerManager: IndexerManager | None = None
    zileanUrl: str | None = None
    torrentclawApiKey: str | None = None
    orionApiKey: str | None = None
    # the user's own FebBox client (their files only)
    febboxClientId: str | None = Field(None, max_length=200)
    febboxClientSecret: str | None = Field(None, max_length=200)
    febboxCookie: str | None = Field(None, max_length=4100)    # instead of the pair
    prepareNextEpisode: bool = False
    enableCows247: bool = False
    forceCacheNextEpisode: bool = False
    # None: the older rule (P2P whenever there's no debrid, or enableTorrent).
    # True/False: P2P only without debrid or usenet, or, when True, as a
    # fallback for a search where no debrid or usenet result is left
    p2pFallback: bool | None = None
    addonSources: list[dict] = Field(default_factory=list, max_length=50)
    usenetServices: list[UsenetServiceEntry] = Field(default_factory=list)
    newznabIndexers: list[dict] = Field(default_factory=list, max_length=50)
    nntpProviders: list[dict] = Field(default_factory=list, max_length=20)

    @field_validator("newznabIndexers")
    @classmethod
    def _plain_keys(cls, v):
        """A pasted API or RSS link becomes the key inside it."""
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
    # the filters; None in configs saved before these settings existed, which
    # are still described by the older ones above
    filtering: FilterConfig | None = None
    formatName: str | None = Field(None, max_length=15000)
    formatTitle: str | None = Field(None, max_length=15000)
    autoPlay: AutoPlay = Field(default_factory=AutoPlay)
    areYouStillThere: StillThere = Field(default_factory=StillThere)
    externalDownloads: bool = False
    hideErrors: bool = False
    statistics: Statistics = Field(default_factory=Statistics)
    # which of the next episode's results "force" adds to the debrid service
    precacheSelector: str | None = Field(None, max_length=2000)
    precacheSingleStream: bool = True
    preloadStreams: Preload = Field(default_factory=Preload)

    @model_validator(mode="after")
    def _every_provider(self):
        if self.providersAll:
            from .source_status import NEEDS_KEY, every_provider
            # plus any keyed source the user ticked and gave a key for
            self.providers = every_provider() + [n for n in dict.fromkeys(self.providers)
                                                 if n in NEEDS_KEY]
        return self

    @field_serializer("filtering")
    def _dump_filtering(self, v: FilterConfig | None):
        return v and v.dump()       # with the names the page and AIOStreams use

    def filter_config(self) -> FilterConfig:
        return self.filtering or migrate(self)


@lru_cache(maxsize=4096)
def load_config(secret: str) -> "UserConfig | None":
    """Resolve a URL path segment to a validated UserConfig.
    Short ids hit the config store; long tokens are decrypted (cached)."""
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
