"""First-run setup progress, derived from real state.

Step flags are never stored except the operator's feed-access choice. A
fresh install is "started" when its first password is set through the
guarded route; an install that already had a password when this code first
ran has no marker and reads as complete.
"""

from __future__ import annotations

import sqlite3

from app.config import Settings
from app.services import auth, llm, settings_store, voices

SETUP_COMPLETED_KEY = "setup_completed"
FEED_ACCESS_KEY = "setup_feed_access"
KEY_ACKNOWLEDGED_KEY = "encryption_key_acknowledged"
FEED_ACCESS_CHOICES = ("culvert", "own_address", "local_only")


def mark_complete(conn: sqlite3.Connection) -> None:
    settings_store.set_(conn, SETUP_COMPLETED_KEY, "1")


def set_feed_access(conn: sqlite3.Connection, choice: str) -> None:
    settings_store.set_without_commit(conn, FEED_ACCESS_KEY, choice)


def acknowledge_key(conn: sqlite3.Connection) -> None:
    settings_store.set_(conn, KEY_ACKNOWLEDGED_KEY, "1")


def key_acknowledged(conn: sqlite3.Connection) -> bool:
    return settings_store.get(conn, KEY_ACKNOWLEDGED_KEY) == "1"


def is_complete(conn: sqlite3.Connection, password_set: bool | None = None) -> bool:
    """Complete when finished explicitly (with or without a password), or when a
    password predates the setup flow."""

    if settings_store.get(conn, SETUP_COMPLETED_KEY):
        return True
    if password_set is None:
        password_set = auth.is_password_set(conn)
    return password_set and not settings_store.get(conn, settings_store.SETUP_STARTED_KEY)


def steps(conn: sqlite3.Connection, settings: Settings, password_set: bool) -> dict[str, bool]:
    """Each flag from live state; ``settings`` is the runtime-overlaid view."""

    packaged_title = Settings.model_fields["FEED_TITLE"].default
    return {
        "password": password_set,
        "ai_provider": llm.is_configured(settings),
        # Stricter than voices.is_ready: a local clip also needs a name.
        "voice": settings.TTS_BACKEND == "openai-api" or voices.has_named_slot(conn),
        # Changed from the packaged title, or an author saved: the operator touched the feed.
        "feed": settings.FEED_TITLE.strip() != packaged_title or bool(settings.FEED_AUTHOR.strip()),
        "feed_access": settings_store.get(conn, FEED_ACCESS_KEY) in FEED_ACCESS_CHOICES,
    }


def needs_setup(conn: sqlite3.Connection, settings: Settings, password_set: bool, complete: bool) -> bool:
    """A fresh install the app sends to /setup: unfinished, no password, and no step touched.

    An open-mode install already configured (provider, voice or feed) is left alone.
    """

    if complete or password_set:
        return False
    done = steps(conn, settings, password_set)
    # Any clip counts as touched, named or not, so an existing open install is not sent to setup.
    return not (done["ai_provider"] or voices.is_ready(settings) or done["feed"])
