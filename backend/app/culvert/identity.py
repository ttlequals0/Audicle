"""Culvert instance identity (route token, instance secret, slug key, pending secret), kept in the settings table."""

from __future__ import annotations

import re
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import StrEnum
from typing import NamedTuple

from app.services import secrets_crypto, settings_store

ROUTE_TOKEN_KEY = "culvert_route_token"
INSTANCE_SECRET_KEY = "culvert_instance_secret"
SLUG_KEY_KEY = "culvert_slug_key"
PENDING_SECRET_KEY = "culvert_pending_secret"
IDENTITY_KEYS = (ROUTE_TOKEN_KEY, INSTANCE_SECRET_KEY, SLUG_KEY_KEY)
KEY_PREFIX = "culvert_"
HEX64 = re.compile(r"[0-9a-f]{64}")

_UPSERT = (
    "INSERT INTO settings(key,value,updated_at) VALUES(?,?,strftime('%Y-%m-%dT%H:%M:%SZ','now')) "
    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at"
)


class SettingsDb:
    """The settings-table calls the Culvert modules need, each on a short-lived connection.

    Connections are opened per call (or per transaction) so the client and service
    threads never share one. Inside settings_transaction() every call on the same
    thread joins that transaction.
    """

    def __init__(self, open_conn: Callable[[], sqlite3.Connection]):
        self._open = open_conn
        self._local = threading.local()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        held = getattr(self._local, "conn", None)
        if held is not None:
            yield held
            return
        conn = self._open()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def settings_transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit every write inside the block together, or none."""
        if getattr(self._local, "conn", None) is not None:
            yield self._local.conn
            return
        conn = self._open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._local.conn = conn
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()
        finally:
            self._local.conn = None
            conn.close()

    def _in_transaction(self) -> bool:
        return getattr(self._local, "conn", None) is not None

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """Connection for one write: the open transaction, else its own immediate one."""
        if self._in_transaction():
            yield self._local.conn
            return
        with self.settings_transaction() as conn:
            yield conn

    def get_setting(self, key: str) -> str | None:
        with self._conn() as conn:
            return settings_store.get(conn, key)

    def set_secret(self, key: str, plaintext: str) -> None:
        """Store a secret encrypted; raises CryptoUnavailableError when encryption is not set up."""
        with self._write() as conn:
            conn.execute(_UPSERT, (key, secrets_crypto.encrypt(conn, plaintext)))

    def decode_secret(self, raw: str | None, key: str = "") -> str | None:
        """The plain text of a stored value already read; None when unset or it cannot be decrypted."""
        with self._conn() as conn:
            return secrets_crypto.decode_secret(conn, raw, key)

    def warm_crypto(self) -> None:
        """Derive the encryption key now; call in a thread, not on the event loop."""
        with self._conn() as conn:
            secrets_crypto.warm(conn)

    def settings_with_prefix(self, prefix: str) -> dict[str, str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT key, value FROM settings WHERE substr(key, 1, ?) = ?", (len(prefix), prefix)
            ).fetchall()
        return {row["key"]: row["value"] for row in rows}

    def set_setting(self, key: str, value: str) -> None:
        with self._write() as conn:
            conn.execute(_UPSERT, (key, value))

    def clear_setting(self, key: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    def clear_setting_if_equal(self, key: str, expected: str) -> bool:
        """Delete a row only while it still holds expected; True when a row was deleted."""
        with self._write() as conn:
            return conn.execute("DELETE FROM settings WHERE key = ? AND value = ?", (key, expected)).rowcount > 0

    def replace_setting_if_equal(self, key: str, expected: str, value: str) -> str:
        """Replace an expected value atomically and return the stored value."""
        with self._write() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is not None and row["value"] == expected:
                conn.execute(_UPSERT, (key, value))
                return value
            return row["value"] if row is not None else ""

    def merge_setting(self, key: str, merge_fn: Callable[[str | None], str]) -> str:
        """Rewrite a row as merge_fn(stored value or None) in one immediate transaction."""
        with self._write() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            merged = merge_fn(row["value"] if row else None)
            conn.execute(_UPSERT, (key, merged))
        return merged


class IdentityState(StrEnum):
    OK = "ok"
    MISSING = "missing"  # none of the three is stored
    PARTIAL = "partial"  # some are stored and some are not
    UNREADABLE = "unreadable"  # a stored value cannot be decrypted or is malformed


class PendingState(StrEnum):
    NONE = "none"
    PRESENT = "present"
    UNREADABLE = "unreadable"  # stored but cannot be decrypted or is malformed; never replaced or cleared


class Identity(NamedTuple):
    route_token: str
    instance_secret: str
    slug_key: str


class IdentityResult(NamedTuple):
    state: IdentityState
    identity: Identity | None = None
    pending: str | None = None  # the secret of a rotation whose outcome is not known yet
    pending_state: PendingState = PendingState.NONE


class IdentityError(Exception):
    """Base class for identity operations that cannot proceed."""


class CryptoUnavailableError(IdentityError):
    """Secret encryption is not set up, so the identity cannot be stored."""


class IdentityStateError(IdentityError):
    """The stored identity is not usable for this operation."""

    def __init__(self, state: IdentityState):
        super().__init__(f"culvert identity is {state.value}")
        self.state = state


class RotationPendingError(IdentityError):
    """A rotation is already pending, or its stored secret cannot be read."""

    def __init__(self, pending_state: PendingState):
        super().__init__(f"culvert rotation is {pending_state.value}")
        self.pending_state = pending_state


class RotationMismatchError(IdentityError):
    """The stored pending secret is not the one being committed."""


def _new_value() -> str:
    return secrets.token_hex(32)


def _valid(value: str | None) -> bool:
    return isinstance(value, str) and HEX64.fullmatch(value) is not None


def identity_exists(db: SettingsDb) -> bool:
    """True when any of the three values is stored."""
    return any(db.get_setting(key) for key in IDENTITY_KEYS)


def load_identity(db: SettingsDb) -> IdentityResult:
    """Read the identity values and any pending secret, each row once; never creates or repairs."""
    rows = db.settings_with_prefix(KEY_PREFIX)
    raw_pending = rows.get(PENDING_SECRET_KEY)
    if not raw_pending:
        pending, pending_state = None, PendingState.NONE
    else:
        decoded = db.decode_secret(raw_pending, PENDING_SECRET_KEY)
        if _valid(decoded):
            pending, pending_state = decoded, PendingState.PRESENT
        else:
            pending, pending_state = None, PendingState.UNREADABLE
    raws = [rows.get(key) for key in IDENTITY_KEYS]
    present = [bool(v) for v in raws]
    if not any(present):
        return IdentityResult(IdentityState.MISSING, None, pending, pending_state)
    if not all(present):
        return IdentityResult(IdentityState.PARTIAL, None, pending, pending_state)
    values = [db.decode_secret(raw, key) for raw, key in zip(raws, IDENTITY_KEYS, strict=True)]
    if not all(_valid(v) for v in values):
        return IdentityResult(IdentityState.UNREADABLE, None, pending, pending_state)
    return IdentityResult(IdentityState.OK, Identity(*values), pending, pending_state)


def _set_secret(db: SettingsDb, key: str, value: str) -> None:
    try:
        db.set_secret(key, value)
    except secrets_crypto.CryptoUnavailableError as exc:
        raise CryptoUnavailableError(str(exc)) from exc


def _store(db: SettingsDb, values: dict[str, str]) -> None:
    for key, value in values.items():
        _set_secret(db, key, value)


def _require_crypto() -> None:
    if not secrets_crypto.is_available():
        raise CryptoUnavailableError("secret encryption is not set up")


def ensure_identity(db: SettingsDb) -> IdentityResult:
    """Create the identity only when all three values are missing; any other state is returned as found."""
    _require_crypto()
    with db.settings_transaction():
        result = load_identity(db)
        if result.state is not IdentityState.MISSING:
            return result
        _store(db, {key: _new_value() for key in IDENTITY_KEYS})
    return load_identity(db)


def reset_identity(db: SettingsDb) -> IdentityResult:
    """Replace all three values, whatever state they are in; a pending secret belongs to the old address."""
    _require_crypto()
    with db.settings_transaction():
        _store(db, {key: _new_value() for key in IDENTITY_KEYS})
        db.clear_setting(PENDING_SECRET_KEY)
    return load_identity(db)


def _ready_for_rotation(db: SettingsDb) -> IdentityResult:
    """The loaded identity, or the error that stops a rotation step; call inside a settings transaction."""
    _require_crypto()
    result = load_identity(db)
    if result.state is not IdentityState.OK:
        raise IdentityStateError(result.state)
    return result


def begin_rotation(db: SettingsDb) -> str:
    """Store a new candidate secret as pending and return it; the instance secret is not touched."""
    with db.settings_transaction():
        result = _ready_for_rotation(db)
        if result.pending_state is not PendingState.NONE:
            raise RotationPendingError(result.pending_state)
        candidate = _new_value()
        _set_secret(db, PENDING_SECRET_KEY, candidate)
    return candidate


def commit_rotation(db: SettingsDb, secret: str) -> None:
    """Make the pending secret the instance secret; a repeat after a commit is a no-op."""
    with db.settings_transaction():
        result = _ready_for_rotation(db)
        if result.pending_state is PendingState.NONE and result.identity.instance_secret == secret:
            return
        if result.pending != secret:
            raise RotationMismatchError("the stored pending secret differs")
        _set_secret(db, INSTANCE_SECRET_KEY, secret)
        db.clear_setting(PENDING_SECRET_KEY)


def abort_rotation(db: SettingsDb) -> None:
    """Drop the pending secret after the relay is known to still hold the instance secret."""
    with db.settings_transaction():
        _ready_for_rotation(db)
        db.clear_setting(PENDING_SECRET_KEY)
