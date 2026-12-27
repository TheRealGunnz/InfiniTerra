import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .auth import auth_warn, require_admin
from .routes import (api_pub_router, api_router, configure_router, nzbp_router,
                     playback_router, stremio_router)
from .settings import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    node = None
    s = get_settings()
    sync_task = None
    if s.cometnet_enabled:
        from .cometnet import remote, start_node
        if remote.remote_url():
            import asyncio
            sync_task = asyncio.create_task(remote.sync_loop())
        else:
            node = await start_node(s)
    auth_warn()
    dmm_task = None
    if s.dmm_enabled:
        import asyncio

        from . import dmm

        async def _dmm_loop():
            while True:
                try:
                    await dmm.ensure_fresh()
                except Exception:
                    pass
                # checks hourly; pulls DMM's changes once they're 6 hours old
                await asyncio.sleep(3600)

        dmm_task = asyncio.create_task(_dmm_loop())
    import asyncio as _aio
    from .scrapers import cloudscrape
    # keep Cloudflare clearances fresh so no user search waits for a solve
    warm_task = _aio.create_task(cloudscrape.warm_loop()) \
        if s.flaresolverr_url else None
    yield
    if warm_task:
        warm_task.cancel()
    from . import searchcache
    if searchcache._cache is not None:
        await searchcache._cache.flush()
    if dmm_task:
        dmm_task.cancel()
    if sync_task:
        sync_task.cancel()
    if node:
        await node.stop()
    from .nntp.pool import _POOLS
    import asyncio as _a
    await _a.gather(*(p.close() for p in _POOLS.values()),
                    return_exceptions=True)


MAX_BODY = 256 * 1024


class BodyLimit:
    """Refuses request bodies over MAX_BODY, declared or streamed."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() \
                    and int(value) > MAX_BODY:
                return await _too_large(send)
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > MAX_BODY:
                    raise _TooLarge()
            return message

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await _too_large(send)


class _TooLarge(Exception):
    pass


async def _too_large(send):
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"request too large"})


def _show_own_messages() -> None:
    """uvicorn only shows its own; what the filters removed is worth reading."""
    log = logging.getLogger("infiniterra")
    log.setLevel(logging.INFO)
    if not log.handlers:
        out = logging.StreamHandler()
        out.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        log.addHandler(out)
        log.propagate = False


def create_app() -> FastAPI:
    _show_own_messages()
    from .netguard import install as install_netguard
    install_netguard()
    app = FastAPI(title="InfiniTerra", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    @app.middleware("http")
    async def _sec_headers(request, call_next):
        r = await call_next(request)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        r.headers.setdefault("X-Frame-Options", "DENY")
        r.headers.setdefault("Referrer-Policy", "no-referrer")
        r.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: https:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
        return r

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(BodyLimit)
    app.include_router(configure_router)
    app.include_router(stremio_router)
    app.include_router(playback_router)
    app.include_router(nzbp_router)
    app.include_router(api_pub_router)
    app.include_router(api_router)

    @app.websocket("/cometnet/ws")
    async def cometnet_ws(ws: WebSocket):
        from .cometnet import get_node
        node = get_node()
        if node is None:
            await ws.close(code=1013)
            return
        await ws.accept()

        class WSAdapter:
            remote_address = ws.client

            async def recv(self):
                return await ws.receive_bytes()

            async def send(self, data: bytes):
                await ws.send_bytes(data)

            async def close(self):
                await ws.close()

        await node.handle_ws(WSAdapter())

    @app.get("/", include_in_schema=False)
    async def root():
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/configure", status_code=302)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/cometnet/stats", dependencies=[Depends(require_admin)])
    async def cometnet_stats():
        from .cometnet import get_node, remote
        if remote.remote_url():
            import httpx
            async with httpx.AsyncClient() as client:
                return await remote.stats(client)
        node = get_node()
        return node.stats() if node else {"enabled": False}

    @app.get("/cometnet/search", dependencies=[Depends(require_admin)])
    async def cometnet_search(q: str, limit: int = 50):
        """Title search over the cometnet store."""
        from .cometnet import get_node, remote
        if remote.remote_url():
            import httpx
            async with httpx.AsyncClient() as client:
                return {"results": await remote.search(
                    client, title=q, limit=max(1, min(limit, 200)))}
        node = get_node()
        if not node:
            return {"enabled": False}
        needle = q.lower().strip()
        if not needle:
            return {"total": len(node.store), "results": []}
        hits = []
        for t in node.store.by_hash.values():
            if needle in (t.title or "").lower():
                hits.append({"hash": t.info_hash, "title": t.title,
                             "size": t.size, "seeders": t.seeders,
                             "imdb": t.imdb_id, "pool": t.pool_id,
                             "season": t.season, "episode": t.episode,
                             "updated_at": t.updated_at})
                if len(hits) >= min(limit, 200):
                    break
        return {"total": len(node.store), "results": hits}

    @app.get("/cometnet/store-sample", dependencies=[Depends(require_admin)])
    async def cometnet_store_sample(n: int = 30):
        from .cometnet import get_node
        import random
        node = get_node()
        if not node:
            return {"enabled": False}
        items = [t for t in node.store.by_hash.values()
                 if t.imdb_id and (t.seeders or 0) > 0]
        random.shuffle(items)
        return {"total": len(node.store),
                "sample": [{"imdb": t.imdb_id, "title": t.title[:70],
                            "seeders": t.seeders}
                           for t in items[: min(n, 30)]]}

    return app


app = create_app()
