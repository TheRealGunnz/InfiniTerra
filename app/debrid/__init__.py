from .alldebrid import AllDebridService
from .base import CachedFile, DebridService
from .debrider import DebriderService
from .debridlink import DebridLinkService
from .deepbrid import DeepbridService
from .offcloud import OffcloudService
from .premiumize import PremiumizeService
from .putio import PutioService
from .realdebrid import RealDebridService
from .stremthru import StremThruService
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
    "deepbrid": DeepbridService,
    "putio": PutioService,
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
    return cls(api_key)

__all__ = ["CachedFile", "DebridService", "build_service"]
