from __future__ import annotations

import pytest

from config import Config


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TTS_DEVICE", "WHISPER_DEVICE", "WHISPER_COMPUTE_TYPE"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_are_cuda() -> None:
    cfg = Config.from_env()
    assert (cfg.device, cfg.whisper_device, cfg.whisper_compute_type) == ("cuda", "cuda", "float16")


@pytest.mark.parametrize("device", ["cuda", "cuda:1", "cpu", "mps"])
def test_tts_device_accepts_supported_values(monkeypatch: pytest.MonkeyPatch, device: str) -> None:
    monkeypatch.setenv("TTS_DEVICE", device)
    assert Config.from_env().device == device


@pytest.mark.parametrize("device", ["gpu", "cuda:", "cuda:x", "MPS ", "metal"])
def test_tts_device_rejects_unknown_values(monkeypatch: pytest.MonkeyPatch, device: str) -> None:
    monkeypatch.setenv("TTS_DEVICE", device)
    with pytest.raises(ValueError, match="TTS_DEVICE must be"):
        Config.from_env()


def test_whisper_follows_tts_device_except_mps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_DEVICE", "cuda:1")
    cfg = Config.from_env()
    assert (cfg.whisper_device, cfg.whisper_compute_type) == ("cuda:1", "float16")
    monkeypatch.setenv("TTS_DEVICE", "mps")
    cfg = Config.from_env()
    assert (cfg.whisper_device, cfg.whisper_compute_type) == ("cpu", "int8")


def test_whisper_device_rejects_mps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WHISPER_DEVICE", "mps")
    with pytest.raises(ValueError, match="WHISPER_DEVICE must be"):
        Config.from_env()
