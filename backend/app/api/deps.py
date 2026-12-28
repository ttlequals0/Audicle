"""FastAPI dependencies for auth + CSRF enforcement.

Mutating admin endpoints depend on ``require_admin``. When no admin password is
set (the open convenience mode for a single-operator localhost install) it is a
no-op; once a password is set it requires a valid session cookie plus a CSRF
header on mutating methods. Read-only public routes (``/rss/*``, ``/media/*``)
stay unauthenticated so podcast clients can subscribe.
"""

from __future__ import annotations

import ipaddress
import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from app.api.access_log import safe_path
from app.config import Settings, get_settings
from app.core import database
from app.core.net import normalize_ip, parse_ip
from app.services import auth, csrf, feed_auth, feeds, runtime_settings, setup_token, voices

logger = logging.getLogger("app.api.deps")

SESSION_KEY_USER = "audicle_user"


def get_conn(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Iterator[sqlite3.Connection]:
    """Request-scoped SQLite connection.

    FastAPI caches dependency results within a request, so ``require_admin`` and
    the handler that both depend on this share one connection -- a single open per
    request instead of one for the auth check plus one for the handler. Opened with
    ``check_same_thread=False`` because FastAPI may resolve this on a threadpool
    thread and run the handler on the event loop (and vice versa); the connection
    is per-request and never used concurrently.
    """

    conn = getattr(request.state, "runtime_settings_conn", None)
    if conn is not None:
        yield conn
        return
    with database.connection(settings.DATA_DIR, check_same_thread=False) as conn:
        yield conn


def client_ip(request: Request, settings: Settings) -> str:
    """Resolve the normalized client address (IPv4-mapped IPv6 unwrapped).

    When ``TRUST_PROXY_HEADERS`` is set, take the ``X-Forwarded-For`` entry
    ``TRUSTED_PROXY_HOPS`` from the right -- the hop our own proxy appended --
    rather than the client-controlled leftmost value, which an attacker could
    spoof. Falls back to the socket peer when the header is absent, the flag is
    off, or the candidate isn't a valid IP.
    """

    if settings.TRUST_PROXY_HEADERS:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            hops = settings.TRUSTED_PROXY_HOPS
            if len(parts) >= hops:
                normalized = normalize_ip(parts[-hops])
                if normalized:
                    return normalized
    if not request.client:
        return "unknown"
    # A dual-stack listener reports IPv4 peers as ::ffff:a.b.c.d.
    return normalize_ip(request.client.host) or request.client.host


def limiter_key(request: Request, settings: Settings) -> str:
    """Client address, with real IPv6 reduced to its /64 (a client controls the whole /64)."""

    ip = client_ip(request, settings)
    parsed = parse_ip(ip)
    if isinstance(parsed, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return ip


def check_session_and_csrf(request: Request, conn: sqlite3.Connection) -> None:
    """401 without a current session, and 403 on a write without a valid CSRF token."""

    if not auth.session_is_current(conn, request.session.get(SESSION_KEY_USER)):
        raise HTTPException(status_code=401, detail="login required")
    # Safe methods don't need the CSRF header (it's a write-side defense).
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if not csrf.verify_token(
        request.headers.get(csrf.CSRF_HEADER_NAME),
        request.cookies.get(csrf.CSRF_COOKIE_NAME),
    ):
        raise HTTPException(status_code=403, detail="csrf token mismatch")


MAC_OPEN_MODE_REMOTE_CODE = "mac_open_mode_remote"
MAC_OPEN_MODE_REMOTE_MESSAGE = "Set an admin password on the Mac before connecting from another device."


def mac_open_mode_untrusted(request: Request, settings: Settings, password_set: bool) -> bool:
    """True for a Mac app with no admin password and a caller that is not the app's own page.

    Needs a loopback socket peer, a local Host, no proxy marker header and no cross-site
    browser signal. ``TRUST_PROXY_HEADERS`` is deliberately ignored: the Mac app has no
    trusted proxy, so a forwarded header is attacker-controlled.
    """

    if not settings.AUDICLE_MAC_APP or password_set:
        return False
    peer = parse_ip(request.client.host) if request.client else None
    if peer is None or not peer.is_loopback:
        return True
    headers = request.headers
    if any(name in headers for name in setup_token.PROXY_MARKER_HEADERS):
        return True
    # A rebound hostile domain reaches loopback with its own name in Host.
    host = headers.get("host")
    if not host or not setup_token.host_is_local(host):
        return True
    # Cross-site pages can fire simple requests at loopback; only same-origin or native passes.
    if headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
        return True
    origin = headers.get("origin")
    if origin is None:
        return False
    try:
        parts = urlsplit(origin)
        return (
            parts.scheme != "http"
            or not setup_token.host_is_local(parts.netloc)
            or (parts.port or 80) != (urlsplit(f"//{host}").port or 80)
        )
    except ValueError:
        return True


def reject_mac_open_mode_remote() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "error": MAC_OPEN_MODE_REMOTE_MESSAGE,
            "details": {"code": MAC_OPEN_MODE_REMOTE_CODE},
        },
    )


def require_admin(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Allow the request only in convenience mode (no password set) or when the
    session cookie + CSRF header are both valid. In the Mac app, convenience mode
    is for loopback callers only."""

    password_set = auth.is_password_set(conn)
    if password_set:
        check_session_and_csrf(request, conn)
    elif mac_open_mode_untrusted(request, settings, password_set):
        raise reject_mac_open_mode_remote()


def get_effective_settings(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Settings:
    """The env/code ``Settings`` with the ``runtime_settings`` overlay applied,
    resolved once per request. FastAPI caches the dependency, so multiple
    consumers -- the feed-key guard and the route handler -- share one overlay
    read instead of each calling ``runtime_settings.overlay()`` itself (what the
    ``overlay`` docstring prescribes)."""

    return getattr(request.state, "effective_settings", None) or runtime_settings.overlay(settings)


@dataclass(frozen=True)
class FeedScope:
    """The feed a public URL serves and the default feed, each read once per request.

    ``feed`` is ``None`` for a URL that names no known feed: an unknown slug or
    episode, or the shared ``default`` cover."""

    feed: feeds.Feed | None
    default: feeds.Feed


def _locate_feed(conn: sqlite3.Connection, request: Request) -> FeedScope:
    feed = None
    feed_slug = request.path_params.get("slug")
    if feed_slug is not None:
        feed = feeds.get_by_slug(conn, feed_slug)
    elif (stem := request.path_params.get("stem")) is not None:
        feed_id, _, _ = feed_auth.split_feed_art_stem(stem)
        feed = feeds.get(conn, feed_id) if feed_id else None
    else:
        episode_id, _ = feed_auth.split_cover_token(request.path_params.get("episode_id"))
        episode_id, _ = feed_auth.split_cover_generation(episode_id)
        is_default_cover, cover_feed_id = feed_auth.split_default_cover(episode_id)
        if cover_feed_id:
            feed = feeds.get(conn, cover_feed_id)
        elif episode_id and not is_default_cover:
            feed = feeds.of_episode(conn, episode_id)
    default = feed if feed is not None and feed.is_default else feeds.get_default(conn)
    return FeedScope(feed, default)


def _session_user(request: Request) -> object:
    """The logged-in user id, or None; an app without SessionMiddleware (the
    Culvert relay app) has no session, which reads as "not an admin"."""

    if "session" not in request.scope:
        return None
    return request.session.get(SESSION_KEY_USER)


def enforce_feed_key(
    request: Request,
    conn: sqlite3.Connection,
    settings: Settings,
    scope: FeedScope,
) -> None:
    """Raise 401 unless the request carries a key that opens ``scope``.

    A known feed takes its own key. An unknown slug or episode, and the shared
    ``default`` cover, may match any feed, so they take every feed's key (and need
    none when no feed has auth on): an unauthenticated caller cannot tell a
    missing id from a protected one.
    """

    candidates = [scope.feed] if scope.feed is not None else feeds.list_feeds(conn)
    protected = [
        key
        for enabled, key in (feeds.effective_auth(feed, scope.default) for feed in candidates)
        if enabled
    ]
    if not protected:
        return
    if auth.session_is_current(conn, _session_user(request)):
        return
    cover_stem = request.path_params.get("episode_id") or request.path_params.get("stem")
    _, cover_key = feed_auth.split_cover_token(cover_stem)
    supplied = request.query_params.get("key") or cover_key
    if not any(feed_auth.verify(supplied, key) for key in protected):
        logger.warning(
            "feed key rejected: %s %s [%s]",
            request.method,
            safe_path(request.url.path),
            client_ip(request, settings),
        )
        raise HTTPException(status_code=401, detail="feed key required")


def require_feed_key(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Gate the media surface on the requested feed's key.

    No-op while the feed's auth is off; when on, 401 unless the request carries
    that feed's key (another feed's key is refused). The key comes from ``?key=``
    (mp3, vtt, txt) or, for cover art, the ``<episode_id>-<key>`` path token. Fails
    closed if enabled with no stored key. Reads only feed rows off the request
    connection -- no full overlay on the hot media path -- per request, so a
    rotation applies with no restart. HEAD is covered (Starlette serves it through
    the GET view). Router-level on the media router; the RSS handler calls
    ``enforce_feed_key`` itself against its own snapshot, and the admin API,
    /health, and the SPA are not gated.

    The resolved feed lands on ``request.state.feed_scope`` for the handler's
    ``Cache-Control``, so each request reads the feed rows once.

    An authenticated admin is exempt: the Feed/Settings UI links to ``/media/...``
    relatively, so the browser sends the session cookie, and the logged-in operator
    should not have to carry the feed key to play audio or open a transcript in their
    own dashboard. Public podcast clients have no session and still need the key.
    """

    scope = _locate_feed(conn, request)
    request.state.feed_scope = scope
    enforce_feed_key(request, conn, settings, scope)


def media_cache_control(request: Request, public_max_age: int) -> str:
    """``Cache-Control`` for a media response, from the scope ``require_feed_key`` resolved.
    An unknown id takes the default feed's."""

    scope: FeedScope = request.state.feed_scope
    return feeds.cache_control(scope.feed or scope.default, scope.default, public_max_age)


def require_voice_loaded(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Reject a new job when no reference voice is loaded. Slots-only model: a job
    has nothing to narrate with until at least one slot is filled, so submit/upload
    fail fast with 400 instead of queuing a job that can only die at the TTS stage.

    Reference-voice slots are a bundled-wrapper concept. A remote
    OpenAI-compatible server manages its own voices and is told which to use by
    name (``TTS_API_VOICE``), so this gate would block every submission on a
    deployment that has no local slots and does not need any."""

    if not voices.is_ready(conn, settings):
        raise HTTPException(
            status_code=400,
            detail="no reference voice is loaded; add at least one voice slot in Settings first",
        )
