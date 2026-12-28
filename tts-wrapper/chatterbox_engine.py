"""Chatterbox (Turbo) engine: zero-shot voice cloning via Resemble AI's
``chatterbox-tts`` library.

The wrapper's TTS engine, behind the :class:`engine.Engine` Protocol. Text-only
(no IPA phoneme injection); text-level lexicon corrections apply upstream in the
pipeline.

The reference voice is encoded once into the model's conditionals
(``prepare_conditionals``) at load / ``/reload`` and reused for every chunk, so
synthesis does not re-read the reference per call. The single-flight
``_gpu_lock``, OOM mapping, and ``reload_reference`` rollback give the wrapper a
consistent 503/500/504 + ``/reload`` behavior.

Imports of ``torch`` and ``chatterbox`` are deferred to :meth:`load` so this
module is importable in test environments without the GPU runtime.

NOTE: the backend sends the sampling knobs (temperature, repetition_penalty,
top_p, top_k, seed, max_chars) on every /generate call
(``engine.GenerationParams`` -- the env knobs were removed in 0.44.0). Turbo's
``generate()`` ignores CFG and exaggeration, so those are not exposed;
exaggeration is baked into the reference conditionals at 0.0 (neutral read).
Every output carries Resemble's inaudible PerTh watermark (no disable flag in
the library).
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import numpy as np

from config import NUM_SLOTS, Config
from engine import (
    _MAX_GEN_TOKENS,
    _S3_TOKENS_PER_SEC,
    GenerationParams,
    GPUOutOfMemoryError,
    InferenceBusyError,
    _split_into_pieces,
    compress_internal_silence_np,
    join_with_silence,
    max_gen_tokens,
    pcm16_wav_bytes,
    trim_edge_silence,
)
from log_setup import capture_stdout
from memory import empty_device_cache

logger = logging.getLogger("tts.chatterbox")

_MPS_OOM_MESSAGE = "MPS backend out of memory"


class ChatterboxEngine:
    """Chatterbox Turbo backend with cached reference conditionals."""

    name = "chatterbox"
    languages: tuple[str, ...] = ("en",)

    def __init__(self, config: Config) -> None:
        self.config = config
        self.model_loaded = False
        self.reference_loaded = False
        # Provisional rate; replaced with the model's own ``sr`` after load.
        self.sample_rate = config.sample_rate
        self.device = config.device
        self._model = None
        self._torch = None  # cached torch module reference; see torch_module
        # The reference clip whose conditionals are currently encoded. Lets
        # ``select_voice`` skip a redundant re-encode when the requested voice is
        # already active -- every /generate carries the job's slot so the switch and
        # the inference share one critical section, and without this that would
        # re-encode on every chunk.
        self._current_ref: Path | None = None
        # Single-flight guard over ALL GPU work (inference and conditional
        # recompute); an overlapping call is rejected rather than run concurrently.
        self._gpu_lock = threading.Lock()
        # Per-piece speech-token budget, set by _infer_piece before each generate
        # and read by the inference_turbo shim (_install_generation_cap). Written
        # only under _gpu_lock, so no race.
        self._piece_max_gen_len = _MAX_GEN_TOKENS

    @property
    def torch_module(self):
        """The cached torch module, or None before the model has loaded.

        Exposed so the per-chunk memory cleanup can call ``empty_cache`` without
        importing torch itself (the import is deliberately lazy so the wrapper's
        tests run without it)."""

        return self._torch

    def _load_model(self, device: str):
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        return ChatterboxTurboTTS.from_pretrained(device=device)

    def unload(self) -> None:
        """Release model weights and GPU memory before a model swap.

        Takes the GPU lock like every other GPU operation: freeing CUDA memory
        under an in-flight inference would run concurrent GPU work."""

        if not self._gpu_lock.acquire(blocking=False):
            raise InferenceBusyError("an inference is already running on this wrapper")
        try:
            self._model = None
            self.model_loaded = False
            self.reference_loaded = False
            if self._torch is not None:
                empty_device_cache(self._torch)
        finally:
            self._gpu_lock.release()

    def load(self) -> None:
        import torch  # intentional lazy import

        self._torch = torch
        device = self.config.device
        logger.info(
            "Loading TTS model",
            extra={"event": "tts_model_loading", "engine": self.name, "device": device},
        )
        load_started = time.perf_counter()
        with capture_stdout():
            self._model = self._load_model(device)
        # Trust the model's native output rate (24 kHz) over the config default.
        self.sample_rate = int(self._model.sr)
        self._install_generation_cap()
        self._install_float32_reference()
        self.model_loaded = True
        logger.info(
            "TTS model loaded",
            extra={
                "event": "tts_model_loaded",
                "engine": self.name,
                "device": device,
                "sample_rate": self.sample_rate,
                "load_ms": int((time.perf_counter() - load_started) * 1000),
            },
        )

        self._load_boot_reference()

    def _load_boot_reference(self) -> None:
        # Reference voice is optional at startup (operator uploads one to a slot via
        # the UI/API). Slots-only model: the resting voice is the lowest filled slot,
        # not a separate committed voice.wav. No slots yet just leaves
        # reference_loaded=false and /generate returning 503 -- the wrapper stays up
        # so the operator can upload a clip.
        ref_path = (
            self._current_ref
            if self._current_ref is not None and self._current_ref.exists()
            else self._boot_reference_path()
        )
        if ref_path is None:
            logger.warning(
                "No voice slots yet; upload one via the UI. /generate is "
                "unavailable until a voice is added.",
                extra={"event": "tts_reference_missing"},
            )
            return
        try:
            self._prepare_reference(ref_path)
        except Exception:
            logger.warning(
                "Reference voice present but could not be decoded; ignoring it. "
                "Upload a valid clip via the UI. /generate is unavailable until a "
                "usable voice is committed.",
                extra={"event": "tts_reference_invalid", "path": str(ref_path)},
                exc_info=True,
            )

    def _prepare_reference(self, ref_path: Path) -> None:
        assert self._model is not None
        # Encoding the reference is GPU work too: reject if an inference (possibly
        # an orphaned post-timeout thread) is still on the device, so /reload
        # can't run concurrently with it. Uncontended at startup (load()).
        if not self._gpu_lock.acquire(blocking=False):
            raise InferenceBusyError("an inference is already running on this wrapper")
        try:
            logger.info(
                "Encoding reference conditionals",
                extra={"event": "tts_embeddings_compute", "reference": str(ref_path)},
            )
            # exaggeration exists only here: it is baked into the conditionals'
            # emotion tensor at prepare time, and Turbo's generate() ignores a
            # per-call value ("CFG, min_p and exaggeration are not supported by
            # Turbo version"). Pin the neutral 0.0 (the library default is 0.5)
            # rather than expose a knob the model would ignore.
            with capture_stdout():
                self._encode_reference(ref_path)
            self.reference_loaded = True
            self._current_ref = ref_path
        finally:
            self._gpu_lock.release()

    def _encode_reference(self, ref_path: Path) -> None:
        assert self._model is not None
        self._model.prepare_conditionals(str(ref_path), exaggeration=0.0)

    async def _swap_reference(self, ref_path: Path) -> None:
        import asyncio

        if not ref_path.exists():
            raise FileNotFoundError(f"reference voice not found at {ref_path}")
        # prepare_conditionals only swaps model.conds on success, so a failed
        # recompute leaves the prior voice in place; we just roll the flag back.
        previous_loaded = self.reference_loaded
        self.reference_loaded = False
        try:
            await asyncio.to_thread(self._prepare_reference, ref_path)
        except Exception:
            self.reference_loaded = previous_loaded
            raise

    def _boot_reference_path(self) -> Path | None:
        """The wrapper's resting voice: the lowest-numbered filled slot, or None when
        no slots exist. Slots-only model -- there is no separate committed voice.wav.
        Uses ``Config.slot_path`` (the same layout /select-voice uses). Keep the
        lowest-filled rule in lockstep with the backend's ``voices.default_slot`` so a
        no-voice job's audio and its recorded label resolve to the same slot."""

        for slot in range(1, NUM_SLOTS + 1):
            candidate = self.config.slot_path(slot)
            if candidate.exists():
                return candidate
        return None

    async def reload_reference(self) -> None:
        """Re-encode the resting voice (lowest filled slot). No-op when no slots
        exist, so a /reload on an empty wrapper doesn't raise."""

        ref_path = self._boot_reference_path()
        if ref_path is not None:
            await self._swap_reference(ref_path)

    async def select_voice(self, ref_path: Path) -> None:
        """Encode a specific reference clip (a voice slot) for the next job. Same
        rollback semantics as /reload -- a failed encode keeps the prior voice.

        Idempotent: if the requested clip is already the active voice, skip the
        re-encode. Every /generate carries the job's slot so selection and inference
        share one critical section, so the no-op path keeps that cheap."""

        if self.reference_loaded and self._current_ref == ref_path:
            return
        await self._swap_reference(ref_path)

    async def synthesize(self, text: str, params: GenerationParams) -> bytes:
        import asyncio

        assert self._model is not None
        assert self._torch is not None
        try:
            wav_array = await asyncio.to_thread(self._run_inference, text, params)
        except self._torch.cuda.OutOfMemoryError as exc:
            self._torch.cuda.empty_cache()
            raise GPUOutOfMemoryError(str(exc)) from exc
        except RuntimeError as exc:
            # MPS reports out-of-memory as a plain RuntimeError.
            if _MPS_OOM_MESSAGE not in str(exc):
                raise
            self._torch.mps.empty_cache()
            raise GPUOutOfMemoryError(str(exc)) from exc
        return pcm16_wav_bytes(wav_array, self.sample_rate)

    def _run_inference(self, text: str, params: GenerationParams):
        import numpy as np  # lazy: numpy comes from torch's wheel

        assert self._model is not None
        # Reject an overlapping GPU operation rather than running it concurrently.
        if not self._gpu_lock.acquire(blocking=False):
            raise InferenceBusyError("an inference is already running on this wrapper")
        try:
            # Chatterbox truncates long input rather than chunking, so split into
            # speakable pieces under the cap and concatenate.
            pieces = _split_into_pieces(text, params.max_chars)
            if not pieces:
                return np.zeros(int(self.sample_rate * 0.05), dtype=np.float32)
            # Seed before generating so a chunk is reproducible run-to-run; this
            # plus the lower temperature is what steadies pronunciation. The
            # backend sends its baseline seed on attempt 0 and a distinct seed on
            # a quality regeneration so the re-gen produces *different* audio.
            if params.seed != 0:
                self._set_seed(params.seed)
            # Remove dead air at the source: a degraded generation pads to the
            # ~40 s token cap with silence, both trailing (edge trim) and strewn
            # through the speech as multi-second pauses (internal compression).
            # The quality gate + whisper verify run on the WAV this produces.
            with capture_stdout():
                wavs = [
                    compress_internal_silence_np(
                        trim_edge_silence(
                            np.asarray(self._infer_piece(piece, params), dtype=np.float32),
                            self.sample_rate,
                        ),
                        self.sample_rate,
                    )
                    for piece in pieces
                ]
            return join_with_silence(wavs, self.sample_rate)
        finally:
            self._gpu_lock.release()

    def _set_seed(self, seed: int) -> None:
        import random

        import numpy as np  # lazy: numpy comes from torch's wheel

        assert self._torch is not None
        self._torch.manual_seed(seed)
        if self._torch.cuda.is_available():
            self._torch.cuda.manual_seed_all(seed)
        # np.random.seed rejects values outside [0, 2**32-1]; mask so an
        # operator-set seed can't crash inference.
        np.random.seed(seed & 0xFFFFFFFF)
        random.seed(seed)

    def _install_float32_reference(self) -> None:
        """Keep the reference waveform float32 through loudness normalization.

        Under numpy 2 a float32 array times a numpy float64 scalar promotes to
        float64, so ``norm_loudness`` hands Chatterbox a double waveform and the
        S3 tokenizer's float32 mel filters reject it at ``prepare_conditionals``.
        Cast the result back; a library without ``norm_loudness`` needs nothing."""

        original = getattr(self._model, "norm_loudness", None)
        if not callable(original):
            return

        def _float32_loudness(wav, sr, *args, **kwargs):
            return np.asarray(original(wav, sr, *args, **kwargs), dtype=np.float32)

        self._model.norm_loudness = _float32_loudness

    def _install_generation_cap(self) -> None:
        """Wrap ``t3.inference_turbo`` so each call gets a per-piece
        ``max_gen_len`` instead of the library's fixed 1000-token default.

        ``ChatterboxTurboTTS.generate()`` never passes ``max_gen_len``, so a
        generation that misses its stop token burns the full ~40 s cap on the
        GPU even though the backend gate rejects anything past its overlong
        bound. The shim injects the bound (``engine.max_gen_tokens``) computed
        per piece by ``_infer_piece``; an explicit caller value wins. Guarded
        against library shape changes: no ``t3`` means no cap, never a failed
        load -- the chatterbox-monitor workflow flags version bumps."""

        t3 = getattr(self._model, "t3", None)
        original = getattr(t3, "inference_turbo", None)
        if not callable(original):
            logger.warning(
                "Generation cap unavailable; running with the library default",
                extra={"event": "tts_gen_cap_unavailable"},
            )
            return

        def _capped_inference(*args, **kwargs):
            kwargs.setdefault("max_gen_len", self._piece_max_gen_len)
            return original(*args, **kwargs)

        t3.inference_turbo = _capped_inference

    def _infer_piece(self, text: str, params: GenerationParams):
        assert self._model is not None
        # Budget this piece's generation at the gate's overlong bound: audio past
        # it can never pass the quality gate, so generating it is pure waste.
        self._piece_max_gen_len = max_gen_tokens(text)
        # No audio_prompt_path -> reuse the conditionals cached by
        # prepare_conditionals (the per-chunk performance win). Only knobs
        # Turbo honors are passed; exaggeration/cfg_weight would be ignored
        # with a per-piece library warning.
        wav = self._model.generate(
            text,
            temperature=params.temperature,
            repetition_penalty=params.repetition_penalty,
            top_p=params.top_p,
            top_k=params.top_k,
        )
        # generate returns a torch.Tensor (1, N) float32 in [-1, 1].
        arr = wav.squeeze(0).detach().cpu().numpy()
        # A piece whose audio reaches its token budget was cut short: the model
        # never sampled its stop token. Loggable signal for measuring how often
        # the cap converts a doomed 40 s generation into a bounded one.
        piece_secs = len(arr) / self.sample_rate
        if piece_secs >= self._piece_max_gen_len / _S3_TOKENS_PER_SEC - 0.3:
            logger.info(
                "Generation ran to its token budget",
                extra={
                    "event": "tts_gen_cap_hit",
                    "budget_tokens": self._piece_max_gen_len,
                    "piece_secs": round(piece_secs, 2),
                    "piece_words": len(text.split()),
                    "piece_chars": len(text),
                },
            )
        return arr


class ChatterboxMultilingualEngine(ChatterboxEngine):
    """Chatterbox Multilingual: same contract as Turbo, with the language
    chosen per request. Nothing reloads on a language change."""

    name = "chatterbox-multilingual"
    # Fallback list; replaced by the package's own table at load time.
    languages: tuple[str, ...] = (
        "ar",
        "da",
        "de",
        "el",
        "en",
        "es",
        "fi",
        "fr",
        "he",
        "hi",
        "it",
        "ja",
        "ko",
        "ms",
        "nl",
        "no",
        "pl",
        "pt",
        "ru",
        "sv",
        "sw",
        "tr",
        "zh",
    )

    def _load_model(self, device: str):
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        try:
            from chatterbox.mtl_tts import SUPPORTED_LANGUAGES

            self.languages = tuple(sorted(SUPPORTED_LANGUAGES))
        except ImportError:
            pass  # keep the class fallback
        return ChatterboxMultilingualTTS.from_pretrained(device=device)

    def _install_generation_cap(self) -> None:
        # The token-budget shim patches the Turbo inference path only; the
        # multilingual model keeps the library's own stop-token behavior.
        return

    def _infer_piece(self, text: str, params: GenerationParams):
        assert self._model is not None
        # Only knobs the multilingual model accepts; top_k is Turbo-only.
        wav = self._model.generate(
            text,
            language_id=params.language,
            temperature=params.temperature,
            repetition_penalty=params.repetition_penalty,
            top_p=params.top_p,
        )
        return wav.squeeze(0).detach().cpu().numpy()
