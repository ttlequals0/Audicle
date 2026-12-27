"""Shared SSRF guard for outbound fetches.

Resolves a hostname and refuses private/loopback/link-local/multicast/reserved
targets so a caller-supplied URL cannot make the service reach internal
addresses (RFC 1918 ranges, cloud metadata endpoints, other compose services).

The artwork download path additionally pins the connection to the resolved IP to
close the DNS-rebinding TOCTOU (see ``pin_url_to_ip``). The extraction pipeline's
fetches (Firecrawl, FlareSolverr) are performed by a separate container, so the
app can't pin those connections; there the realistic guard is host validation
before the URL is handed off, via ``assert_url_public``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx


class BlockedHostError(RuntimeError):
    def __init__(self, host: str, reason: str, *, blocked: bool = True) -> None:
        super().__init__(f"host {host!r} blocked: {reason}")
        self.host = host
        self.reason = reason
        # True when the host resolved to a non-public address -- a real SSRF hit,
        # permanent. False when resolution itself failed (DNS error, no records,
        # empty host): the caller can't conclude the target is internal, so it
        # should fall through to the normal fetch path rather than hard-reject.
        self.blocked = blocked


def pin_url_to_ip(url: str, ip: str) -> str:
    """Return ``url`` rewritten so the host component is ``ip`` (literal),
    preserving scheme, port, path, query, and fragment. IPv6 literals are
    bracketed."""

    parts = urlsplit(url)
    netloc_host = f"[{ip}]" if ":" in ip else ip
    netloc = f"{netloc_host}:{parts.port}" if parts.port else netloc_host
    if parts.username or parts.password:
        # Preserve credentials in case (operator-set basic auth).
        userinfo = parts.username or ""
        if parts.password:
            userinfo += f":{parts.password}"
        netloc = f"{userinfo}@{netloc}"
    return parts._replace(netloc=netloc).geturl()


# LAN ranges an operator can opt into; ``ip.is_private`` is avoided because it
# also matches loopback and link-local (including the cloud metadata address).
_PRIVATE_ALLOWED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "fc00::/7",
    )
)


# Cloud metadata addresses that sit inside the ranges above and stay refused.
_ALWAYS_BLOCKED_NETWORKS = (
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


# IPv6 prefixes that embed an IPv4 address; Python reports some as global, so a
# NAT64/6to4/Teredo gateway could relay a fetch to a private IPv4 host. Refused outright.
# Keep in step with the copy in render/renderer.py.
_TRANSITION_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32", "::/96")
)


def _unmapped(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """An IPv4-mapped IPv6 address as its IPv4 address; anything else unchanged."""

    return getattr(ip, "ipv4_mapped", None) or ip


def is_public_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for a global, non-multicast address outside the IPv6 transition prefixes."""

    classified = _unmapped(ip)
    if any(classified in net for net in _TRANSITION_NETWORKS):
        return False
    return classified.is_global and not classified.is_multicast


async def resolve_public_host(host: str, *, allow_private: bool = False) -> str:
    """SSRF guard: resolve ``host`` and refuse private/loopback/link-local/
    multicast/reserved addresses. Returns the resolved IP literal so the
    caller can pin the connection to that IP -- closing the DNS-rebinding
    TOCTOU where the validation lookup gets a public IP and httpx's
    subsequent lookup gets a private one.

    The returned IP literal is substituted into the URL via ``pin_url_to_ip``;
    httpx still sends the original ``Host:`` header (preserved via
    ``Request.headers``) so the upstream sees the operator-controlled name
    and TLS SNI works correctly.

    ``allow_private`` additionally accepts RFC 1918, CGNAT and ULA addresses.
    """

    if not host:
        raise BlockedHostError("", "empty hostname", blocked=False)
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BlockedHostError(host, f"dns_resolution_failed: {exc}", blocked=False) from exc
    if not infos:
        raise BlockedHostError(host, "dns_no_records", blocked=False)
    public_ip: str | None = None
    for info in infos:
        sockaddr = info[4]
        addr = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise BlockedHostError(host, f"invalid_ip_{addr}") from None
        classified = _unmapped(ip)
        if not is_public_address(classified) and not (
            allow_private
            and not any(classified in net for net in _ALWAYS_BLOCKED_NETWORKS)
            and any(classified in net for net in _PRIVATE_ALLOWED_NETWORKS)
        ):
            raise BlockedHostError(host, f"non_public_address_{ip}")
        if public_ip is None:
            public_ip = str(ip)
    assert public_ip is not None  # we'd have raised above
    return public_ip


def build_redirect_pin_hook(initial_ip: str) -> Callable[[httpx.Request], Awaitable[None]]:
    """An httpx request event-hook that re-pins every redirect hop to a freshly
    validated public IP, closing the DNS-rebinding TOCTOU on redirects.

    The initial request is already pinned by the caller (its host is ``initial_ip``),
    so the hook no-ops on it and only rewrites synthesized redirect URLs: it re-resolves
    the ``Location`` hostname through the SSRF guard, points the connection at that IP,
    and restores the original ``Host`` header + TLS SNI. A non-public redirect target
    raises ``BlockedHostError``."""

    async def _hook(request: httpx.Request) -> None:
        if request.url.host == initial_ip:
            return  # the initial GET, already pinned by the caller
        original_host = request.url.host or ""
        redirect_ip = await resolve_public_host(original_host)
        request.url = request.url.copy_with(host=redirect_ip)
        request.headers["Host"] = original_host
        request.extensions["sni_hostname"] = original_host

    return _hook


async def assert_url_public(url: str) -> None:
    """Raise ``BlockedHostError`` if ``url``'s host resolves to a non-public
    address. Used before handing a caller-supplied URL to an out-of-process
    fetcher (Firecrawl, FlareSolverr) where the app can't pin the connection."""

    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"}:
        raise BlockedHostError(parts.hostname or "", "unsupported_scheme")
    await resolve_public_host(parts.hostname or "")
