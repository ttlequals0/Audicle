"""Integrity edges of the multiple-feeds feature: dangling feed ids, NULL feed ids,
per-feed job expiry, a 033 database missing its feed_state row, and book locking."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app import worker
from app.config import get_settings
from app.core import database
from app.services import books, feed_revision, feeds, jobs
from fastapi.testclient import TestClient

from tests.conftest import simple_epub
from tests.test_api_feeds import API, _client, _db, _default_id, _make_feed, _publish, _submit
from tests.test_migration_034 import _KEY, _seed_033


def _upload_book(client: TestClient) -> dict:
    response = client.post(
        f"{API}/upload",
        files={"file": ("a.epub", simple_epub(), "application/epub+zip")},
        data={"split_chapters": "true"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_conflict_with_a_dangling_owner_feed_names_the_default(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        other = _make_feed(client, "Other")
        url = "https://site.test/dangling"
        _publish(env, jobs.compute_episode_id(url), "feed-that-is-gone", url)
        clash = _submit(client, url, feed=other["id"], reprocess=True)
    assert clash.status_code == 409
    assert clash.json()["feed"]["id"] == default_id


def test_book_conflict_with_a_dangling_owner_feed_names_the_default(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        other = _make_feed(client, "Other")
        book = _upload_book(client)
        conn = _db(env)
        conn.execute("UPDATE books SET feed_id = 'feed-that-is-gone'")
        conn.close()
        clash = client.post(
            f"{API}/books/{book['book_id']}/chapters",
            json={"chapters": [1], "feed": other["id"]},
        )
    assert clash.status_code == 409
    assert clash.json()["feed"]["id"] == default_id


def test_deleting_a_book_with_null_feed_id_still_bumps_the_default_feed(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        book = _upload_book(client)
        conn = _db(env)
        chapter = books.get_chapters(conn, book["book_id"])[0]
        conn.close()
        _publish(env, chapter.episode_id, default_id)
        conn = _db(env)
        conn.execute("UPDATE books SET feed_id = NULL")
        before = feed_revision.current(conn, default_id).revision
        conn.close()
        assert client.delete(f"{API}/books/{book['book_id']}").status_code == 204
    conn = _db(env)
    assert feed_revision.current(conn, default_id).revision > before


def _freeze_now(monkeypatch: pytest.MonkeyPatch, fake_now: datetime) -> None:
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now

    monkeypatch.setattr(worker, "datetime", _Frozen)


def _seed_old_job(conn, job_id: str, feed_id: str) -> None:
    conn.execute(
        "INSERT INTO jobs (id, url, episode_id, status, created_at, feed_id) "
        "VALUES (?, 'u', ?, 'done', '2020-01-01T00:00:00Z', ?)",
        (job_id, f"e-{job_id}", feed_id),
    )


def _sweep_and_list_jobs(env: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    hour = get_settings().RETENTION_SWEEP_HOUR_UTC
    _freeze_now(monkeypatch, datetime(2026, 5, 28, hour, 30, tzinfo=UTC))
    assert worker._maybe_run_retention_sweep(get_settings(), None) == "2026-05-28"
    conn = _db(env)
    try:
        return {row["id"] for row in conn.execute("SELECT id FROM jobs")}
    finally:
        conn.close()


def test_keep_forever_feed_keeps_its_jobs_when_default_has_a_window(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _db(env)
    default = feeds.get_default(conn)  # 90-day window from the environment
    keep = feeds.create(conn, get_settings(), title="Keep", retention_days=0)
    _seed_old_job(conn, "j-default", default.id)
    _seed_old_job(conn, "j-keep", keep.id)
    conn.close()
    assert _sweep_and_list_jobs(env, monkeypatch) == {"j-keep"}


def test_feed_window_expires_its_jobs_when_default_keeps_forever(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _db(env)
    default = feeds.get_default(conn)
    feeds.update(conn, default.id, {"retention_days": 0})
    short = feeds.create(conn, get_settings(), title="Short", retention_days=30)
    _seed_old_job(conn, "j-default", default.id)
    _seed_old_job(conn, "j-short", short.id)
    conn.close()
    assert _sweep_and_list_jobs(env, monkeypatch) == {"j-default"}


def test_migration_survives_a_missing_feed_state_row(env: Path) -> None:
    _seed_033(env)
    conn = database.connect(database.db_path(env))
    conn.execute("DELETE FROM feed_state")
    conn.close()
    assert database.run_migrations(env) == ["034_feeds", "035_book_m4b"]
    conn = database.connect(database.db_path(env))
    try:
        default = feeds.get_default(conn)
        identity = feed_revision.current(conn, default.id)
        row = conn.execute(
            "SELECT modified_at, settings_fingerprint, ims_ambiguous FROM feeds WHERE id = ?",
            (default.id,),
        ).fetchone()
    finally:
        conn.close()
    assert identity.revision == 0
    assert row["modified_at"]
    assert row["settings_fingerprint"] == ""
    assert row["ims_ambiguous"] == 0
    assert default.auth_key == _KEY


def test_moving_a_chapter_locks_on_the_book_id(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked: list[str] = []
    original = database.upload_staging_lock

    @contextmanager
    def _recording(data_dir: Path, key: str, *, blocking: bool = True):
        locked.append(key)
        with original(data_dir, key, blocking=blocking) as acquired:
            yield acquired

    monkeypatch.setattr(database, "upload_staging_lock", _recording)
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        book = _upload_book(client)
        conn = _db(env)
        chapter = books.get_chapters(conn, book["book_id"])[0]
        conn.close()
        _publish(env, chapter.episode_id, default_id)
        _publish(env, "plain-episode", default_id)
        locked.clear()
        assert (
            client.patch(f"{API}/episodes/{chapter.episode_id}", json={"feed": feed["id"]}).status_code
            == 200
        )
        assert locked == [book["book_id"]]
        locked.clear()
        assert (
            client.patch(f"{API}/episodes/plain-episode", json={"feed": feed["id"]}).status_code
            == 200
        )
        assert locked == ["plain-episode"]


def test_a_feed_vanishing_mid_request_is_404_not_500(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _gone(*args, **kwargs):
        raise feeds.UnknownFeedError("gone")

    with _client(env) as client:
        feed = _make_feed(client)
        monkeypatch.setattr(feeds, "update", _gone)
        response = client.patch(f"{API}/feeds/{feed['id']}", json={"author": "x"})
    assert response.status_code == 404
