import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import require_member
from ..config_model import UserConfig, load_config
from ..debrid import build_service
from ..settings import get_settings

router = APIRouter(prefix="/api", dependencies=[Depends(require_member)])
pub = APIRouter(prefix="/api")


_TEST_BUCKET: dict = {}
_KEY_BUCKET: dict = {}


def _not_too_often(bucket: dict, request: Request, most: int) -> None:
    """At most this many a minute per address."""
    now, ip = time.monotonic(), _client(request)
    recent = [t for t in bucket.get(ip, []) if now - t < 60]
    if len(recent) >= most:
        raise HTTPException(429, "Too many tests. Try again in a minute.")
    if len(bucket) > 5000:
        bucket.clear()
    bucket[ip] = [*recent, now]


class KeyCheck(BaseModel):
    service: str
    apiKey: str = ""
    storeName: str | None = None
    url: str | None = None
    username: str | None = None
    password: str | None = None
    publicUrl: str | None = None
    usenet: bool = False


async def _member_or_owner(request: Request, x_config_id: str | None = Header(None)):
    """The access key, or a request from the editor of a saved config."""
    if not (x_config_id and _stored(x_config_id)):
        await require_member(request)


@pub.post("/validate-key", dependencies=[Depends(_member_or_owner)])
async def validate_key(body: KeyCheck, request: Request,
                       x_config_id: str | None = Header(None)):
    _not_too_often(_KEY_BUCKET, request, 20)
    from .. import cfgstore
    if x_config_id and cfgstore._MASK in (body.apiKey, body.username, body.password):
        # a hidden saved key: check the one stored for this service
        old = _stored(x_config_id)
        usenet = body.usenet or body.service == "easynews"
        rows = old.get("usenetServices" if usenet else "debridServices") or []
        real = next((r for r in rows if r.get("service") == body.service and (
            usenet or (r.get("storeName") or None) == (body.storeName or None))), {})
        for f in ("apiKey", "username", "password"):
            if getattr(body, f) == cfgstore._MASK:
                setattr(body, f, real.get(f) or "")
    if body.service == "easynews":
        from ..usenet import EasynewsSource
        src = EasynewsSource(body.username or "", body.password or "")
        timeout = httpx.Timeout(get_settings().http_timeout)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            return {"valid": await src.validate_creds(client)}
    if body.usenet:
        from ..config_model import UsenetServiceEntry
        from ..nzb_services import build_nzb_service
        try:
            nzb = build_nzb_service(UsenetServiceEntry(
                **body.model_dump(exclude={"storeName", "usenet"},
                                  exclude_none=True)))
        except ValueError as e:
            return {"valid": False, "reason": str(e)}
        if nzb is None:
            return {"valid": False, "reason": "unknown usenet service"}
        async with httpx.AsyncClient(timeout=15) as client:
            ok, reason = await nzb.validate(client)
        return {"valid": ok, "reason": reason}
    try:
        svc = build_service(body.service, body.apiKey, body)
    except Exception:
        svc = None
    if svc is None:
        return {"valid": False, "reason": "unknown or bad service"}
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            ok = await svc.validate_key(client)
        except ValueError as e:
            return {"valid": False, "reason": str(e)}
    return {"valid": ok}


@pub.get("/server-info")
async def server_info():
    """Non-secret server defaults the configure page needs."""
    s = get_settings()
    return {
        "zileanUrlDefault": bool(s.zilean_url and "localhost" not in s.zilean_url),
        "torrentclawKeyDefault": bool(s.torrentclaw_api_key),
        "tmdbKeyDefault": bool(s.tmdb_api_key),
        "cometnet": bool(s.cometnet_enabled),
        "dmm": bool(s.dmm_enabled),
    }


class SourceList(BaseModel):
    sources: list[str] = Field(max_length=500)     # there are over 100


@pub.get("/sources")
async def sources():
    """Every source with its latest check, for the Discord status board."""
    from ..source_status import statuses
    return {"sources": statuses()}


@pub.post("/sources/check")
async def check_sources(body: SourceList,
                        x_status_token: str | None = Header(None)):
    """Starts checking the given sources in the background. Only the Discord
    status board may ask (with the shared token), and one that was checked
    recently is left alone even then."""
    import hmac
    from ..source_status import start
    token = get_settings().status_token
    if not token or not x_status_token or not hmac.compare_digest(
            x_status_token.encode(), token.encode()):
        raise HTTPException(403, "Only the status board starts checks")
    return {"started": len(start(body.sources))}


def _status_board_only(x_status_token: str | None) -> None:
    import hmac
    token = get_settings().status_token
    if not token or not x_status_token or not hmac.compare_digest(
            x_status_token.encode(), token.encode()):
        raise HTTPException(403, "Only the status board may ask")


class AuditAck(BaseModel):
    date: str = Field(max_length=20)


@pub.get("/audit")
async def audit_pending(x_status_token: str | None = Header(None)):
    """The monthly source audit waiting to be posted to Discord's
    #monthly-audit (tools/source_audit.py). Status board only."""
    from ..audit_store import pending
    _status_board_only(x_status_token)
    got = pending()
    return {"pending": False} if got is None else {"pending": True, **got}


@pub.post("/audit/ack")
async def audit_posted(body: AuditAck, x_status_token: str | None = Header(None)):
    """Discord has it: the report is deleted here (only last month's grades
    stay, for the next "what changed")."""
    from ..audit_store import posted
    _status_board_only(x_status_token)
    return {"deleted": posted(body.date)}


@pub.post("/indexer-test")
async def indexer_test(config: UserConfig, request: Request,
                       x_config_id: str | None = Header(None)):
    """Tests a configuration's sources, see source_check. Public, as users test
    their own keys; 10 a minute per address. Keys left hidden by the editor
    come from the saved config named in X-Config-Id."""
    from .. import cfgstore
    from ..source_check import check
    _not_too_often(_TEST_BUCKET, request, 10)
    if x_config_id:
        config = UserConfig.model_validate(
            cfgstore.unmask(config.model_dump(), _stored(x_config_id)))
    return await check(config)


@pub.post("/validate-usenet", dependencies=[Depends(_member_or_owner)])
async def validate_usenet(config: UserConfig, request: Request,
                          x_config_id: str | None = Header(None)):
    """Tests the NNTP providers and Newznab indexers a configuration lists."""
    from .. import cfgstore
    from ..source_check import usenet
    _not_too_often(_KEY_BUCKET, request, 20)
    if x_config_id:
        config = UserConfig.model_validate(
            cfgstore.unmask(config.model_dump(), _stored(x_config_id)))
    return {"results": await usenet(config)}


@pub.get("/filters/options")
async def filter_options():
    """Every value the filters know, and the settings a new config starts with."""
    from ..filtering import constants as C
    from ..filtering.config import CATEGORIES, FilterConfig, fresh
    from ..filtering.tv import public as tv_public
    from ..filtering.quality_presets import public as quality_public
    return {"categories": {k: v for k, v in CATEGORIES.items() if v},
            "settings": [k for k in FilterConfig.model_fields if k != "tmdbApiKey"],
            "sortKeys": C.SORT_KEYS, "smartAttributes": C.SMART_ATTRIBUTES,
            "mergeFields": C.MERGE_FIELDS, "passthroughStages": C.PASSTHROUGH_STAGES,
            "max": {"seeders": C.MAX_SEEDERS, "age": C.MAX_AGE, "size": C.MAX_SIZE,
                    "bitrate": C.MAX_BITRATE},
            "blank": FilterConfig().dump(), "fresh": fresh().dump(), "tvPresets": tv_public(),
            "qualityPresets": quality_public()}


@pub.get("/filters/quality-presets/{pid}")
async def filter_quality_preset(pid: str):
    """A TRaSH quality preset's filter settings, with its patterns."""
    from ..filtering.quality_presets import settings
    got = settings(pid)
    if got is None:
        raise HTTPException(404, "no such preset")
    return got


@pub.get("/filters/builds/{bid}")
async def filter_build(bid: str):
    """A ready-made build, with its source order from the latest checks."""
    from ..filtering.builds import gunnz
    from ..source_status import statuses
    if bid != "gunnz":
        raise HTTPException(404, "no such build")
    return gunnz(statuses())


class FilterCheck(BaseModel):
    patterns: list[str] = Field(default_factory=list, max_length=500)
    expressions: list[str] = Field(default_factory=list, max_length=500)
    urls: list[str] = Field(default_factory=list, max_length=20)
    settings: dict | None = None
    items: bool = False         # also return what the lists hold


_FILTER_BUCKET: dict = {}
_EXAMPLE_BUCKET: dict = {}


class SortExample(BaseModel):
    settings: dict
    kind: Literal["movie", "series", "anime"] = "movie"
    services: list[str] = Field(default_factory=list, max_length=20)
    usenet: list[str] = Field(default_factory=list, max_length=20)
    sources: list[str] = Field(default_factory=list, max_length=80)


@pub.post("/filters/sort-example")
async def sort_example(body: SortExample, request: Request):
    """Made-up results in the order these settings would show them."""
    import asyncio

    from pydantic import ValidationError

    from ..filtering import example
    _not_too_often(_EXAMPLE_BUCKET, request, 240)
    try:
        return await asyncio.to_thread(example.run, body.settings, body.kind, body.services,
                                       body.usenet, body.sources)
    except ValidationError as e:
        first = e.errors()[0]
        raise HTTPException(422, f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None


@pub.post("/filters/check")
async def check_filters(body: FilterCheck, request: Request):
    """What is wrong with each pattern, expression or synced list; null when
    nothing is."""
    import asyncio

    from pydantic import ValidationError

    from ..filtering import patterns, sel, sync
    from ..filtering.config import FilterConfig
    _not_too_often(_FILTER_BUCKET, request, 30)

    def pattern(text):
        try:
            patterns.compile_pattern(text)
        except patterns.PatternError as e:
            return str(e)
        return None

    def both():
        return [pattern(p) for p in body.patterns], [sel.check(e) for e in body.expressions]
    settings = None
    if body.settings is not None:
        try:
            settings = FilterConfig.model_validate(body.settings).dump()
        except ValidationError as e:
            first = e.errors()[0]
            raise HTTPException(422, f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None
    bad_patterns, bad_expressions = await asyncio.to_thread(both)
    async with httpx.AsyncClient(timeout=6, follow_redirects=False, headers={
            "User-Agent": get_settings().http_user_agent}) as client:
        lists = await asyncio.gather(*(sync.fetch(client, u) for u in body.urls))
    return {"patterns": bad_patterns, "expressions": bad_expressions, "settings": settings,
            "urls": [{"count": len(items), "error": error,
                      **({"items": items} if body.items else {})} for items, error in lists]}


class FormatPreview(BaseModel):
    name: str | None = Field(None, max_length=15000)
    title: str | None = Field(None, max_length=15000)
    settings: dict | None = None
    kind: Literal["movie", "series", "anime"] = "movie"
    services: list[str] = Field(default_factory=list, max_length=20)
    usenet: list[str] = Field(default_factory=list, max_length=20)


_FORMAT_BUCKET: dict = {}


_COWS_BUCKET: dict = {}


@pub.get("/cows-status")
async def cows_status(request: Request):
    """Cows and its three cams, as the landing page reports them."""
    _not_too_often(_COWS_BUCKET, request, 60)
    from ..cows import status
    return await status()


@pub.get("/format/presets")
async def format_presets(staging: bool = False):
    """The formatter presets and snippets, as AIOStreams ships them. Presets
    marked "staging" are offered only to the /test/configure page."""
    from ..formatting import DATA, FIELD_REGISTRY
    presets = [p for p in DATA["presets"] if staging or not p.get("staging")]
    return {"presets": presets, "snippets": DATA["snippets"],
            "fields": {k: v for k, v in FIELD_REGISTRY.items() if k != "debug"}}


@pub.post("/format-preview")
async def format_preview(body: FormatPreview, request: Request):
    """Render formatter templates against a few made-up results."""
    import asyncio

    _not_too_often(_FORMAT_BUCKET, request, 240)

    def run():
        from pydantic import ValidationError

        from ..filtering import example
        from ..formatting import build_value, render
        try:
            samples, req, cfg = example.format_samples(body.settings, body.kind,
                                                       body.services, body.usenet)
        except ValidationError:
            samples, req, cfg = example.format_samples(None, body.kind, body.services,
                                                       body.usenet)
        streams = [s for _, s in samples]
        top_r = max((s.regex_score for s in streams if s.regex_score is not None), default=None)
        top_e = max((s.expr_score for s in streams if s.expr_score is not None), default=None)
        out = []
        for label, s in samples:
            pv = build_value(s, req=req, cfg=cfg, max_regex=top_r, max_se=top_e,
                             overrides={"addon": {"name": "InfiniTerra"}})
            out.append({"label": label, "name": render(body.name, pv),
                        "title": render(body.title, pv)})
        return out
    samples = await asyncio.to_thread(run)
    return {"name": samples[0]["name"], "title": samples[0]["title"], "samples": samples}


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


@router.get("/key-check")
async def key_check():
    """200 when the access key is right (the router's own check)."""
    return {"ok": True}


@router.post("/config")
async def create_config(config: UserConfig, request: Request):
    """Configure page posts UserConfig -> stored under a short id. The id is
    the install secret; a separate edit token (kept hashed) guards editing.
    A new config needs the access key; editing one needs only its edit token."""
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


def _owned(cid: str, token: str | None, *, install_ok: bool) -> dict:
    """The stored config. Its install id is enough to load it with keys hidden
    and to change it (Stremio's Configure button opens /{id}/configure); only
    the private edit link shows the saved keys."""
    from .. import cfgstore
    cfg = cfgstore.load(cid)
    if cfg is None:
        raise HTTPException(404, "unknown config id")
    if install_ok or cfgstore.edit_ok(cfg, token):
        return cfg
    raise HTTPException(403, "edit link required")


def _stored(cid: str | None) -> dict:
    from .. import cfgstore
    return (cfgstore.load(cid) or {}) if cid else {}


def _with_filters(cfg: dict) -> dict:
    """A config from before the present filters, with its old ones translated."""
    if not cfg.get("filtering"):
        try:
            cfg["filtering"] = UserConfig.model_validate(cfg).filter_config().dump()
        except ValueError:
            pass
    return cfg


@pub.get("/config/{cid}")
async def get_config(cid: str, x_edit_token: str | None = Header(None)):
    """Stored config for the /{id}/configure editor, secrets masked."""
    from .. import cfgstore
    cfg = _owned(cid, x_edit_token, install_ok=True)
    out = _with_filters(cfgstore.masked(cfg))
    out["_canReveal"] = cfgstore.edit_ok(cfg, x_edit_token)
    return out


@pub.get("/config/{cid}/reveal")
async def reveal_config(cid: str, x_edit_token: str | None = Header(None)):
    """Unmasked secrets, only for the holder of the edit link."""
    from .. import cfgstore
    cfg = dict(_owned(cid, x_edit_token, install_ok=False))
    cfg.pop(cfgstore._EDIT, None)
    return _with_filters(cfg)


@pub.post("/config/{cid}")
async def update_config(cid: str, config: UserConfig, request: Request,
                        x_edit_token: str | None = Header(None)):
    """Inline edit: masked secret fields restore from stored values. A config
    from before edit tokens gets one on its first save."""
    from .. import cfgstore
    from .stremio import _throttle
    _throttle(f"cfg-edit:{_client(request)}", rpm=30)
    old = _owned(cid, x_edit_token, install_ok=True)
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
