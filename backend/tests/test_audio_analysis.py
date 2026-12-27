"""Post-TTS chunk quality detector (audio_analysis).

Pure numpy/torch metrics -- no ffmpeg -- so these run unconditionally. Each
helper synthesizes a waveform with a known failure signature (flat drone, steady
noise, mostly-silent, over-long) or a speech-like signal that must pass.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from app.config import get_settings
from app.services import audio_analysis

_SR = 24000


def _drone(duration_secs: float = 1.0, freq: float = 440.0, amp: float = 0.5) -> torch.Tensor:
    n = round(duration_secs * _SR)
    t = torch.arange(n, dtype=torch.float32) / _SR
    return (amp * torch.sin(2 * torch.pi * freq * t)).unsqueeze(0)


def _white_noise(duration_secs: float = 1.0, amp: float = 0.1, seed: int = 0) -> torch.Tensor:
    n = round(duration_secs * _SR)
    rng = np.random.default_rng(seed)
    return torch.from_numpy((amp * rng.standard_normal(n)).astype(np.float32)).unsqueeze(0)


def _speechlike(duration_secs: float = 2.0, carrier: float = 180.0, amp: float = 0.6) -> torch.Tensor:
    """A carrier under a 4 Hz syllabic envelope with two silent pauses -- the
    high envelope variance a real narrated chunk has."""

    n = round(duration_secs * _SR)
    t = torch.arange(n, dtype=torch.float32) / _SR
    env = 0.5 + 0.5 * torch.sin(2 * torch.pi * 4.0 * t)
    env[(t > 0.7) & (t < 0.95)] = 0.0  # a pause between "words"
    env[(t > 1.5) & (t < 1.7)] = 0.0
    return (amp * torch.sin(2 * torch.pi * carrier * t) * env).unsqueeze(0)


def _mostly_silent(duration_secs: float = 2.0) -> torch.Tensor:
    n = round(duration_secs * _SR)
    wave = torch.zeros(n)
    island = round(0.05 * _SR)  # a 50 ms voiced blip in an otherwise empty chunk
    t = torch.arange(island, dtype=torch.float32) / _SR
    wave[:island] = 0.5 * torch.sin(2 * torch.pi * 200 * t)
    return wave.unsqueeze(0)


def test_flags_constant_tone_as_drone(env: Path) -> None:
    verdict = audio_analysis.analyze_chunk(_drone(), _SR, word_count=5, settings=get_settings())
    assert verdict.ok is False
    assert "flat_envelope" in verdict.reasons


def test_flags_white_noise(env: Path) -> None:
    verdict = audio_analysis.analyze_chunk(
        _white_noise(), _SR, word_count=5, settings=get_settings()
    )
    assert verdict.ok is False
    assert "broadband_noise" in verdict.reasons


def test_passes_speechlike(env: Path) -> None:
    verdict = audio_analysis.analyze_chunk(
        _speechlike(), _SR, word_count=5, settings=get_settings()
    )
    assert verdict.ok is True, verdict.reasons


def test_flags_overlong_duration(env: Path) -> None:
    # Envelope is fine, but 1 word can't fill 3 seconds -> repetition signature.
    verdict = audio_analysis.analyze_chunk(
        _speechlike(duration_secs=3.0), _SR, word_count=1, settings=get_settings()
    )
    assert verdict.ok is False
    assert "overlong" in verdict.reasons


def test_short_chunk_not_flagged_overlong(env: Path) -> None:
    # Regression (prod chunk 119): a 1-word chunk that reads in ~1s is normal,
    # not "overlong". The plain words-per-second model called it ~3.5x too long
    # because it ignores the fixed per-chunk overhead (silence + a single word).
    verdict = audio_analysis.analyze_chunk(
        _speechlike(duration_secs=1.0), _SR, word_count=1, settings=get_settings()
    )
    assert "overlong" not in verdict.reasons


def test_flags_mostly_silent(env: Path) -> None:
    verdict = audio_analysis.analyze_chunk(
        _mostly_silent(), _SR, word_count=5, settings=get_settings()
    )
    assert verdict.ok is False
    assert "mostly_silent" in verdict.reasons


def test_short_chunk_is_ok(env: Path) -> None:
    # Shorter than one analysis frame -> degenerate verdict, never flagged.
    verdict = audio_analysis.analyze_chunk(
        torch.zeros((1, 100)), _SR, word_count=1, settings=get_settings()
    )
    assert verdict.ok is True


def test_rms_cv_orders_speech_above_drone(env: Path) -> None:
    settings = get_settings()
    speech = audio_analysis.analyze_chunk(_speechlike(), _SR, 5, settings)
    drone = audio_analysis.analyze_chunk(_drone(), _SR, 5, settings)
    # Ordering is robust even if absolute thresholds drift during tuning.
    assert speech.metrics.rms_cv > drone.metrics.rms_cv


def test_analyze_wav_path_loads_and_flags(env: Path, tmp_path: Path) -> None:
    path = tmp_path / "chunk.wav"
    sf.write(str(path), _drone().squeeze(0).numpy(), _SR, subtype="PCM_16")
    verdict = audio_analysis.analyze_wav_path(path, word_count=5, settings=get_settings())
    assert verdict.ok is False


def test_windowed_gate_flags_localized_drone(env: Path) -> None:
    # A 5 s tone inside 25 s of speech is ~20% of the chunk: too diluted for the
    # whole-chunk reductions, caught by the windowed pass (2a).
    speech = _speechlike(duration_secs=25.0)
    drone = _drone(duration_secs=5.0, freq=217.0, amp=0.35)
    spliced = torch.cat(
        [speech[:, : 10 * _SR], drone, speech[:, 10 * _SR : 20 * _SR]], dim=1
    )
    settings = get_settings()
    clean = audio_analysis.analyze_chunk(speech, _SR, word_count=65, settings=settings)
    assert clean.ok is True, clean.reasons
    verdict = audio_analysis.analyze_chunk(spliced, _SR, word_count=65, settings=settings)
    assert verdict.ok is False
    assert "flat_envelope" in verdict.reasons


def test_worst_window_metrics_reported(env: Path) -> None:
    speech = _speechlike(duration_secs=25.0)
    drone = _drone(duration_secs=5.0, freq=217.0, amp=0.35)
    spliced = torch.cat(
        [speech[:, : 10 * _SR], drone, speech[:, 10 * _SR : 20 * _SR]], dim=1
    )
    settings = get_settings()
    metrics = audio_analysis.analyze_chunk(
        spliced, _SR, word_count=65, settings=settings
    ).metrics
    assert metrics.worst_window_rms_cv < metrics.rms_cv
    assert metrics.worst_window_rms_cv < settings.AUDIO_ANALYSIS_MIN_RMS_CV
    assert metrics.worst_window_crest < settings.AUDIO_ANALYSIS_MIN_CREST


def test_median_f0_matches_carrier(env: Path) -> None:
    metrics = audio_analysis.analyze_chunk(
        _speechlike(duration_secs=5.0, carrier=180.0), _SR, word_count=12, settings=get_settings()
    ).metrics
    assert 170.0 <= metrics.median_f0_hz <= 190.0


def test_median_f0_zero_for_noise(env: Path) -> None:
    metrics = audio_analysis.analyze_chunk(
        _white_noise(duration_secs=2.0), _SR, word_count=5, settings=get_settings()
    ).metrics
    assert metrics.median_f0_hz == 0.0


def test_pitch_tracker_warms_up_then_flags_semitone_drift(env: Path) -> None:
    settings = get_settings()
    tracker = audio_analysis.PitchTracker(settings)
    # No reference until AUDIO_ANALYSIS_F0_WARMUP_CHUNKS chunks are accepted.
    assert tracker.deviation_semitones(200.0) is None
    for f0 in (100.0, 101.0, 99.0):
        tracker.accept(f0)
    # 119 Hz against a 100 Hz reference is ~3 semitones.
    dev = tracker.deviation_semitones(119.0)
    assert dev is not None and 2.5 < dev < 3.5
    # An unmeasured chunk (f0=0) is never judged.
    assert tracker.deviation_semitones(0.0) is None


def _looped(duration_secs: float = 6.0, period_secs: float = 0.5) -> torch.Tensor:
    rng = np.random.default_rng(1)
    n_period = round(period_secs * _SR)
    env = np.repeat(rng.uniform(0.05, 1.0, 50), n_period // 50)
    burst = (env * rng.standard_normal(n_period)).astype(np.float32) * 0.3
    reps = round(duration_secs / period_secs)
    return torch.from_numpy(np.tile(burst, reps)).unsqueeze(0)


def _random_envelope(duration_secs: float = 6.0, seed: int = 7) -> torch.Tensor:
    rng = np.random.default_rng(seed)
    n = round(duration_secs * _SR)
    seg = _SR // 20
    env = np.repeat(rng.uniform(0.05, 1.0, n // seg + 1), seg)[:n]
    return torch.from_numpy((0.3 * env * rng.standard_normal(n)).astype(np.float32)).unsqueeze(0)


def test_clipped_fraction_zero_for_unclipped_sine(env: Path) -> None:
    v = audio_analysis.analyze_chunk(_drone(amp=0.5), _SR, 5, get_settings())
    assert v.metrics.clipped_fraction == 0.0


def test_clipped_fraction_matches_analytic_value(env: Path) -> None:
    wave = torch.clamp(_drone(duration_secs=2.0, amp=3.0), -1.0, 1.0)
    v = audio_analysis.analyze_chunk(wave, _SR, 5, get_settings())
    # |3 sin| >= 0.999 when |sin| >= 0.333: fraction 1 - (2/pi) * asin(1/3)
    expected = 1 - (2 / np.pi) * np.arcsin(0.999 / 3.0)
    assert abs(v.metrics.clipped_fraction - expected) < 0.01
    assert v.metrics.clipped_fraction > 0.5


def test_repeat_detects_loop(env: Path) -> None:
    m = audio_analysis.analyze_chunk(_looped(), _SR, 15, get_settings()).metrics
    assert m.repeat_max_similarity >= 0.9
    assert m.repeat_window_count >= 1


def test_repeat_low_for_random_envelope(env: Path) -> None:
    m = audio_analysis.analyze_chunk(_random_envelope(), _SR, 15, get_settings()).metrics
    assert m.repeat_max_similarity < 0.6
    assert m.repeat_window_count == 0


def test_repeat_zero_for_short_audio(env: Path) -> None:
    m = audio_analysis.analyze_chunk(_looped(duration_secs=1.0), _SR, 3, get_settings()).metrics
    assert m.repeat_max_similarity == 0.0
    assert m.repeat_window_count == 0


def _repeat_scores_loop(frame_rms: np.ndarray, hop_ms: int, floor: float) -> tuple[float, int]:
    fps = 1000.0 / hop_ms
    win = round(audio_analysis._REPEAT_WINDOW_SECS * fps)
    step = max(1, round(audio_analysis._REPEAT_HOP_SECS * fps))
    lag_lo = max(1, round(audio_analysis._REPEAT_MIN_LAG_SECS * fps))
    lag_hi = round(audio_analysis._REPEAT_MAX_LAG_SECS * fps)
    best, flagged = 0.0, 0
    for start in range(0, frame_rms.shape[0] - win + 1, step):
        seg = frame_rms[start : start + win].astype(np.float64)
        if seg.mean() < floor:
            continue
        seg = seg - seg.mean()
        score = 0.0
        if float(seg @ seg) > audio_analysis._EPS:
            for lag in range(lag_lo, min(lag_hi, win - 2) + 1):
                a, b = seg[:-lag], seg[lag:]
                denom = float(np.sqrt((a @ a) * (b @ b)))
                if denom > audio_analysis._EPS:
                    score = max(score, float(a @ b) / denom)
        score = min(1.0, max(0.0, score))
        best = max(best, score)
        if score >= audio_analysis._REPEAT_FLAG_SIMILARITY:
            flagged += 1
    return best, flagged


def test_repeat_scores_match_the_per_lag_reference() -> None:
    rng = np.random.default_rng(7)
    cases = [
        rng.uniform(0.05, 1.0, 3000),
        np.tile(rng.uniform(0.05, 1.0, 50), 60),
        np.concatenate([np.zeros(400), rng.uniform(0.0, 0.5, 800), np.full(500, 0.2)]),
        np.zeros(1000),
        rng.uniform(0.0, 1.0, 100),
    ]
    for hop_ms in (10, 20):
        for rms in cases:
            got = audio_analysis._repeat_scores(rms, hop_ms, 0.01)
            want = _repeat_scores_loop(rms, hop_ms, 0.01)
            assert got[1] == want[1]
            assert abs(got[0] - want[0]) < 1e-6


def test_punctuation_lengthens_expected_duration(env: Path) -> None:
    wave = _speechlike(duration_secs=3.0)
    s = get_settings()
    plain = audio_analysis.analyze_chunk(wave, _SR, 6, s, text="one two three four five six").metrics
    punct = audio_analysis.analyze_chunk(wave, _SR, 6, s, text="one, two. three, four. five, six!").metrics
    assert punct.expected_secs_punct > plain.expected_secs_punct
    assert punct.duration_ratio_punct < plain.duration_ratio_punct


def test_ellipsis_counts_once(env: Path) -> None:
    wave = _speechlike(duration_secs=3.0)
    s = get_settings()
    base = audio_analysis.analyze_chunk(wave, _SR, 2, s, text="wait now").metrics
    for text in ("wait... now", "wait\u2026 now"):
        m = audio_analysis.analyze_chunk(wave, _SR, 2, s, text=text).metrics
        assert abs(m.expected_secs_punct - base.expected_secs_punct - 0.40) < 1e-9


def test_punct_metrics_zero_without_text(env: Path) -> None:
    m = audio_analysis.analyze_chunk(_speechlike(), _SR, 5, get_settings()).metrics
    assert m.expected_secs_punct == 0.0
    assert m.duration_ratio_punct == 0.0


def test_new_metrics_never_change_verdict(env: Path) -> None:
    s = get_settings()
    txt = "a, b. c! d? e: f; g... h"
    clipped = torch.clamp(_drone(duration_secs=2.0, amp=3.0), -1.0, 1.0)
    cases = [
        (_drone(), 5, ["flat_envelope"]),
        (_white_noise(), 5, ["broadband_noise"]),
        (_speechlike(), 5, []),
        (_speechlike(duration_secs=3.0), 1, ["overlong"]),
        (_mostly_silent(), 5, ["mostly_silent"]),
        (clipped, 5, ["flat_envelope"]),
        (_looped(), 15, ["broadband_noise"]),
    ]
    for wave, words, reasons in cases:
        for text in (None, txt):
            v = audio_analysis.analyze_chunk(wave, _SR, words, s, text=text)
            assert list(v.reasons) == reasons
            assert v.ok is (not reasons)
