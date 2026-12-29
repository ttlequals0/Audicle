"""POST /api/v1/episodes/{id}/chapters -- regenerate chapters for a finished
episode from its stored transcript, without re-running the pipeline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import episodes, llm, pipeline, transcript
from fastapi.testclient import TestClient


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _seed(
    env: Path,
    *,
    id_: str = "ep1",
    duration: int = 1800,
    vtt: str | None = None,
    chapters_json: str | None = None,
) -> None:
    database.run_migrations(env)
    if vtt is None:
        vtt = transcript.build_vtt(
            [
                transcript.TranscriptChunk(text="Opening words.", duration_secs=600.0),
                transcript.TranscriptChunk(text="The middle part.", duration_secs=600.0),
                transcript.TranscriptChunk(text="The closing part.", duration_secs=600.0),
            ],
            silence_ms=0,
        )
    conn = database.connect(database.db_path(env))
    audio_path = media_dir(get_settings()) / f"{id_}.mp3"
    try:
        episodes.upsert(
            conn,
            id=id_,
            job_id=None,
            original_url="https://example.test/a",
            title="An Article",
            author="Author",
            audio_path=str(audio_path),
            artwork_path=None,
            transcript_vtt=vtt,
            duration_secs=duration,
            chapters_json=chapters_json,
        )
    finally:
        conn.close()


async def _fake_llm(system, user, _settings, **_kwargs):
    # The instructions must be in the user turn, ahead of the transcript: with
    # them only in the system prompt the model answers conversationally.
    assert "OUTPUT FORMAT" in user
    assert "[00:00]" in user
    assert user.index("OUTPUT FORMAT") < user.index("[00:00]")
    assert system  # a role line, never empty (some providers reject that)
    return "00:00 Opening remarks\n10:00 The middle\n20:00 Closing thoughts"


def test_regenerate_writes_chapters_and_serves_them(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import pipeline

    _seed(env)
    monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
        assert response.status_code == 200, response.text
        assert response.json()["chapter_count"] == 3
        served = client.get("/media/ep1.chapters.json")
    assert served.status_code == 200
    doc = json.loads(served.content)
    assert doc["version"] == "1.2.0"
    assert doc["chapters"][0] == {"startTime": 0, "title": "Opening remarks"}
    assert doc["chapters"][2] == {"startTime": 1200, "title": "Closing thoughts"}


def test_regenerate_embeds_frames_when_the_mp3_exists(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from app.services import pipeline

    _seed(env)
    monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
    embedded: dict = {}
    monkeypatch.setattr(
        pipeline.audio,
        "embed_chapters",
        lambda path, pairs, total: embedded.update(path=path, pairs=pairs, total=total),
    )
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / "ep1.mp3").write_bytes(b"FAKE_MP3")
    with _client(env) as client:
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200
    assert embedded["pairs"][0] == (0.0, "Opening remarks")
    assert embedded["total"] == 1800


def test_regenerate_copies_audio_before_retagging(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from app.services import pipeline

    _seed(env)
    monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    original = media / "ep1.mp3"
    original.write_bytes(b"OLD_AUDIO")

    def _retag(path, _pairs, _total):
        path.write_bytes(path.read_bytes() + b"_CHAPTERS")

    monkeypatch.setattr(pipeline.audio, "embed_chapters", _retag)
    conn = database.connect(database.db_path(env))
    try:
        before = episodes.get_by_id(conn, "ep1")
    finally:
        conn.close()
    assert before is not None and before.generation_token

    with _client(env) as client:
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200

    conn = database.connect(database.db_path(env))
    try:
        after = episodes.get_by_id(conn, "ep1")
        old_generation = episodes.generation(conn, "ep1", before.generation_token)
    finally:
        conn.close()
    assert after is not None and after.audio_path
    assert old_generation is not None
    assert original.read_bytes() == b"OLD_AUDIO"
    assert Path(after.audio_path).read_bytes() == b"OLD_AUDIO_CHAPTERS"
    assert after.audio_size_bytes == len(b"OLD_AUDIO_CHAPTERS")
    assert after.audio_generation_token == after.generation_token
    assert after.guid_generation_token == before.guid_generation_token


def test_regenerate_404_for_unknown_episode(env: Path) -> None:
    database.run_migrations(env)
    with _client(env) as client:
        assert client.post("/api/v1/episodes/nope/chapters").status_code == 404


def test_failed_window_keeps_existing_chapters_audio_and_generation(env, monkeypatch):
    existing = '{"version":"1.2.0","chapters":[{"startTime":0,"title":"Existing"}]}'
    vtt = transcript.build_vtt(
        [
            transcript.TranscriptChunk(text="Opening words.", duration_secs=1350),
            transcript.TranscriptChunk(text="The middle part.", duration_secs=1350),
            transcript.TranscriptChunk(text="The closing part.", duration_secs=2700),
        ],
        silence_ms=0,
    )
    _seed(env, duration=5400, vtt=vtt, chapters_json=existing)

    async def detect(_system, user, _settings):
        if "Window: 2700" in user:
            raise llm.LLMProviderError("provider unavailable")
        return "00:00 Opening\n22:30 Middle"

    monkeypatch.setattr(pipeline, "_llm_with_retry", detect)
    with database.connection(env) as conn:
        before = episodes.get_by_id(conn, "ep1")
    original = Path(before.audio_path)
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(b"OLD_AUDIO")
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 422
    with database.connection(env) as conn:
        after = episodes.get_by_id(conn, "ep1")
    assert after.chapters_json == existing
    assert after.generation_token == before.generation_token
    assert after.audio_path == before.audio_path
    assert original.read_bytes() == b"OLD_AUDIO"
    assert list(original.parent.glob("ep1.*.mp3")) == []  # No staged audio remains.


def test_regenerate_409_without_a_transcript(env: Path) -> None:
    _seed(env, vtt="")
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 409
    assert "transcript" in response.text.lower()


def test_regenerate_422_when_the_llm_returns_nothing_usable(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed generation must not wipe whatever chapters the episode had."""

    from app.services import pipeline

    _seed(env)

    async def _junk(_system, _user, _settings, **_kwargs):
        return "I could not find any chapters."

    monkeypatch.setattr(pipeline, "_llm_with_retry", _junk)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 422
    conn = database.connect(database.db_path(env))
    try:
        assert episodes.get_by_id(conn, "ep1").chapters_json is None
    finally:
        conn.close()


def test_regenerate_publishes_a_new_generation_without_changing_revision(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chapter retagging is copy-on-write and advances the media generation."""

    from app.services import pipeline

    _seed(env)
    monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
    conn = database.connect(database.db_path(env))
    try:
        before = episodes.get_by_id(conn, "ep1")
    finally:
        conn.close()
    with _client(env) as client:
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200
    conn = database.connect(database.db_path(env))
    try:
        after = episodes.get_by_id(conn, "ep1")
    finally:
        conn.close()
    assert after.revision == before.revision
    assert after.generation_token != before.generation_token
    assert after.audio_generation_token == before.audio_generation_token
    assert after.guid_generation_token == before.guid_generation_token


def test_regenerate_uses_runtime_settings_not_just_env(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The LLM connection lives in runtime_settings, not env, so the endpoint
    must apply the same overlay the worker does. Without it every call fails
    with "LLM base URL is not configured" even on a configured server."""

    from app.services import pipeline, runtime_settings

    _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        runtime_settings.set_value(conn, "OPENAI_BASE_URL", "https://llm.example.test/v1")
    finally:
        conn.close()

    seen: dict = {}

    async def _capture(_system, _user, settings, **_kwargs):
        seen["base_url"] = settings.OPENAI_BASE_URL
        return "00:00 One\n10:00 Two"

    monkeypatch.setattr(pipeline, "_llm_with_retry", _capture)
    with _client(env) as client:
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200
    assert seen["base_url"] == "https://llm.example.test/v1"


def test_episode_list_reports_whether_chapters_exist(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Feed only offers a chapters link when there is something to open."""

    from app.services import pipeline

    _seed(env)
    with _client(env) as client:
        before = client.get("/api/v1/episodes").json()[0]
        assert before["has_chapters"] is False
        monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200
        after = client.get("/api/v1/episodes").json()[0]
    assert after["has_chapters"] is True


def _forbid_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the LLM is called or an MP3 is copied."""

    import shutil

    async def _no_llm(*_args, **_kwargs):
        raise AssertionError("LLM must not be called")

    def _no_copy(*_args, **_kwargs):
        raise AssertionError("audio must not be copied")

    monkeypatch.setattr(pipeline, "_llm_with_retry", _no_llm)
    monkeypatch.setattr(shutil, "copy2", _no_copy)



def _put_audio(env: Path) -> None:
    mp3 = media_dir(get_settings()) / "ep1.mp3"
    mp3.parent.mkdir(parents=True, exist_ok=True)
    mp3.write_bytes(b"AUDIO")


def test_regenerate_422_episode_too_short(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(env, duration=100)
    _put_audio(env)
    _forbid_work(monkeypatch)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == (
        "This episode is 1:40 long. Chapters are generated for episodes of at least 3:00 "
        "(CHAPTERS_MIN_DURATION_SECS)."
    )
    assert body["details"] == {
        "code": "episode_too_short",
        "duration_secs": 100,
        "min_duration_secs": 180,
    }


def test_regenerate_gives_a_4_minute_episode_chapters(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vtt = transcript.build_vtt(
        [transcript.TranscriptChunk(text=f"Part {i}.", duration_secs=16.0) for i in range(15)],
        silence_ms=0,
    )
    _seed(env, duration=240, vtt=vtt)

    async def llm_reply(_system, user, _settings, **_kwargs):
        assert "up to 2 topic changes" in user
        return "00:00 Opening\n01:20 Middle\n02:40 Closing"

    monkeypatch.setattr(pipeline, "_llm_with_retry", llm_reply)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
        assert response.status_code == 200, response.text
        assert response.json()["chapter_count"] == 3
        doc = json.loads(client.get("/media/ep1.chapters.json").content)
    assert [c["startTime"] for c in doc["chapters"]] == [0, 80, 160]


def test_regenerate_too_short_message_uses_hours(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAPTERS_MIN_DURATION_SECS", "7200")
    _seed(env, duration=3725)
    _forbid_work(monkeypatch)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert "1:02:05 long" in response.json()["error"]
    assert "at least 2:00:00" in response.json()["error"]


def test_regenerate_422_chapters_disabled(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAPTERS_ENABLED", "false")
    _seed(env)
    _put_audio(env)
    _forbid_work(monkeypatch)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 422
    assert response.json()["error"] == "Chapters are disabled (CHAPTERS_ENABLED)."
    assert response.json()["details"] == {"code": "chapters_disabled"}


def test_regenerate_422_no_chapters_code(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(env)

    async def _junk(_system, _user, _settings, **_kwargs):
        return "nothing usable"

    monkeypatch.setattr(pipeline, "_llm_with_retry", _junk)
    with _client(env) as client:
        response = client.post("/api/v1/episodes/ep1/chapters")
    assert response.status_code == 422
    assert response.json()["error"] == (
        "Chapter generation produced fewer than 2 chapters. The existing chapters were kept."
    )
    assert response.json()["details"] == {"code": "no_chapters"}


def test_regenerate_at_the_minimum_still_runs(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAPTERS_MIN_DURATION_SECS", "1800")
    _seed(env, duration=1800)
    monkeypatch.setattr(pipeline, "_llm_with_retry", _fake_llm)
    with _client(env) as client:
        assert client.post("/api/v1/episodes/ep1/chapters").status_code == 200
