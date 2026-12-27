"""SSRF guard tests for app.services.ssrf.

Marked ``real_ssrf`` so the autouse public-IP stub in conftest is skipped and the
genuine resolver runs. Hosts are numeric IP literals so getaddrinfo resolves them
locally without a network/DNS round trip.
"""

from __future__ import annotations

import socket

import httpx
import pytest
from app.services import ssrf

pytestmark = pytest.mark.real_ssrf


async def test_resolve_public_host_accepts_public_ip() -> None:
    assert await ssrf.resolve_public_host("8.8.8.8") == "8.8.8.8"


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",  # loopback
        "10.0.0.1",  # private
        "192.168.1.1",  # private
        "172.16.0.1",  # private
        "169.254.0.1",  # link-local
        "::1",  # IPv6 loopback
        "0.0.0.0",  # unspecified
        "100.64.0.1",  # shared address space
        "224.0.0.1",  # multicast
        "::ffff:224.0.0.1",  # IPv4-mapped multicast
    ],
)
async def test_resolve_public_host_blocks_non_public(host: str) -> None:
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.resolve_public_host(host)


async def test_resolve_public_host_blocks_empty() -> None:
    with pytest.raises(ssrf.BlockedHostError) as excinfo:
        await ssrf.resolve_public_host("")
    assert excinfo.value.reason == "empty hostname"
    assert excinfo.value.blocked is False


async def test_private_address_sets_blocked_true() -> None:
    with pytest.raises(ssrf.BlockedHostError) as excinfo:
        await ssrf.resolve_public_host("192.168.0.1")
    assert excinfo.value.blocked is True


async def test_dns_failure_sets_blocked_false() -> None:
    # A name that can't resolve (RFC 2606 .invalid) is a resolution failure, not a
    # confirmed-internal target, so blocked is False and callers fall through.
    with pytest.raises(ssrf.BlockedHostError) as excinfo:
        await ssrf.resolve_public_host("nonexistent.invalid")
    assert excinfo.value.blocked is False


async def test_assert_url_public_blocks_private_url() -> None:
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.assert_url_public("http://192.168.0.1/secret")


async def test_assert_url_public_blocks_loopback_url() -> None:
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.assert_url_public("http://127.0.0.1:8000/admin")


async def test_assert_url_public_allows_public_url() -> None:
    await ssrf.assert_url_public("http://8.8.8.8/article")  # no raise


async def test_assert_url_public_rejects_non_http_scheme() -> None:
    with pytest.raises(ssrf.BlockedHostError) as excinfo:
        await ssrf.assert_url_public("file:///etc/passwd")
    assert excinfo.value.reason == "unsupported_scheme"


def test_pin_url_to_ip_rewrites_host_preserving_path_and_port() -> None:
    assert (
        ssrf.pin_url_to_ip("https://example.com:8443/a?b=1#c", "203.0.113.7")
        == "https://203.0.113.7:8443/a?b=1#c"
    )


def test_pin_url_to_ip_brackets_ipv6() -> None:
    assert ssrf.pin_url_to_ip("https://example.com/x", "2001:db8::1") == "https://[2001:db8::1]/x"


@pytest.mark.parametrize(
    "host",
    [
        "10.1.2.3",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.1.5",
        "100.64.0.1",
        "100.127.255.254",
        "fc00::1",
        "fd12:3456::1",
        "::ffff:192.168.1.5",
        "100.100.100.201",
        "fd00:ec2::1",
    ],
)
async def test_allow_private_accepts_lan_ranges(host: str) -> None:
    assert await ssrf.resolve_public_host(host, allow_private=True)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "169.254.0.1",
        "fe80::1",
        "224.0.0.1",
        "ff02::1",
        "0.0.0.0",
        "240.0.0.1",
        "192.0.2.1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "100.100.100.200",
        "fd00:ec2::254",
        "::ffff:100.100.100.200",
    ],
)
async def test_allow_private_still_blocks_dangerous_ranges(host: str) -> None:
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.resolve_public_host(host, allow_private=True)


async def test_allow_private_still_accepts_public() -> None:
    assert await ssrf.resolve_public_host("8.8.8.8", allow_private=True) == "8.8.8.8"


@pytest.mark.parametrize("host", ["10.1.2.3", "fd12:3456::1", "::ffff:192.168.1.5"])
async def test_default_still_blocks_lan_ranges(host: str) -> None:
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.resolve_public_host(host)


_TRANSITION_ADDRS = [
    "64:ff9b::a00:1",  # NAT64, embeds 10.0.0.1
    "64:ff9b::a9fe:a9fe",  # NAT64, embeds 169.254.169.254
    "64:ff9b::808:808",  # NAT64, embeds a public address, still refused
    "64:ff9b:1::a00:1",  # NAT64 local-use
    "2002:a00:1::1",  # 6to4
    "2001:0:a00:1::1",  # Teredo
    "::10.0.0.1",  # IPv4-compatible
]


def _mock_dns(monkeypatch: pytest.MonkeyPatch, addr: str) -> None:
    def _getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (addr, 0, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)


@pytest.mark.parametrize("addr", _TRANSITION_ADDRS)
async def test_blocks_ipv6_transition_prefixes(addr: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_dns(monkeypatch, addr)
    with pytest.raises(ssrf.BlockedHostError) as excinfo:
        await ssrf.resolve_public_host("transition.example")
    assert excinfo.value.blocked is True


@pytest.mark.parametrize("addr", _TRANSITION_ADDRS)
async def test_allow_private_still_blocks_transition_prefixes(
    addr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_dns(monkeypatch, addr)
    with pytest.raises(ssrf.BlockedHostError):
        await ssrf.resolve_public_host("transition.example", allow_private=True)


@pytest.mark.parametrize(
    "addr", ["2606:4700:4700::1111", "2001:4860:4860::8888", "::ffff:8.8.8.8", "8.8.8.8"]
)
async def test_accepts_global_addresses(addr: str, monkeypatch: pytest.MonkeyPatch) -> None:
    family = socket.AF_INET6 if ":" in addr else socket.AF_INET

    def _getaddrinfo(host, port, *args, **kwargs):
        return [(family, socket.SOCK_STREAM, 6, "", (addr, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)
    assert await ssrf.resolve_public_host("public.example") == addr


@pytest.mark.parametrize("addr", _TRANSITION_ADDRS)
async def test_redirect_hook_blocks_transition_prefixes(
    addr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_dns(monkeypatch, addr)
    hook = ssrf.build_redirect_pin_hook("203.0.113.1")
    request = httpx.Request("GET", "http://redirect.example/next")
    with pytest.raises(ssrf.BlockedHostError):
        await hook(request)
