from __future__ import annotations

import uuid
from pathlib import Path

from app.core import database
from app.services import settings_store


def _open(env: Path):
    database.run_migrations(env)
    return database.connect(database.db_path(env))


def test_get_returns_none_for_unknown_key(env: Path) -> None:
    conn = _open(env)
    try:
        assert settings_store.get(conn, "missing") is None
    finally:
        conn.close()


def test_set_then_get_round_trips(env: Path) -> None:
    conn = _open(env)
    try:
        settings_store.set_(conn, "foo", "bar")
        assert settings_store.get(conn, "foo") == "bar"
    finally:
        conn.close()


def test_set_upserts_on_existing_key(env: Path) -> None:
    conn = _open(env)
    try:
        settings_store.set_(conn, "foo", "first")
        settings_store.set_(conn, "foo", "second")
        assert settings_store.get(conn, "foo") == "second"
    finally:
        conn.close()


def test_get_or_init_session_secret_persists_first_call(env: Path) -> None:
    conn = _open(env)
    try:
        first = settings_store.get_or_init_session_secret(conn)
        second = settings_store.get_or_init_session_secret(conn)
        assert first == second
        assert settings_store.get(conn, settings_store.SESSION_SECRET_KEY_NAME) == first
    finally:
        conn.close()


def test_get_or_init_session_secret_converges_across_connections(env: Path) -> None:
    """Two separate connections (the cross-process worker case) must converge on
    a single persisted secret -- the INSERT OR IGNORE makes init first-writer-
    wins instead of last-writer-overwrites."""

    database.run_migrations(env)
    conn_a = database.connect(database.db_path(env))
    conn_b = database.connect(database.db_path(env))
    try:
        secret_a = settings_store.get_or_init_session_secret(conn_a)
        secret_b = settings_store.get_or_init_session_secret(conn_b)
        assert secret_a == secret_b
    finally:
        conn_a.close()
        conn_b.close()


def test_get_or_init_session_secret_never_overwrites_existing(env: Path) -> None:
    conn = _open(env)
    try:
        settings_store.set_(conn, settings_store.SESSION_SECRET_KEY_NAME, "pre-existing")
        assert settings_store.get_or_init_session_secret(conn) == "pre-existing"
    finally:
        conn.close()


def test_derive_podcast_guid_is_uuid5_of_pc2_namespace() -> None:
    """The Podcasting 2.0 spec mandates UUIDv5 over the PC2 namespace
    ``ead4c236-bf58-58c6-a2c6-a6b28d128cb6`` with the scheme stripped and
    trailing slash removed. Any other derivation produces a value no other
    PC2-aware tool will agree with."""

    pc2_ns = uuid.UUID("ead4c236-bf58-58c6-a2c6-a6b28d128cb6")
    derived = str(uuid.uuid5(pc2_ns, "feed.example.test"))
    assert settings_store.derive_podcast_guid("https://feed.example.test/") == derived


def test_derive_podcast_guid_is_stable_and_salt_changes_it() -> None:
    base = "https://feed.example.test"
    assert settings_store.derive_podcast_guid(base) == settings_store.derive_podcast_guid(base)
    salted = settings_store.derive_podcast_guid(base, "2")
    assert salted != settings_store.derive_podcast_guid(base)
    pc2_ns = uuid.UUID("ead4c236-bf58-58c6-a2c6-a6b28d128cb6")
    assert salted == str(uuid.uuid5(pc2_ns, "feed.example.test#2"))


def test_canonical_feed_url_strips_scheme_and_trailing_slash() -> None:
    assert settings_store._canonical_feed_url("https://feed.example.test/") == "feed.example.test"
    assert (
        settings_store._canonical_feed_url("http://feed.example.test/path/")
        == "feed.example.test/path"
    )
    assert settings_store._canonical_feed_url("https://feed.example.test") == "feed.example.test"
