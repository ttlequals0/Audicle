from __future__ import annotations

import threading
from pathlib import Path

from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import episodes
from fastapi.testclient import TestClient


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _seed(
    env: Path,
    *,
    id_: str,
    with_files: bool = False,
    title: str | None = None,
    url: str | None = None,
    filename: str | None = None,
) -> None:
    database.run_migrations(env)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    audio_path = str(media / f"{id_}.mp3")
    jpg_path = str(media / f"{id_}.jpg")
    if with_files:
        (media / f"{id_}.mp3").write_bytes(b"FAKE")
        (media / f"{id_}.jpg").write_bytes(b"FAKE")
    conn = database.connect(database.db_path(env))
    try:
        episodes.upsert(
            conn,
            id=id_,
            job_id=None,
            original_url=url or f"https://example.test/{id_}",
            title=title or id_,
            author="A",
            audio_path=audio_path,
            artwork_path=jpg_path if with_files else None,
            transcript_vtt="WEBVTT\n",
            duration_secs=10,
            source_type="upload" if filename else "url",
            source_filename=filename,
        )
    finally:
        conn.close()


def test_list_episodes_returns_paginated_results_with_total_header(
    env: Path,
) -> None:
    for n in range(3):
        _seed(env, id_=f"ep{n}")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?page=1&per_page=2")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "3"
    assert len(response.json()) == 2


def test_list_episodes_second_page(env: Path) -> None:
    for n in range(5):
        _seed(env, id_=f"ep{n}")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?page=2&per_page=2")
    assert response.headers["X-Total-Count"] == "5"
    assert len(response.json()) == 2


def test_list_episodes_reports_audio_size_bytes(env: Path) -> None:
    _seed(env, id_="sized", with_files=True)  # 4-byte FAKE mp3
    with _client(env) as client:
        response = client.get("/api/v1/episodes")
    assert response.json()[0]["audio_size_bytes"] == 4


def test_list_episodes_audio_size_zero_when_file_missing(env: Path) -> None:
    _seed(env, id_="ghost")  # row present, no file on disk, no stored size
    with _client(env) as client:
        response = client.get("/api/v1/episodes")
    assert response.json()[0]["audio_size_bytes"] == 0


def test_list_episodes_prefers_stored_audio_size_over_stat(env: Path) -> None:
    # A stored audio_size_bytes (0.6.0+) is returned verbatim, even when the file
    # on disk is a different size -- proving no stat() happens for new rows.
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        episodes.upsert(
            conn,
            id="sized",
            job_id=None,
            original_url="https://example.test/sized",
            title="t",
            author="a",
            audio_path="/data/media/sized.mp3",
            artwork_path=None,
            transcript_vtt=None,
            duration_secs=10,
            audio_size_bytes=123456,
        )
    finally:
        conn.close()
    with _client(env) as client:
        response = client.get("/api/v1/episodes")
    assert response.json()[0]["audio_size_bytes"] == 123456


def test_list_episodes_has_cleaned_text_flag(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        episodes.upsert(
            conn,
            id="withtext",
            job_id=None,
            original_url="https://example.test/withtext",
            title="t",
            author="a",
            audio_path="/data/media/withtext.mp3",
            artwork_path=None,
            transcript_vtt=None,
            duration_secs=10,
            cleaned_text="cleaned article body",
        )
        episodes.upsert(
            conn,
            id="notext",
            job_id=None,
            original_url="https://example.test/notext",
            title="t",
            author="a",
            audio_path="/data/media/notext.mp3",
            artwork_path=None,
            transcript_vtt=None,
            duration_secs=10,
        )
    finally:
        conn.close()
    with _client(env) as client:
        rows = client.get("/api/v1/episodes").json()
    flags = {r["id"]: r["has_cleaned_text"] for r in rows}
    assert flags == {"withtext": True, "notext": False}


def test_list_episodes_returns_voice_label(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        episodes.upsert(
            conn,
            id="voiced",
            job_id=None,
            original_url="https://example.test/voiced",
            title="t",
            author="a",
            audio_path="/data/media/voiced.mp3",
            artwork_path=None,
            transcript_vtt=None,
            duration_secs=10,
            voice_label="Morgan",
        )
    finally:
        conn.close()
    with _client(env) as client:
        rows = client.get("/api/v1/episodes").json()
    assert rows[0]["voice_label"] == "Morgan"


def test_list_episodes_returns_season_and_episode_numbers(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        for id_ in ("chap", "plain"):
            episodes.upsert(
                conn,
                id=id_,
                job_id=None,
                original_url=f"https://example.test/{id_}",
                title="t",
                author="a",
                audio_path=f"/data/media/{id_}.mp3",
                artwork_path=None,
                transcript_vtt=None,
                duration_secs=10,
            )
        conn.execute("UPDATE episodes SET season_number = 2, episode_number = 7 WHERE id = 'chap'")
    finally:
        conn.close()
    with _client(env) as client:
        rows = {r["id"]: r for r in client.get("/api/v1/episodes").json()}
    assert (rows["chap"]["season_number"], rows["chap"]["episode_number"]) == (2, 7)
    assert rows["plain"]["season_number"] is None and rows["plain"]["episode_number"] is None


def test_list_episodes_returns_book_id_for_chapter_episodes(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        for id_ in ("chap", "plain"):
            episodes.upsert(
                conn,
                id=id_,
                job_id=None,
                original_url=f"https://example.test/{id_}",
                title="t",
                author="a",
                audio_path=f"/data/media/{id_}.mp3",
                artwork_path=None,
                transcript_vtt=None,
                duration_secs=10,
            )
        conn.execute(
            "INSERT INTO book_chapters (book_id, idx, title, locator, word_count, "
            "char_count, selectable, default_selected, episode_id) "
            "VALUES ('book1', 1, 'c', 'l', 1, 1, 1, 1, 'chap')"
        )
    finally:
        conn.close()
    with _client(env) as client:
        rows = {r["id"]: r for r in client.get("/api/v1/episodes").json()}
    assert rows["chap"]["book_id"] == "book1"
    assert rows["plain"]["book_id"] is None


def test_delete_episode_removes_row_and_files(env: Path) -> None:
    _seed(env, id_="del", with_files=True)
    media = media_dir(get_settings())
    assert (media / "del.mp3").exists()

    with _client(env) as client:
        response = client.delete("/api/v1/episodes/del")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "del"
    assert body["files_removed"] >= 1
    assert not (media / "del.mp3").exists()

    conn = database.connect(database.db_path(env))
    try:
        assert episodes.get_by_id(conn, "del") is None
    finally:
        conn.close()


def test_delete_episode_waits_for_upload_and_preserves_reuploaded_source(
    env: Path, monkeypatch
) -> None:
    _seed(env, id_="del-upload", with_files=True, filename="report.pdf")
    media = media_dir(get_settings())
    source = media / "del-upload.source.pdf"
    source.write_bytes(b"old document")
    client = _client(env)
    delete_waiting = threading.Event()
    original_lock = database.upload_staging_lock

    def _signal_delete_lock(data_dir: Path, episode_id: str, *, blocking: bool = True):
        delete_waiting.set()
        return original_lock(data_dir, episode_id, blocking=blocking)

    monkeypatch.setattr(database, "upload_staging_lock", _signal_delete_lock)
    responses = []

    def _delete() -> None:
        with client:
            responses.append(client.delete("/api/v1/episodes/del-upload"))

    with original_lock(env, "del-upload"):
        request = threading.Thread(target=_delete)
        request.start()
        assert delete_waiting.wait(timeout=5)
        conn = database.connect(database.db_path(env))
        try:
            conn.execute(
                "INSERT INTO jobs (id, url, episode_id, status, reprocess) "
                "VALUES ('del-upload-job', 'upload://replacement/report.pdf', 'del-upload', 'staging', 1)"
            )
        finally:
            conn.close()
        source.write_bytes(b"replacement document")

    request.join(timeout=5)
    assert not request.is_alive()
    assert responses[0].status_code == 409
    assert source.read_bytes() == b"replacement document"


def test_delete_episode_removes_every_generation(env: Path) -> None:
    _seed(env, id_="del", with_files=True)
    media = media_dir(get_settings())
    newer = media / "del.new.mp3"
    newer.write_bytes(b"NEW")
    conn = database.connect(database.db_path(env))
    try:
        episode = episodes.get_by_id(conn, "del")
        assert episode is not None
        episodes.publish_generation(
            conn,
            "del",
            episode.generation_token,
            {"audio_path": str(newer), "audio_size_bytes": 3},
        )
    finally:
        conn.close()

    with _client(env) as client:
        response = client.delete("/api/v1/episodes/del")

    assert response.status_code == 200
    assert not (media / "del.mp3").exists()
    assert not newer.exists()
    conn = database.connect(database.db_path(env))
    try:
        assert (
            conn.execute("SELECT 1 FROM episode_generations WHERE episode_id = 'del'").fetchone()
            is None
        )
    finally:
        conn.close()


def test_delete_episode_returns_404_when_missing(env: Path) -> None:
    with _client(env) as client:
        response = client.delete("/api/v1/episodes/unknown")
    assert response.status_code == 404


def test_delete_episode_rejects_unsafe_id_before_opening_lock(env: Path) -> None:
    with _client(env) as client:
        response = client.delete("/api/v1/episodes/unsafe.id")
    assert response.status_code == 404
    assert not (env / ".upload-unsafe.id.lock").exists()


def test_list_episodes_defaults_to_25_per_page(env: Path) -> None:
    for n in range(30):
        _seed(env, id_=f"ep{n:02d}")
    with _client(env) as client:
        response = client.get("/api/v1/episodes")
    assert response.headers["X-Total-Count"] == "30"
    assert len(response.json()) == 25


def test_list_episodes_search_filters_and_counts(env: Path) -> None:
    _seed(env, id_="a", title="Rust memory model")
    _seed(env, id_="b", title="Python packaging")
    _seed(env, id_="c", title="Rust async")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?q=rust")
    assert response.status_code == 200
    # The total is the filtered total, which is what drives the page count.
    assert response.headers["X-Total-Count"] == "2"
    assert {row["id"] for row in response.json()} == {"a", "c"}


def test_list_episodes_search_matches_url_and_filename(env: Path) -> None:
    _seed(env, id_="a", title="One", url="https://wired.test/story")
    _seed(env, id_="b", title="Two", url="upload://xyz", filename="quarterly.pdf")
    with _client(env) as client:
        by_url = client.get("/api/v1/episodes?q=wired")
        by_name = client.get("/api/v1/episodes?q=quarterly")
    assert [row["id"] for row in by_url.json()] == ["a"]
    assert [row["id"] for row in by_name.json()] == ["b"]


def test_list_episodes_search_wildcard_is_literal(env: Path) -> None:
    _seed(env, id_="a", title="Up 50 percent")
    _seed(env, id_="b", title="Nothing special")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?q=%25")  # a bare percent sign
    # Neither title contains a literal %, so an escaped wildcard matches nothing.
    assert response.headers["X-Total-Count"] == "0"
    assert response.json() == []


def test_list_episodes_blank_search_returns_everything(env: Path) -> None:
    _seed(env, id_="a")
    _seed(env, id_="b")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?q=%20%20")
    assert response.headers["X-Total-Count"] == "2"


def test_list_episodes_page_past_the_end_is_empty(env: Path) -> None:
    _seed(env, id_="a")
    with _client(env) as client:
        response = client.get("/api/v1/episodes?page=9&per_page=25")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "1"
    assert response.json() == []
