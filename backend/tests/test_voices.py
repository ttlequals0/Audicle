from __future__ import annotations

from pathlib import Path

import pytest
from app.config import Settings
from app.core import database
from app.services import voices


@pytest.fixture
def _slots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the voices dir at a temp folder so tests don't touch the repo."""

    d = tmp_path / "voices"
    d.mkdir()
    monkeypatch.setattr(voices, "voices_dir", lambda: d)
    return d


def _fill(d: Path, *slots: int) -> None:
    for n in slots:
        (d / f"slot{n}.wav").write_bytes(b"RIFFFAKEWAVE")


def test_filled_slots(_slots: Path) -> None:
    assert voices.filled_slots() == []
    _fill(_slots, 2, 4)
    assert voices.filled_slots() == [2, 4]


def test_default_slot(_slots: Path) -> None:
    assert voices.default_slot() is None  # no slots filled
    _fill(_slots, 3, 5)
    assert voices.default_slot() == 3  # lowest filled wins


def test_resolve_no_slots_is_legacy_none(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        assert voices.resolve(conn, "random") is None
        assert voices.resolve(conn, "2") is None


def test_resolve_forced_slot(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    _fill(_slots, 1, 3)
    with database.connection(env) as conn:
        assert voices.resolve(conn, "3") == "3"
        # A forced-but-empty slot falls back to a filled one.
        assert voices.resolve(conn, "5") in {"1", "3"}


def test_resolve_random_picks_filled(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    _fill(_slots, 2)
    with database.connection(env) as conn:
        assert voices.resolve(conn, "random") == "2"
        assert voices.resolve(conn, None) == "2"


def test_resolve_last_used(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    _fill(_slots, 1, 4)
    with database.connection(env) as conn:
        conn.execute(
            "INSERT INTO jobs (id, url, episode_id, status, voice_id) "
            "VALUES ('j1', 'u', 'e1', 'done', '4')"
        )
        conn.commit()
        assert voices.resolve(conn, "last") == "4"


def test_labels_round_trip(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        voices.set_label(conn, 1, "Morgan")
        voices.set_label(conn, 2, "Alex")
        assert voices.get_labels(conn) == {"1": "Morgan", "2": "Alex"}
        voices.set_label(conn, 1, "")  # clearing removes it
        assert voices.get_labels(conn) == {"2": "Alex"}


def test_label_for(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        # No slot loaded: a None voice_id is the legacy "Default".
        assert voices.label_for(conn, None) == "Default"
        # With a slot loaded, None resolves to the default (lowest) slot -- the voice
        # synthesis falls back to -- so the label matches the audio.
        _fill(_slots, 2)
        assert voices.label_for(conn, None) == "Slot 2"
        assert voices.label_for(conn, "3") == "Slot 3"  # explicit unlabelled slot
        voices.set_label(conn, 3, "Morgan")
        assert voices.label_for(conn, "3") == "Morgan"


def test_job_ready_and_setup_step_differ_for_an_unnamed_clip(env: Path, _slots: Path) -> None:
    database.run_migrations(env)
    local = Settings(TTS_BACKEND="wrapper")
    remote = Settings(TTS_BACKEND="openai-api", TTS_API_BASE_URL="http://tts.test/v1")
    with database.connection(env) as conn:
        assert not voices.job_ready(local)
        assert not voices.setup_step_done(conn, local)
        _fill(_slots, 1)  # a clip with no name
        assert voices.job_ready(local)
        assert not voices.setup_step_done(conn, local)
        voices.set_label(conn, 1, "Morgan")
        assert voices.setup_step_done(conn, local)
        assert voices.job_ready(remote) and voices.setup_step_done(conn, remote)
