"""User-supplied outbound URL validation (SSRF guard).

Always rejects non-http(s) schemes and malformed URLs.
Strict mode (allow_private=False — for publicly hosted instances) additionally
resolves the host and rejects private/loopback/link-local/reserved ranges,
blocking SSRF to cloud metadata endpoints and internal networks.
Self-hosted installs keep allow_private=True since their indexers ARE on LAN."""

import asyncio
import ipaddress
import socket
import time
from urllib.parse import urlparse

from .settings import get_settings


_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _check_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr in _CGNAT:
        return False
    return not (
        addr.is_private or addr.is_loopback or addr.is_link_local
        or addr.is_multicast or addr.is_reserved or addr.is_unspecified
    )


_DNS_CACHE: dict[str, tuple[bool, float]] = {}
_DNS_TTL = 60.0


async def url_allowed(url: str, allow_private: bool | None = None,
                      allow_creds: bool = False) -> bool:
    try:
        u = urlparse(url.strip())
    except (ValueError, AttributeError):
        return False
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    if (u.username or u.password) and not allow_creds:
        return False
    if allow_private is None:
        allow_private = get_settings().allow_private_upstreams
    if allow_private:
        return True

    ck = f"{u.hostname}:{allow_private}"
    hit = _DNS_CACHE.get(ck)
    if hit and hit[1] > time.time():
        return hit[0]
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, u.hostname, None)
        ok = bool(infos) and all(_check_ip(info[4][0]) for info in infos)
    except (socket.gaierror, socket.error):
        ok = False
    if len(_DNS_CACHE) > 5000:
        _DNS_CACHE.clear()
    _DNS_CACHE[ck] = (ok, time.time() + _DNS_TTL)
    return ok




async def bounded_get(client, url: str, max_bytes: int = 25_000_000,
                      max_hops: int = 3, allow_private: bool | None = None,
                      **kw):
    """Stream a GET with a hard body-size cap AND redirect-hop revalidation
    (V10-1) — 302s to private/internal targets are refused, so the shared
    client no longer needs follow_redirects=True. aiter_bytes yields
    DECOMPRESSED bytes, so encoding headers must be stripped or httpx
    double-decompresses."""
    import httpx
    for _ in range(max_hops):
        kw.pop("follow_redirects", None)
        async with client.stream("GET", url, follow_redirects=False,
                                 **kw) as r:
            loc = r.headers.get("location")
            if r.is_redirect and loc:
                from urllib.parse import urljoin
                url = urljoin(str(r.url), loc)
                if not await url_allowed(url, allow_private=allow_private):
                    raise ValueError("redirect target blocked")
                continue
            parts = []
            total = 0
            async for chunk in r.aiter_bytes(64 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError(f"response over {max_bytes} bytes")
                parts.append(chunk)
            hdrs = {k: v for k, v in r.headers.items()
                    if k.lower() not in ("content-encoding", "content-length",
                                         "transfer-encoding")}
            return httpx.Response(r.status_code, headers=hdrs,
                                  content=b"".join(parts), request=r.request)
    raise ValueError("too many redirects")


async def revalidated_get(client, url: str, max_hops: int = 3,
                          allow_private: bool | None = None,
                          allow_creds: bool = False,
                          method: str = "GET", **kw):
    """Follow redirects manually, re-validating each Location — kills
    redirect-hop SSRF (302 to private IP) since clients carry
    follow_redirects=False."""
    for _ in range(max_hops):
        r = await client.request(method, url, follow_redirects=False, **kw)
        loc = r.headers.get("location")
        if r.is_redirect and loc:
            from urllib.parse import urljoin
            url = urljoin(str(r.url), loc)
            if not await url_allowed(url, allow_private=allow_private,
                                     allow_creds=allow_creds):
                raise ValueError("redirect target blocked")
            continue
        return r
    raise ValueError("too many redirects")


async def revalidated_stream(client, url: str, max_hops: int = 3,
                             allow_private: bool | None = None,
                             allow_creds: bool = False, **kw):
    """client.stream() variant of revalidated_get — re-checks each redirect
    hop without buffering the body. Caller must close client."""
    for _ in range(max_hops):
        ctx = client.stream("GET", url, follow_redirects=False, **kw)
        r = await ctx.__aenter__()
        loc = r.headers.get("location")
        if r.is_redirect and loc:
            await ctx.__aexit__(None, None, None)
            from urllib.parse import urljoin
            url = urljoin(str(r.url), loc)
            if not await url_allowed(url, allow_private=allow_private,
                                     allow_creds=allow_creds):
                raise ValueError("redirect target blocked")
            continue
        return r, ctx
    raise ValueError("too many redirects")


async def host_allowed(host: str | None, allow_private: bool | None = None) -> bool:
    """Hostname-or-IP check for non-HTTP services (NNTP, ws) — resolves DNS,
    rejects private/loopback/CGNAT unless allow_private."""
    if not host:
        return False
    if allow_private is None:
        allow_private = get_settings().allow_private_upstreams
    if allow_private:
        return True
    try:
        ips = [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        try:
            infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
            ips = [i[4][0] for i in infos]
        except (socket.gaierror, socket.error):
            return False
    return bool(ips) and all(_check_ip(s) for s in ips)


def safe_xml(text):
    """Shared XML parse gate — rejects DOCTYPE/ENTITY anywhere (prolog
    comments can push the decl past a prefix window). Input is already
    body-capped upstream."""
    import xml.etree.ElementTree as ET
    if b"<!DOCTYPE" in text.encode() or b"<!ENTITY" in text.encode():
        raise ValueError("XML entities forbidden")
    return ET.fromstring(text)
