from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import Settings

_FEED_FIELDS = (
    "BASE_URL",
    "FEED_TITLE",
    "FEED_DESCRIPTION",
    "FEED_AUTHOR",
    "FEED_EMAIL",
    "FEED_LANGUAGE",
    "FEED_CATEGORY",
    "FEED_EXPLICIT",
    "FEED_ARTWORK_URL",
    "FEED_AUTH_ENABLED",
    "FEED_AUTH_KEY",
    "DEFAULT_ARTWORK_URL",
)


@dataclass(frozen=True)
class FeedIdentity:
    revision: int
    modified_at: datetime
    settings_fingerprint: str
    ims_ambiguous: bool


def _modification_state(conn: sqlite3.Connection, feed_id: str) -> tuple[str, int]:
    row = conn.execute(
        "SELECT revision, modified_at FROM feeds WHERE id=?", (feed_id,)
    ).fetchone()
    now = datetime.now(UTC)
    if row is not None:
        previous = datetime.fromisoformat(row["modified_at"]).astimezone(UTC)
        ambiguous = int(
            int(row["revision"]) > 0
            and now.replace(microsecond=0) <= previous.replace(microsecond=0)
        )
    else:
        ambiguous = 0
    return now.isoformat(timespec="microseconds"), ambiguous


def fingerprint(settings: Settings) -> str:
    return hashlib.sha256(
        json.dumps(
            {field: getattr(settings, field) for field in _FEED_FIELDS},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()


def bump(conn: sqlite3.Connection, feed_id: str, settings: Settings | None = None) -> None:
    modified_at, ambiguous = _modification_state(conn, feed_id)
    if settings is None:
        conn.execute(
            "UPDATE feeds SET revision=revision+1, modified_at=?, ims_ambiguous=? WHERE id=?",
            (modified_at, ambiguous, feed_id),
        )
    else:
        conn.execute(
            "UPDATE feeds SET revision=revision+1, modified_at=?, settings_fingerprint=?, "
            "ims_ambiguous=? WHERE id=?",
            (modified_at, fingerprint(settings), ambiguous, feed_id),
        )


def bump_with_inheritors(
    conn: sqlite3.Connection,
    feed_id: str,
    settings: Settings | None = None,
    *,
    inheritors: bool = True,
) -> None:
    """Bump a feed; ``inheritors`` also bumps every other feed, which inherit from the
    default feed, so pass it only when the default feed changed."""

    bump(conn, feed_id, settings)
    if inheritors:
        bump_all(conn, skip=feed_id)


def bump_all(
    conn: sqlite3.Connection, *, skip: str | None = None, where: str | None = None
) -> None:
    """Bump every feed but ``skip``, or only those matching the SQL condition ``where``.

    Each one's stale fingerprint is refreshed on its next request."""

    condition = f" AND ({where})" if where else ""
    for row in conn.execute(
        f"SELECT id FROM feeds WHERE id IS NOT ?{condition}", (skip,)
    ).fetchall():
        bump(conn, row["id"])


def identity(conn: sqlite3.Connection, feed_id: str, settings: Settings) -> FeedIdentity:
    fingerprint_value = fingerprint(settings)
    existing = current(conn, feed_id)
    if existing.settings_fingerprint == fingerprint_value:
        return existing
    modified_at, ambiguous = _modification_state(conn, feed_id)
    if not existing.settings_fingerprint:
        ambiguous = 0
    conn.execute(
        "UPDATE feeds SET revision=revision+1, modified_at=?, settings_fingerprint=?, "
        "ims_ambiguous=? WHERE id=? AND settings_fingerprint<>?",
        (modified_at, fingerprint_value, ambiguous, feed_id, fingerprint_value),
    )
    return current(conn, feed_id)


def current(conn: sqlite3.Connection, feed_id: str) -> FeedIdentity:
    row = conn.execute(
        "SELECT revision, modified_at, settings_fingerprint, ims_ambiguous FROM feeds WHERE id=?",
        (feed_id,),
    ).fetchone()
    return FeedIdentity(
        revision=int(row["revision"]),
        modified_at=datetime.fromisoformat(row["modified_at"]).astimezone(UTC),
        settings_fingerprint=str(row["settings_fingerprint"]),
        ims_ambiguous=bool(row["ims_ambiguous"]),
    )
