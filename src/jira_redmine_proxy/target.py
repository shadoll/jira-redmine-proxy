"""Parse the Redmine target from the request path and check the host."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from typing import Awaitable, Callable
from urllib.parse import unquote, urlsplit

from .config import Settings
from .errors import ProxyError

Resolver = Callable[[str, int], Awaitable[list[str]]]
_MARKER = re.compile(r"/rest/(api/|agile/)")


def split_path(path: str) -> tuple[str, str] | None:
    """Split '/<target>/rest/api/2/x' into ('<target>', '/rest/api/2/x')."""
    match = _MARKER.search(path)
    if not match:
        return None
    return path[: match.start()], path[match.start():]


def parse_target(raw: str) -> str:
    """Return the Redmine base URL (no trailing slash) for the accepted path forms."""
    text = unquote(raw).strip().strip("/")
    if not text:
        raise ProxyError(400, "No Redmine URL in the request path. Use http://<proxy>/https://<redmine-host> as the base URL.")
    match = re.match(r"^(https?):/+(.+)$", text, re.IGNORECASE)
    if not match and re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:(?!\d+(/|$))", text):
        raise ProxyError(400, "The Redmine URL in the request path is not valid.")
    text = f"{match.group(1).lower()}://{match.group(2)}" if match else f"https://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ProxyError(400, "The Redmine URL in the request path is not valid.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProxyError(400, "The Redmine URL in the request path is not valid.")
    if parts.username is not None or parts.password is not None:
        raise ProxyError(400, "User information in the Redmine URL is not allowed.")
    if parts.query or parts.fragment:
        raise ProxyError(400, "A query or fragment in the Redmine URL is not allowed.")
    host = parts.hostname.lower().rstrip(".")
    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc += f":{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    for entry in allowed:
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


async def default_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


def _is_blocked(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global


async def check_host(base_url: str, settings: Settings, resolver: Resolver = default_resolver) -> None:
    """Raise ProxyError when the host is not allowed or resolves to a private address."""
    if not settings.allowed_hosts:
        raise ProxyError(
            403,
            "The proxy has no allowed Redmine hosts. Set the environment variable ALLOWED_REDMINE_HOSTS "
            "to a comma list of host names.",
        )
    parts = urlsplit(base_url)
    host = parts.hostname or ""
    if not host_allowed(host, settings.allowed_hosts):
        raise ProxyError(403, f"The Redmine host '{host}' is not in ALLOWED_REDMINE_HOSTS.")
    if settings.allow_private_hosts:
        return
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        try:
            addresses = await resolver(host, port)
        except OSError:
            raise ProxyError(502, f"The Redmine host '{host}' cannot be resolved.") from None
    if not addresses or any(_is_blocked(a) for a in addresses):
        raise ProxyError(
            403,
            f"The Redmine host '{host}' resolves to a private or reserved address. "
            "Set ALLOW_PRIVATE_HOSTS=true to allow it.",
        )
