"""Regression tests for v3 review findings."""
import gzip
import hashlib
import zlib

import httpx
import pytest

from app.crypto import cache_key, sig, sig_ok
from app.scrapers.base import Torrent
from app.urlvalidate import bounded_get


@pytest.mark.asyncio
async def test_bounded_get_gzip():
    """Gzip upstream → aiter_bytes yields decompressed; rebuilt response
    must not double-decompress."""
    payload = b'{"ok": true}'
    gz = gzip.compress(payload)

    async def handler(request):
        return httpx.Response(200, headers={
            "Content-Encoding": "gzip",
            "Content-Type": "application/json",
        }, content=gz)

    async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)) as client:
        r = await bounded_get(client, "http://example.com/x")
    assert r.json() == {"ok": True}


@pytest.mark.asyncio
async def test_bounded_get_deflate():
    payload = b'{"d": 1}'
    dz = zlib.compress(payload)

    async def handler(request):
        return httpx.Response(200, headers={
            "Content-Encoding": "deflate"}, content=dz)

    async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)) as client:
        r = await bounded_get(client, "http://example.com/x")
    assert r.json() == {"d": 1}


@pytest.mark.asyncio
async def test_bounded_get_cap():
    async def handler(request):
        return httpx.Response(200, content=b"x" * 5_000_000)

    async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(RuntimeError):
            await bounded_get(client, "http://example.com/x",
                              max_bytes=1_000_000)


def test_nzb_sig_roundtrip():
    """Emit-side and verify-side fields must match (v2 R2 regression)."""
    secret = cache_key("tok")[:16]
    url, pidx, s, e, f = "https://idx/dl?x=1", 0, 1, 2, None
    emit = sig(secret, "nzb", url, pidx, s, e, f)
    assert sig_ok(emit, secret, "nzb", url, pidx, s, e, f)
    assert not sig_ok(emit, cache_key("other")[:16], "nzb", url, pidx, s, e, f)


def test_usenet_pseudo_hash_survives():
    """sha1(url) is 40-hex → survives Torrent.__post_init__ hash check."""
    h = hashlib.sha1(b"https://members.easynews.com/dl/x").hexdigest()
    t = Torrent(info_hash=h, title="t", size=1, seeders=None, tracker="EN")
    assert t.info_hash == h


def test_md5_hash_rejected():
    """32-hex pseudo-hash (old bug) is dropped → "" so it can't reach magnets."""
    h = hashlib.md5(b"x").hexdigest()
    t = Torrent(info_hash=h, title="t", size=1, seeders=None, tracker="NZB")
    assert t.info_hash == ""


@pytest.mark.asyncio
async def test_auth_unconfigured_dev_mode():
    """V4-1: no admin token + loopback base_url → dev mode passes;
    public base_url → 503, and NO NameError on the way."""
    from fastapi import HTTPException
    from unittest.mock import MagicMock
    from app.auth import require_admin
    from app.settings import get_settings

    s = get_settings()
    old_tok, old_team, old_base = s.admin_token, s.access_team_url, s.base_url
    s.admin_token = s.access_team_url = None
    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {}
    wan_req = MagicMock()
    wan_req.client.host = "192.168.1.50"
    wan_req.headers = {}

    try:
        s.base_url = "http://localhost:8000"
        await require_admin(req)               # loopback client → OK
        try:
            await require_admin(wan_req)       # LAN client → denied
            assert False
        except HTTPException as e:
            assert e.status_code == 403

        s.base_url = "https://infiniterra.example.com"
        try:
            await require_admin(req)
            assert False, "should have raised"
        except HTTPException as e:
            assert e.status_code == 503
    finally:
        s.admin_token, s.access_team_url, s.base_url = old_tok, old_team, old_base


def test_easy_token_roundtrip():
    """V6-1: token minted the way pipeline emits it (eu-encrypted) must
    survive the route's decode+decrypt+sig path."""
    import base64, json
    from app.crypto import encrypt_config, decrypt_config
    secret = "tok"
    link = "https://user:pass@members.easynews.com/dl/x"
    ck = cache_key(secret)[:16]
    tok = base64.urlsafe_b64encode(json.dumps(
        {"eu": encrypt_config(link),
         "sig": sig(ck, "easy", link)}).encode()).decode().rstrip("=")
    # route decode path
    meta = json.loads(base64.urlsafe_b64decode(
        tok + "=" * (-len(tok) % 4)))
    url = meta.get("u") or decrypt_config(meta.get("eu") or "")
    assert url == link
    assert sig_ok(meta["sig"], ck, "easy", url)


def test_nzb_token_roundtrip():
    secret = "tok"
    link, pidx, s_, e_, f = "https://idx/dl?apikey=k", 1, 3, 4, 2
    ck = cache_key(secret)[:16]
    import base64, json
    from app.crypto import encrypt_config, decrypt_config
    tok = base64.urlsafe_b64encode(json.dumps(
        {"eu": encrypt_config(link), "p": pidx, "f": f,
         "s": s_, "e": e_,
         "sig": sig(ck, "nzb", link, pidx, s_, e_, f)})
        .encode()).decode().rstrip("=")
    meta = json.loads(base64.urlsafe_b64decode(
        tok + "=" * (-len(tok) % 4)))
    nzb_url = meta.get("u") or decrypt_config(meta.get("eu") or "")
    assert nzb_url == link
    assert sig_ok(meta["sig"], ck, "nzb", nzb_url,
                  meta["p"], meta["s"], meta["e"], meta["f"])
