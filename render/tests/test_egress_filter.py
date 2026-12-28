from __future__ import annotations

import asyncio
import ipaddress

import pytest

from egress_filter import MAX_CONNECTIONS, MAX_HEAD_BYTES, EgressFilter

PUBLIC = "93.184.216.34"
PRIVATE = "10.0.0.5"


class Resolver:
    def __init__(self, mapping: dict[str, list[str]]) -> None:
        self.mapping = mapping
        self.calls: list[tuple[str, int]] = []

    async def __call__(self, host: str, port: int) -> list[str]:
        self.calls.append((host, port))
        return self.mapping[host]


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return str(ip) in {PUBLIC, "127.0.0.1"}


@pytest.fixture
async def origin():
    """A loopback TCP server standing in for the origin; records what it receives."""

    received: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        data = await reader.read(65536)
        received.append(data)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi" if b"GET" in data else b"echo:" + data)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1], received
    server.close()
    await server.wait_closed()


class Filter(EgressFilter):
    """EgressFilter that remembers the port start() returned."""

    port = 0

    async def start(self) -> str:
        url = await super().start()
        self.port = int(url.rsplit(":", 1)[1])
        return url


async def _filter(resolver: Resolver, check=_is_public) -> Filter:
    egress = Filter(resolver=resolver, is_public=check)
    await egress.start()
    return egress


async def _talk(egress: Filter, payload: bytes) -> tuple[bytes, asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", egress.port)
    writer.write(payload)
    await writer.drain()
    return await reader.readuntil(b"\r\n\r\n"), reader, writer


async def test_connect_relays_both_ways(origin, monkeypatch) -> None:
    port, _ = origin
    egress = await _filter(Resolver({"ok.test": ["127.0.0.1"]}))
    # Redirect the fixed 443 to the loopback origin's port.
    real = asyncio.open_connection
    monkeypatch.setattr(
        "egress_filter.open_connection", lambda ip, _port: real(ip, port)
    )
    head, reader, writer = await _talk(egress, b"CONNECT ok.test:443 HTTP/1.1\r\nHost: ok.test:443\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    writer.write(b"ping")
    assert await asyncio.wait_for(reader.read(100), 5) == b"echo:ping"
    writer.close()
    await egress.stop()


@pytest.mark.parametrize(
    ("addresses", "target"),
    [
        ([PRIVATE], "private.test:443"),
        ([PUBLIC, PRIVATE], "mixed.test:443"),
        ([PUBLIC], "ok.test:8443"),
        ([PUBLIC], "ok.test:80"),
    ],
)
async def test_connect_refusals(addresses, target) -> None:
    host = target.split(":")[0]
    egress = await _filter(Resolver({host: addresses}))
    head, _, writer = await _talk(egress, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
    assert head.startswith(b"HTTP/1.1 403")
    writer.close()
    await egress.stop()


async def test_resolution_failure_is_refused() -> None:
    async def failing(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    egress = Filter(resolver=failing, is_public=_is_public)
    await egress.start()
    head, _, writer = await _talk(egress, b"CONNECT gone.test:443 HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 403")
    writer.close()
    await egress.stop()


async def test_http_80_redirects_to_https_without_lookup_or_connect(monkeypatch) -> None:
    resolver = Resolver({})
    connected: list[str] = []

    async def fake_open(ip: str, port: int):
        connected.append(ip)
        raise OSError("must not connect")

    monkeypatch.setattr("egress_filter.open_connection", fake_open)
    egress = await _filter(resolver)
    head, _, writer = await _talk(egress, b"GET http://example.test/a?b=1 HTTP/1.1\r\nHost: example.test\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 307")
    assert b"Location: https://example.test/a?b=1\r\n" in head
    assert resolver.calls == [] and connected == []
    writer.close()
    await egress.stop()


async def test_http_redirect_keeps_ipv6_brackets() -> None:
    egress = await _filter(Resolver({}))
    head, _, writer = await _talk(egress, b"GET http://[2001:db8::1]/x HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 307")
    assert b"Location: https://[2001:db8::1]/x\r\n" in head
    writer.close()
    await egress.stop()


async def test_http_other_port_refused() -> None:
    egress = await _filter(Resolver({"site.test": [PUBLIC]}))
    head, _, writer = await _talk(egress, b"GET http://example.test:8080/ HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 403")
    writer.close()
    await egress.stop()


async def test_control_character_in_target_gets_400() -> None:
    egress = await _filter(Resolver({}))
    head, _, writer = await _talk(egress, b"GET http://example.test/a\tb HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 400")
    assert b"Location" not in head
    writer.close()
    await egress.stop()


@pytest.mark.parametrize(
    "payload",
    [b"garbage\r\n\r\n", b"GET /relative HTTP/1.1\r\n\r\n", b"CONNECT :443 HTTP/1.1\r\n\r\n"],
)
async def test_malformed_head_gets_400(payload) -> None:
    egress = await _filter(Resolver({}))
    head, _, writer = await _talk(egress, payload)
    assert head.startswith(b"HTTP/1.1 400")
    writer.close()
    await egress.stop()


async def test_oversized_head_gets_400() -> None:
    egress = await _filter(Resolver({}))
    port = egress.port
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"GET http://a.test/ HTTP/1.1\r\nX: " + b"a" * (MAX_HEAD_BYTES + 1000))
    assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 400")
    writer.close()
    await egress.stop()


async def test_cap_serves_20th_and_refuses_21st() -> None:
    egress = await _filter(Resolver({}))
    held = [await asyncio.open_connection("127.0.0.1", egress.port) for _ in range(MAX_CONNECTIONS - 1)]
    await asyncio.sleep(0.1)
    # The 20th is served: it gets a 400 for its bad request, not a 503.
    reader, writer = await asyncio.open_connection("127.0.0.1", egress.port)
    writer.write(b"garbage\r\n\r\n")
    assert (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)).startswith(b"HTTP/1.1 400")
    writer.close()
    await asyncio.sleep(0.1)
    held.append(await asyncio.open_connection("127.0.0.1", egress.port))  # 20th, held open
    await asyncio.sleep(0.1)
    reader, writer = await asyncio.open_connection("127.0.0.1", egress.port)
    assert (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)).startswith(b"HTTP/1.1 503")
    writer.close()
    await egress.stop()
    for _, w in held:
        w.close()


async def test_stop_closes_open_tunnel_and_leaves_no_tasks(monkeypatch) -> None:
    eof = asyncio.Event()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while await reader.read(1024):
            pass
        eof.set()
        writer.close()

    origin = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = origin.sockets[0].getsockname()[1]
    real = asyncio.open_connection
    monkeypatch.setattr("egress_filter.open_connection", lambda ip, _port: real(ip, port))
    egress = await _filter(Resolver({"ok.test": ["127.0.0.1"]}))
    head, _, writer = await _talk(egress, b"CONNECT ok.test:443 HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    await egress.stop()
    await asyncio.wait_for(eof.wait(), 5)
    leftover = [
        task.get_coro().__qualname__
        for task in asyncio.all_tasks()
        if task is not asyncio.current_task()
        and task.get_coro().__qualname__.split(".")[-1] in {"_pump", "_handle", "_serve", "_tunnel"}
    ]
    assert leftover == []
    writer.close()
    origin.close()
    await origin.wait_closed()


async def test_vetted_ip_is_connected_and_resolved_once(monkeypatch) -> None:
    resolver = Resolver({"ok.test": [PUBLIC]})
    connected: list[tuple[str, int]] = []

    async def fake_open(ip: str, port: int):
        connected.append((ip, port))
        raise OSError("stop here")

    monkeypatch.setattr("egress_filter.open_connection", fake_open)
    egress = await _filter(resolver)
    head, _, writer = await _talk(egress, b"CONNECT ok.test:443 HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 502")
    assert connected == [(PUBLIC, 443)]
    assert len(resolver.calls) == 1
    writer.close()
    await egress.stop()


async def test_real_rule_refuses_private_targets() -> None:
    egress = Filter()
    await egress.start()
    for target in ("127.0.0.1:443", "10.0.0.1:443", "169.254.169.254:443", "[::1]:443"):
        head, _, writer = await _talk(egress, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
        assert head.startswith(b"HTTP/1.1 403"), target
        writer.close()
    await egress.stop()


async def test_stop_closes_listener() -> None:
    egress = await _filter(Resolver({}))
    port = egress.port
    await egress.stop()
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)
