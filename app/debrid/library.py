"""What already is in a user's debrid account, for the filters that ask."""

import asyncio
import hashlib
import logging

from ..cache import TTLCache
from ..filtering.config import FilterConfig

log = logging.getLogger("infiniterra.filters")
_cache = TTLCache(ttl=600, maxsize=500)


def wanted(cfg: FilterConfig) -> bool:
    """Whether any setting looks at it; nobody's account is listed otherwise."""
    d = cfg.deduplicator
    if d.enabled and (d.libraryBehaviour != "ignore"
                      or d.merge.enabled and "library" in d.merge.fields):
        return True
    if any(k.key == "library" for _, keys in cfg.sortCriteria for k in keys):
        return True
    return any("library" in e.expression.lower() for lst in (
        cfg.excludedStreamExpressions, cfg.includedStreamExpressions,
        cfg.requiredStreamExpressions, cfg.preferredStreamExpressions,
        cfg.rankedStreamExpressions) for e in lst)


def _hashes(items, ready) -> set[str]:
    return {str(x.get("hash") or x.get("hashString") or "").lower()
            for x in items if isinstance(x, dict) and ready(x)} - {""}


async def _list(client, svc) -> set[str]:
    if svc.name == "realdebrid":
        got = await svc._get(client, f"{svc.API}/torrents", {"limit": 2500})
        return _hashes(got or [], lambda x: x.get("status") == "downloaded")
    if svc.name == "alldebrid":
        got = (await svc._api(client, "POST", "/v4.1/magnet/status", {})).get("magnets")
        got = list(got.values()) if isinstance(got, dict) else got
        return _hashes(got or [], lambda x: x.get("statusCode") == 4)
    if svc.name == "debridlink":
        got = await svc._api(client, "GET", "/seedbox/list", params={"perPage": 50})
        return _hashes(got or [], lambda x: x.get("downloadPercent") == 100)
    if svc.name == "torbox":
        got = await svc.listing(client)
        return _hashes(got, lambda x: x.get("download_finished"))
    if hasattr(svc, "_find_magnet"):                    # StremThru and its stores
        got = await svc._api(client, "GET", "/magnets", params={"limit": 500, "offset": 0})
        return _hashes(got.get("items") or [],
                       lambda x: x.get("status") in ("cached", "downloaded"))
    return set()


async def library(client, services: list[tuple[str, object]]) -> dict[str, set[str]]:
    """service -> hashes of the finished torrents in the account."""
    async def one(name, svc):
        key = hashlib.sha256(f"{name}|{getattr(svc, 'base_url', '')}|"
                             f"{getattr(svc, 'store_name', '')}|{svc.api_key}".encode()).hexdigest()
        if (hit := _cache.get(key)) is None:
            try:
                hit = await asyncio.wait_for(_list(client, svc), 5)
            except Exception as e:      # one account's trouble must not stop the request
                log.info("could not list the %s library: %s", name, type(e).__name__)
                return name, set()
            _cache[key] = hit
        return name, hit
    return dict(await asyncio.gather(*(one(n, s) for n, s in services)))
