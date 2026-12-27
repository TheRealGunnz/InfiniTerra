"""Client for a CometNet node that runs as its own service (its private API:
/stats, /search, /torrents, /announce). Used instead of the built-in node when
INFINITERRA_COMETNET_URL is set."""

import asyncio
import json
import logging
from pathlib import Path

import httpx

from ..settings import get_settings

log = logging.getLogger("infiniterra.cometnet")
_CURSOR = Path("data/cometnet-sync.json")
_tasks: set = set()


def remote_url() -> str | None:
    """The node's API address, None when the built-in node is used."""
    s = get_settings()
    return (s.cometnet_url or "").rstrip("/") or None if s.cometnet_enabled else None


async def _call(client, path: str, timeout: float = 10, body=None, **params) -> dict:
    r = await client.request("POST" if body is not None else "GET",
                             f"{remote_url()}{path}", params=params or None,
                             json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


async def stats(client) -> dict:
    return await _call(client, "/stats", timeout=5)


async def search(client, imdb_id=None, title=None, season=None, episode=None,
                 limit=200) -> list[dict]:
    """With an imdb id the node also asks its peers, for up to 2 seconds."""
    params = {"imdb_id": imdb_id, "title": None if imdb_id else title,
              "season": season, "episode": episode}
    d = await _call(client, "/search", limit=limit, wait=2,
                    **{k: v for k, v in params.items() if v is not None})
    return d["torrents"]


# hashes already handed to the node: answers served from the search cache
# come back again and again, and the node has them
_SHARED: set[str] = set()


def share(imdb_id: str | None, found: list, season, episode) -> None:
    """Hands scraped torrents to the node, which signs and gossips them.
    Torrents that came from CometNet are not sent back."""
    if not (imdb_id or "").startswith("tt"):
        return
    fresh = [(t, p) for t, p in found[:200] if t.info_hash not in _SHARED]
    batch = [{"info_hash": t.info_hash, "title": t.title, "size": t.size,
              "seeders": t.seeders, "tracker": t.tracker or "infiniterra",
              "season": season,
              # a season pack is not one episode
              "episode": episode if getattr(p, "episodes", None) else None,
              "sources": [f"dht:{t.info_hash}"]}
             for t, p in fresh
             if t.size and not (t.tracker or "").startswith("cometnet:")]
    if not batch:
        return

    async def send():
        try:
            async with httpx.AsyncClient() as client:
                await _call(client, "/announce",
                            body={"imdb_id": imdb_id, "torrents": batch})
            if len(_SHARED) > 1_000_000:
                _SHARED.clear()
            _SHARED.update(t["info_hash"] for t in batch)
        except (httpx.HTTPError, ValueError) as e:
            log.warning("cometnet: could not share: %s", type(e).__name__)
    task = asyncio.create_task(send())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def sync_once() -> int:
    """Folds the node's new torrents into the permanent DMM store."""
    from ..dmm import upsert_rows
    try:
        cursor = int(json.loads(_CURSOR.read_text())["after"])
    except (OSError, ValueError, KeyError, TypeError):
        cursor = 0
    added = 0
    async with httpx.AsyncClient() as client:
        if cursor:
            # a node that started over counts from 1 again
            last = (await _call(client, "/torrents", after=cursor, limit=1))["last"]
            cursor = cursor if last >= cursor else 0
        while True:
            rows = (await _call(client, "/torrents", timeout=30, after=cursor,
                                limit=5000))["rows"]
            if not rows:
                return added
            added += await asyncio.to_thread(
                upsert_rows, [(h, t, s) for _, h, t, s in rows if t and s > 0])
            cursor = rows[-1][0]
            _CURSOR.parent.mkdir(parents=True, exist_ok=True)
            _CURSOR.write_text(json.dumps({"after": cursor}))


async def sync_loop() -> None:
    while True:
        try:
            n = await sync_once()
            if n:
                log.info("cometnet: synced %d new torrents to dmm store", n)
        except Exception as e:
            log.warning("cometnet: sync failed: %s", type(e).__name__)
        await asyncio.sleep(300)
