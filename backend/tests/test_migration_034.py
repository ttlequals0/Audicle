from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

import defusedxml.ElementTree as DET
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import feed_revision, runtime_settings, settings_store
from fastapi.testclient import TestClient

_PODCAST_NS = "https://podcastindex.org/namespace/1.0"
_KEY = "a" * 64
_MODIFIED_AT = "2026-05-28T18:00:00.123456+00:00"
_EPOCH = 3
_REVISION = 7
_STORED = {
    "FEED_TITLE": "Renamed Show",
    "FEED_DESCRIPTION": "Seeded description",
    "FEED_AUTH_ENABLED": "true",
    "FEED_AUTH_KEY": _KEY,
    "RETENTION_DAYS": "45",
}


def _migrate_to_033(env: Path) -> None:
    conn = database.connect(database.db_path(env))
    try:
        database._ensure_meta_table(conn)
        old = [(name, fn) for name, fn in database.MIGRATIONS if name < "034"]
        database._apply_pending(conn, old, [])
    finally:
        conn.close()


def _seed_033(env: Path) -> tuple[str, str]:
    """Seed a 033-shaped database; return (old podcast guid, old fingerprint)."""

    _migrate_to_033(env)
    effective = runtime_settings.validated_overlay(get_settings(), _STORED)
    guid = settings_store.derive_podcast_guid(effective.BASE_URL, str(_EPOCH))
    fingerprint = feed_revision.fingerprint(effective)
    conn = database.connect(database.db_path(env))
    try:
        for key, value in _STORED.items():
            conn.execute("INSERT INTO runtime_settings(key, value) VALUES(?, ?)", (key, value))
        conn.execute("INSERT INTO settings(key, value) VALUES('podcast_guid', ?)", (guid,))
        conn.execute("INSERT INTO settings(key, value) VALUES('feed_guid_epoch', ?)", (str(_EPOCH),))
        conn.execute(
            "UPDATE feed_state SET revision=?, modified_at=?, settings_fingerprint=?, "
            "ims_ambiguous=0 WHERE id=1",
            (_REVISION, _MODIFIED_AT, fingerprint),
        )
        conn.execute(
            "INSERT INTO jobs(id, url, episode_id, status) VALUES('j1','https://x.test/1','ep1','done')"
        )
        for ep_id, url, token in (("ep1", "https://x.test/1", "tok1"), ("ep2", "https://x.test/2", "tok2")):
            conn.execute(
                "INSERT INTO episodes(id, original_url, title, audio_path, audio_size_bytes, "
                "pub_date, updated_at, generation_token, audio_generation_token, "
                "guid_generation_token) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    ep_id, url, f"Title {ep_id}", f"/data/media/{ep_id}.mp3", 1000,
                    "2026-05-28T17:00:00Z", "2026-05-28T17:00:00Z", token, token, token,
                ),
            )
        conn.execute(
            "INSERT INTO books(id, source_uri, filename, format, season_number) "
            "VALUES('b1','upload://h/b.epub','b.epub','epub',1)"
        )
    finally:
        conn.close()
    return guid, fingerprint


def test_migration_keeps_feed_identity_and_validators(env: Path) -> None:
    guid, fingerprint = _seed_033(env)
    modified = datetime.fromisoformat(_MODIFIED_AT).astimezone(UTC)
    old_etag_input = f"{_REVISION}:{modified.isoformat()}:{fingerprint}"
    expected_etag = f'"{hashlib.sha256(old_etag_input.encode()).hexdigest()[:32]}"'
    old_slug = "renamed_show"

    assert database.run_migrations(env) == ["034_feeds", "035_book_m4b", "036_service_events"]

    with TestClient(create_app()) as client:
        response = client.get(f"/rss/{old_slug}.xml?key={_KEY}")
        revalidated = client.get(
            f"/rss/{old_slug}.xml?key={_KEY}", headers={"If-None-Match": expected_etag}
        )
        unkeyed = client.get(f"/rss/{old_slug}.xml")

    assert response.status_code == 200
    assert response.headers["etag"] == expected_etag
    assert response.headers["last-modified"] == format_datetime(modified, usegmt=True)
    assert revalidated.status_code == 304
    assert unkeyed.status_code == 401
    root = DET.fromstring(response.content)
    assert root.find(f"channel/{{{_PODCAST_NS}}}guid").text == guid
    assert root.find("channel/title").text == "Renamed Show"
    assert root.find("channel/description").text == "Seeded description"
    item_guids = sorted(g.text for g in root.findall("channel/item/guid"))
    assert item_guids == [f"ep1-{_EPOCH}-vtok1", f"ep2-{_EPOCH}-vtok2"]
    self_link = root.find("channel/{http://www.w3.org/2005/Atom}link[@rel='self']")
    assert self_link.get("href") == f"{get_settings().BASE_URL}/rss/{old_slug}.xml?key={_KEY}"


def test_migration_moves_state_and_tags_every_row(env: Path) -> None:
    guid, fingerprint = _seed_033(env)
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        rows = conn.execute("SELECT * FROM feeds").fetchall()
        assert len(rows) == 1
        feed = rows[0]
        assert feed["is_default"] == 1
        assert feed["title"] == "Renamed Show"
        assert feed["slug"] == "renamed_show"
        assert feed["description"] == "Seeded description"
        assert feed["author"] == "Test Author"
        assert feed["auth_enabled"] == 1
        assert feed["auth_key"] == _KEY
        assert feed["retention_days"] == 45
        assert feed["artwork_version"] is None
        assert feed["podcast_guid"] == guid
        assert feed["guid_epoch"] == _EPOCH
        assert feed["revision"] == _REVISION
        assert feed["modified_at"] == _MODIFIED_AT
        assert feed["settings_fingerprint"] == fingerprint
        for table, count in (("episodes", 2), ("jobs", 1), ("books", 1)):
            tagged = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE feed_id = ?", (feed["id"],)
            ).fetchone()[0]
            assert tagged == count
        assert conn.execute("SELECT COUNT(*) FROM feed_host_rules").fetchone()[0] == 0
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "feed_state" not in tables
        leftover = {r["key"] for r in conn.execute("SELECT key FROM runtime_settings")}
        assert not leftover & runtime_settings.FEED_BACKED_KEYS
        assert settings_store.get(conn, "podcast_guid") is None
        assert settings_store.get(conn, "feed_guid_epoch") is None
    finally:
        conn.close()


def test_migration_on_empty_database_seeds_default_feed_from_environment(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        feed = conn.execute("SELECT * FROM feeds WHERE is_default = 1").fetchone()
        assert feed["title"] == "Test Feed"
        assert feed["slug"] == "test_feed"
        assert feed["auth_enabled"] is None
        assert feed["auth_key"] == ""
        assert feed["retention_days"] == 90
        assert feed["revision"] == 0
        assert feed["podcast_guid"] == settings_store.derive_podcast_guid(get_settings().BASE_URL)
    finally:
        conn.close()


def _seed_with_extra(env: Path, extra: dict[str, str]) -> None:
    _seed_033(env)
    conn = database.connect(database.db_path(env))
    try:
        for key, value in extra.items():
            conn.execute(
                "INSERT OR REPLACE INTO runtime_settings(key, value) VALUES(?, ?)", (key, value)
            )
    finally:
        conn.close()


def test_invalid_unrelated_stored_value_does_not_stop_migration(env: Path) -> None:
    _seed_with_extra(env, {"MP3_BITRATE": "not-a-number", "UPLOAD_MAX_MB": "-5"})
    assert database.run_migrations(env) == ["034_feeds", "035_book_m4b", "036_service_events"]
    conn = database.connect(database.db_path(env))
    try:
        feed = conn.execute("SELECT * FROM feeds WHERE is_default = 1").fetchone()
        assert feed["title"] == "Renamed Show"
        assert feed["retention_days"] == 45
        kept = {r["key"] for r in conn.execute("SELECT key FROM runtime_settings")}
        assert {"MP3_BITRATE", "UPLOAD_MAX_MB"} <= kept
    finally:
        conn.close()


def test_invalid_stored_retention_falls_back_to_env(env: Path, caplog) -> None:
    _seed_with_extra(env, {"RETENTION_DAYS": "-9"})
    with caplog.at_level("WARNING", logger="app.core.database"):
        database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        feed = conn.execute("SELECT * FROM feeds WHERE is_default = 1").fetchone()
        assert feed["retention_days"] == get_settings().RETENTION_DAYS
        assert feed["title"] == "Renamed Show"
    finally:
        conn.close()
    records = [r for r in caplog.records if getattr(r, "event", "") == "feed_migration_setting_fallback"]
    assert [r.key for r in records] == ["RETENTION_DAYS"]
    assert "-9" not in caplog.text


def test_migration_leaves_auth_unset_without_stored_override(env: Path) -> None:
    _migrate_to_033(env)
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        feed = conn.execute("SELECT auth_enabled, auth_key FROM feeds WHERE is_default = 1").fetchone()
        assert feed["auth_enabled"] is None
        assert feed["auth_key"] == ""
    finally:
        conn.close()
