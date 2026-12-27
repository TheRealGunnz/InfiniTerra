"""Admin auth for /api/* — belt + suspenders.

Gate 1 (always available): Authorization: Bearer <INFINITERRA_ADMIN_TOKEN>
Gate 2 (tunnel hardening): Cf-Access-Jwt-Assertion verified against the
Cloudflare Access team certs when INFINITERRA_ACCESS_TEAM_URL is set.

If neither mechanism is configured, /api/* stays open (dev mode) — the
server logs a warning once on startup so it can't go unnoticed.
"""
import base64
import json
import logging
import secrets
import time

import httpx
from fastapi import HTTPException, Request

from .settings import get_settings

log = logging.getLogger(__name__)

_cf_keys: dict | None = None
_cf_keys_at = 0.0


def _b64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


async def _cf_jwt_ok(token: str, team_url: str) -> bool:
    global _cf_keys, _cf_keys_at
    try:
        head, payload, sig = token.split(".")
        data = json.loads(_b64u(payload))
        if data.get("exp", 0) < time.time():
            return False
        aud = get_settings().access_aud_tag
        if not aud:
            return False
        a = data.get("aud") or []
        if aud not in (a if isinstance(a, list) else [a]):
            return False
        if data.get("iss") and data["iss"].rstrip("/") != team_url.rstrip("/"):
            return False
        if time.time() - _cf_keys_at > 3600 or _cf_keys is None:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get(f"{team_url.rstrip('/')}/cdn-cgi/access/certs")
            _cf_keys = r.json()["keys"]
            _cf_keys_at = time.time()
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives import hashes
        for k in _cf_keys:
            if k.get("kty") != "RSA":
                continue
            pub = RSAPublicNumbers(
                e=int.from_bytes(_b64u(k["e"]), "big"),
                n=int.from_bytes(_b64u(k["n"]), "big")).public_key()
            try:
                pub.verify(sig=__import__("base64").urlsafe_b64decode(
                    sig + "=" * (-len(sig) % 4)),
                    data=f"{head}.{payload}".encode(),
                    padding=padding.PKCS1v15(),
                    algorithm=hashes.SHA256())
                return True
            except Exception:
                continue
        return False
    except Exception:
        return False


async def require_admin(request: Request):
    s = get_settings()
    if not s.admin_token and not s.access_team_url:
        from urllib.parse import urlparse
        h = (urlparse(s.base_url or "").hostname or "").lower()
        local = h in ("localhost", "127.0.0.1", "::1") or h.endswith(".localhost")
        if h and not local:
            raise HTTPException(503, "admin auth not configured "
                                "(INFINITERRA_ADMIN_TOKEN) — refusing public mode")
        c = (request.client.host if request.client else "") or ""
        if not (c in ("127.0.0.1", "::1", "localhost")
                or c.startswith("::ffff:127.")):
            raise HTTPException(403, "dev mode: admin API is loopback-only")
        return
    auth = request.headers.get("authorization", "")
    if s.admin_token and auth.startswith("Bearer ") and \
            secrets.compare_digest(auth[7:].encode(), s.admin_token.encode()):
        return
    jwt = request.headers.get("cf-access-jwt-assertion")
    if jwt and s.access_team_url and await _cf_jwt_ok(jwt, s.access_team_url):
        return
    raise HTTPException(401, "admin auth required")


async def require_member(request: Request):
    """The member key, or anything that passes as admin."""
    key = get_settings().member_key
    auth = request.headers.get("authorization", "")
    if key and auth.startswith("Bearer ") and \
            secrets.compare_digest(auth[7:].encode(), key.encode()):
        return
    await require_admin(request)


def auth_warn() -> None:
    s = get_settings()
    if not s.admin_token and not s.access_team_url:
        log.warning("admin auth UNCONFIGURED — set INFINITERRA_ADMIN_TOKEN "
                    "before exposing /api/* publicly")
