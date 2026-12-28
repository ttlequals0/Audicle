"""Setup token guard for setting the FIRST admin password (MinusPod rules).

A caller needs no token only when the request reaches the app directly from
this machine (or, with a generated token, a private network) with no proxy
marker header and a local Host header. Everything else must present the
token: the operator's ``AUDICLE_SETUP_TOKEN`` if set, else one generated and
stored on first start. The token authorizes only setting the first password
and is deleted with it. The decision uses the socket peer, never the
``TRUST_PROXY_HEADERS`` client address, so a forwarded header can only make
the rule stricter.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import secrets
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from app.config import Settings
from app.core.net import parse_ip
from app.services import auth, settings_store

logger = logging.getLogger("app.services.setup_token")

SETUP_NONE = "none"
SETUP_TOKEN = "token"
SETUP_UNAVAILABLE = "unavailable"
SOURCE_ENV = "env"
SOURCE_GENERATED = "generated"

TOKEN_HEADER = "x-audicle-setup-token"
LAUNCHER_HEADER = "x-audicle-launcher-secret"
LOCKOUT_PREFIX = "setup:"
_TOKEN_BYTES = 32

_PROXY_MARKER_HEADERS = {"forwarded", "x-real-ip", "via"}

# Loopback, RFC 1918 and link-local only; CGNAT (Tailscale) is deliberately absent. Not the
# ssrf.py list: that one includes CGNAT and excludes loopback and link-local.
_TOKENLESS_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

# Tokens already announced by this process, so the log line is not repeated.
_announced: set[str] = set()


class SetupTokenRefused(Exception):
    """The caller may not set the first password without a valid token."""


@dataclass(frozen=True)
class SetupDecision:
    """What a caller needs to set the first password and the token that would satisfy it."""

    access: str
    token: str | None
    source: str | None


def is_tokenless_peer(value: str | None) -> bool:
    peer = parse_ip(value or "")
    return peer is not None and any(
        peer in network for network in _TOKENLESS_NETWORKS if network.version == peer.version
    )


def host_is_local(host: str) -> bool:
    """True when the Host header names localhost or a loopback IP literal."""

    host = host.strip()
    port = None
    if host.startswith("["):
        name, end, rest = host[1:].partition("]")
        if not end or (rest and not rest.startswith(":")):
            return False
        if rest:
            port = rest[1:]
    elif host.count(":") == 1:
        name, port = host.split(":")
    else:
        name = host
    if port is not None and not (
        port.isascii() and port.isdigit() and len(port) <= 5 and int(port) <= 65535
    ):
        return False
    name = name.rstrip(".").lower()
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return (ip.ipv4_mapped or ip).is_loopback if ip.version == 6 else ip.is_loopback


def secrets_match(supplied: str | None, expected: str | None) -> bool:
    if not supplied or not expected:
        return False
    return hmac.compare_digest(supplied.encode(), expected.encode())


def is_proxied(header_names: Iterable[str]) -> bool:
    """True when any header marks the request as forwarded by a proxy."""

    return any(
        (name := h.lower()) in _PROXY_MARKER_HEADERS or name.startswith("x-forwarded-")
        for h in header_names
    )


def launcher_secret_valid(peer: str | None, supplied: str | None, settings: Settings) -> bool:
    """The Mac launcher's per-launch secret, accepted from a loopback peer only."""

    parsed = parse_ip(peer or "")
    return (
        parsed is not None
        and parsed.is_loopback
        and secrets_match(supplied, settings.AUDICLE_APP_LAUNCHER_SECRET.get_secret_value().strip())
    )


def decide(
    *,
    peer: str | None,
    host: str,
    header_names: Iterable[str],
    token: str | None,
    source: str | None,
    required: bool,
    launcher_ok: bool = False,
) -> SetupDecision:
    """Pure rule: what this caller needs to set the first password."""

    if launcher_ok:
        return SetupDecision(SETUP_NONE, token, source)
    direct = not is_proxied(header_names) and host_is_local(host)
    parsed = parse_ip(peer or "")
    if direct and parsed is not None and not required:
        if parsed.is_loopback:
            return SetupDecision(SETUP_NONE, token, source)
        # An env token or the REQUIRED flag keeps every non-loopback caller gated.
        if source == SOURCE_GENERATED and is_tokenless_peer(peer):
            return SetupDecision(SETUP_NONE, token, source)
    return SetupDecision(SETUP_TOKEN if token else SETUP_UNAVAILABLE, token, source)


def effective_token(
    conn: sqlite3.Connection, settings: Settings, *, create: bool = False
) -> tuple[str | None, str | None]:
    """(token, source). Env wins; a generated token exists only while no password is set.

    Reads only unless ``create``; request paths must not write.
    """

    env = settings.AUDICLE_SETUP_TOKEN.get_secret_value().strip()
    if env:
        return env, SOURCE_ENV
    if auth.is_password_set(conn):
        return None, None
    token = settings_store.get(conn, settings_store.GENERATED_SETUP_TOKEN_KEY)
    if not token and create:
        # One statement, so a racing password set or second worker cannot leave a stray token.
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value, updated_at) "
            "SELECT ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE NOT EXISTS "
            "(SELECT 1 FROM settings WHERE key = ? AND value <> '')",
            (
                settings_store.GENERATED_SETUP_TOKEN_KEY,
                secrets.token_urlsafe(_TOKEN_BYTES),
                settings_store.APP_PASSWORD_KEY,
            ),
        )
        conn.commit()
        token = settings_store.get(conn, settings_store.GENERATED_SETUP_TOKEN_KEY)
    return (token, SOURCE_GENERATED) if token else (None, None)


def announce_generated_token(conn: sqlite3.Connection, settings: Settings) -> None:
    """Create the generated token if missing and log it once per process; the only place it is logged."""

    token, source = effective_token(conn, settings, create=True)
    if source != SOURCE_GENERATED or token is None or token in _announced:
        return
    _announced.add(token)
    where = (
        "To find the token, open `web.log` in the Audicle log folder."
        if settings.AUDICLE_MAC_APP
        else "To find the token in Docker, run 'docker compose logs app'."
    )
    logger.warning(
        "First-run setup token: %s. If Audicle prompts for a token, enter it with the first "
        "admin password. %s",
        token,
        where,
    )


def decision_for(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    peer: str | None,
    host: str,
    headers: dict[str, str],
) -> SetupDecision:
    """The decision for one request; ``headers`` is keyed by lowercase name."""

    token, source = effective_token(conn, settings)
    return decide(
        peer=peer,
        host=host,
        header_names=headers.keys(),
        token=token,
        source=source,
        required=settings.AUDICLE_SETUP_TOKEN_REQUIRED,
        launcher_ok=launcher_secret_valid(peer, headers.get(LAUNCHER_HEADER), settings),
    )


def enforce_first_password(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    peer: str | None,
    host: str,
    headers: dict[str, str],
    identifier: str,
) -> None:
    """Raise unless this caller may set the first password.

    Raises :class:`SetupTokenRefused` for a missing or wrong token and
    :class:`auth.LockedOutError` while the caller's setup lockout is active.
    Failed attempts count under a key separate from password logins.
    """

    decision = decision_for(conn, settings, peer=peer, host=host, headers=headers)
    if decision.access == SETUP_NONE:
        return
    if decision.access == SETUP_UNAVAILABLE or decision.token is None:
        raise SetupTokenRefused("Setup token is missing or incorrect.")
    key = LOCKOUT_PREFIX + identifier
    auth.check_lockout(conn, key)
    if secrets_match(headers.get(TOKEN_HEADER), decision.token):
        auth.clear_failed_attempts(conn, key)
        return
    auth.record_failed_attempt(conn, key, settings)
    logger.warning("Rejected setup token from %s", identifier)
    raise SetupTokenRefused("Setup token is missing or incorrect.")
