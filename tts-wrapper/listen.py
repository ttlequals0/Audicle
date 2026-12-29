"""Open the listening socket ourselves and serve uvicorn on it, dual-stack when possible.

Run as `python listen.py` from /app. With one worker uvicorn would bind "::" itself, but asyncio
sets IPV6_V6ONLY on that socket, which silently drops IPv4 (with more workers uvicorn binds it and
leaves the option at the system default). Setting it explicitly also removes the dependence on
the net.ipv6.bindv6only sysctl. `--fd` is no
alternative: uvicorn labels that socket AF_UNIX, so asyncio skips TCP_NODELAY. So we start
the server in-process with our socket, as `uvicorn.run` does. This file is duplicated in
backend/ and render/ (separate Docker build contexts).
"""

from __future__ import annotations

import errno
import ipaddress
import os
import socket
import sys

import uvicorn
from uvicorn.config import STARTUP_FAILURE
from uvicorn.supervisors import Multiprocess

BIND_HOST_VAR = "TTS_BIND_HOST"
BIND_PORT_VAR = "TTS_PORT"
DEFAULT_PORT = 8000


# Keep the bind-host handling in step with backend/app/listen.py and render/listen.py (separate Docker build contexts).
def bind_host() -> str | None:
    """The single address to bind from $TTS_BIND_HOST, or None to bind every interface."""

    raw = (os.environ.get(BIND_HOST_VAR) or "").strip()
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        raise SystemExit(f"{BIND_HOST_VAR} must be an IPv4 or IPv6 address, got {raw!r}") from None


# Keep the port handling in step with the other two listen modules (separate Docker build contexts).
def bind_port() -> int:
    """The TCP port to bind from $TTS_PORT, or 8000 when unset or empty."""

    raw = (os.environ.get(BIND_PORT_VAR) or "").strip()
    if not raw:
        return DEFAULT_PORT
    if raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 65535:
        return int(raw)
    raise SystemExit(f"{BIND_PORT_VAR} must be an integer from 1 to 65535, got {raw!r}")


def listen_socket(port: int, host: str | None = None) -> tuple[socket.socket, str]:
    """Return a bound socket and its address: ``host`` when given, else dual-stack "::"
    if possible, else "0.0.0.0"."""

    if host is not None:
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            sock.close()
            raise
        return sock, host
    sock = None
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(("::", port))
        return sock, "::"
    except OSError as exc:
        if sock is not None:
            sock.close()
        if exc.errno == errno.EADDRINUSE:
            raise
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    return sock, "0.0.0.0"


def serve(config: uvicorn.Config, sock: socket.socket) -> None:
    """Serve on `sock` the way uvicorn.run does after it binds."""

    sock.set_inheritable(True)
    server = uvicorn.Server(config)
    try:
        if config.workers > 1:
            Multiprocess(config, sockets=[sock]).run()
        else:
            server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    if config.workers == 1 and not server.started:
        sys.exit(STARTUP_FAILURE)


def main() -> None:
    config = uvicorn.Config("main:create_app", factory=True, workers=1, timeout_keep_alive=300)
    sock, host = listen_socket(bind_port(), bind_host())
    print(f"tts-wrapper: listening on {host}", file=sys.stderr, flush=True)
    serve(config, sock)


if __name__ == "__main__":
    main()
