from __future__ import annotations

from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.services import pipeline

from tests.helper_tts_stage import FakeChunks, chunk_texts, make_job, wire_fake_chunks


def _wire(monkeypatch: pytest.MonkeyPatch) -> FakeChunks:
    return wire_fake_chunks(monkeypatch, attempts_for=lambda i: 2 if i in (0, 1) else 1)


async def test_adaptive_max_chars_lowers_after_early_qa_failures(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two chunks inside the first _ADAPTIVE_WINDOW needing a regen (attempts > 1)
    lower max_chars for every chunk from that point on; the two chunks that
    triggered it, and everything before them, still got the operator's
    configured baseline (None)."""

    database.run_migrations(env)
    fake = _wire(monkeypatch)

    settings = get_settings()
    await pipeline._stage_tts(make_job("ajob", "e1"), chunk_texts(5), settings)

    expected = int(
        pipeline.clamp_to_bounds(
            settings.CHATTERBOX_MAX_CHARS * pipeline._ADAPTIVE_FACTOR,
            pipeline._MAX_CHARS_BOUNDS,
        )
    )
    assert fake.base_max_chars == [None, None, expected, expected, expected]


async def test_adaptive_max_chars_disabled_never_overrides(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same early-failure pattern, but with the setting off: max_chars must stay
    at the operator's baseline (None) for the whole job."""

    database.run_migrations(env)
    fake = _wire(monkeypatch)
    monkeypatch.setenv("TTS_ADAPTIVE_MAX_CHARS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        await pipeline._stage_tts(make_job("ajob2", "e2"), chunk_texts(5), settings)
    finally:
        get_settings.cache_clear()

    assert fake.base_max_chars == [None, None, None, None, None]
