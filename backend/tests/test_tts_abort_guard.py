from __future__ import annotations

import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.services import episodes, jobs, pipeline
from app.services import tts as tts_mod
from fastapi.testclient import TestClient

from tests.test_pipeline import _job_after, _seed_job, _stub_full_chain


def _job() -> jobs.Job:
    return jobs.Job(
        id="gjob",
        url="u",
        episode_id="gep",
        status="processing",
        stage="tts",
        error=None,
        created_at="t",
        updated_at="t",
        voice_id="2",
    )


def _wire(monkeypatch: pytest.MonkeyPatch, unresolved_at, attempts_for=lambda i: 1) -> list[int]:
    """Fake chunk generator: chunk i is unresolved when unresolved_at(i) is true."""

    calls: list[int] = []

    async def _fake_select(_settings, _slot):
        pass

    async def _fake_gen(_job, _text, index, _settings, *a, outcome_out=None, **_kw):
        calls.append(index)
        if outcome_out is not None and unresolved_at(index):
            outcome_out["unresolved"] = True
        result = tts_mod.GenerateResult(
            wav_path=f"/tmp/c{index}.wav", duration_secs=1.0, sample_rate=24000
        )
        return result, attempts_for(index)

    monkeypatch.setattr(tts_mod, "select_voice_with_retry", _fake_select)
    monkeypatch.setattr(pipeline, "_generate_chunk_quality_checked", _fake_gen)
    monkeypatch.setattr(pipeline, "_set_progress", lambda *a, **k: None)
    return calls


def _chunks(n: int) -> list[str]:
    return [f"chunk {i}" for i in range(n)]


async def test_all_unresolved_stops_at_the_minimum_chunk(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: True)
    with (
        caplog.at_level(logging.ERROR, logger="app.services.pipeline"),
        pytest.raises(pipeline.TTSUnresolvedAbortError) as exc_info,
    ):
        await pipeline._stage_tts(_job(), _chunks(100), get_settings())
    assert len(calls) == 30
    assert str(exc_info.value) == (
        "Narration stopped: 30 of the first 30 sections could not be read clearly. "
        "This usually means the article is mostly tables, code, or lists."
    )
    record = next(
        r for r in caplog.records if getattr(r, "event", None) == "tts_aborted_unresolved"
    )
    assert record.attempted == 30
    assert record.unresolved == 30
    assert record.min_chunks == 30
    assert record.ratio_threshold == 0.3
    assert record.total_chunks == 100


async def test_does_not_trip_below_the_minimum(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: True)
    await pipeline._stage_tts(_job(), _chunks(29), get_settings())
    assert len(calls) == 29


@pytest.mark.parametrize(("total", "bad"), [(88, 1), (53, 2), (34, 1)])
async def test_normal_job_profiles_do_not_trip(
    env: Path, monkeypatch: pytest.MonkeyPatch, total: int, bad: int
) -> None:
    """Worst case for the rule: the unresolved chunks come first."""

    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: i < bad)
    await pipeline._stage_tts(_job(), _chunks(total), get_settings())
    assert len(calls) == total


async def test_observed_bad_job_profile_stops_at_chunk_30(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """69 unresolved of the first 161 chunks, failures from chunk 2 onward, spread evenly."""

    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: i >= 1 and (i * 69) // 160 > ((i - 1) * 69) // 160)
    with pytest.raises(pipeline.TTSUnresolvedAbortError):
        await pipeline._stage_tts(_job(), _chunks(412), get_settings())
    assert len(calls) == 30


async def test_recovered_regenerations_do_not_count(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: False, attempts_for=lambda i: 3)
    await pipeline._stage_tts(_job(), _chunks(100), get_settings())
    assert len(calls) == 100


async def test_cache_hits_count_as_attempted_and_resolved(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """8 unresolved chunks stay under 0.3 as the resolved chunks (cache hits included) pile up."""

    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: i < 8)
    await pipeline._stage_tts(_job(), _chunks(60), get_settings())
    assert len(calls) == 60


async def test_trips_at_exactly_the_ratio(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: i < 9)
    with pytest.raises(pipeline.TTSUnresolvedAbortError):
        await pipeline._stage_tts(_job(), _chunks(100), get_settings())
    assert len(calls) == 30


async def test_ratio_zero_disables_the_guard(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_ABORT_UNRESOLVED_RATIO", "0")
    get_settings.cache_clear()
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: True)
    await pipeline._stage_tts(_job(), _chunks(100), get_settings())
    assert len(calls) == 100


async def test_min_chunks_setting_is_honored(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_ABORT_MIN_CHUNKS", "5")
    get_settings.cache_clear()
    database.run_migrations(env)
    calls = _wire(monkeypatch, lambda i: True)
    with pytest.raises(pipeline.TTSUnresolvedAbortError):
        await pipeline._stage_tts(_job(), _chunks(100), get_settings())
    assert len(calls) == 5


async def test_job_ends_failed_with_message_no_episode_and_webhook(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_ABORT_MIN_CHUNKS", "5")
    get_settings.cache_clear()
    database.run_migrations(env)
    _stub_full_chain(monkeypatch)
    _wire(monkeypatch, lambda i: True)
    fired: list[str] = []
    monkeypatch.setattr(pipeline, "_fire_webhook", lambda event, *_a: fired.append(event))

    job = _seed_job(env)
    await pipeline.process_job(job, get_settings())

    after = _job_after(env, job.id)
    assert after.status == "failed"
    assert after.stage == "tts"
    assert after.error is not None
    assert after.error.startswith("Narration stopped: ")
    assert "of the first" in after.error
    assert fired == ["episode.failed"]
    conn = database.connect(database.db_path(env))
    try:
        assert episodes.get_by_id(conn, job.episode_id) is None
    finally:
        conn.close()


async def test_reprocess_runs_the_guard_again(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database.run_migrations(env)
    _wire(monkeypatch, lambda i: True)
    for _ in range(2):
        with pytest.raises(pipeline.TTSUnresolvedAbortError):
            await pipeline._stage_tts(_job(), _chunks(100), get_settings())


async def test_chunk_check_reports_unresolved_only_when_regens_are_exhausted(
    env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AUDIO_ANALYSIS_ENABLED", "false")
    monkeypatch.setenv("WHISPER_VERIFY_ENABLED", "true")
    get_settings.cache_clear()
    database.run_migrations(env)
    text = " ".join(f"tok{i}" for i in range(40))
    transcripts = {"bad": "zzz " * 40, "good": text}
    state = {"calls": 0, "recover_on": None}

    async def _fake_tts(text, episode_id, chunk_index, settings, seed=None, verify=False, **_kw):
        state["calls"] += 1
        good = state["recover_on"] is not None and state["calls"] >= state["recover_on"]
        return tts_mod.GenerateResult(
            wav_path=str(tmp_path / "ep_chunk_0.wav"),
            duration_secs=1.0,
            sample_rate=24000,
            transcript=transcripts["good" if good else "bad"],
        )

    monkeypatch.setattr(tts_mod, "generate_chunk_with_retry", _fake_tts)
    job = _seed_job(env)

    exhausted: dict[str, bool] = {}
    await pipeline._generate_chunk_quality_checked(
        job, text, 0, get_settings(), outcome_out=exhausted
    )
    assert exhausted == {"unresolved": True}

    state.update(calls=0, recover_on=2)  # first take bad, regeneration recovers
    recovered: dict[str, bool] = {}
    await pipeline._generate_chunk_quality_checked(
        job, text, 0, get_settings(), outcome_out=recovered
    )
    assert recovered == {}


def test_abort_settings_defaults_bounds_and_round_trip(env: Path) -> None:
    from app.main import create_app

    database.run_migrations(env)
    bad = [
        {"TTS_ABORT_MIN_CHUNKS": 4},
        {"TTS_ABORT_MIN_CHUNKS": 1001},
        {"TTS_ABORT_UNRESOLVED_RATIO": -0.1},
        {"TTS_ABORT_UNRESOLVED_RATIO": 1.1},
    ]
    with TestClient(create_app()) as client:
        defaults = client.get("/api/v1/settings").json()["defaults"]
        assert defaults["TTS_ABORT_MIN_CHUNKS"] == 30
        assert defaults["TTS_ABORT_UNRESOLVED_RATIO"] == 0.3
        for payload in bad:
            assert client.put("/api/v1/settings", json=payload).status_code == 400, payload
        updates = {"TTS_ABORT_MIN_CHUNKS": 5, "TTS_ABORT_UNRESOLVED_RATIO": 0}
        response = client.put("/api/v1/settings", json=updates)
        assert response.status_code == 200
        assert response.json()["values"] == updates
        edge = {"TTS_ABORT_MIN_CHUNKS": 1000, "TTS_ABORT_UNRESOLVED_RATIO": 1}
        assert client.put("/api/v1/settings", json=edge).status_code == 200
        reset = client.put("/api/v1/settings", json=dict.fromkeys(edge))
        assert reset.json()["values"] == {}
