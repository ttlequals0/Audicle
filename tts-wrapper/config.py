"""Wrapper-side configuration.

Structural container settings (device, paths), plus initial Whisper settings,
loaded from environment variables and overridable through the private runtime
config endpoint. Generation tuning (temperature, repetition_penalty,
top_p, top_k, seed, max_chars) is NOT configured here: the backend sends those
knobs on every ``/generate`` request (``engine.GenerationParams``), sourced
from its operator-tunable runtime settings.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_DEVICE_RE = re.compile(r"cuda(:\d+)?|cpu|mps|mlx")
# faster-whisper (ctranslate2) has no MPS or MLX backend.
_WHISPER_DEVICE_RE = re.compile(r"cuda(:\d+)?|cpu")

NUM_SLOTS = 5  # reference-voice slots; matches the backend's voices.NUM_SLOTS


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return default if raw is None or raw == "" else int(raw)


def _nonnegative_int_env(name: str, default: int) -> int:
    value = _int_env(name, default)
    if value < 0:
        raise ValueError(f"{name} must be at least 0")
    return value


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _str_env(name: str, default: str) -> str:
    # Treat an empty-string env var as "unset" (-> default), matching the typed
    # helpers above. A plain os.environ.get returns "", which for whisper model/
    # device would silently break the model load.
    raw = os.environ.get(name)
    return default if raw is None or raw == "" else raw


@dataclass(frozen=True)
class Config:
    device: str  # cuda | cuda:N | cpu | mps | mlx
    language: str
    reference_path: str  # absolute path inside the container
    data_dir: str  # writes WAVs under {data_dir}/media

    sample_rate: int  # provisional rate; replaced with the model's own sr at load
    request_timeout_seconds: float
    log_level: str
    log_format: str

    # Post-TTS ASR verification (off by default). When enabled, /generate
    # transcribes the produced audio with faster-whisper when the request asks
    # for it (verify=true), so the backend can diff that transcript against the
    # text it sent. compute_type follows device unless overridden (float16 on
    # cuda, int8 on cpu). The model downloads to the HF cache on first use.
    whisper_enabled: bool
    whisper_model: str
    whisper_device: str
    whisper_compute_type: str

    # Memory hygiene (0.55.0). The wrapper had none: torch.cuda.empty_cache()
    # ran only on model reset and reference change, and gc.collect() nowhere. On
    # long jobs resident memory climbed to ~20 GB and the host OOM killer took
    # the process out mid-chunk, three times in one day, each costing a job that
    # had already run 84-91 minutes. Growth is host RSS, not VRAM, so
    # empty_cache() alone would not have stopped any of them.
    #
    # soft_limit: RSS above this triggers gc + empty_cache + malloc_trim after a
    #   chunk. malloc_trim is the one that returns glibc arenas to the kernel,
    #   which is the suspected bulk of the growth.
    # hard_limit: still above this after a clean means the process restarts at
    #   the next chunk boundary. A restart we choose beats a SIGKILL mid-
    #   inference: the in-flight chunk completes and only the next request meets
    #   a reloading wrapper, which the backend's connect budget rides out.
    # Zero disables either stage.
    memory_soft_limit_mb: int
    memory_hard_limit_mb: int
    idle_unload_seconds: int
    # Percent of device VRAM in use (after cleanup) that triggers a restart at a
    # chunk boundary. 0 disables.
    vram_limit_percent: int = 90
    # MLX engine only (TTS_DEVICE=mlx): Hugging Face repo ids, so a pin can change
    # without code, and whether to apply Resemble's PerTh watermark that the MLX
    # ports skip.
    mlx_turbo_repo: str = "mlx-community/chatterbox-turbo-8bit"
    mlx_multilingual_repo: str = "mlx-community/chatterbox-multilingual-v3"
    mlx_watermark: bool = True

    def __post_init__(self) -> None:
        if not _DEVICE_RE.fullmatch(self.device):
            raise ValueError(f"TTS_DEVICE must be cuda, cuda:N, cpu, mps or mlx, got {self.device!r}")
        if not _WHISPER_DEVICE_RE.fullmatch(self.whisper_device):
            raise ValueError(f"WHISPER_DEVICE must be cuda, cuda:N or cpu, got {self.whisper_device!r}")
        if self.request_timeout_seconds <= 0:
            raise ValueError("TTS_REQUEST_TIMEOUT_SECONDS must be positive")
        if self.memory_soft_limit_mb < 0 or self.memory_hard_limit_mb < 0:
            raise ValueError("TTS memory limits must be nonnegative")
        if (
            self.memory_soft_limit_mb
            and self.memory_hard_limit_mb
            and self.memory_soft_limit_mb > self.memory_hard_limit_mb
        ):
            raise ValueError("TTS_MEMORY_SOFT_LIMIT_MB must not exceed TTS_MEMORY_HARD_LIMIT_MB")
        if not 0 <= self.vram_limit_percent <= 100:
            raise ValueError("TTS_VRAM_LIMIT_PERCENT must be between 0 and 100")
        if self.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL is invalid")
        if self.log_format not in {"json", "text"}:
            raise ValueError("LOG_FORMAT must be json or text")

    @classmethod
    def from_env(cls) -> Config:
        # ASR device defaults to the TTS device family (cpu on mps and mlx); compute_type then follows it
        # (float16 on GPU, int8 on CPU). Resolve once so the two can't drift.
        device = _str_env("TTS_DEVICE", "cuda")
        whisper_device = _str_env("WHISPER_DEVICE", "cpu" if device in {"mps", "mlx"} else device)
        return cls(
            device=device,
            language=os.environ.get("TTS_LANGUAGE", "en"),
            reference_path=os.environ.get("TTS_REFERENCE_PATH", "/app/reference/voice.wav"),
            data_dir=os.environ.get("DATA_DIR", "/data"),
            sample_rate=_int_env("TTS_SAMPLE_RATE", 24000),
            request_timeout_seconds=float(os.environ.get("TTS_REQUEST_TIMEOUT_SECONDS", "120")),
            log_level=_str_env("LOG_LEVEL", "INFO").upper(),
            log_format=_str_env("LOG_FORMAT", "json").lower(),
            whisper_enabled=_bool_env("WHISPER_ENABLED", False),
            whisper_model=_str_env("WHISPER_MODEL", "base"),
            whisper_device=whisper_device,
            whisper_compute_type=_str_env(
                "WHISPER_COMPUTE_TYPE", "float16" if whisper_device == "cuda" else "int8"
            ),
            memory_soft_limit_mb=_int_env("TTS_MEMORY_SOFT_LIMIT_MB", 8000),
            memory_hard_limit_mb=_int_env("TTS_MEMORY_HARD_LIMIT_MB", 14000),
            idle_unload_seconds=_nonnegative_int_env("TTS_IDLE_UNLOAD_SECONDS", 300),
            vram_limit_percent=_int_env("TTS_VRAM_LIMIT_PERCENT", 90),
            mlx_turbo_repo=_str_env("TTS_MLX_TURBO_REPO", "mlx-community/chatterbox-turbo-8bit"),
            mlx_multilingual_repo=_str_env(
                "TTS_MLX_MULTILINGUAL_REPO", "mlx-community/chatterbox-multilingual-v3"
            ),
            mlx_watermark=_bool_env("TTS_MLX_WATERMARK", True),
        )

    def slot_path(self, slot: int) -> Path:
        """Path to reference-voice slot ``slot``, under ``voices/`` next to
        ``reference_path`` (the read-only mount the backend writes slots into).
        Single source of the slot layout for the wrapper (boot pick + /select-voice)."""

        return Path(self.reference_path).parent / "voices" / f"slot{slot}.wav"
