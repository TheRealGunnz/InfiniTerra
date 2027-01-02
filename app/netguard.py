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
