"""Culvert connection state and its sharing between processes.

CulvertStatus is the thread-safe state of the relay client. The leader publishes one
settings row; rotation and reconnect requests are further rows.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

from app.culvert.contract import version_compatible
from app.culvert.identity import Identity, SettingsDb, load_identity

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MAX_IDLE_EXPIRY_DAYS = 3650
STATUS_SETTING = "culvert_status"
ROTATE_SETTING = "culvert_rotation"
RECONNECT_SETTING = "culvert_reconnect"
HEARTBEAT_SECONDS = 30
STALE_SECONDS = 90
REQUEST_EXPIRY_SECONDS = 60
ADD_PAGE_CONTRACT = "0.2.0"  # first relay contract that serves the /add page
UNKNOWN = "unknown"  # the leader is not reporting; never a client state


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_now_iso() -> str:
    return utc_now().strftime(ISO_FORMAT)


def parse_iso_utc(value: str | None) -> datetime | None:
    """Parse an ISO 8601 string to a UTC-aware datetime; None if empty or unparseable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def clamp_idle_expiry_days(value: object) -> int | None:
    """A positive int capped at MAX_IDLE_EXPIRY_DAYS; None for anything else, so stored or relayed junk cannot reach date math."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return min(value, MAX_IDLE_EXPIRY_DAYS)


class State(StrEnum):
    DISABLED = "disabled"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    OFFLINE = "offline"
    LIMITED = "limited"
    ADDRESS_LOST = "address_lost"
    SECRET_REJECTED = "secret_rejected"
    IN_USE_ELSEWHERE = "in_use_elsewhere"
    VERSION_NOT_SUPPORTED = "version_not_supported"


class Snapshot(NamedTuple):
    state: State
    last_error: str | None  # short code, never carries a secret
    last_connected_at: str | None
    idle_expiry_days: int | None  # from the last ready frame
    rotation_pending: bool = False  # a secret rotation whose outcome is not settled
    relay_contract: str | None = None  # contract version from the last ready frame


class CulvertStatus:
    """Holds the state, last error code, last connect time and the relay's idle expiry."""

    def __init__(self, state: State = State.DISABLED):
        self._lock = threading.Lock()
        self._state = state
        self._last_error = None
        self._last_connected_at = None
        self._idle_expiry_days = None
        self._rotation_pending = False
        self._relay_contract = None

    def set(self, state: State, error: str | None = None) -> None:
        with self._lock:
            self._state = state
            if error is not None:
                self._last_error = error

    def connected(self, idle_expiry_days: int | None, relay_contract: str | None = None) -> None:
        with self._lock:
            self._state = State.CONNECTED
            self._last_connected_at = utc_now_iso()
            self._idle_expiry_days = idle_expiry_days
            self._relay_contract = relay_contract

    def set_rotation_pending(self, pending: bool) -> None:
        with self._lock:
            self._rotation_pending = pending

    def restore(
        self, last_connected_at: str | None, idle_expiry_days: int | None, relay_contract: str | None = None
    ) -> None:
        """Seed the connection history persisted by an earlier process; live values are kept."""
        with self._lock:
            if self._last_connected_at is None:
                self._last_connected_at = last_connected_at
                self._idle_expiry_days = idle_expiry_days
                self._relay_contract = relay_contract

    def forget_connection(self) -> None:
        """Drop the history of an address that no longer exists."""
        with self._lock:
            self._last_connected_at = None
            self._idle_expiry_days = None
            self._relay_contract = None
            self._last_error = None

    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                self._state,
                self._last_error,
                self._last_connected_at,
                self._idle_expiry_days,
                self._rotation_pending,
                self._relay_contract,
            )


def fingerprint(identity: Identity | None) -> str | None:
    """Short digest naming one address, so history from an earlier address is never reused."""
    if identity is None:
        return None
    return hashlib.sha256(identity.route_token.encode()).hexdigest()[:16]


def _parse(raw: str | None) -> dict:
    """The stored JSON object, or {} when the value is missing or malformed."""
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _load(db: SettingsDb, key: str) -> dict:
    return _parse(db.get_setting(key))


def add_page_supported(contract: object) -> bool:
    """True when the relay's reported contract version serves the /add page; unknown or older is False."""
    return version_compatible(contract, ADD_PAGE_CONTRACT) is True


def _serves_add_page(db: SettingsDb, row: dict) -> bool:
    """add_page_supported for the stored contract, only while it was observed on the current address."""
    if not add_page_supported(row.get("relayContract")):
        return False
    return row.get("identity") == fingerprint(load_identity(db).identity)


def load_history(db: SettingsDb, current_fingerprint: str | None) -> tuple[str | None, int | None, str | None]:
    """Last connected time, idle expiry and relay contract of the stored address, or Nones when they belong to another."""
    row = _load(db, STATUS_SETTING)
    if current_fingerprint is None or row.get("identity") != current_fingerprint:
        return None, None, None
    return row.get("lastConnectedAt"), clamp_idle_expiry_days(row.get("idleExpiryDays")), row.get("relayContract")


class StatusPublisher:
    """Leader side: writes the snapshot when it changes and at least every HEARTBEAT_SECONDS."""

    def __init__(self, db: SettingsDb):
        self._db = db
        self._last = None
        self._last_at = None

    def publish(self, snapshot: Snapshot, identity_fingerprint: str | None) -> None:
        body = {
            "state": snapshot.state.value,
            "lastError": snapshot.last_error,
            "lastConnectedAt": snapshot.last_connected_at,
            "idleExpiryDays": snapshot.idle_expiry_days,
            "rotationPending": snapshot.rotation_pending,
            "relayContract": snapshot.relay_contract,
            "identity": identity_fingerprint,
        }
        now = utc_now()
        due = self._last_at is None or (now - self._last_at).total_seconds() >= HEARTBEAT_SECONDS
        if body == self._last and not (due and snapshot.state is not State.DISABLED):  # nothing reads a disabled heartbeat
            return
        self._db.set_setting(STATUS_SETTING, json.dumps({**body, "observedAt": now.strftime(ISO_FORMAT)}))
        self._last, self._last_at = body, now


def _fresh(stamp: str | None, seconds: float) -> bool:
    parsed = parse_iso_utc(stamp)
    return parsed is not None and (utc_now() - parsed).total_seconds() <= seconds


def _expires_at(last_connected_at: str | None, idle_expiry_days: object) -> str | None:
    parsed = parse_iso_utc(last_connected_at)
    days = clamp_idle_expiry_days(idle_expiry_days)
    if parsed is None or days is None:
        return None
    try:
        return (parsed + timedelta(days=days)).strftime(ISO_FORMAT)
    except OverflowError:
        return None


def rotation_view(db: SettingsDb) -> dict | None:
    """The latest rotation request and its outcome, without the request id."""
    row = _load(db, ROTATE_SETTING)
    if not row:
        return None
    status = row.get("status")
    if status in ("pending", "running") and not _fresh(row.get("requestedAt"), REQUEST_EXPIRY_SECONDS):
        status = "done"
        row = {**row, "outcome": "failed", "reason": "expired"}
    return {
        "status": status,
        "outcome": row.get("outcome"),
        "reason": row.get("reason"),
        "requestedAt": row.get("requestedAt"),
        "finishedAt": row.get("finishedAt"),
    }


def _state(row: dict, enabled: bool) -> str:
    if not enabled:
        return State.DISABLED.value
    if not _fresh(row.get("observedAt"), STALE_SECONDS):
        return UNKNOWN
    if row.get("state") == State.DISABLED.value:
        return State.CONNECTING.value  # enabled, leader has not reconciled yet
    return row.get("state", UNKNOWN)


def current_state(db: SettingsDb, enabled: bool) -> str:
    """Just the connection state of status_view."""
    return _state(_load(db, STATUS_SETTING), enabled)


def status_view(db: SettingsDb, enabled: bool, identity_exists: bool) -> dict:
    """The connection status any worker reports; no secret, token or digest leaves here."""
    row = _load(db, STATUS_SETTING)
    last_connected = row.get("lastConnectedAt")
    days = clamp_idle_expiry_days(row.get("idleExpiryDays"))
    return {
        "state": _state(row, enabled),
        "lastError": row.get("lastError") if enabled else None,
        "lastConnectedAt": last_connected,
        "idleExpiryDays": days,
        "rotationPending": bool(row.get("rotationPending")) and enabled,
        "expiresAt": _expires_at(last_connected, days) if identity_exists and not enabled else None,
        "rotation": rotation_view(db),
        "addPage": enabled and _serves_add_page(db, row),
    }


def add_page(db: SettingsDb, enabled: bool) -> bool:
    """Just the addPage flag of status_view."""
    return enabled and _serves_add_page(db, _load(db, STATUS_SETTING))


def request_rotation(db: SettingsDb) -> str:
    """Ask the leader to rotate: accepted, busy (one is already queued or running) or not_connected."""
    row = _load(db, STATUS_SETTING)
    if not (_fresh(row.get("observedAt"), STALE_SECONDS) and row.get("state") == State.CONNECTED.value):
        return "not_connected"
    outcome = "accepted"

    def create_or_reuse(raw: str | None) -> str:
        nonlocal outcome
        current = _parse(raw)
        if current.get("status") in ("pending", "running") and _fresh(
            current.get("requestedAt"), REQUEST_EXPIRY_SECONDS
        ):
            outcome = "busy"
            return raw
        return json.dumps({"requestId": uuid.uuid4().hex, "status": "pending", "requestedAt": utc_now_iso()})

    db.merge_setting(ROTATE_SETTING, create_or_reuse)
    return outcome


def rotation_requested(raw: str | None) -> bool:
    """True when the stored rotation row is a request waiting for the leader."""
    return _parse(raw).get("status") == "pending"


def claim_rotation(db: SettingsDb) -> str | None:
    """Leader side: move a pending request to running and return its id, or None."""
    raw = db.get_setting(ROTATE_SETTING)
    row = _parse(raw)
    if row.get("status") != "pending":
        return None
    if not _fresh(row.get("requestedAt"), REQUEST_EXPIRY_SECONDS):
        return None
    claimed = json.dumps({**row, "status": "running"})
    return row.get("requestId") if db.replace_setting_if_equal(ROTATE_SETTING, raw, claimed) == claimed else None


def finish_rotation(db: SettingsDb, request_id: str | None, outcome: str, reason: str | None) -> None:
    """Leader side: record the result of the request it claimed."""

    def done(raw: str | None) -> str:
        row = _parse(raw)
        if row.get("requestId") != request_id:
            return raw or ""
        return json.dumps(
            {**row, "status": "done", "outcome": outcome, "reason": reason, "finishedAt": utc_now_iso()}
        )

    db.merge_setting(ROTATE_SETTING, done)


def request_reconnect(db: SettingsDb) -> None:
    """Ask the leader to reconnect (a healthy connection is kept); repeated requests collapse into one."""
    db.set_setting(RECONNECT_SETTING, json.dumps({"requestId": uuid.uuid4().hex, "requestedAt": utc_now_iso()}))


def claim_reconnect(db: SettingsDb) -> bool:
    """Leader side: consume a fresh reconnect request; a stale one is dropped unserved."""
    raw = db.get_setting(RECONNECT_SETTING)
    if not raw:
        return False
    row = _parse(raw)
    claimed = db.clear_setting_if_equal(RECONNECT_SETTING, raw)
    return claimed and _fresh(row.get("requestedAt"), REQUEST_EXPIRY_SECONDS)
