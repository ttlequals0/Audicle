from __future__ import annotations

import asyncio
import io
import itertools
import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from app import worker
from app.config import get_settings
from app.core import database
from app.core.paths import feed_artwork_path
from app.main import create_app
from app.services import artwork, auth, books, feeds, m4b, runtime_settings
from fastapi.testclient import TestClient
from PIL import Image

from tests.conftest import simple_epub

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not available in test environment",
)

PASSWORD = "m4b-test-pass"


@pytest.fixture(autouse=True)
def _no_cover_download(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(url: str, settings: object) -> None:
        return None

    monkeypatch.setattr(artwork, "fetch_cover_jpeg", none)


def _mp3(path: Path, secs: float, freq: int = 440, rate: int = 24000, xing: int = 1) -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         f"sine=frequency={freq}:duration={secs}:sample_rate={rate}", "-ac", "1",
         "-b:a", "48k", "-write_xing", str(xing), str(path)],
        check=True,
    )  # fmt: skip
    return path


def _probe(path: Path, *args: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", *args, str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return json.loads(out.stdout)


def _db(env: Path) -> sqlite3.Connection:
    return database.connect(database.db_path(env))


def _make_book(env: Path, *, cover: bool = False, chapters: int = 3) -> str:
    database.run_migrations(env)
    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/v1/upload",
            files={"file": ("book.epub", simple_epub(chapters), "application/epub+zip")},
            data={"split_chapters": "true"},
        )
    book_id = resp.json()["book_id"]
    if cover:
        books.cover_file(get_settings(), book_id).write_bytes(_jpeg())
        conn = _db(env)
        conn.execute("UPDATE books SET has_cover = 1 WHERE id = ?", (book_id,))
        conn.close()
    return book_id


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (10, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _publish(
    env: Path, book_id: str, idx: int, secs: float, token: str = "t1", rate: int = 24000, xing: int = 1
) -> Path:
    conn = _db(env)
    try:
        episode_id = books.get_chapters(conn, book_id)[idx - 1].episode_id
        path = _mp3(env / f"{episode_id}.mp3", secs, 300 + idx * 100, rate, xing)
        conn.execute("DELETE FROM episodes WHERE id = ?", (episode_id,))
        conn.execute(
            "INSERT INTO episodes (id, original_url, audio_path, audio_generation_token) "
            "VALUES (?, ?, ?, ?)",
            (episode_id, f"x-{episode_id}", str(path), token),
        )
        return path
    finally:
        conn.close()


def _status(env: Path, book_id: str) -> dict:
    conn = _db(env)
    try:
        status = m4b.status(conn, runtime_settings.overlay_from_conn(get_settings(), conn), book_id)
        return status.model_dump()
    finally:
        conn.close()


def _build(env: Path, book_id: str) -> dict:
    conn = _db(env)
    m4b.request_build(conn, book_id)
    assert m4b.claim_next(conn) == book_id
    conn.close()
    asyncio.run(m4b.build(get_settings(), book_id))
    return _status(env, book_id)


def test_build_orders_chapters_and_marks_times(env: Path) -> None:
    book_id = _make_book(env)
    secs = {1: 2.0, 2: 1.5, 3: 2.5}
    paths = {i: _publish(env, book_id, i, s) for i, s in secs.items()}
    status = _build(env, book_id)
    assert status["state"] == "ready"
    assert (status["chapters_included"], status["chapters_total"]) == (3, 3)
    assert status["skipped"] == []
    out = m4b.m4b_path(get_settings(), book_id)
    chapters = _probe(out, "-show_chapters")["chapters"]
    assert [c["tags"]["title"] for c in chapters] == ["Chapter 1", "Chapter 2", "Chapter 3"]
    real = [float(_probe(p, "-show_format")["format"]["duration"]) for p in paths.values()]
    starts = [0.0, real[0], real[0] + real[1]]
    for ch, start in zip(chapters, starts, strict=True):
        assert abs(float(ch["start_time"]) - start) < 0.05
    assert abs(float(chapters[-1]["end_time"]) - sum(real)) < 0.05


def _many_chapter_book(env: Path, n: int = 12) -> tuple[list[dict], list[float], dict]:
    book_id = _make_book(env, chapters=n)
    rates = (24000, 22050, 44100)
    paths = [
        _publish(env, book_id, i, 0.4 + 0.37 * (i % 5), rate=rates[i % 3], xing=i % 2)
        for i in range(1, n + 1)
    ]
    assert _build(env, book_id)["state"] == "ready"
    out = m4b.m4b_path(get_settings(), book_id)
    real = [float(_probe(p, "-show_format")["format"]["duration"]) for p in paths]
    return _probe(out, "-show_chapters")["chapters"], real, _probe(out, "-show_format")["format"]


def test_chapter_markers_track_cumulative_input_durations(env: Path) -> None:
    chapters, real, fmt = _many_chapter_book(env)
    assert len(chapters) == 12
    start = 0.0
    for ch, dur in zip(chapters, real, strict=True):
        assert abs(float(ch["start_time"]) - start) < 0.05
        start += dur
    assert abs(float(chapters[-1]["end_time"]) - sum(real)) < 0.05
    assert abs(float(chapters[-1]["end_time"]) - float(fmt["duration"])) < 0.05


def test_chapter_markers_are_increasing_and_contiguous(env: Path) -> None:
    chapters, _real, _fmt = _many_chapter_book(env)
    starts = [int(c["start"]) for c in chapters]
    assert starts == sorted(set(starts))
    for cur, nxt in itertools.pairwise(chapters):
        assert cur["end"] == nxt["start"]
        assert int(cur["end"]) > int(cur["start"])


def test_tags_and_cover(env: Path) -> None:
    book_id = _make_book(env, cover=True)
    _publish(env, book_id, 1, 1.0)
    _build(env, book_id)
    out = m4b.m4b_path(get_settings(), book_id)
    info = _probe(out, "-show_format", "-show_streams")
    tags = {k.lower(): v for k, v in info["format"]["tags"].items()}
    assert (tags["title"], tags["album"], tags["artist"], tags["genre"]) == (
        "Test Book", "Test Book", "Test Author", "Audiobook",
    )  # fmt: skip
    kinds = {s["codec_type"]: s for s in info["streams"]}
    assert kinds["audio"]["codec_name"] == "aac" and kinds["audio"]["channels"] == 1
    assert kinds["video"]["disposition"]["attached_pic"] == 1


def test_no_cover_without_book_cover_or_local_artwork(env: Path) -> None:
    book_id = _make_book(env)
    default = get_settings().DATA_DIR / "media" / "default.jpg"
    default.unlink(missing_ok=True)
    _publish(env, book_id, 1, 1.0)
    _build(env, book_id)
    streams = _probe(m4b.m4b_path(get_settings(), book_id), "-show_streams")["streams"]
    assert "video" not in {s["codec_type"] for s in streams}


def test_partial_book_lists_skipped(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 2, 1.0)
    status = _build(env, book_id)
    assert (status["chapters_included"], status["chapters_total"]) == (1, 3)
    assert status["skipped"] == [
        {"index": 1, "title": "Chapter 1", "reason": "no published audio"},
        {"index": 3, "title": "Chapter 3", "reason": "no published audio"},
    ]


def test_zero_audio_fails_cleanly(env: Path) -> None:
    book_id = _make_book(env)
    status = _build(env, book_id)
    assert status["state"] == "failed"
    assert "no chapter" in status["error"]
    assert not m4b.m4b_path(get_settings(), book_id).exists()


def test_stale_detection(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    assert _build(env, book_id)["stale"] is False
    _publish(env, book_id, 1, 1.0, token="t2")
    assert _status(env, book_id)["stale"] is True

    _build(env, book_id)
    assert _status(env, book_id)["stale"] is False
    _publish(env, book_id, 2, 1.0)
    assert _status(env, book_id)["stale"] is True

    _build(env, book_id)
    assert _status(env, book_id)["stale"] is False
    conn = _db(env)
    runtime_settings.set_value(conn, "M4B_BITRATE_KBPS", 96)
    conn.close()
    assert _status(env, book_id)["stale"] is True


def test_post_twice_does_not_queue_twice(env: Path) -> None:
    book_id = _make_book(env)
    with TestClient(create_app()) as client:
        first = client.post(f"/api/v1/books/{book_id}/m4b")
        conn = _db(env)
        claimed = m4b.claim_next(conn)
        conn.close()
        second = client.post(f"/api/v1/books/{book_id}/m4b")
        status = client.get(f"/api/v1/books/{book_id}/m4b")
    assert first.status_code == 202 and first.json()["state"] == "queued"
    assert claimed == book_id
    assert second.status_code == 202 and second.json()["state"] == "building"
    assert status.json()["state"] == "building"
    conn = _db(env)
    assert conn.execute("SELECT COUNT(*) FROM book_m4b").fetchone()[0] == 1
    conn.close()


def test_building_row_requeued_at_worker_start(env: Path) -> None:
    book_id = _make_book(env)
    conn = _db(env)
    m4b.request_build(conn, book_id)
    m4b.claim_next(conn)
    conn.close()
    asyncio.run(worker._crash_recovery(env))
    assert _status(env, book_id)["state"] == "queued"


def test_status_for_unbuilt_book(env: Path) -> None:
    book_id = _make_book(env)
    with TestClient(create_app()) as client:
        body = client.get(f"/api/v1/books/{book_id}/m4b").json()
        assert client.get("/api/v1/books/" + "0" * 16 + "/m4b").status_code == 404
        assert client.get(f"/api/v1/books/{book_id}/m4b/download").status_code == 404
    assert body["state"] == "none" and body["chapters_total"] == 3 and body["skipped"] == []


def test_download_needs_admin_range_and_ignores_feed_key(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    _build(env, book_id)
    conn = _db(env)
    auth.set_password(conn, PASSWORD)
    runtime_settings.set_value(conn, "FEED_AUTH_KEY", "a" * 64)
    runtime_settings.set_value(conn, "FEED_AUTH_ENABLED", True)
    conn.close()
    url = f"/api/v1/books/{book_id}/m4b/download"
    with TestClient(create_app()) as client:
        assert client.get(url).status_code == 401
        assert client.get(url, params={"key": "a" * 64}).status_code == 401
        assert client.post(f"/api/v1/books/{book_id}/m4b").status_code == 401
        client.post("/api/v1/auth/login", json={"password": PASSWORD})
        full = client.get(url)
        part = client.get(url, headers={"Range": "bytes=0-9"})
    assert full.status_code == 200
    assert full.headers["content-disposition"].startswith("attachment")
    assert "Test%20Book.m4b" in full.headers["content-disposition"]
    assert full.content[4:8] == b"ftyp"
    assert part.status_code == 206 and part.content == full.content[:10]


def test_delete_book_removes_file_and_row(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    _build(env, book_id)
    out = m4b.m4b_path(get_settings(), book_id)
    assert out.is_file()
    with TestClient(create_app()) as client:
        assert client.delete(f"/api/v1/books/{book_id}").status_code == 204
    assert not out.exists()
    conn = _db(env)
    assert conn.execute("SELECT COUNT(*) FROM book_m4b").fetchone()[0] == 0
    conn.close()


def test_migration_035_leaves_books_untouched(env: Path) -> None:
    conn = _db(env)
    database._ensure_meta_table(conn)
    old = [(n, fn) for n, fn in database.MIGRATIONS if n < "035"]
    database._apply_pending(conn, old, [])
    conn.execute(
        "INSERT INTO books(id, source_uri, filename, format, title, season_number) "
        "VALUES('b1','upload://h/b.epub','b.epub','epub','Kept',1)"
    )
    conn.close()
    assert database.run_migrations(env) == ["035_book_m4b"]
    conn = _db(env)
    assert conn.execute("SELECT title FROM books WHERE id = 'b1'").fetchone()[0] == "Kept"
    assert conn.execute("SELECT COUNT(*) FROM book_m4b").fetchone()[0] == 0
    conn.close()


def test_worker_starts_queued_build(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    m4b.request_build(conn, book_id)
    conn.close()

    async def run() -> None:
        task = await worker._start_m4b_build(get_settings())
        assert task is not None
        await task
        assert await worker._start_m4b_build(get_settings()) is None

    asyncio.run(run())
    assert _status(env, book_id)["state"] == "ready"


def test_failed_rebuild_keeps_last_good_file(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    first = _build(env, book_id)
    assert first["state"] == "ready" and first["download_available"] is True
    out = m4b.m4b_path(get_settings(), book_id)
    old_bytes = out.read_bytes()
    conn = _db(env)
    runtime_settings.set_value(conn, "M4B_BITRATE_KBPS", 96)
    conn.close()

    async def boom(*args: object, **kwargs: object) -> None:
        raise m4b.FfmpegError(1, "encoder exploded")

    monkeypatch.setattr(m4b, "_encode", boom)
    failed = _build(env, book_id)
    assert failed["state"] == "failed"
    assert "encoder exploded" in failed["error"]
    assert failed["download_available"] is True and failed["stale"] is True
    for key in ("size_bytes", "duration_secs", "bitrate_kbps", "built_at", "chapters_included"):
        assert failed[key] == first[key]
    assert out.read_bytes() == old_bytes
    assert not list(out.parent.glob("*.tmp"))

    url = f"/api/v1/books/{book_id}/m4b/download"
    with TestClient(create_app()) as client:
        full = client.get(url)
        part = client.get(url, headers={"Range": "bytes=0-9"})
        conn = _db(env)
        m4b.request_build(conn, book_id)
        conn.close()
        queued = client.get(f"/api/v1/books/{book_id}/m4b").json()
        still = client.get(url)
    assert full.status_code == 200 and full.content == old_bytes
    assert part.status_code == 206 and part.content == old_bytes[:10]
    assert queued["state"] == "queued" and queued["download_available"] is True
    assert still.status_code == 200


def test_never_built_book_has_no_download(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    async def boom(*args: object, **kwargs: object) -> None:
        raise m4b.FfmpegError(1, "x")

    monkeypatch.setattr(m4b, "_encode", boom)
    failed = _build(env, book_id)
    assert failed["state"] == "failed" and failed["download_available"] is False
    with TestClient(create_app()) as client:
        assert client.get(f"/api/v1/books/{book_id}/m4b/download").status_code == 404


def test_bitrate_bounds_enforced_on_put(env: Path) -> None:
    with TestClient(create_app()) as client:
        for bad in (15, 321):
            res = client.put("/api/v1/settings", json={"M4B_BITRATE_KBPS": bad})
            assert res.status_code == 400
            assert "M4B_BITRATE_KBPS must be" in res.text
        assert client.put("/api/v1/settings", json={"M4B_BITRATE_KBPS": 96}).status_code == 200


def test_unreadable_chapter_file_is_not_stale_forever(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    bad = _publish(env, book_id, 2, 1.0)
    bad.write_bytes(b"not an mp3")
    gone = _publish(env, book_id, 3, 1.0)
    gone.unlink()
    status = _build(env, book_id)
    assert status["state"] == "ready" and status["chapters_included"] == 1
    assert {s["reason"] for s in status["skipped"]} == {"audio file unreadable", "audio file missing"}
    assert status["stale"] is False
    _publish(env, book_id, 3, 1.0, token="t2")
    assert _status(env, book_id)["stale"] is True


def test_list_and_detail_carry_the_audiobook_summary(env: Path) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    with TestClient(create_app()) as client:
        row = client.get("/api/v1/books").json()[0]
        assert (row["m4b_state"], row["m4b_stale"], row["m4b_download_available"]) == ("none", False, False)
        _build(env, book_id)
        row = client.get("/api/v1/books").json()[0]
        detail = client.get(f"/api/v1/books/{book_id}").json()
    for body in (row, detail):
        assert (body["m4b_state"], body["m4b_stale"], body["m4b_download_available"]) == ("ready", False, True)


def test_claim_next_is_a_read_when_nothing_is_queued(env: Path) -> None:
    database.run_migrations(env)
    conn = _db(env)
    assert m4b.claim_next(conn) is None
    conn.close()


def test_cancelling_a_build_stops_ffmpeg_and_leaves_the_row_building(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    m4b.request_build(conn, book_id)
    assert m4b.claim_next(conn) == book_id
    conn.close()
    pidfile = env / "ffmpeg.pid"
    real = m4b.run_ffmpeg

    async def slow(cmd: list[str], timeout: float) -> tuple[int, str]:
        script = f"echo $$ > {pidfile}; exec sleep 60"
        return await real(["sh", "-c", script], timeout)

    monkeypatch.setattr(m4b, "run_ffmpeg", slow)

    async def run() -> None:
        task = asyncio.create_task(m4b.build(get_settings(), book_id))
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    pid = int(pidfile.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    out = m4b.m4b_path(get_settings(), book_id)
    assert not list(out.parent.glob("*.tmp")) and not out.exists()
    assert _status(env, book_id)["state"] == "building"


def test_reaping_a_crashed_build_task_logs_it(caplog: pytest.LogCaptureFixture) -> None:
    async def crash() -> None:
        raise RuntimeError("boom")

    async def run() -> asyncio.Task[None]:
        task = asyncio.create_task(crash())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return task

    task = asyncio.run(run())
    with caplog.at_level("ERROR"):
        worker._log_m4b_result(task)
        worker._log_m4b_result(None)
    assert [r.event for r in caplog.records if hasattr(r, "event")] == ["m4b_task_crashed"]


def test_remote_feed_artwork_becomes_the_cover(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    default = conn.execute("SELECT id FROM feeds WHERE is_default = 1").fetchone()[0]
    conn.execute("UPDATE feeds SET artwork_url = ? WHERE id = ?", ("https://example.com/a.jpg", default))
    conn.close()
    seen: list[str] = []

    async def fake(url: str, settings: object) -> bytes:
        seen.append(url)
        return _jpeg()

    monkeypatch.setattr(artwork, "fetch_cover_jpeg", fake)
    _build(env, book_id)
    out = m4b.m4b_path(get_settings(), book_id)
    streams = _probe(out, "-show_streams")["streams"]
    assert seen == ["https://example.com/a.jpg"]
    assert any(s["codec_type"] == "video" for s in streams)


def test_failed_cover_fetch_does_not_fail_the_build(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    conn.execute("UPDATE feeds SET artwork_url = 'https://example.com/a.jpg' WHERE is_default = 1")
    conn.close()

    async def none(url: str, settings: object) -> None:
        return None

    monkeypatch.setattr(artwork, "fetch_cover_jpeg", none)
    status = _build(env, book_id)
    assert status["state"] == "ready"
    assert all(s["codec_type"] != "video" for s in _probe(m4b.m4b_path(get_settings(), book_id), "-show_streams")["streams"])


def _upload_art(env: Path, feed_id: str, version: str = "v1") -> None:
    path = feed_artwork_path(get_settings(), feed_id, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_jpeg())
    conn = _db(env)
    conn.execute("UPDATE feeds SET artwork_version = ? WHERE id = ?", (version, feed_id))
    conn.close()


def _forbid_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(url: str, settings: object) -> None:
        raise AssertionError("uploaded artwork must not be fetched")

    monkeypatch.setattr(artwork, "fetch_cover_jpeg", boom)


def _has_cover(book_id: str) -> bool:
    streams = _probe(m4b.m4b_path(get_settings(), book_id), "-show_streams")["streams"]
    return any(s["codec_type"] == "video" for s in streams)


def test_uploaded_feed_artwork_becomes_the_cover(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    feed_id = conn.execute("SELECT feed_id FROM books WHERE id = ?", (book_id,)).fetchone()[0]
    conn.close()
    _upload_art(env, feed_id)
    _forbid_fetch(monkeypatch)
    assert _build(env, book_id)["state"] == "ready"
    assert _has_cover(book_id)


def test_inheriting_feed_uses_default_feed_upload(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    default = conn.execute("SELECT id FROM feeds WHERE is_default = 1").fetchone()[0]
    other = feeds.create(conn, get_settings(), title="Other").id
    conn.execute("UPDATE books SET feed_id = ? WHERE id = ?", (other, book_id))
    conn.close()
    _upload_art(env, default)
    _forbid_fetch(monkeypatch)
    assert _build(env, book_id)["state"] == "ready"
    assert _has_cover(book_id)


def test_own_cover_beats_feed_upload(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env, cover=True)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    feed_id = conn.execute("SELECT feed_id FROM books WHERE id = ?", (book_id,)).fetchone()[0]
    conn.close()
    _upload_art(env, feed_id)
    seen: list[object] = []
    real = m4b._cover_for

    async def spy(conn, settings, book):
        seen.append(await real(conn, settings, book))
        return seen[-1]

    monkeypatch.setattr(m4b, "_cover_for", spy)
    _build(env, book_id)
    assert seen[0] == books.cover_file(get_settings(), book_id)


def test_missing_uploaded_file_means_no_cover_and_build_succeeds(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    book_id = _make_book(env)
    _publish(env, book_id, 1, 1.0)
    conn = _db(env)
    feed_id = conn.execute("SELECT feed_id FROM books WHERE id = ?", (book_id,)).fetchone()[0]
    conn.execute("UPDATE feeds SET artwork_version = 'gone' WHERE id = ?", (feed_id,))
    conn.close()
    _forbid_fetch(monkeypatch)
    assert _build(env, book_id)["state"] == "ready"
    assert not _has_cover(book_id)
