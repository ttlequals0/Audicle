"""Answer a relayed Culvert request by calling the relay ASGI app in process."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from urllib.parse import unquote

from starlette.types import ASGIApp

from app.api.access_log import safe_path, safe_query
from app.core.net import normalize_ip
from app.culvert.slug import resolve_feed_slug

logger = logging.getLogger("app.culvert")
access_logger = logging.getLogger("app.access")

DEFAULT_CHUNK_BYTES = 262144
QUEUE_BOUND = 4
START_TIMEOUT_SECONDS = 60.0
ALLOWED_METHODS = frozenset({"GET", "HEAD"})
FORWARDED_REQUEST_HEADERS = frozenset(
    {"range", "if-range", "if-none-match", "if-modified-since", "user-agent", "accept", "accept-encoding"}
)
RESPONSE_HEADERS = frozenset(
    {
        "content-type",
        "content-length",
        "content-range",
        "accept-ranges",
        "content-encoding",
        "etag",
        "last-modified",
        "cache-control",
        "retry-after",
        "location",
        "content-disposition",
        "referrer-policy",
    }
)
_RSS_PATH = re.compile(r"/rss/([0-9a-f]{16})\.xml")
_MEDIA_PATH = re.compile(r"/media/[A-Za-z0-9_-]+\.(?:mp3|jpg|vtt|chapters\.json|txt)")
# Never a real host: no link is derived from a relay-supplied value.
_SERVER_NAME = "culvert.invalid"
_MAX_HEADER_CHARS = 8192
_UNSAFE_LOG_CHARS = re.compile(r"[^\x20-\x7e]")
_PUT_POLL_SECONDS = 0.1
_GET_POLL_SECONDS = 0.5
_END = object()


def _listener_ip(value: object) -> str | None:
    """The IP literal as given, or None when it is not a plain IPv4 or IPv6 address."""
    if not isinstance(value, str) or "%" in value:
        return None
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return None
    return value


def _forwarded_headers(headers: object) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(headers, dict):
        return out
    for name, value in headers.items():
        key = str(name).lower()
        if key in FORWARDED_REQUEST_HEADERS and isinstance(value, str) and len(value) <= _MAX_HEADER_CHARS:
            out[key] = value.replace("\r", " ").replace("\n", " ")
    return out


def translate_path(
    slugs_fn: Callable[[], Iterable[str]], slug_key: str, path: object
) -> tuple[str, str | None] | None:
    """(local path, slug hash or None) for a remote path, or None when the remote namespace does not serve it."""
    if not isinstance(path, str):
        return None
    decoded = unquote(path)
    if not decoded.startswith("/") or any(ord(ch) < 32 or ch == "\x7f" for ch in decoded):
        return None
    rss = _RSS_PATH.fullmatch(decoded)
    if rss:
        real = resolve_feed_slug(slugs_fn(), slug_key, rss.group(1))
        return (f"/rss/{real}.xml", rss.group(1)) if real else None
    if _MEDIA_PATH.fullmatch(decoded):
        return decoded, None
    return None


class _Stream:
    """The producer side of one response: the ASGI task puts pieces, the response iterator takes them."""

    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue(maxsize=QUEUE_BOUND)
        self.closed = threading.Event()
        self.started = threading.Event()
        self.status: int | None = None
        self.headers: dict[str, str] = {}
        self.failed = False
        self.future = None

    def put(self, item: object) -> bool:
        """Block until the item is queued; False once the response is closed. Runs in an executor thread."""
        while not self.closed.is_set():
            try:
                self.queue.put(item, timeout=_PUT_POLL_SECONDS)
                return True
            except queue.Full:
                continue
        return False

    def drain(self) -> None:
        while True:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                return


async def _run(app: ASGIApp, scope: dict, stream: _Stream, method: str) -> None:
    loop = asyncio.get_running_loop()
    sent_request = False
    never = asyncio.Event()

    async def receive() -> dict:
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await never.wait()  # a relayed listener has no disconnect to report; close() cancels this task
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        kind = message["type"]
        if kind == "http.response.start":
            stream.status = int(message["status"])
            stream.headers = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in message.get("headers", ())
                if name.decode("latin-1").lower() in RESPONSE_HEADERS
            }
            stream.started.set()
        elif kind == "http.response.body":
            body = message.get("body", b"")
            if body and method != "HEAD":
                await loop.run_in_executor(None, stream.put, bytes(body))

    try:
        await app(scope, receive, send)
    except asyncio.CancelledError:
        stream.started.set()
        raise
    except Exception as exc:
        logger.error("Culvert dispatch failed: %s", type(exc).__name__)
        stream.failed = True
    stream.started.set()
    await loop.run_in_executor(None, stream.put, _END)


class DispatchResponse:
    """Status, allowlisted headers and a chunk iterator; close() stops the stream and cancels the app task."""

    def __init__(
        self,
        status: int,
        headers: dict[str, str] | None = None,
        stream: _Stream | None = None,
        *,
        method: str = "GET",
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
        log_ip: str = "-",
        log_path: str = "-",
        log_query: str = "",
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self.failed = False
        self._stream = stream
        self._method = method
        self._chunk_bytes = chunk_bytes
        self._log = (log_ip, log_path, log_query)
        self._started_at = time.monotonic()
        self._lock = threading.Lock()
        self._closed = False
        self._sent = 0
        self.body = self._chunks()

    def __iter__(self) -> Iterator[bytes]:
        return self.body

    def _next_piece(self) -> bytes | None:
        stream = self._stream
        if stream is None or self._method == "HEAD":
            return None
        while True:
            if self._closed:
                return None
            try:
                item = stream.queue.get(timeout=_GET_POLL_SECONDS)
                break
            except queue.Empty:
                continue
        if item is _END:
            self.failed = stream.failed
            return None
        return item

    def _chunks(self) -> Iterator[bytes]:
        try:
            while not self._closed:
                piece = self._next_piece()
                if piece is None:
                    return
                view = memoryview(piece)
                for start in range(0, len(view), self._chunk_bytes):
                    if self._closed:
                        return
                    chunk = bytes(view[start : start + self._chunk_bytes])
                    self._sent += len(chunk)
                    yield chunk
        finally:
            self.close()

    def close(self) -> None:
        """Cancel the app task and release anything blocked on the queue; safe to call more than once."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        stream = self._stream
        if stream is not None:
            stream.closed.set()
            if stream.future is not None:
                stream.future.cancel()
            stream.drain()
            with contextlib.suppress(queue.Full):
                stream.queue.put_nowait(_END)  # wakes an iterator blocked on an empty queue
        self._write_access_line()

    def _write_access_line(self) -> None:
        ip, path, query = self._log
        access_logger.info(
            "http_access",
            extra={
                "event": "http_access",
                "method": self._method,
                "path": safe_path(path),
                "query": safe_query(query.encode("latin-1", "replace")),
                "status": self.status,
                "duration_ms": round((time.monotonic() - self._started_at) * 1000, 1),
                "client": normalize_ip(ip) or ip,
                "bytes": self._sent,
                "relay": "culvert",
            },
        )


def dispatch(
    asgi_app: ASGIApp,
    loop: asyncio.AbstractEventLoop,
    slugs_fn: Callable[[], Iterable[str]],
    slug_key: str,
    base: str,
    method: str,
    path: str,
    query: str,
    headers: dict,
    client_ip: str,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> DispatchResponse:
    """Call the relay app on ``loop`` for one relayed request; never raises."""
    try:
        chunk_bytes = max(1, int(chunk_bytes))
    except (TypeError, ValueError):
        chunk_bytes = DEFAULT_CHUNK_BYTES
    query = query if isinstance(query, str) and query.isprintable() else ""
    safe_method = method if method in ALLOWED_METHODS else "GET"
    log_path = _UNSAFE_LOG_CHARS.sub("?", path if isinstance(path, str) else "-")[:512]
    ip = _listener_ip(client_ip)
    common = {
        "method": safe_method,
        "chunk_bytes": chunk_bytes,
        "log_ip": ip or "-",
        "log_path": log_path,
        "log_query": query,
    }
    if method not in ALLOWED_METHODS:
        return DispatchResponse(405, **common)
    if ip is None:
        return DispatchResponse(400, **common)
    try:
        translated = translate_path(slugs_fn, slug_key, path)
    except Exception as exc:
        logger.error("Culvert path translation failed: %s", type(exc).__name__)
        return DispatchResponse(500, **common)
    if translated is None:
        return DispatchResponse(404, **common)
    local, slug_hash = translated
    common["log_path"] = local
    try:
        return _call_app(asgi_app, loop, base, local, slug_hash, query, headers, ip, common)
    except Exception as exc:
        logger.error("Culvert dispatch failed: %s", type(exc).__name__)
        return DispatchResponse(500, **common)


def _call_app(
    asgi_app: ASGIApp,
    loop: asyncio.AbstractEventLoop,
    base: str,
    local: str,
    slug_hash: str | None,
    query: str,
    headers: dict,
    ip: str,
    common: dict,
) -> DispatchResponse:
    method = common["method"]
    forwarded = _forwarded_headers(headers)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": local,
        "raw_path": local.encode("ascii"),
        "root_path": "",
        "query_string": query.encode("latin-1", "replace"),
        "headers": [(name.encode("latin-1"), value.encode("latin-1", "replace")) for name, value in forwarded.items()]
        + [(b"host", _SERVER_NAME.encode())],
        "client": (ip, 0),
        "server": (_SERVER_NAME, 443),
        "state": {"culvert_base": base, "culvert_slug": slug_hash},
    }
    stream = _Stream()
    stream.future = asyncio.run_coroutine_threadsafe(_run(asgi_app, scope, stream, method), loop)
    stream.future.add_done_callback(lambda _fut: stream.started.set())
    if not stream.started.wait(START_TIMEOUT_SECONDS) or stream.status is None:
        stream.closed.set()
        stream.future.cancel()
        stream.drain()
        return DispatchResponse(500, **common)
    return DispatchResponse(stream.status, stream.headers, stream, **common)
