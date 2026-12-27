from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from app import worker
from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import (
    auth,
    books,
    episodes,
    feed_auth,
    feed_revision,
    feeds,
    jobs,
    retention,
    runtime_settings,
    settings_store,
)
from app.services.book_chapters import DetectedBook, DetectedChapter
from fastapi.testclient import TestClient

_PODCAST_NS = "https://podcastindex.org/namespace/1.0"
_SAMPLES: dict[str, object] = {
    "description": "Own description",
    "author": "Own Author",
    "email": "own@example.test",
    "language": "de-de",
    "category": "Technology",
    "artwork_url": "https://audifeed.example.test/own.png",
    "explicit": True,
    "auth_enabled": True,
    "retention_days": 7,
}


def _freeze_now(monkeypatch: pytest.MonkeyPatch, fake_now: datetime) -> None:
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now

    monkeypatch.setattr(worker, "datetime", _Frozen)


def _conn(env: Path) -> sqlite3.Connection:
    database.run_migrations(env)
    return database.connect(database.db_path(env))


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _second_feed(conn: sqlite3.Connection, title: str = "Second Show", **fields) -> feeds.Feed:
    return feeds.create(conn, get_settings(), title=title, **fields)


def _seed_episode(
    env: Path, episode_id: str, feed_id: str, *, pub_date: str = "2026-05-28T18:00:00Z"
) -> Path:
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / f"{episode_id}.mp3").write_bytes(b"ID3fake")
    (media / f"{episode_id}.jpg").write_bytes(b"\xff\xd8\xff")
    conn = database.connect(database.db_path(env))
    try:
        episodes.upsert(
            conn,
            id=episode_id,
            job_id=None,
            original_url=f"https://example.test/{episode_id}",
            title=f"Title {episode_id}",
            author="Author",
            audio_path=str(media / f"{episode_id}.mp3"),
            artwork_path=str(media / f"{episode_id}.jpg"),
            transcript_vtt="WEBVTT\n\n1\n00:00:00.000 --> 00:00:01.000\nhi\n",
            duration_secs=10,
            cleaned_text="Some cleaned text.",
        )
        conn.execute(
            "UPDATE episodes SET feed_id=?, pub_date=? WHERE id=?", (feed_id, pub_date, episode_id)
        )
        conn.commit()
    finally:
        conn.close()
    return media


# --- resolver --------------------------------------------------------------


def test_new_feed_inherits_every_field_from_default(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    feed = _second_feed(conn)
    resolved = feeds.effective(feed, default)
    for field in feeds.INHERITABLE:
        assert getattr(feed, field) is None
        assert getattr(resolved, field) == getattr(feeds.effective(default, default), field)
    settings = feeds.as_settings(get_settings(), feed, default)
    assert settings.FEED_TITLE == "Second Show"
    assert default.description == settings.FEED_DESCRIPTION
    assert default.retention_days == settings.RETENTION_DAYS
    assert feed.auth_key == settings.FEED_AUTH_KEY
    assert feed.auth_key != default.auth_key


@pytest.mark.parametrize("field", feeds.INHERITABLE)
def test_override_then_reset_returns_to_inherit(env: Path, field: str) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    feed = _second_feed(conn)
    value = _SAMPLES[field]

    overridden = feeds.update(conn, feed.id, {field: value})
    assert getattr(overridden, field) == value
    assert getattr(feeds.effective(overridden, default), field) == value

    reset = feeds.update(conn, feed.id, {field: None})
    assert getattr(reset, field) is None
    resolved_default = feeds.effective(default, default)
    assert getattr(feeds.effective(reset, default), field) == getattr(resolved_default, field)


def test_inherited_value_follows_default_changes(env: Path) -> None:
    conn = _conn(env)
    feed = _second_feed(conn)
    feeds.update(conn, feeds.get_default(conn).id, {"description": "New default text"})
    default = feeds.get_default(conn)
    assert feeds.effective(feed, default).description == "New default text"


def test_default_feed_field_reset_falls_back_to_environment(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    feeds.update(conn, default.id, {"description": "Changed"})
    reset = feeds.update(conn, default.id, {"description": None})
    assert reset.description == get_settings().FEED_DESCRIPTION


def test_auth_key_is_never_accepted_from_a_caller(env: Path) -> None:
    conn = _conn(env)
    feed = _second_feed(conn)
    with pytest.raises(feeds.InvalidFeedValueError):
        feeds.update(conn, feed.id, {"auth_key": "b" * 64})
    with pytest.raises(feeds.InvalidFeedValueError):
        _second_feed(conn, "Other", auth_key="b" * 64)


def test_regenerate_key_changes_only_that_feed(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    feed = _second_feed(conn)
    new_key = feeds.regenerate_key(conn, feed.id)
    assert feed_auth.KEY_RE.fullmatch(new_key)
    assert feeds.get(conn, feed.id).auth_key == new_key != feed.auth_key
    assert feeds.get_default(conn).auth_key == default.auth_key


@pytest.mark.parametrize("days", [-1, 100_001])
def test_retention_days_bounds(env: Path, days: int) -> None:
    conn = _conn(env)
    with pytest.raises(feeds.InvalidFeedValueError):
        _second_feed(conn, retention_days=days)


def test_title_must_not_be_blank(env: Path) -> None:
    conn = _conn(env)
    with pytest.raises(feeds.InvalidFeedValueError):
        _second_feed(conn, "   ")
    with pytest.raises(feeds.InvalidFeedValueError):
        feeds.update(conn, feeds.get_default(conn).id, {"title": ""})


def test_lookup_by_id_slug_and_ref_and_listing_order(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn, "Alpha Show")
    assert feeds.get(conn, second.id) == second
    assert feeds.get_by_slug(conn, "alpha_show") == second
    assert feeds.get_by_ref(conn, second.id) == second
    assert feeds.get_by_ref(conn, "alpha_show") == second
    assert feeds.get_by_ref(conn, "nope") is None
    assert [f.id for f in feeds.list_feeds(conn)] == [default.id, second.id]


# --- new rows ---------------------------------------------------------------


def test_new_job_episode_and_book_get_the_default_feed_id(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    job = jobs.create_job(conn, "https://example.test/new").job
    book = books.create_book(
        conn,
        source_uri="upload://x/x.epub",
        filename="x.epub",
        detected=DetectedBook(
            format="epub",
            title="B",
            author=None,
            cover=None,
            chapters=[
                DetectedChapter(
                    idx=1,
                    title="One",
                    locator={"start": 1},
                    word_count=1,
                    char_count=1,
                    default_selected=True,
                    selectable=True,
                )
            ],
        ),
        has_cover=False,
    )
    episode = episodes.upsert(
        conn,
        id="newep",
        job_id=job.id,
        original_url="https://example.test/new",
        title="T",
        author="A",
        audio_path="/data/media/newep.mp3",
        artwork_path=None,
        transcript_vtt=None,
        duration_secs=1,
    )
    assert conn.execute("SELECT feed_id FROM jobs WHERE id = ?", (job.id,)).fetchone()[0] == default.id
    assert book.feed_id == default.id
    assert episode.feed_id == default.id


def test_reprocess_keeps_the_episodes_feed(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    conn.close()
    _seed_episode(env, "stay", second.id)
    conn = database.connect(database.db_path(env))
    again = episodes.upsert(
        conn,
        id="stay",
        job_id=None,
        original_url="https://example.test/stay",
        title="T2",
        author="A",
        audio_path="/data/media/stay.mp3",
        artwork_path=None,
        transcript_vtt=None,
        duration_secs=1,
    )
    assert again.feed_id == second.id


# --- guids -----------------------------------------------------------------


def test_new_feed_guid_is_salted_with_feed_id(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    feed = _second_feed(conn)
    base = get_settings().BASE_URL
    assert feed.podcast_guid == settings_store.derive_podcast_guid(base, f"feed:{feed.id}")
    assert feed.podcast_guid != default.podcast_guid


def test_rotate_guids_uses_legacy_formula_for_default_only(env: Path) -> None:
    conn = _conn(env)
    base = get_settings().BASE_URL
    default = feeds.get_default(conn)
    feed = _second_feed(conn)

    guid, epoch = feeds.rotate_guids(conn, default, base)
    assert (guid, epoch) == (settings_store.derive_podcast_guid(base, "1"), 1)
    guid, epoch = feeds.rotate_guids(conn, feed, base)
    assert (guid, epoch) == (settings_store.derive_podcast_guid(base, f"feed:{feed.id}#1"), 1)
    assert feeds.get(conn, feed.id).guid_epoch == 1
    assert feeds.get_default(conn).guid_epoch == 1


# --- routing ---------------------------------------------------------------


def test_slug_collision_raises_on_create_and_rename(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    _second_feed(conn, "Second Show")
    with pytest.raises(feeds.SlugConflictError):
        _second_feed(conn, "second  SHOW!")
    third = _second_feed(conn, "Third Show")
    with pytest.raises(feeds.SlugConflictError):
        feeds.update(conn, third.id, {"title": "Second Show"})
    with pytest.raises(feeds.SlugConflictError):
        feeds.update(conn, default.id, {"title": "Second Show"})
    assert feeds.get(conn, third.id).slug == "third_show"


def test_rename_recomputes_slug_and_old_url_404s(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    conn.close()
    with _client(env) as client:
        assert client.get("/rss/second_show.xml").status_code == 200
        conn = database.connect(database.db_path(env))
        feeds.update(conn, second.id, {"title": "Renamed Second"})
        conn.close()
        assert client.get("/rss/second_show.xml").status_code == 404
        assert client.get("/rss/renamed_second.xml").status_code == 200


def test_each_slug_serves_only_its_own_episodes(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn)
    conn.close()
    _seed_episode(env, "ep-default", default.id)
    _seed_episode(env, "ep-second", second.id)
    with _client(env) as client:
        default_xml = client.get("/rss/test_feed.xml")
        second_xml = client.get("/rss/second_show.xml")
        assert client.get("/rss/unknown.xml").status_code == 404
    default_root = DET.fromstring(default_xml.content)
    second_root = DET.fromstring(second_xml.content)
    assert [g.text.split("-v")[0] for g in default_root.findall("channel/item/guid")] == [
        "ep-default"
    ]
    assert [g.text.split("-v")[0] for g in second_root.findall("channel/item/guid")] == [
        "ep-second"
    ]
    assert second_root.find("channel/title").text == "Second Show"
    assert second_root.find(f"channel/{{{_PODCAST_NS}}}guid").text == second.podcast_guid
    assert default_xml.headers["etag"] != second_xml.headers["etag"]


def test_second_feed_inherits_default_metadata_and_overrides(env: Path) -> None:
    conn = _conn(env)
    _second_feed(conn, description="Second desc")
    conn.close()
    with _client(env) as client:
        root = DET.fromstring(client.get("/rss/second_show.xml").content)
    assert root.find("channel/description").text == "Second desc"
    author = root.find("channel/{http://www.itunes.com/dtds/podcast-1.0.dtd}author")
    assert author.text == "Test Author"


def test_feed_environment_values_only_seed_the_default_feed(env: Path, monkeypatch) -> None:
    _client(env)  # first start: the migration seeds the default feed from the environment
    monkeypatch.setenv("FEED_DESCRIPTION", "Changed through the environment")
    monkeypatch.setenv("RETENTION_DAYS", "11")
    get_settings.cache_clear()
    with _client(env) as client:
        root = DET.fromstring(client.get("/rss/test_feed.xml").content)
    assert root.find("channel/description").text == "Test description"
    conn = database.connect(database.db_path(env))
    try:
        assert feeds.get_default(conn).retention_days == 90
    finally:
        conn.close()


def test_editing_default_changes_inheriting_feed_etag(env: Path) -> None:
    conn = _conn(env)
    _second_feed(conn)
    conn.close()
    with _client(env) as client:
        first = client.get("/rss/second_show.xml")
        assert client.put("/api/v1/settings", json={"FEED_AUTHOR": "New Author"}).status_code == 200
        refreshed = client.get("/rss/second_show.xml", headers={"If-None-Match": first.headers["etag"]})
    assert refreshed.status_code == 200
    assert refreshed.headers["etag"] != first.headers["etag"]


# --- per-feed auth ---------------------------------------------------------


def _auth_setup(env: Path) -> tuple[str, str]:
    """Default feed open, second feed keyed; one episode in each. Returns (key, default key)."""

    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn, auth_enabled=True)
    conn.close()
    _seed_episode(env, "epdef", default.id)
    _seed_episode(env, "epsec", second.id)
    return second.auth_key, default.auth_key


def test_per_feed_key_on_rss_and_every_media_type(env: Path) -> None:
    key, _ = _auth_setup(env)
    with _client(env) as client:
        assert client.get("/rss/test_feed.xml").status_code == 200  # default is open
        assert client.get("/rss/second_show.xml").status_code == 401
        assert client.get(f"/rss/second_show.xml?key={key}").status_code == 200
        for path in ("mp3", "vtt", "txt"):
            assert client.get(f"/media/epsec.{path}").status_code == 401
            assert client.get(f"/media/epsec.{path}?key={key}").status_code == 200
        assert client.get("/media/epsec.jpg").status_code == 401
        assert client.get(f"/media/epsec-{key}.jpg").status_code == 200
        # The open feed's media needs nothing.
        assert client.get("/media/epdef.mp3").status_code == 200


def test_one_feeds_key_is_refused_on_another_feed(env: Path) -> None:
    key, _ = _auth_setup(env)
    conn = database.connect(database.db_path(env))
    third = _second_feed(conn, "Third Show", auth_enabled=True)
    conn.close()
    _seed_episode(env, "epthird", third.id)
    with _client(env) as client:
        assert client.get(f"/rss/third_show.xml?key={key}").status_code == 401
        assert client.get(f"/media/epthird.mp3?key={key}").status_code == 401
        assert client.get(f"/media/epthird-{key}.jpg").status_code == 401
        assert client.get(f"/rss/third_show.xml?key={third.auth_key}").status_code == 200
        assert client.get(f"/media/epsec.mp3?key={third.auth_key}").status_code == 401


def test_default_cover_accepts_any_feeds_key_when_some_feed_has_auth(env: Path) -> None:
    key, _ = _auth_setup(env)
    media = media_dir(get_settings())
    (media / "default.jpg").write_bytes(b"\xff\xd8\xffDEFAULT")
    with _client(env) as client:
        assert client.get("/media/default.jpg").status_code == 401
        assert client.get(f"/media/default-{'b' * 64}.jpg").status_code == 401
        assert client.get(f"/media/default-{key}.jpg").status_code == 200


def test_default_cover_is_open_when_no_feed_has_auth(env: Path) -> None:
    conn = _conn(env)
    _second_feed(conn)
    conn.close()
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / "default.jpg").write_bytes(b"\xff\xd8\xffDEFAULT")
    with _client(env) as client:
        assert client.get("/media/default.jpg").status_code == 200


def test_unknown_ids_cannot_be_probed_while_any_feed_has_auth(env: Path) -> None:
    key, _ = _auth_setup(env)
    with _client(env) as client:
        assert client.get("/media/nosuchep.mp3").status_code == 401
        assert client.get("/rss/no_such_feed.xml").status_code == 401
        assert client.get(f"/media/nosuchep.mp3?key={key}").status_code == 404
        assert client.get(f"/rss/no_such_feed.xml?key={key}").status_code == 404


def test_unknown_ids_404_when_no_feed_has_auth(env: Path) -> None:
    with _client(env) as client:
        assert client.get("/media/nosuchep.mp3").status_code == 404
        assert client.get("/rss/no_such_feed.xml").status_code == 404


def test_admin_session_is_exempt_from_every_feed_key(env: Path) -> None:
    _auth_setup(env)
    conn = database.connect(database.db_path(env))
    auth.set_password(conn, "s3cret-pass")
    conn.close()
    with _client(env) as client:
        assert client.get("/media/epsec.mp3").status_code == 401
        client.post("/api/v1/auth/login", json={"password": "s3cret-pass"})
        assert client.get("/media/epsec.mp3").status_code == 200
        assert client.get("/rss/second_show.xml").status_code == 200


def test_effective_auth_inherits_enabled_but_not_the_key(env: Path) -> None:
    conn = _conn(env)
    runtime_settings.set_value(conn, "FEED_AUTH_KEY", "a" * 64)
    runtime_settings.set_value(conn, "FEED_AUTH_ENABLED", True)
    inheriting = _second_feed(conn)
    enabled, key = feeds.effective_auth(inheriting, feeds.get_default(conn))
    assert enabled is True
    assert key == inheriting.auth_key != "a" * 64
    opted_out = _second_feed(conn, "Opted Out", auth_enabled=False)
    assert feeds.effective_auth(opted_out, feeds.get_default(conn))[0] is False


# --- revision --------------------------------------------------------------


def test_revision_is_tracked_per_feed(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn)
    before = feed_revision.current(conn, second.id).revision
    feed_revision.bump(conn, default.id)
    assert feed_revision.current(conn, second.id).revision == before
    assert feed_revision.current(conn, default.id).revision == 1
    feed_revision.bump_all(conn)
    assert feed_revision.current(conn, second.id).revision == before + 1
    assert feed_revision.current(conn, default.id).revision == 2


def test_publishing_an_episode_bumps_only_its_feed(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    default = feeds.get_default(conn)
    default_before = feed_revision.current(conn, default.id).revision
    second_before = feed_revision.current(conn, second.id).revision
    conn.close()
    _seed_episode(env, "epnew", default.id)
    conn = database.connect(database.db_path(env))
    try:
        assert feed_revision.current(conn, default.id).revision > default_before
        assert feed_revision.current(conn, second.id).revision == second_before
    finally:
        conn.close()


# --- retention -------------------------------------------------------------


def test_purge_older_than_with_feed_id_only_touches_that_feed(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn)
    conn.close()
    media = _seed_episode(env, "old-default", default.id, pub_date="2020-01-01T00:00:00Z")
    _seed_episode(env, "old-second", second.id, pub_date="2020-01-01T00:00:00Z")

    result = retention.purge_older_than(get_settings(), 30, feed_id=second.id)

    assert result.episode_ids == ("old-second",)
    assert not (media / "old-second.mp3").exists()
    assert (media / "old-default.mp3").exists()
    conn = database.connect(database.db_path(env))
    assert episodes.get_by_id(conn, "old-default") is not None
    assert feed_revision.current(conn, second.id).revision >= 1


def _days_ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_worker_sweep_uses_each_feeds_own_window(env: Path, monkeypatch) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)  # 90-day window from the environment
    short = _second_feed(conn, "Short", retention_days=30)
    inherits = _second_feed(conn, "Inherits")
    keep = _second_feed(conn, "Keep Forever", retention_days=0)
    conn.close()
    named = {"default": default, "short": short, "inherits": inherits, "keep": keep}
    for name, feed in named.items():
        _seed_episode(env, f"mid-{name}", feed.id, pub_date=_days_ago(60))
        _seed_episode(env, f"old-{name}", feed.id, pub_date=_days_ago(120))
    hour = get_settings().RETENTION_SWEEP_HOUR_UTC
    _freeze_now(monkeypatch, datetime(2026, 5, 28, hour, 30, tzinfo=UTC))

    assert worker._maybe_run_retention_sweep(get_settings(), None) == "2026-05-28"

    conn = database.connect(database.db_path(env))
    try:
        remaining = {
            e.id for e in episodes.list_published(conn)
        }
    finally:
        conn.close()
    assert remaining == {"mid-default", "mid-inherits", "mid-keep", "old-keep"}


# --- delete ----------------------------------------------------------------


def test_delete_removes_rows_files_books_jobs_and_rules(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    second = _second_feed(conn)
    conn.execute(
        "INSERT INTO feed_host_rules(host, feed_id) VALUES('example.test', ?)", (second.id,)
    )
    conn.execute(
        "INSERT INTO books(id, source_uri, filename, format, season_number, feed_id) "
        "VALUES('bk','upload://h/b.epub','b.epub','epub',1,?)",
        (second.id,),
    )
    conn.execute(
        "INSERT INTO jobs(id, url, episode_id, status, feed_id) "
        "VALUES('jdone','https://x.test/j','jdone','failed',?)",
        (second.id,),
    )
    conn.commit()
    conn.close()
    media = _seed_episode(env, "gone", second.id)
    _seed_episode(env, "stays", default.id)

    conn = database.connect(database.db_path(env))
    feeds.delete(conn, get_settings(), second.id)

    assert feeds.get(conn, second.id) is None
    assert episodes.get_by_id(conn, "gone") is None
    assert episodes.get_by_id(conn, "stays") is not None
    assert not (media / "gone.mp3").exists()
    assert (media / "stays.mp3").exists()
    for table in ("books", "jobs", "feed_host_rules"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE feed_id = ?", (second.id,)).fetchone()[0] == 0
    assert feeds.get_default(conn).id == default.id


def test_delete_refuses_default_and_busy_feeds(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    with pytest.raises(feeds.DefaultFeedError):
        feeds.delete(conn, get_settings(), feeds.get_default(conn).id)
    conn.execute(
        "INSERT INTO jobs(id, url, episode_id, status, feed_id) "
        "VALUES('jq','https://x.test/q','jq','queued',?)",
        (second.id,),
    )
    with pytest.raises(feeds.FeedBusyError):
        feeds.delete(conn, get_settings(), second.id)
    assert feeds.get(conn, second.id) is not None


def test_only_one_default_feed_can_exist(env: Path) -> None:
    conn = _conn(env)
    feed = _second_feed(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE feeds SET is_default = 1 WHERE id = ?", (feed.id,))


# --- runtime settings bridge ----------------------------------------------


def test_put_feed_title_lands_on_default_feed_and_changes_its_slug(env: Path) -> None:
    conn = _conn(env)
    default = feeds.get_default(conn)
    conn.close()
    with _client(env) as client:
        response = client.put("/api/v1/settings", json={"FEED_TITLE": "A Brand New Name"})
        assert response.status_code == 200
        assert response.json()["feed_url"].endswith("/rss/a_brand_new_name.xml")
        assert client.get("/rss/test_feed.xml").status_code == 404
        assert client.get("/rss/a_brand_new_name.xml").status_code == 200
    conn = database.connect(database.db_path(env))
    try:
        renamed = feeds.get_default(conn)
        assert renamed.id == default.id
        assert (renamed.title, renamed.slug) == ("A Brand New Name", "a_brand_new_name")
        assert renamed.guid_epoch == default.guid_epoch + 1  # rename rotates, as before
    finally:
        conn.close()


def test_put_feed_title_conflicting_with_another_feed_is_409(env: Path) -> None:
    conn = _conn(env)
    _second_feed(conn, "Taken Name")
    conn.close()
    with _client(env) as client:
        response = client.put("/api/v1/settings", json={"FEED_TITLE": "Taken Name"})
        assert response.status_code == 409
        assert client.get("/rss/test_feed.xml").status_code == 200


def test_put_rejects_a_blank_feed_title(env: Path) -> None:
    with _client(env) as client:
        assert client.put("/api/v1/settings", json={"FEED_TITLE": "  "}).status_code == 400


def test_feed_backed_keys_never_reach_runtime_settings_table(env: Path) -> None:
    payload = {
        "FEED_TITLE": "Stored Elsewhere",
        "FEED_DESCRIPTION": "d",
        "FEED_AUTHOR": "a",
        "FEED_EMAIL": "e@example.test",
        "FEED_LANGUAGE": "fr-fr",
        "FEED_CATEGORY": "Arts",
        "FEED_EXPLICIT": True,
        "FEED_ARTWORK_URL": "https://audifeed.example.test/x.png",
        "RETENTION_DAYS": 12,
        "LLM_MODEL": "other-model",
    }
    with _client(env) as client:
        assert client.put("/api/v1/settings", json=payload).status_code == 200
        body = client.get("/api/v1/settings").json()
    conn = database.connect(database.db_path(env))
    try:
        rows = {r["key"] for r in conn.execute("SELECT key FROM runtime_settings")}
        assert rows == {"LLM_MODEL"}
        default = feeds.get_default(conn)
        assert (default.language, default.category, default.explicit) == ("fr-fr", "Arts", True)
        assert default.retention_days == 12
    finally:
        conn.close()
    assert body["values"]["FEED_TITLE"] == "Stored Elsewhere"
    assert body["values"]["RETENTION_DAYS"] == 12


def test_overlay_returns_default_feed_values(env: Path) -> None:
    conn = _conn(env)
    feeds.update(conn, feeds.get_default(conn).id, {"title": "Overlay Title", "explicit": True})
    conn.close()
    effective = runtime_settings.overlay(get_settings())
    assert effective.FEED_TITLE == "Overlay Title"
    assert effective.FEED_EXPLICIT is True
    assert effective.RETENTION_DAYS == 90


def test_runtime_settings_writers_route_feed_keys_to_default_feed(env: Path) -> None:
    conn = _conn(env)
    runtime_settings.set_value(conn, "FEED_TITLE", "Via Set Value")
    runtime_settings.apply(conn, {"FEED_AUTHOR": "Via Apply", "RETENTION_DAYS": 5})
    assert runtime_settings.set_if_absent(conn, "FEED_AUTH_KEY", "a" * 64) == "a" * 64
    assert runtime_settings.set_if_absent(conn, "FEED_AUTH_KEY", "b" * 64) == "a" * 64
    default = feeds.get_default(conn)
    assert (default.title, default.slug, default.author, default.retention_days) == (
        "Via Set Value",
        "via_set_value",
        "Via Apply",
        5,
    )
    assert default.auth_key == "a" * 64
    runtime_settings.apply(conn, {"FEED_TITLE": None, "FEED_AUTHOR": None, "RETENTION_DAYS": None})
    runtime_settings.delete(conn, "FEED_AUTH_KEY")
    reset = feeds.get_default(conn)
    assert (reset.title, reset.slug) == ("Test Feed", "test_feed")
    assert reset.author == "Test Author"
    assert reset.retention_days == 90
    assert reset.auth_key == ""
    assert not conn.execute(
        "SELECT 1 FROM runtime_settings WHERE key IN ('FEED_TITLE','FEED_AUTHOR','RETENTION_DAYS')"
    ).fetchone()


def test_feed_recreate_acts_on_default_feed_only(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    conn.close()
    with _client(env) as client:
        body = client.post("/api/v1/feed/recreate?confirm=true").json()
    conn = database.connect(database.db_path(env))
    try:
        assert feeds.get_default(conn).podcast_guid == body["podcast_guid"]
        assert feeds.get_default(conn).guid_epoch == body["guid_epoch"] == 1
        assert feeds.get(conn, second.id).guid_epoch == 0
    finally:
        conn.close()


def test_feed_auth_routes_act_on_default_feed(env: Path) -> None:
    conn = _conn(env)
    second = _second_feed(conn)
    conn.close()
    with _client(env) as client:
        status = client.post("/api/v1/feed-auth", json={"enabled": True}).json()
        rotated = client.post("/api/v1/feed-auth/regenerate").json()
    conn = database.connect(database.db_path(env))
    try:
        default = feeds.get_default(conn)
        assert default.auth_enabled is True
        assert default.auth_key == rotated["key"] != status["key"]
        assert feeds.get(conn, second.id).auth_key not in (status["key"], rotated["key"])
        assert feeds.effective_auth(feeds.get(conn, second.id), feeds.get_default(conn))[0] is True  # inherited
    finally:
        conn.close()


# --- environment fallback for the default feed's auth ------------------------

_ENV_KEY = "e" * 64


def _env_auth(monkeypatch: pytest.MonkeyPatch, key: str = _ENV_KEY, enabled: str = "true") -> None:
    monkeypatch.setenv("FEED_AUTH_ENABLED", enabled)
    monkeypatch.setenv("FEED_AUTH_KEY", key)
    get_settings.cache_clear()


def test_env_auth_applies_to_feed_and_media_with_no_override(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env_auth(monkeypatch)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / "default.jpg").write_bytes(b"\xff\xd8\xffDEFAULT")
    with _client(env) as client:
        assert client.get("/rss/test_feed.xml").status_code == 401
        assert client.get(f"/rss/test_feed.xml?key={_ENV_KEY}").status_code == 200
        assert client.get("/media/default.jpg").status_code == 401
        assert client.get(f"/media/default-{_ENV_KEY}.jpg").status_code == 200
        body = client.get(f"/rss/test_feed.xml?key={_ENV_KEY}").text
        assert f"key={_ENV_KEY}" in body


def test_stored_override_false_beats_env_true(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_auth(monkeypatch)
    conn = _conn(env)
    runtime_settings.set_value(conn, "FEED_AUTH_ENABLED", False)
    conn.close()
    with _client(env) as client:
        assert client.get("/rss/test_feed.xml").status_code == 200


def test_env_key_change_after_upgrade_takes_effect_without_stored_key(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env_auth(monkeypatch)
    _conn(env).close()
    new_key = "f" * 64
    _env_auth(monkeypatch, new_key)
    with _client(env) as client:
        assert client.get(f"/rss/test_feed.xml?key={new_key}").status_code == 200
        assert client.get(f"/rss/test_feed.xml?key={_ENV_KEY}").status_code == 401


def test_stored_key_beats_env_key(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env_auth(monkeypatch)
    conn = _conn(env)
    stored = "d" * 64
    runtime_settings.set_value(conn, "FEED_AUTH_KEY", stored)
    conn.close()
    with _client(env) as client:
        assert client.get(f"/rss/test_feed.xml?key={stored}").status_code == 200
        assert client.get(f"/rss/test_feed.xml?key={_ENV_KEY}").status_code == 401


def test_non_default_feed_inherits_env_enabled_with_its_own_key(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env_auth(monkeypatch)
    conn = _conn(env)
    second = _second_feed(conn)
    enabled, key = feeds.effective_auth(second, feeds.get_default(conn))
    conn.close()
    assert enabled is True
    assert key == second.auth_key != _ENV_KEY
    with _client(env) as client:
        assert client.get("/rss/second_show.xml").status_code == 401
        assert client.get(f"/rss/second_show.xml?key={_ENV_KEY}").status_code == 401
        assert client.get(f"/rss/second_show.xml?key={second.auth_key}").status_code == 200


def test_gets_settings_reports_the_same_effective_auth(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env_auth(monkeypatch)
    conn = _conn(env)
    stored = runtime_settings.get_all(conn)
    assert stored["FEED_AUTH_ENABLED"] == "true"
    assert stored["FEED_AUTH_KEY"] == _ENV_KEY
    default = feeds.get_default(conn)
    assert feeds.as_settings(get_settings(), default, default).FEED_AUTH_KEY == _ENV_KEY
