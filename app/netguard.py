"""Connection-time SSRF guard.

url_allowed() checks a hostname before a request, but the HTTP client resolves
it again when it connects, so a DNS-rebinding name can pass the check and then
point at a private address. This guard closes that gap: every outbound TCP
connection to a host the operator did not configure is resolved once, every
address is checked, and the socket connects to the checked address itself.
TLS still uses the original hostname for SNI and certificate checks.

Hosts named in the server's own settings (and every host when
allow_private_upstreams is on) connect as before."""

import asyncio
import ipaddress
import socket
from functools import lru_cache
from urllib.parse import urlparse

import httpcore
from httpcore._backends.auto import AutoBackend

from .settings import get_settings
from .urlvalidate import _check_ip


class BlockedAddress(httpcore.ConnectError, OSError):
    pass


@lru_cache(maxsize=1)
def trusted_hosts() -> frozenset[str]:
    hosts = {"localhost", "127.0.0.1", "::1"}
    for value in get_settings().model_dump().values():
        if isinstance(value, str) and "://" in value:
            try:
                host = urlparse(value.strip()).hostname
            except ValueError:
                host = None
            if host:
                hosts.add(host.lower())
    return frozenset(hosts)


def guarded(host: str) -> bool:
    if get_settings().allow_private_upstreams:
        return False
    return host.strip("[]").lower() not in trusted_hosts()


async def resolve_public(host: str, port: int) -> str:
    """The address to connect to: refuses names that resolve anywhere private."""
    bare = host.strip("[]")
    try:
        ips = [str(ipaddress.ip_address(bare))]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                bare, port, type=socket.SOCK_STREAM)
        except (socket.gaierror, OSError) as error:
            raise BlockedAddress(f"cannot resolve {bare}") from error
        ips = list(dict.fromkeys(info[4][0] for info in infos))
    if not ips or not all(_check_ip(ip) for ip in ips):
        raise BlockedAddress(f"{bare} resolves to a non-public address")
    return ips[0]


_original_connect_tcp = AutoBackend.connect_tcp


async def _connect_tcp(self, host, port, timeout=None, local_address=None,
                       socket_options=None):
    if guarded(host):
        host = await resolve_public(host, port)
    return await _original_connect_tcp(
        self, host, port, timeout=timeout, local_address=local_address,
        socket_options=socket_options)


def install() -> None:
    AutoBackend.connect_tcp = _connect_tcp
