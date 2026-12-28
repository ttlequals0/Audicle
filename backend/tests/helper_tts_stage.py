"""Shared fakes for tests that drive ``pipeline._stage_tts`` without a wrapper."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from app.services import jobs, pipeline
from app.services import tts as tts_mod


def make_job(job_id: str = "gjob", episode_id: str = "gep", voice_id: str = "2") -> jobs.Job:
    return jobs.Job(
        id=job_id,
        url="u",
        episode_id=episode_id,
        status="processing",
        stage="tts",
        error=None,
        created_at="t",
        updated_at="t",
        voice_id=voice_id,
    )


def chunk_texts(n: int) -> list[str]:
    return [f"chunk {i}" for i in range(n)]


@dataclass
class FakeChunks:
    calls: list[int] = field(default_factory=list)
    base_max_chars: list[int | None] = field(default_factory=list)
    guard_calls: list[tuple[int, int]] = field(default_factory=list)


def spy_guard(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """Record ``(attempted, unresolved)`` each time the early-stop guard is reached."""

    seen: list[tuple[int, int]] = []
    real = pipeline._raise_if_mostly_unresolved

    def _spy(settings, attempted, unresolved, total):
        seen.append((attempted, unresolved))
        real(settings, attempted, unresolved, total)

    monkeypatch.setattr(pipeline, "_raise_if_mostly_unresolved", _spy)
    return seen


def wire_fake_chunks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    unresolved_at: Callable[[int], bool] = lambda i: False,
    attempts_for: Callable[[int], int] = lambda i: 1,
    wav_dir: Path | None = None,
    on_chunk: Callable[[int], None] | None = None,
) -> FakeChunks:
    """Replace the per-chunk generator. Chunk ``i`` reports a degraded kept take when
    ``unresolved_at(i)`` and ``attempts_for(i)`` tries. With ``wav_dir`` it writes the
    per-chunk WAV the real wrapper would. ``on_chunk`` runs first, so it can fail or
    cancel the job at a chosen chunk."""

    fake = FakeChunks()

    async def _fake_select(_settings, _slot):
        pass

    async def _fake_gen(
        job,
        _text,
        index,
        _settings,
        slot=None,
        pitch_tracker=None,
        model_confirmed=True,
        base_max_chars=None,
        source_text=None,
        metrics_out=None,
    ):
        fake.calls.append(index)
        fake.base_max_chars.append(base_max_chars)
        if on_chunk is not None:
            on_chunk(index)
        if wav_dir is not None:
            wav_dir.mkdir(parents=True, exist_ok=True)
            wav_path = str(wav_dir / f"{job.episode_id}_chunk_{index}.wav")
            Path(wav_path).write_bytes(b"WAV")
        else:
            wav_path = f"/tmp/c{index}.wav"
        if metrics_out is not None:
            metrics_out["degraded_kept"] = unresolved_at(index)
        result = tts_mod.GenerateResult(wav_path=wav_path, duration_secs=1.0, sample_rate=24000)
        return result, attempts_for(index)

    monkeypatch.setattr(tts_mod, "select_voice_with_retry", _fake_select)
    monkeypatch.setattr(tts_mod, "select_voice", _fake_select)
    monkeypatch.setattr(pipeline, "_generate_chunk_quality_checked", _fake_gen)
    monkeypatch.setattr(pipeline, "_set_progress", lambda *a, **k: None)
    fake.guard_calls = spy_guard(monkeypatch)
    return fake
