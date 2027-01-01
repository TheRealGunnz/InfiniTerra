from .alldebrid import AllDebridService
from .base import CachedFile, DebridService
from .debrider import DebriderService
from .debridlink import DebridLinkService
from .deepbrid import DeepbridService
from .easydebrid import EasyDebridService
from .offcloud import OffcloudService
from .premiumize import PremiumizeService
from .putio import PutioService
from .realdebrid import RealDebridCachedService, RealDebridService
from .seedr import SeedrService
from .stremthru import PikPakService, StremThruService
from .torbox import TorboxService
from .torrin import TorrinService

_REGISTRY = {
    "torbox": TorboxService,
    "realdebrid": RealDebridService,
    "alldebrid": AllDebridService,
    "premiumize": PremiumizeService,
    "debridlink": DebridLinkService,
    "offcloud": OffcloudService,
    "debrider": DebriderService,
    "easydebrid": EasyDebridService,
    "deepbrid": DeepbridService,
    "putio": PutioService,
    "seedr": SeedrService,
    "pikpak": PikPakService,
    "torrin": TorrinService,
    "stremthru": StremThruService,
}


def build_service(name: str, api_key: str, entry=None) -> DebridService | None:
    cls = _REGISTRY.get(name)
    if cls is None:
        return None
    if cls is StremThruService:
        return cls(api_key, store_name=(entry.storeName if entry else None),
                   base_url=(entry.url if entry else None))
    if cls is PikPakService:
        return cls(api_key, base_url=(entry.url if entry else None))
    if cls is RealDebridService and entry is not None \
            and getattr(entry, "cacheViaStremThru", None):
        return RealDebridCachedService(api_key)
    return cls(api_key)


__all__ = ["CachedFile", "DebridService", "build_service"]
