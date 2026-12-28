from __future__ import annotations

import errno
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn
from app import listen
from app.listen import bind_host, bind_port, listen_socket


def _has_ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
    except OSError:
        return False
    return True


def _connects(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as c:
        c.settimeout(2)
        try:
            c.connect((host, port))
        except OSError:
            return False
    return True


def test_listen_socket_is_dual_stack() -> None:
    sock, host = listen_socket(0)
    with sock:
        sock.listen()
        port = sock.getsockname()[1]
        if host != "::":
            pytest.skip("host cannot bind AF_INET6")
        assert sock.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY) == 0
        assert _connects("127.0.0.1", port)
        if _has_ipv6_loopback():
            assert _connects("::1", port)


def test_listen_socket_falls_back_to_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.socket

    def no_v6(family=-1, *args, **kwargs):
        if family == socket.AF_INET6:
            raise OSError("ipv6 disabled")
        return real(family, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", no_v6)
    sock, host = listen_socket(0)
    with sock:
        sock.listen()
        assert host == "0.0.0.0"
        assert sock.family == socket.AF_INET
        assert _connects("127.0.0.1", sock.getsockname()[1])


def test_listen_socket_does_not_mask_a_busy_port(monkeypatch: pytest.MonkeyPatch) -> None:
    families: list[int] = []

    def busy(family=-1, *args, **kwargs):
        families.append(family)
        raise OSError(errno.EADDRINUSE, "address already in use")

    monkeypatch.setattr(socket, "socket", busy)
    with pytest.raises(OSError) as excinfo:
        listen_socket(8000)
    assert excinfo.value.errno == errno.EADDRINUSE
    assert families == [socket.AF_INET6]


def test_serve_sets_tcp_nodelay_on_accepted_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    # Guards against --fd, which makes uvicorn label the socket AF_UNIX and asyncio skip NODELAY.
    servers: list[uvicorn.Server] = []

    class CapturingServer(uvicorn.Server):
        def __init__(self, config: uvicorn.Config) -> None:
            super().__init__(config)
            servers.append(self)

    async def asgi(scope, receive, send) -> None:
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"ok"})

    monkeypatch.setattr(listen.uvicorn, "Server", CapturingServer)
    sock, _ = listen_socket(0)
    port = sock.getsockname()[1]
    config = uvicorn.Config(asgi, lifespan="off", log_level="warning")
    thread = threading.Thread(target=listen.serve, args=(config, sock))
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not (servers and servers[0].started) and time.monotonic() < deadline:
            time.sleep(0.02)
        with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
            c.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            assert b"200 OK" in c.recv(4096)
            (protocol,) = servers[0].server_state.connections
            conn = protocol.transport.get_extra_info("socket")
            assert conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
    finally:
        servers[0].should_exit = True
        thread.join(5)


_CHILD = """
import uvicorn
from app import listen

sock, _ = listen.listen_socket(0)
print(sock.getsockname()[1], flush=True)
config = uvicorn.Config("listen_asgi_app:app", workers=2, lifespan="off", log_level="warning")
listen.serve(config, sock)
"""


def test_serve_multiworker_answers_and_stops_cleanly() -> None:
    tests_dir = Path(__file__).parent
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tests_dir.parent), str(tests_dir)])}
    proc = subprocess.Popen(
        [sys.executable, "-c", _CHILD], stdout=subprocess.PIPE, env=env, cwd=tests_dir, text=True
    )
    try:
        port = int(proc.stdout.readline())
        deadline = time.monotonic() + 15
        body = None
        while body is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
                    assert r.status == 200
                    body = r.read()
            except OSError:
                assert time.monotonic() < deadline, "multi-worker server never answered"
                time.sleep(0.05)
        assert body == b"ok"
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_bind_host_unset_means_all_interfaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_BIND_HOST", raising=False)
    assert bind_host() is None
    monkeypatch.setenv("APP_BIND_HOST", "  ")
    assert bind_host() is None


def test_bind_host_ipv4_binds_only_that_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_BIND_HOST", "127.0.0.1")
    sock, host = listen_socket(0, bind_host())
    with sock:
        sock.listen()
        assert host == "127.0.0.1"
        assert sock.family == socket.AF_INET
        assert sock.getsockname()[0] == "127.0.0.1"
        assert _connects("127.0.0.1", sock.getsockname()[1])


@pytest.mark.skipif(not _has_ipv6_loopback(), reason="host cannot bind ::1")
def test_bind_host_ipv6_binds_only_that_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_BIND_HOST", "::1")
    sock, host = listen_socket(0, bind_host())
    with sock:
        sock.listen()
        assert host == "::1"
        assert sock.family == socket.AF_INET6
        assert _connects("::1", sock.getsockname()[1])


@pytest.mark.parametrize("value", ["localhost", "300.1.1.1", "0.0.0.0/0", "abc"])
def test_bind_host_rejects_non_ip(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("APP_BIND_HOST", value)
    with pytest.raises(SystemExit, match="APP_BIND_HOST must be an IPv4 or IPv6 address"):
        bind_host()


@pytest.mark.parametrize("value", [None, "", "  "])
def test_bind_port_defaults_to_8000(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("APP_PORT", raising=False)
    else:
        monkeypatch.setenv("APP_PORT", value)
    assert bind_port() == 8000


@pytest.mark.parametrize(("value", "expected"), [("9000", 9000), ("  9001\t", 9001), ("1", 1), ("65535", 65535)])
def test_bind_port_accepts_valid_values(monkeypatch: pytest.MonkeyPatch, value: str, expected: int) -> None:
    monkeypatch.setenv("APP_PORT", value)
    assert bind_port() == expected


@pytest.mark.parametrize("value", ["abc", "80.5", "0", "65536", "-1", "+80", "1_000", "0x50", "8000 8001"])
def test_bind_port_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("APP_PORT", value)
    with pytest.raises(SystemExit, match="APP_PORT must be an integer from 1 to 65535"):
        bind_port()


def test_bind_port_is_the_port_the_server_binds(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    monkeypatch.setenv("APP_PORT", f" {free} ")
    monkeypatch.setenv("APP_BIND_HOST", "127.0.0.1")
    sock, _ = listen_socket(bind_port(), bind_host())
    with sock:
        sock.listen()
        assert sock.getsockname() == ("127.0.0.1", free)
        assert _connects("127.0.0.1", free)


@pytest.mark.skipif(not _has_ipv6_loopback(), reason="host cannot bind ::1")
def test_bind_port_applies_to_an_ipv6_bind(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
        probe.bind(("::1", 0))
        free = probe.getsockname()[1]
    monkeypatch.setenv("APP_PORT", str(free))
    monkeypatch.setenv("APP_BIND_HOST", "::1")
    sock, _ = listen_socket(bind_port(), bind_host())
    with sock:
        sock.listen()
        assert sock.getsockname()[1] == free
        assert _connects("::1", free)
