"""In-process forward proxy that lets the browser reach only public addresses.

The Mac app has no iptables, so the sidecar vets every destination itself: it resolves
the host once, refuses unless every address is public, and connects to the vetted IP.
CONNECT is allowed on 443 only; plain HTTP (absolute URI) on 80 only, one request per
connection so no vetted connection is reused for another host.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from asyncio import open_connection
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from renderer import is_public_address

logger = logging.getLogger("render.egress")

MAX_CONNECTIONS = 20
MAX_HEAD_BYTES = 64 * 1024
HEAD_TIMEOUT_S = 10
CONNECT_TIMEOUT_S = 30
IDLE_TIMEOUT_S = 30
_DROPPED_HEADERS = {"proxy-connection", "connection"}

Resolver = Callable[[str, int], Awaitable[list[str]]]
AddressCheck = Callable[[ipaddress.IPv4Address | ipaddress.IPv6Address], bool]


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=1)
    return list(dict.fromkeys(info[4][0] for info in infos))


class _Refusal(Exception):
    def __init__(self, status: str) -> None:
        self.status = status


def _reply(status: str) -> bytes:
    return f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()


class EgressFilter:
    def __init__(
        self, resolver: Resolver = _resolve, is_public: AddressCheck = is_public_address
    ) -> None:
        self._resolver = resolver
        self._is_public = is_public
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self.url = ""

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
        return self.url

    async def stop(self) -> None:
        if self._server is None:
            return
        self._server.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._server.wait_closed()
        self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        upstream: asyncio.StreamWriter | None = None
        try:
            if len(self._tasks) > MAX_CONNECTIONS:
                writer.write(_reply("503 Service Unavailable"))
                return
            try:
                upstream = await self._serve(reader, writer)
            except _Refusal as refusal:
                writer.write(_reply(refusal.status))
        except Exception:  # a bad peer must never take the handler (or proxy) down
            logger.debug("egress connection failed", exc_info=True)
        finally:
            if task is not None:
                self._tasks.discard(task)
            for stream in (upstream, writer):
                if stream is not None:
                    stream.close()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> asyncio.StreamWriter | None:
        head, rest = await self._read_head(reader)
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/"):
            raise _Refusal("400 Bad Request")
        method, target, version = parts
        is_connect = method.upper() == "CONNECT"
        try:
            split = urlsplit(f"//{target}" if is_connect else target)
            host, port = split.hostname, split.port
        except ValueError:
            raise _Refusal("400 Bad Request") from None
        scheme = "https" if is_connect else split.scheme.lower()
        if not host or scheme not in {"http", "https"} or (not is_connect and not split.netloc):
            raise _Refusal("400 Bad Request")
        port = port or (443 if scheme == "https" else 80)
        if port != (443 if is_connect else 80) or (not is_connect and scheme != "http"):
            self._log_refusal(host, port)
            raise _Refusal("403 Forbidden")

        ips = await self._vet(host, port)
        upstream_reader, upstream = await self._connect(ips, port)
        if is_connect:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            if rest:
                upstream.write(rest)
            await _relay_both(reader, writer, upstream_reader, upstream)
            return upstream

        path = split.path or "/"
        if split.query:
            path += f"?{split.query}"
        headers = [
            line
            for line in lines[1:]
            if line and line.split(":", 1)[0].strip().lower() not in _DROPPED_HEADERS
        ]
        out = [f"{method} {path} {version}", *headers, "Connection: close", "", ""]
        upstream.write("\r\n".join(out).encode("latin-1") + rest)
        await upstream.drain()
        to_upstream = asyncio.create_task(_pump(reader, upstream))
        try:
            await _pump(upstream_reader, writer)
        finally:
            to_upstream.cancel()
        return upstream

    async def _read_head(self, reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
        buffer = b""

        async def read() -> tuple[bytes, bytes]:
            nonlocal buffer
            while b"\r\n\r\n" not in buffer:
                if len(buffer) > MAX_HEAD_BYTES:
                    raise _Refusal("400 Bad Request")
                chunk = await reader.read(4096)
                if not chunk:
                    raise _Refusal("400 Bad Request")
                buffer += chunk
            head, _, rest = buffer.partition(b"\r\n\r\n")
            if len(head) > MAX_HEAD_BYTES:
                raise _Refusal("400 Bad Request")
            return head, rest

        try:
            return await asyncio.wait_for(read(), HEAD_TIMEOUT_S)
        except TimeoutError:
            raise _Refusal("400 Bad Request") from None

    async def _vet(self, host: str, port: int) -> list[str]:
        try:
            ips = await self._resolver(host, port)
            ok = bool(ips) and all(self._is_public(ipaddress.ip_address(ip)) for ip in ips)
        except (OSError, ValueError):
            ok = False
        if not ok:
            self._log_refusal(host, port)
            raise _Refusal("403 Forbidden")
        return ips

    @staticmethod
    async def _connect(
        ips: list[str], port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        error: Exception = OSError("no address")
        for ip in ips:
            try:
                return await asyncio.wait_for(
                    open_connection(ip, port), CONNECT_TIMEOUT_S
                )
            except (OSError, TimeoutError) as exc:
                error = exc
        raise _Refusal("502 Bad Gateway") from error

    @staticmethod
    def _log_refusal(host: str | None, port: int | None) -> None:
        logger.info("egress refused", extra={"event": "egress_refused", "host": host, "port": port})


async def _pump(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
    try:
        while chunk := await asyncio.wait_for(source.read(65536), IDLE_TIMEOUT_S):
            sink.write(chunk)
            await sink.drain()
    except (OSError, TimeoutError):
        pass


async def _relay_both(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    tasks = [
        asyncio.create_task(_pump(client_reader, upstream_writer)),
        asyncio.create_task(_pump(upstream_reader, client_writer)),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
