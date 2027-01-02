import asyncio
import hashlib
import logging

from ..cache import TTLCache
from ..filtering.config import FilterConfig

log = logging.getLogger("infiniterra.filters")
_cache = TTLCache(ttl=600, maxsize=500)


def wanted(cfg: FilterConfig) -> bool:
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


def _entries(items, ready, name="name", size="size") -> list[tuple[str, str, int | None]]:
    out = []
    for x in items:
        if isinstance(x, dict) and ready(x):
            h = str(x.get("hash") or x.get("hashString") or "").lower()
            if h:
                out.append((h, str(x.get(name) or ""), x.get(size)))
    return out


async def _list(client, svc) -> list[tuple[str, str, int | None]]:
    if svc.name == "realdebrid":
        got = await svc._get(client, f"{svc.API}/torrents", {"limit": 2500})
        return _entries(got or [], lambda x: x.get("status") == "downloaded",
                        "filename", "bytes")
    if svc.name == "alldebrid":
        got = (await svc._api(client, "POST", "/v4.1/magnet/status", {})).get("magnets")
        got = list(got.values()) if isinstance(got, dict) else got
        return _entries(got or [], lambda x: x.get("statusCode") == 4, "filename")
    if svc.name == "debridlink":
        got = await svc._api(client, "GET", "/seedbox/list", params={"perPage": 50})
        return _entries(got or [], lambda x: x.get("downloadPercent") == 100,
                        "name", "totalSize")
    if svc.name == "torbox":
        got = await svc.listing(client)
        return _entries(got, lambda x: x.get("download_finished"))
    if hasattr(svc, "_find_magnet"):
        got = await svc._api(client, "GET", "/magnets", params={"limit": 500, "offset": 0})
        return _entries(got.get("items") or [],
                        lambda x: x.get("status") in ("cached", "downloaded"))
    return []


async def entries(client, name: str, svc) -> list[tuple[str, str, int | None]]:
    key = hashlib.sha256(f"{name}|{getattr(svc, 'base_url', '')}|"
                         f"{getattr(svc, 'store_name', '')}|{svc.api_key}".encode()).hexdigest()
    if (hit := _cache.get(key)) is None:
        try:
            hit = await asyncio.wait_for(_list(client, svc), 5)
        except Exception as e:
            log.info("could not list the %s library: %s", name, type(e).__name__)
            return []
        _cache[key] = hit
    return hit


async def library(client, services: list[tuple[str, object]]) -> dict[str, set[str]]:
    got = await asyncio.gather(*(entries(client, n, s) for n, s in services))
    return {n: {h for h, _, _ in found} for (n, _), found in zip(services, got)}
