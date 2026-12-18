import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from ..auth import require_admin
from ..config_model import load_config
from ..config_model import UserConfig
from ..crypto import encrypt_config
from ..debrid import build_service
from ..settings import get_settings

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])
pub = APIRouter(prefix="/api")

class KeyCheck(BaseModel):
    service: str
    apiKey: str
    storeName: str | None = None
    url: str | None = None
    username: str | None = None
    password: str | None = None

@router.post("/validate-key")
async def validate_key(body: KeyCheck):
    if body.service == "easynews":
        from ..usenet import EasynewsSource
        src = EasynewsSource(body.username or "", body.password or "")
        timeout = httpx.Timeout(get_settings().http_timeout)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            return {"valid": await src.validate_creds(client)}
    try:
        svc = build_service(body.service, body.apiKey, body)
    except Exception:
        svc = None
    if svc is None:
        return {"valid": False, "reason": "unknown or bad service"}
    async with httpx.AsyncClient(timeout=10) as client:
        ok = await svc.validate_key(client)
    return {"valid": ok}

_UPTIME_CACHE: dict = {"at": 0.0, "data": None}

@router.get("/server-info")
async def server_info():
    s = get_settings()
    return {
        "zileanUrlDefault": bool(s.zilean_url and "localhost" not in s.zilean_url),
        "torrentclawKeyDefault": bool(s.torrentclaw_api_key),
        "cometnet": bool(s.cometnet_enabled),
        "dmm": bool(s.dmm_enabled),
    }

@router.get("/uptime")
async def uptime_status():
    import time

    if _UPTIME_CACHE["data"] and time.time() - _UPTIME_CACHE["at"] < 600:
        return _UPTIME_CACHE["data"]
    url = get_settings().uptime_api_url
    try:
        async with httpx.AsyncClient(
            timeout=12, follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as client:
            r = await client.get(url)
            r.raise_for_status()
            raw = r.json()
    except Exception:
        if _UPTIME_CACHE["data"]:
            return _UPTIME_CACHE["data"]
        return {"error": "upstream check failed", "services": {},
                "overall": None}

    services = {}
    for s in raw.get("services") or []:
        last = s.get("last") or {}
        services[s.get("name", "")] = {
            "state": last.get("state") or "UNKNOWN",
            "up": bool(last.get("up")),
            "latency": last.get("latency"),
            "url": s.get("url"),
            "group": s.get("group"),
        }
    out = {
        "overall": raw.get("overall"),
        "summary": raw.get("summary"),
        "generatedAt": raw.get("generatedAt"),
        "services": services,
    }
    _UPTIME_CACHE["at"] = time.time()
    _UPTIME_CACHE["data"] = out
    return out

@router.post("/indexer-test")
async def indexer_test(config: UserConfig, solve: bool = False):
    import asyncio
    import time

    from ..pipeline import _build_scrapers

    scrapers = _build_scrapers(config)
    s = get_settings()
    if "kimcartoon" in config.providers:
        from ..scrapers.kimcartoon import KimCartoonScraper
        kc = KimCartoonScraper(s.kimcartoon_url); kc.provider = "kimcartoon"
        scrapers.append(kc)
    if "wcotv" in config.providers:
        from ..scrapers.wcotv import WCOTvScraper
        w = WCOTvScraper(s.wcotv_url); w.provider = "wcotv"
        scrapers.append(w)
    if "hdhub" in config.providers:
        from ..scrapers.addon import DirectAddonScraper, hdhub_url
        hd = DirectAddonScraper("hdhub", hdhub_url(s.hdhub_url), reads_kitsu=False)
        hd.provider = "hdhub"
        scrapers.append(hd)
    if not scrapers:
        return {"results": {}}

    _ANIME = {"nyaa", "animetosho", "tokyotosho", "subsplease", "nekobt", "seadex", "tsukihime", "kimcartoon", "wcotv"}
    _TV = {"eztv"}
    _ITEM = {
        "anime": ("one piece", "series", None),
        "seadex": ("one piece", "anime", "anilist:21"),
        "tv": ("breaking bad", "series", "tt0903747"),
        "movie": ("the shawshank redemption", "movie", "tt0111161"),
    }

    def _item_for(name):
        if name == "seadex":
            return _ITEM["seadex"]
        if name in _ANIME:
            return _ITEM["anime"]
        if name in _TV:
            return _ITEM["tv"]
        return _ITEM["movie"]

    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False,
        headers={"User-Agent":
                 "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"},
    ) as client:
        if not solve:
            client._nosolve = True
        async def probe(sc):
            key = getattr(sc, "provider", None) or sc.name
            t0 = time.monotonic()
            query, mtype, mid = _item_for(sc.name)
            try:
                if key in ("kimcartoon", "wcotv"):
                    from ..urlvalidate import bounded_get
                    r = await asyncio.wait_for(
                        bounded_get(client, sc.base_url,
                                    headers={"User-Agent":
                        "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}),
                        timeout=60 if solve else 18)
                    r.raise_for_status()
                    return key, {
                        "results": 1, "site": True,
                        "ms": int((time.monotonic() - t0) * 1000),
                        "error": None, "hashes": [],
                    }
                if key == "cometnet":
                    from ..cometnet import get_node
                    node = get_node()
                    if node is None or not node.connections:
                        return key, {
                            "results": 0,
                            "ms": int((time.monotonic() - t0) * 1000),
                            "error": "no peers connected", "hashes": [],
                        }
                    matches = node.store.for_imdb("tt0111161", 100) or []
                    n_store = len(node.store)
                    return key, {
                        "results": len(matches) if matches else 1,
                        "peers": len(node.connections),
                        "store": n_store,
                        "ms": int((time.monotonic() - t0) * 1000),
                        "error": None,
                        "hashes": [t.info_hash for t in matches if t.info_hash][:8],
                    }
                items = await asyncio.wait_for(
                    sc.search(client, query, mtype, mid, None, None),
                    timeout=60 if solve else 18)
                return key, {
                    "results": len(items),
                    "ms": int((time.monotonic() - t0) * 1000),
                    "error": None,
                    "hashes": [t.info_hash for t in items if t.info_hash][:8],
                }
            except Exception as e:
                return key, {
                    "results": 0,
                    "ms": int((time.monotonic() - t0) * 1000),
                    "error": type(e).__name__,
                    "hashes": [],
                }

        raw = dict(await asyncio.gather(*(probe(s) for s in scrapers)))

        cached_hashes: set = set()
        for entry in config.debridServices:
            try:
                svc = build_service(entry.service, entry.apiKey, entry)
            except Exception:
                continue
            if svc is None:
                continue
            try:
                all_hashes = [h for v in raw.values() for h in v["hashes"]]
                if not all_hashes:
                    break
                res = await asyncio.wait_for(
                    svc.check_cached(client, all_hashes[:40]), timeout=15)
                cached_hashes |= {h for h, files in (res or {}).items() if files}
            except Exception:
                continue

        out = {}
        for name, v in raw.items():
            out[name] = {
                "ok": v["results"] > 0,
                "results": v["results"],
                "ms": v["ms"],
                "error": v["error"],
                "streamable": any(h in cached_hashes for h in v["hashes"]),
                "peers": v.get("peers"),
                "store": v.get("store"),
            }
        return {"results": out}

class FormatPreview(BaseModel):
    name: str | None = None
    title: str | None = None

@router.post("/format-preview")
async def format_preview(body: FormatPreview):
    from ..formatting import render
    ctx = {"stream": {
        "type": "debrid", "title": "Movie.2024.1080p.BluRay.REMUX.HDR.DV.Atmos.x265-GRP",
        "filename": "Movie.2024.1080p.BluRay.REMUX.HDR.DV.Atmos.x265-GRP",
        "resolution": "1080p", "quality": "remux", "encode": "hevc", "year": 2024,
        "releaseGroup": "GRP", "visualTags": ["hdr", "dv"],
        "audioTags": ["atmos", "dd+"], "audioChannels": ["7.1"],
        "language": ["en"], "seeders": 128, "size": 22_300_000_000,
        "indexer": "knaben", "seasonEpisode": ["S01E05"],
        "languages": ["en"]},
        "service": {"shortName": "TB", "name": "torbox", "id": "torbox",
                    "cached": True},
        "addon": {"name": "InfiniTerra", "id": "infiniterra"},
        "metadata": {"queryType": "movie"},
        "user": {"languages": ["en"], "subtitles": []}}
    return {"name": render(body.name, ctx), "title": render(body.title, ctx)}

def _links(cid: str) -> dict:
    base = get_settings().base_url.rstrip("/")
    return {
        "secret": cid,
        "manifest_url": f"{base}/{cid}/manifest.json",
        "install_url": f"stremio://{base.split('://', 1)[-1]}/{cid}/manifest.json",
        "configure_url": f"{base}/{cid}/configure",
    }

def _client(request: Request) -> str:
    return request.client.host if request.client else "?"

@pub.post("/config")
async def create_config(config: UserConfig, request: Request):
    from .. import cfgstore
    from .stremio import _throttle
    _throttle(f"cfg-new:{_client(request)}", rpm=10)
    cid = cfgstore.new_id()
    token, digest = cfgstore.new_edit_token()
    data = config.model_dump()
    data[cfgstore._EDIT] = digest
    if not cfgstore.save(cid, data):
        raise HTTPException(507, "config store full")
    return {**_links(cid), "edit_token": token}

def _owned(cid: str, token: str | None, *, legacy_ok: bool) -> dict:
    from .. import cfgstore
    cfg = cfgstore.load(cid)
    if cfg is None:
        raise HTTPException(404, "unknown config id")
    if cfgstore.edit_ok(cfg, token):
        return cfg
    if legacy_ok and not cfgstore.edit_hash(cfg):
        return cfg
    raise HTTPException(403, "edit link required")

@pub.get("/config/{cid}")
async def get_config(cid: str, x_edit_token: str | None = Header(None)):
    from .. import cfgstore
    return cfgstore.masked(_owned(cid, x_edit_token, legacy_ok=True))

@pub.get("/config/{cid}/reveal")
async def reveal_config(cid: str, x_edit_token: str | None = Header(None)):
    from .. import cfgstore
    cfg = dict(_owned(cid, x_edit_token, legacy_ok=False))
    cfg.pop(cfgstore._EDIT, None)
    return cfg

@pub.post("/config/{cid}")
async def update_config(cid: str, config: UserConfig, request: Request,
                        x_edit_token: str | None = Header(None)):
    from .. import cfgstore
    from .stremio import _throttle
    _throttle(f"cfg-edit:{_client(request)}", rpm=30)
    old = _owned(cid, x_edit_token, legacy_ok=True)
    merged = cfgstore.unmask(config.model_dump(), old)
    out = _links(cid)
    if cfgstore.edit_hash(old):
        merged[cfgstore._EDIT] = cfgstore.edit_hash(old)
    else:
        token, merged[cfgstore._EDIT] = cfgstore.new_edit_token()
        out["edit_token"] = token
    load_config.cache_clear()
    if not cfgstore.save(cid, merged):
        raise HTTPException(507, "config store full")
    return out
