import asyncio
import base64
import json
import logging
import os

import hmac

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..config_model import load_config
from ..crypto import cache_key, decrypt_config, sig, sig_ok
from ..settings import get_settings
from ..nntp import NNTPPool, fetch_nzb, pick_video, stream_file
from ..nntp.rar import (merge_volumes, parse_rar_heads, pick_rar_video,
                        rar_volumes)
from ..urlvalidate import url_allowed


def _vol_bases(merged, vol_idx) -> list[int]:
    nvol = max(vol_idx) + 1
    est = []
    for vi in range(nvol):
        enc = sum(s.enc_size for i, s in enumerate(merged.segments)
                  if vol_idx[i] == vi)
        est.append(int(enc * 0.97))
    bases, acc = [], 0
    for e in est:
        bases.append(acc)
        acc += e
    return bases

router = APIRouter()
log = logging.getLogger(__name__)

from ..cache import TTLCache as _TTL

_STREAM_SEMS: dict[str, asyncio.Semaphore] = _TTL(ttl=600, maxsize=512)


def _token_sem(secret: str):
    return _STREAM_SEMS.setdefault(secret, asyncio.Semaphore(4))
_NZB_CACHE: dict[str, list] = _TTL(ttl=600, maxsize=200)


async def _host_ok(host: str | None) -> bool:
    from ..urlvalidate import host_allowed
    return await host_allowed(host)


async def _pool(prov: dict) -> NNTPPool:
    if not await _host_ok(prov.get("host")):
        raise ValueError("nntp host blocked")
    from ..nntp.pool import get_pool
    return await get_pool(prov)


async def _nzb(client, url):
    if url not in _NZB_CACHE:
        _NZB_CACHE[url] = await fetch_nzb(client, url)
    return _NZB_CACHE[url]


@router.get("/{secret}/playback/easy/{token}")
async def easy_playback(secret: str, token: str, request: Request):
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    """Streaming proxy for Easynews — keeps user creds out of emitted URLs."""
    config = load_config(secret)
    if config is None:
        return StreamingResponse(iter([b"bad config"]), status_code=404)
    try:
        meta = json.loads(base64.urlsafe_b64decode(
            token + "=" * (-len(token) % 4)))
    except (ValueError, json.JSONDecodeError):
        return StreamingResponse(iter([b"bad token"]), status_code=400)
    url = meta.get("u") or decrypt_config(meta.get("eu") or "")
    if not url or not sig_ok(meta.get("sig") or "",
                             cache_key(secret)[:16], "easy", url):
        return StreamingResponse(iter([b"bad sig"]), status_code=403)
    from ..settings import get_settings
    if not await url_allowed(url,
                             allow_private=get_settings().allow_private_upstreams,
                             allow_creds=True):
        return StreamingResponse(iter([b"bad url"]), status_code=400)
    timeout = httpx.Timeout(30, read=120)
    client = httpx.AsyncClient(timeout=timeout)
    try:
        from ..urlvalidate import revalidated_stream
        r, ctx = await revalidated_stream(
            client, url,
            allow_private=get_settings().allow_private_upstreams,
            allow_creds=True,
            headers={"Range": rng} if (rng := request.headers.get("range"))
            else {})
    except Exception:
        await client.aclose()
        return StreamingResponse(iter([b"upstream error"]), status_code=502)

    async def _gen():
        try:
            async for chunk in r.aiter_bytes(256 * 1024):
                yield chunk
        finally:
            await ctx.__aexit__(None, None, None)
            await client.aclose()

    return StreamingResponse(
        _gen(), status_code=r.status_code,
        media_type=r.headers.get("content-type", "application/octet-stream"),
        headers={k: v for k, v in r.headers.items()
                 if k.lower() in ("content-length", "content-range",
                                  "accept-ranges", "content-disposition")})


@router.get("/{secret}/playback/febbox/{fid}")
async def febbox_playback(secret: str, fid: int, request: Request):
    from fastapi.responses import RedirectResponse
    from .. import febbox
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    config = load_config(secret)
    login = config and febbox.login_of(config)
    if not login:
        raise HTTPException(404)
    try:
        url = await febbox.play_url(login, fid)
    except febbox.FebBoxError as e:
        raise HTTPException(502, str(e))
    return RedirectResponse(url, status_code=302)


@router.get("/{secret}/playback/tblib/{uid}")
async def torbox_library_playback(secret: str, uid: int, request: Request,
                                  s: str = "", e: str = ""):
    from fastapi.responses import RedirectResponse
    from .. import library_source
    from ..nzb_services import TorboxUsenet
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    config = load_config(secret)
    key = config and library_source.torbox_key(config)
    if not key:
        raise HTTPException(404)

    class _Entry:
        apiKey = key
    season, episode = (int(x) if x.isdigit() else None for x in (s, e))
    async with httpx.AsyncClient(timeout=20) as client:
        url = await TorboxUsenet(_Entry).download_link(client, uid, season, episode)
    if not url:
        raise HTTPException(502, "TorBox gave no link for this download")
    return RedirectResponse(url, status_code=302)


@router.get("/{secret}/playback/direct/{token}")
async def direct_playback(secret: str, token: str, request: Request):
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    config = load_config(secret)
    if not config:
        raise HTTPException(404)
    try:
        meta = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except Exception:
        raise HTTPException(400)
    url = decrypt_config(meta.get("eu") or "")
    if not url or not hmac.compare_digest(
            str(meta.get("sig") or ""),
            sig(cache_key(secret)[:16], "direct", url)):
        raise HTTPException(403)
    from ..settings import get_settings
    if not await url_allowed(url,
                             allow_private=get_settings().allow_private_upstreams):
        raise HTTPException(400)
    from fastapi.responses import RedirectResponse
    from ..scrapers.kimcartoon import resolve_direct
    from ..scrapers.wcotv import resolve_wco
    if "wco.tv" in url or "wcostream.tv" in url:
        resolver = resolve_wco
    elif "anipm.pk" in url:
        from ..scrapers.anipm import resolve_anipm
        resolver = resolve_anipm
    elif "miruro.cx" in url:
        from ..scrapers.miruro import resolve_miruro
        resolver = resolve_miruro
    else:
        resolver = resolve_direct
    from ..scrapers.sitereaders import is_embed, resolve_embed
    if is_embed(url):
        resolver = resolve_embed
    try:
        async with httpx.AsyncClient(timeout=30,
                                     follow_redirects=False) as client:
            if resolver is resolve_wco:
                agent = request.headers.get("user-agent", "")
                target = await resolve_wco(
                    client, url,
                    agent if agent.isprintable() and len(agent) <= 400 else None)
            else:
                target = await resolver(client, url)
            if target and resolver is not resolve_embed \
                    and (".m3u8" in target or "media.settlar.io" in target):
                import re as _re
                from urllib.parse import urljoin as _uj
                ref = ("https://embed.settlar.io/" if "settlar" in target
                       or "anipm.pk" in url else "https://megaplay.buzz/")
                hdrs = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140",
                        "Referer": ref}
                if "settlar" in target or "anipm.pk" in url:
                    hdrs["Origin"] = "https://embed.settlar.io"
                if "miruro.cx" in url:
                    from ..scrapers.miruro import headers_of
                    hdrs = {"User-Agent": hdrs["User-Agent"], **headers_of(url)}
                try:
                    pr = await client.get(target, headers=hdrs, timeout=20)
                except httpx.HTTPError:
                    pr = None
                if pr is not None and pr.status_code == 200 \
                        and pr.text.lstrip().startswith("#EXTM3U"):
                    out_lines = []
                    for line in pr.text.splitlines():
                        stripped = line.strip()
                        if stripped and not stripped.startswith("#"):
                            line = _uj(target, stripped)
                        elif "URI=\"" in line:
                            def _abs(m):
                                return f'URI="{_uj(target, m.group(1))}"'
                            line = _re.sub(r'URI="([^"]+)"', _abs, line)
                        out_lines.append(line)
                    from fastapi.responses import Response
                    return Response("\n".join(out_lines) + "\n",
                                    media_type="application/vnd.apple.mpegurl")
    except httpx.HTTPError:
        target = None
    if not target:
        raise HTTPException(502, "direct stream resolve failed")
    return RedirectResponse(target)


_SVC_LINKS = _TTL(ttl=55 * 60, maxsize=2048)
_SVC_LOCKS = _TTL(ttl=3600, maxsize=2048)


@router.get("/{secret}/playback/nzbsvc/{token}")
async def nzb_service_playback(secret: str, token: str, request: Request):
    from fastapi.responses import RedirectResponse

    from ..nzb_services import build_nzb_service
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    config = load_config(secret)
    if not config:
        raise HTTPException(404, "bad config")
    try:
        meta = json.loads(base64.urlsafe_b64decode(
            token + "=" * (-len(token) % 4)))
        link = decrypt_config(meta["eu"])
        name, title = str(meta["n"]), str(meta["t"])
        season, episode = meta["s"], meta["e"]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400, "bad token")
    ck = cache_key(secret)[:16]
    if not link or not sig_ok(str(meta.get("sig") or ""), ck, "nzbsvc", name,
                              link, title, season, episode):
        raise HTTPException(403, "bad signature")
    entry = next((e for e in config.usenetServices if e.service == name), None)
    try:
        svc = build_nzb_service(entry) if entry else None
    except ValueError:
        svc = None
    if svc is None:
        raise HTTPException(400, "usenet service not in config")
    key = cache_key(ck, entry.model_dump_json(), link, season, episode)
    async with _SVC_LOCKS.setdefault(key, asyncio.Lock()):
        url = _SVC_LINKS.get(key)
        if not url:
            try:
                async with httpx.AsyncClient(
                        timeout=get_settings().http_timeout * 2,
                        follow_redirects=False) as client:
                    url = await svc.resolve(client, link, title, season, episode)
            except (httpx.HTTPError, ValueError) as e:
                log.warning("usenet service %s failed: %s", name,
                            type(e).__name__)
                url = None
            if not url:
                raise HTTPException(502, "usenet service could not play this")
            _SVC_LINKS[key] = url
    return RedirectResponse(url, status_code=302)


@router.get("/{secret}/playback/nzb/{token}")
async def nzb_playback(secret: str, token: str, request: Request):
    from .stremio import _throttle
    _throttle(request.client.host if request.client else "?", rpm=120)
    config = load_config(secret)
    if not config:
        return StreamingResponse(iter([b"bad config"]), status_code=404)
    try:
        meta = json.loads(base64.urlsafe_b64decode(
            token + "=" * (-len(token) % 4)))
    except (ValueError, json.JSONDecodeError):
        return StreamingResponse(iter([b"bad token"]), status_code=400)
    from ..crypto import decrypt_config as _dc
    nzb_url = meta.get("u") or _dc(meta.get("eu") or "")
    pidx = meta.get("p", 0)
    fidx = meta.get("f")
    season, episode = meta.get("s"), meta.get("e")
    from ..crypto import cache_key, sig_ok
    if not sig_ok(meta.get("sig") or "", cache_key(secret)[:16], "nzb",
                  nzb_url or "", pidx, season, episode, fidx):
        return StreamingResponse(iter([b"bad sig"]), status_code=403)
    if not nzb_url or pidx >= len(config.nntpProviders):
        return StreamingResponse(iter([b"missing"]), status_code=400)
    if not await url_allowed(nzb_url):
        return StreamingResponse(iter([b"bad url"]), status_code=400)
    async with httpx.AsyncClient(
            timeout=40,
            headers={"User-Agent": get_settings().http_user_agent},
            follow_redirects=True) as client:
        try:
            files = await _nzb(client, nzb_url)
        except (httpx.HTTPError, RuntimeError) as e:
            log.warning("nzb fetch failed: %s %s", type(e).__name__,
                        getattr(getattr(e, "request", None), "url", None)
                        and e.request.url.host)
            return StreamingResponse(iter([b"nzb fetch failed"]), status_code=502)
    target = pick_video(files, fidx, season=season, episode=episode)
    vol_idx = vol_bases = None
    if not target:
        vols = rar_volumes(files)
        if not vols:
            return StreamingResponse(iter([b"no playable video"]),
                                     status_code=404)
        target, vol_idx = merge_volumes(vols)
        vol_bases = _vol_bases(target, vol_idx)
    try:
        primary = await _pool(config.nntpProviders[pidx])
    except ValueError:
        return StreamingResponse(iter([b"provider blocked"]), status_code=502)
    pools = [primary]
    for i, p in enumerate(config.nntpProviders):
        if i == pidx:
            continue
        try:
            pools.append(await _pool(p))
        except ValueError:
            continue
    pool = pools[0]
    try:
        fs = await stream_file(pool, target, pools=pools, vol_idx=vol_idx,
                               vol_bases=vol_bases)
    except Exception as e:
        log.warning("nntp stream open failed: %s", e)
        return StreamingResponse(iter([b"stream open failed"]), status_code=502)
    rar_shift, rar_len = 0, None
    if vol_idx is not None:
        entry = None
        head = b""
        want = 256 * 1024
        async for chunk in fs.range_gen(0, 24 * 1024 * 1024):
            head += chunk
            if len(head) >= want:
                _, entries = parse_rar_heads(head)
                entry = pick_rar_video(entries, season=season,
                                       episode=episode)
                if entry or len(head) >= 24 * 1024 * 1024:
                    break
                want += 1024 * 1024
        if not entry:
            from starlette.responses import FileResponse
            from ..nntp.extract import stage_and_extract
            par_files = [f for f in files
                         if ".par2" in (f.name or "").lower()]
            vid = await stage_and_extract(pools, vols, nzb_url,
                                          par_files=par_files,
                                          season=season, episode=episode)
            if not vid:
                return StreamingResponse(
                    iter([b"rar extraction failed"]), status_code=502)
            from ..nntp.extract import STAGE_DIR
            real = os.path.realpath(vid)
            if not real.startswith(os.path.realpath(STAGE_DIR) + os.sep) \
                    or os.path.islink(vid):
                return StreamingResponse(iter([b"unsafe path"]), status_code=400)
            return FileResponse(real, media_type="video/x-matroska")
        rar_shift, rar_len = entry.data_off, entry.data_size
    total = rar_len or fs.total or _estimate_total(target)
    start, end = _parse_range(request.headers.get("Range"), total)
    if start < 0:
        return StreamingResponse(iter([b"bad range"]), status_code=416,
                                 headers={"Content-Range": f"bytes */{total}"})
    headers = {"Accept-Ranges": "bytes"}
    status = 200
    if start:
        status = 206
        last = (end if end is not None else total) - 1
        headers["Content-Range"] = f"bytes {start}-{last}/{total}"
        headers["Content-Length"] = str((end or total) - start)
    else:
        headers["Content-Length"] = str(total)
        start = 0
    sem = _token_sem(secret)
    if sem.locked() and sem._value == 0:
        return StreamingResponse(iter([b"too many streams"]), status_code=429)

    async def _bounded_gen():
        async with sem:
            async for c in fs.range_gen(rar_shift + start,
                                        rar_shift + (end or total)):
                yield c
    gen = _bounded_gen()
    return StreamingResponse(gen, status_code=status,
                             headers=headers, media_type="video/x-matroska")


def _parse_range(header, total):
    if not header or not total:
        return (0, total)
    if not header.startswith("bytes="):
        return (0, total)
    try:
        a, b = header[6:].split(",")[0].split("-")
        if a:
            start = int(a)
            end = int(b) + 1 if b else total
        else:
            n = int(b)
            if n <= 0:
                return (-1, -1)
            start = max(0, total - n)
            end = total
        if end <= start or start >= total:
            return (-1, -1)
        return (min(start, total), min(end, total))
    except ValueError:
        return (0, total)


def _estimate_total(nzb_file) -> int:
    return int(sum(s.enc_size for s in nzb_file.segments) * 0.75)
