from __future__ import annotations

import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import audio_analysis, episodes, jobs, pipeline, tts_cache
from app.services import tts as tts_mod
from fastapi.testclient import TestClient

from tests.helper_tts_stage import chunk_texts, make_job, spy_guard, wire_fake_chunks
from tests.test_pipeline import (
    _job_after,
    _seed_job,
    _stub_full_chain,
    _write_drone_wav,
    _write_speechlike_wav,
)


def _set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


# (total chunks, unresolved_at, attempts_for, env, expected calls, expected last guard
# call, trips). The guard is reached once per chunk, so the last (attempted, unresolved)
# pair shows what it counted.
_CASES = {
    "below_minimum": (29, lambda i: True, lambda i: 1, {}, 29, (29, 29), False),
    "one_in_88_up_front": (88, lambda i: i < 1, lambda i: 1, {}, 88, (88, 1), False),
    "two_in_53_up_front": (53, lambda i: i < 2, lambda i: 1, {}, 53, (53, 2), False),
    "one_in_34_up_front": (34, lambda i: i < 1, lambda i: 1, {}, 34, (34, 1), False),
    "share_stays_under_ratio": (60, lambda i: i < 8, lambda i: 1, {}, 60, (60, 8), False),
    "recovered_regens_do_not_count": (100, lambda i: False, lambda i: 3, {}, 100, (100, 0), False),
    "exactly_at_the_ratio": (100, lambda i: i < 9, lambda i: 1, {}, 30, (30, 9), True),
    "ratio_zero_disables": (
        100, lambda i: True, lambda i: 1, {"TTS_ABORT_UNRESOLVED_RATIO": "0"}, 100, (100, 100), False
    ),
    "min_chunks_setting": (
        100, lambda i: True, lambda i: 1, {"TTS_ABORT_MIN_CHUNKS": "5"}, 5, (5, 5), True
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", list(_CASES))
async def test_guard_counts_and_trips(
    env: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    total, unresolved_at, attempts_for, overrides, calls, last_guard, trips = _CASES[case]
    _set_env(monkeypatch, **overrides)
    database.run_migrations(env)
    fake = wire_fake_chunks(monkeypatch, unresolved_at=unresolved_at, attempts_for=attempts_for)
    run = pipeline._stage_tts(make_job(), chunk_texts(total), get_settings())
    if trips:
        with pytest.raises(pipeline.TTSUnresolvedAbortError):
            await run
    else:
        await run
    assert len(fake.calls) == calls
    assert fake.guard_calls[-1] == last_guard
    assert len(fake.guard_calls) == calls


async def test_all_unresolved_stops_at_the_minimum_chunk(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    database.run_migrations(env)
    fake = wire_fake_chunks(monkeypatch, unresolved_at=lambda i: True)
    with (
        caplog.at_level(logging.INFO, logger="app.services.pipeline"),
        pytest.raises(pipeline.TTSUnresolvedAbortError) as exc_info,
    ):
        await pipeline._stage_tts(make_job(), chunk_texts(100), get_settings())
    assert len(fake.calls) == 30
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
    done = [r for r in caplog.records if getattr(r, "event", None) == "tts_chunk_done"]
    assert len(done) == 30
    assert all(r.degraded_kept is True for r in done)


async def test_chunk_done_log_always_carries_degraded_kept(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    database.run_migrations(env)
    wire_fake_chunks(monkeypatch)

    async def _bare_gen(_job, _text, _index, _settings, *a, **_kw):
        result = tts_mod.GenerateResult(wav_path="/tmp/x.wav", duration_secs=1.0, sample_rate=1)
        return result, 1

    monkeypatch.setattr(pipeline, "_generate_chunk_quality_checked", _bare_gen)
    with caplog.at_level(logging.INFO, logger="app.services.pipeline"):
        await pipeline._stage_tts(make_job(), chunk_texts(2), get_settings())
    done = [r for r in caplog.records if getattr(r, "event", None) == "tts_chunk_done"]
    assert [r.degraded_kept for r in done] == [False, False]


async def test_observed_bad_job_profile_stops_at_chunk_30(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """69 unresolved of the first 161 chunks, failures from chunk 2 onward, spread evenly."""

    database.run_migrations(env)
    fake = wire_fake_chunks(
        monkeypatch, unresolved_at=lambda i: i >= 1 and (i * 69) // 160 > ((i - 1) * 69) // 160
    )
    with pytest.raises(pipeline.TTSUnresolvedAbortError):
        await pipeline._stage_tts(make_job(), chunk_texts(412), get_settings())
    assert len(fake.calls) == 30


async def test_job_ends_failed_with_message_no_episode_and_webhook(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, TTS_ABORT_MIN_CHUNKS="5")
    database.run_migrations(env)
    _stub_full_chain(monkeypatch)
    wire_fake_chunks(monkeypatch, unresolved_at=lambda i: True)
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


async def test_cancel_during_the_tripping_chunk_ends_cancelled(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, TTS_ABORT_MIN_CHUNKS="5")
    database.run_migrations(env)
    _stub_full_chain(monkeypatch)
    job = _seed_job(env)

    def _cancel_at_fifth(index: int) -> None:
        if index == 4:  # the chunk whose guard check would otherwise trip
            conn = database.connect(database.db_path(env))
            try:
                jobs.mark_cancelled(conn, job.id)
            finally:
                conn.close()

    wire_fake_chunks(monkeypatch, unresolved_at=lambda i: True, on_chunk=_cancel_at_fifth)
    fired: list[str] = []
    monkeypatch.setattr(pipeline, "_fire_webhook", lambda event, *_a: fired.append(event))

    await pipeline.process_job(job, get_settings())

    assert _job_after(env, job.id).status == "cancelled"
    assert fired == []


# Chunk kinds for the real-generator tests: "pitch" fails only on pitch drift, "asr" fails
# the transcript check, "ok" passes.
_TEXT = "alpha beta gamma delta"


def _wire_real_generator(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind) -> dict[str, str]:
    state = {"kind": "ok"}

    async def _fake_tts(text, episode_id, chunk_index, settings, seed=None, verify=False, **_kw):
        state["kind"] = kind(chunk_index)
        wav = tmp_path / f"{episode_id}_chunk_{chunk_index}.wav"
        _write_speechlike_wav(wav)
        transcript = "zzz zzz zzz zzz" if state["kind"] == "asr" else text
        return tts_mod.GenerateResult(
            wav_path=str(wav), duration_secs=2.0, sample_rate=24000, transcript=transcript
        )

    async def _fake_select(_settings, _slot):
        pass

    def _deviation(self, _f0):
        return 11.0 if state["kind"] == "pitch" else 0.0

    monkeypatch.setattr(tts_mod, "generate_chunk_with_retry", _fake_tts)
    monkeypatch.setattr(tts_mod, "select_voice_with_retry", _fake_select)
    monkeypatch.setattr(audio_analysis.PitchTracker, "deviation_semitones", _deviation)
    monkeypatch.setattr(pipeline, "_set_progress", lambda *a, **k: None)
    return state


# kind(i), total chunks, expected last guard call, trips
_REAL_CASES = {
    "all_pitch_only_kept_closest": (lambda i: "pitch", 40, (40, 0), False),
    "all_asr_kept_last": (lambda i: "asr", 40, (30, 30), True),
    "mixed_few_asr": (lambda i: "asr" if i % 6 == 0 else "pitch", 40, (40, 7), False),
    "mixed_many_asr": (lambda i: "asr" if i % 2 else "pitch", 40, (30, 15), True),
}


@pytest.mark.parametrize("case", list(_REAL_CASES))
async def test_real_chunk_outcomes_decide_what_counts(
    env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    kind, total, last_guard, trips = _REAL_CASES[case]
    _set_env(monkeypatch, WHISPER_VERIFY_ENABLED="true", TTS_CHUNK_CACHE_ENABLED="false")
    database.run_migrations(env)
    _wire_real_generator(monkeypatch, tmp_path, kind)
    seen = spy_guard(monkeypatch)
    run = pipeline._stage_tts(_seed_job(env), [_TEXT] * total, get_settings())
    if trips:
        with pytest.raises(pipeline.TTSUnresolvedAbortError):
            await run
    else:
        await run
    assert seen[-1] == last_guard


@pytest.mark.parametrize(
    ("kept", "reasons", "degraded"),
    [
        ("closest_pitch", ["pitch_drift"], False),
        ("closest_pitch", ["asr_divergence"], False),  # last take bad, earlier pitch-only restored
        ("last", ["pitch_drift"], False),  # sidecar copy failed, last take is pitch-only
        ("last", ["asr_divergent_run"], True),
        ("last", ["asr_divergence"], True),
        ("last", ["pitch_drift", "asr_divergence"], True),
        ("last", ["drone"], True),
    ],
)
def test_kept_audio_is_degraded_rule(kept: str, reasons: list[str], degraded: bool) -> None:
    assert pipeline._kept_audio_is_degraded(kept, reasons) is degraded


async def test_cache_hits_count_as_attempted_and_follow_current_checks(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _set_env(monkeypatch, TTS_MODEL="chatterbox-turbo", AUDIO_ANALYSIS_MAX_REGEN="1")
    database.run_migrations(env)
    synth = {"n": 0, "drone": True}

    async def _fake_tts(text, episode_id, chunk_index, settings, seed=None, verify=False, **_kw):
        synth["n"] += 1
        wav = tmp_path / f"synth-{synth['n']}.wav"
        (_write_drone_wav if synth["drone"] else _write_speechlike_wav)(wav)
        return tts_mod.GenerateResult(wav_path=str(wav), duration_secs=2.0, sample_rate=24000)

    async def _fake_select(_settings, _slot):
        pass

    monkeypatch.setattr(tts_mod, "generate_chunk_with_retry", _fake_tts)
    monkeypatch.setattr(tts_mod, "select_voice_with_retry", _fake_select)
    monkeypatch.setattr(tts_mod, "select_model_with_retry", _fake_select)
    monkeypatch.setattr(pipeline, "_set_progress", lambda *a, **k: None)
    seen = spy_guard(monkeypatch)
    voice_one = make_job("c1", "cep", voice_id="1")

    # Stored while analysis was off, so the cached take is unverified drone audio.
    _set_env(monkeypatch, AUDIO_ANALYSIS_ENABLED="false")
    await pipeline._stage_tts(voice_one, ["two words here now"], get_settings())
    assert synth["n"] == 1

    # Cached drone audio now fails the current checks; regens stay bad: counted unresolved.
    _set_env(monkeypatch, AUDIO_ANALYSIS_ENABLED="true")
    with caplog.at_level(logging.INFO, logger="app.services.pipeline"):
        await pipeline._stage_tts(voice_one, ["two words here now"], get_settings())
    assert any(getattr(r, "event", None) == "tts_cache_hit" for r in caplog.records)
    assert synth["n"] == 2  # one regeneration after the cache hit, not a fresh baseline too
    assert seen == [(1, 0), (1, 1)]

    # Cached audio that passes the current checks counts as attempted and resolved.
    synth["drone"] = False
    _write_speechlike_wav(next(tts_cache.cache_dir(env).glob("*.wav")))
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.services.pipeline"):
        await pipeline._stage_tts(voice_one, ["two words here now"], get_settings())
    assert any(getattr(r, "event", None) == "tts_cache_hit" for r in caplog.records)
    assert synth["n"] == 2
    assert seen[-1] == (1, 0)


def _chunk_wavs(env: Path, episode_id: str) -> list[Path]:
    return sorted(media_dir(get_settings()).glob(f"{episode_id}_chunk_*.wav*"))


async def _run_failing_tts_job(
    env: Path, monkeypatch: pytest.MonkeyPatch, *, abort: bool
) -> tuple[jobs.Job, Path, Path]:
    _set_env(monkeypatch, TTS_ABORT_MIN_CHUNKS="5")
    database.run_migrations(env)
    _stub_full_chain(monkeypatch)
    job = _seed_job(env)
    out = media_dir(get_settings())
    out.mkdir(parents=True, exist_ok=True)
    other = out / "other_chunk_0.wav"
    other.write_bytes(b"WAV")
    cached = tts_cache.cache_dir(env) / "keep.wav"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"CACHED")

    def _fail_at_fourth(index: int) -> None:
        if index == 3:
            raise tts_mod.TTSError("wrapper exploded")

    wire_fake_chunks(
        monkeypatch,
        unresolved_at=lambda i: abort,
        wav_dir=out,
        on_chunk=None if abort else _fail_at_fourth,
    )
    (out / f"{job.episode_id}_chunk_9.wav.pitchbest").write_bytes(b"SIDE")
    await pipeline.process_job(job, get_settings())
    return job, other, cached


@pytest.mark.parametrize("abort", [True, False], ids=["early_stop", "tts_error"])
async def test_failed_tts_stage_removes_its_chunk_wavs_and_keeps_the_cache(
    env: Path, monkeypatch: pytest.MonkeyPatch, abort: bool
) -> None:
    job, other, cached = await _run_failing_tts_job(env, monkeypatch, abort=abort)
    assert _job_after(env, job.id).status == "failed"
    assert _chunk_wavs(env, job.episode_id) == []
    assert other.read_bytes() == b"WAV"
    assert cached.read_bytes() == b"CACHED"


def test_abort_settings_defaults_bounds_and_round_trip(env: Path) -> None:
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
