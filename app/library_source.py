import asyncio
import hashlib
import logging

from .debrid import build_service
from .debrid.library import entries
from .nzb_services import TorboxUsenet
from .parsing.matching import _plain
from .scrapers.base import Torrent

log = logging.getLogger(__name__)
SOURCE = "library"


def about(items: list[Torrent], names: list[str]) -> list[Torrent]:
    wanted = [w for w in map(_plain, names) if w]
    return [t for t in items if any(w in _plain(t.title) for w in wanted)]


async def torrents(client, debrid) -> list[Torrent]:
    services = []
    for entry in debrid:
        try:
            svc = build_service(entry.service, entry.apiKey, entry)
        except Exception:
            continue
        if svc is not None:
            services.append((entry.service, svc))
    got = await asyncio.gather(*(entries(client, n, s) for n, s in services))
    found: dict[str, Torrent] = {}
    for h, name, size in (x for one in got for x in one):
        if name:
            found.setdefault(h, Torrent(
                info_hash=h, title=name, size=size if isinstance(size, int) else None,
                seeders=None, tracker=SOURCE, provider=SOURCE))
    return [t for t in found.values() if t.info_hash]


def torbox_key(config) -> str | None:
    return next((e.apiKey for e in [*config.usenetServices, *config.debridServices]
                 if e.service == "torbox" and e.apiKey), None)


async def usenet(client, config) -> list[tuple[int, Torrent]]:
    if not (key := torbox_key(config)):
        return []

    class _Entry:
        apiKey = key
    try:
        got = await TorboxUsenet(_Entry).downloads(client)
    except Exception as e:
        log.info("could not list the TorBox usenet library: %s", type(e).__name__)
        return []
    return [(uid, Torrent(
        info_hash=hashlib.sha1(f"torbox-usenet:{uid}".encode()).hexdigest(), title=name,
        size=size if isinstance(size, int) else None, seeders=None,
        tracker=SOURCE, provider=SOURCE)) for uid, name, size in got if name]
