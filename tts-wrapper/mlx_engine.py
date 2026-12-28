"""MLX engine: Chatterbox Turbo and Multilingual on Apple GPUs through mlx-audio.

Selected with ``TTS_DEVICE=mlx``. It reuses :class:`ChatterboxEngine` for the
single-flight lock, voice-slot handling, reference rollback, piece splitting and
silence trimming, and replaces only the model calls. Every ``mlx`` and
``mlx_audio`` call goes through :class:`MlxAdapter`, imported lazily when the
engine loads, so no other device ever imports MLX and tests inject a fake.

The call sequence follows ``spikes/macos/02-tts-benchmark/bench.py``
(``MlxCandidate``): ``load_model(repo)``, ``prepare_conditionals`` once per
reference, ``model.generate(text=..., **kwargs)`` per piece, ``mx.random.seed``.
The MLX ports do not apply Resemble's PerTh watermark (upstream Turbo and
Multilingual both do), so this engine does.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from chatterbox_engine import ChatterboxEngine, ChatterboxMultilingualEngine
from config import Config
from engine import GenerationParams, GPUOutOfMemoryError, max_gen_tokens, pcm16_wav_bytes
from log_setup import capture_stdout

logger = logging.getLogger("tts.mlx")

_BYTES_PER_MB = 1024 * 1024
# Substrings (lowercase) of MLX out-of-memory RuntimeErrors. "[metal::malloc]" and
# "[malloc] unable to allocate" are thrown by mlx/backend/metal/allocator.cpp; the
# other two come from Metal's own command-buffer error text.
_OOM_MARKERS = (
    "[metal::malloc]",
    "[malloc] unable to allocate",
    "insufficient memory",
    "kiogpucommandbuffercallbackerroroutofmemory",
    "out of memory",
)
# The torch multilingual path never passes these, so the library defaults apply
# (upstream generate: exaggeration 0.5, cfg_weight 0.5, min_p 0.05). Pinned here
# because the mlx-audio defaults for exaggeration differ (0.1).
_MTL_EXAGGERATION = 0.5
_MTL_CFG_WEIGHT = 0.5
_MTL_MIN_P = 0.05


class MlxUnavailableError(RuntimeError):
    """MLX cannot run on this host: wrong platform or a missing package."""


def _is_oom(exc: BaseException) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _OOM_MARKERS)


class MlxAdapter:
    """The only code that touches ``mlx`` and ``mlx_audio``."""

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise MlxUnavailableError(
                f"TTS_DEVICE=mlx needs macOS on Apple silicon; this host is {sys.platform}"
            )
        try:
            # Lazy on purpose: MLX must never be imported unless this engine is selected.
            import mlx.core as mx
            from mlx_audio.tts.utils import load_model
        except ImportError as exc:
            raise MlxUnavailableError(
                f"TTS_DEVICE=mlx needs the mlx and mlx-audio packages installed: {exc}"
            ) from exc
        self._mx = mx
        self._load_model = load_model

    def load_model(self, repo: str) -> Any:
        return self._load_model(repo)

    def model_sample_rate(self, model: Any) -> int | None:
        rate = getattr(model, "sample_rate", None)
        return int(rate) if rate else None

    def prepare_turbo(self, model: Any, ref_path: str, exaggeration: float) -> None:
        # Turbo stores the conditionals on the model.
        model.prepare_conditionals(ref_path, exaggeration=exaggeration)

    def prepare_multilingual(self, model: Any, ref_path: str, exaggeration: float) -> None:
        # mlx-audio 0.6.13 multilingual returns the conditionals (ref_wav, ref_sr, exaggeration).
        model._conds = model.prepare_conditionals(ref_path, None, exaggeration=exaggeration)

    def generate(self, model: Any, text: str, **kwargs: Any) -> tuple[np.ndarray, int]:
        results = list(model.generate(text=text, **kwargs))
        if not results:
            raise RuntimeError("MLX model returned no audio")
        audio = np.concatenate(
            [np.asarray(r.audio, dtype=np.float32).reshape(-1) for r in results]
        )
        return audio, int(results[0].sample_rate)

    def seed(self, seed: int) -> None:
        self._mx.random.seed(seed)

    def load_watermarker(self) -> Callable[[np.ndarray, int], np.ndarray]:
        try:
            import perth  # lazy: only the MLX engine needs it outside chatterbox
        except ImportError as exc:
            raise MlxUnavailableError(
                "TTS_MLX_WATERMARK is on but resemble-perth is not installed; "
                f"install it or set TTS_MLX_WATERMARK=false: {exc}"
            ) from exc
        if perth.PerthImplicitWatermarker is None:  # perth sets it to None when its model deps fail to import
            raise MlxUnavailableError(
                "TTS_MLX_WATERMARK is on but perth.PerthImplicitWatermarker is unavailable; "
                "set TTS_MLX_WATERMARK=false or fix the resemble-perth install"
            )
        watermarker = perth.PerthImplicitWatermarker()
        return lambda audio, sr: watermarker.apply_watermark(audio, sample_rate=sr)

    def _fn(self, name: str) -> Callable[[], Any] | None:
        return getattr(self._mx, name, None) or getattr(getattr(self._mx, "metal", None), name, None)

    def empty_device_cache(self) -> None:
        clear = self._fn("clear_cache")
        if clear is not None:
            clear()

    def device_memory_stats(self) -> dict[str, int]:
        """Same keys the MPS path reports; see ``memory.vram_stats``."""

        stats: dict[str, int] = {}
        for key, name in (
            ("vram_allocated_mb", "get_active_memory"),
            ("vram_reserved_mb", "get_cache_memory"),
            ("vram_peak_mb", "get_peak_memory"),
        ):
            fn = self._fn(name)
            if fn is not None:
                stats[key] = int(fn()) // _BYTES_PER_MB
        if "vram_allocated_mb" in stats:
            stats["vram_used_mb"] = stats["vram_allocated_mb"]
        info_fn = getattr(self._mx, "device_info", None) or getattr(
            getattr(self._mx, "metal", None), "device_info", None
        )
        if info_fn is not None:
            budget = info_fn().get("max_recommended_working_set_size")
            if budget:
                stats["vram_total_mb"] = int(budget) // _BYTES_PER_MB
        return stats


class MlxEngine(ChatterboxEngine):
    """Chatterbox Turbo on MLX. Same contract and name as the torch engine."""

    name = "chatterbox"
    languages: tuple[str, ...] = ("en",)

    def __init__(
        self, config: Config, adapter_factory: Callable[[], MlxAdapter] = MlxAdapter
    ) -> None:
        super().__init__(config)
        self._adapter_factory = adapter_factory
        self._adapter: MlxAdapter | None = None
        self._watermark: Callable[[np.ndarray, int], np.ndarray] | None = None

    @property
    def torch_module(self):
        """The adapter, which ``memory`` uses for cache clearing and VRAM stats
        in place of a torch module."""

        return self._adapter

    def _repo(self) -> str:
        return self.config.mlx_turbo_repo

    def _log_ignored_params(self) -> None:
        logger.debug(
            "MLX Turbo ignores cfg_weight (not exposed by the wrapper)",
            extra={"event": "tts_mlx_ignored_params"},
        )

    def load(self) -> None:
        self._adapter = self._adapter_factory()
        repo = self._repo()
        logger.info(
            "Loading TTS model",
            extra={"event": "tts_model_loading", "engine": self.name, "device": "mlx", "repo": repo},
        )
        load_started = time.perf_counter()
        with capture_stdout():
            self._model = self._adapter.load_model(repo)
        rate = self._adapter.model_sample_rate(self._model)
        if rate:
            self.sample_rate = rate
        self._watermark = self._adapter.load_watermarker() if self.config.mlx_watermark else None
        self._log_ignored_params()
        self.model_loaded = True
        logger.info(
            "TTS model loaded",
            extra={
                "event": "tts_model_loaded",
                "engine": self.name,
                "device": "mlx",
                "sample_rate": self.sample_rate,
                "load_ms": int((time.perf_counter() - load_started) * 1000),
            },
        )
        self._load_boot_reference()

    def unload(self) -> None:
        super().unload()
        if self._adapter is not None:
            self._adapter.empty_device_cache()

    def _encode_reference(self, ref_path: Path) -> None:
        assert self._adapter is not None
        self._adapter.prepare_turbo(self._model, str(ref_path), exaggeration=0.0)

    async def synthesize(self, text: str, params: GenerationParams) -> bytes:
        import asyncio

        assert self._adapter is not None
        try:
            wav_array = await asyncio.to_thread(self._run_inference, text, params)
        except RuntimeError as exc:
            if not _is_oom(exc):
                raise
            self._adapter.empty_device_cache()
            raise GPUOutOfMemoryError(str(exc)) from exc
        return pcm16_wav_bytes(wav_array, self.sample_rate)

    def _set_seed(self, seed: int) -> None:
        assert self._adapter is not None
        self._adapter.seed(seed)

    def _generate_kwargs(self, text: str, params: GenerationParams) -> dict[str, Any]:
        return {
            "temperature": params.temperature,
            "repetition_penalty": params.repetition_penalty,
            "top_p": params.top_p,
            "top_k": params.top_k,
            "max_tokens": max_gen_tokens(text),
            # One generation per wrapper piece, as in the torch path. mlx-audio would
            # otherwise re-split at (max_tokens // 8) * 4 characters.
            "split_pattern": None,
        }

    def _infer_piece(self, text: str, params: GenerationParams):
        assert self._adapter is not None
        audio, rate = self._adapter.generate(self._model, text, **self._generate_kwargs(text, params))
        self.sample_rate = rate
        if self._watermark is not None:
            audio = np.asarray(self._watermark(audio, rate), dtype=np.float32).reshape(-1)
        return audio


class MlxMultilingualEngine(MlxEngine):
    """Chatterbox Multilingual on MLX; the language is chosen per request."""

    name = "chatterbox-multilingual"
    languages = ChatterboxMultilingualEngine.languages

    def _repo(self) -> str:
        return self.config.mlx_multilingual_repo

    def _log_ignored_params(self) -> None:
        logger.debug(
            "MLX Multilingual has no top_k and keeps the library's 1000-token cap, as the torch path does",
            extra={"event": "tts_mlx_ignored_params"},
        )

    def _encode_reference(self, ref_path: Path) -> None:
        assert self._adapter is not None
        self._adapter.prepare_multilingual(self._model, str(ref_path), exaggeration=0.0)

    def _generate_kwargs(self, text: str, params: GenerationParams) -> dict[str, Any]:
        return {
            "temperature": params.temperature,
            "repetition_penalty": params.repetition_penalty,
            "top_p": params.top_p,
            "lang_code": params.language,
            "exaggeration": _MTL_EXAGGERATION,
            "cfg_weight": _MTL_CFG_WEIGHT,
            "min_p": _MTL_MIN_P,
        }
