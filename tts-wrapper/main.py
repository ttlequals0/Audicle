"""FastAPI wrapper around a TTS :class:`Engine`.

The container starts via:

    python listen.py

listen.py (run by entrypoint.sh) opens a dual-stack "::" socket, or an IPv4
0.0.0.0 one when IPv6 is unavailable, and serves uvicorn on it in-process.

so the lifespan can load the engine once at startup, fail the process on a
missing reference voice or model load error, and serve ``/generate`` /
``/health`` / ``/reload`` against the loaded instance.
"""

from __future__ import annotations

import asyncio
import hmac
import importlib.metadata as _metadata
import io
import logging
import os
import re
import signal
import tempfile
import time
import wave
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from config import NUM_SLOTS, WHISPER_DEVICE_RE, Config
from engine import (
    GENERATION_BOUNDS,
    Engine,
    GenerationParams,
    GPUOutOfMemoryError,
    InferenceBusyError,
)
from log_setup import apply_logging, setup_logging
from memory import (
    maybe_cleanup,
    over_hard_limit,
    over_soft_limit,
    over_vram_limit,
    rss_mb,
    vram_stats,
)
from whisper_verify import WhisperVerifier

setup_logging()
logger = logging.getLogger("tts.main")

# The knob subset of GenerateRequest, forwarded to GenerationParams verbatim.
_KNOB_FIELDS = frozenset(GenerationParams.__dataclass_fields__)


# Wrapper's own version, surfaced in /health so the main app's
# /health/ready can aggregate it into components.tts_wrapper.version. The repo
# root VERSION file is the single source. In dev/tests we walk up to it; in the
# image the wrapper build context is tts-wrapper/ (can't see the root file), so
# the build passes it as AUDICLE_WRAPPER_VERSION (from `cat VERSION`).
def _wrapper_version() -> str:
    env = os.environ.get("AUDICLE_WRAPPER_VERSION")
    if env:
        return env.strip()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "VERSION"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()
    return "0.0.0"


__version__ = _wrapper_version()


def _pkg_version(name: str) -> str | None:
    """Installed distribution version, or None if the package isn't present
    (e.g. the test environment runs without torch)."""

    try:
        return _metadata.version(name)
    except _metadata.PackageNotFoundError:
        return None


# Resolved once at import: installed versions never change for a running
# process, and /health is polled every 30s by the docker healthcheck plus the
# backend's readiness probe -- no point re-scanning dist metadata per request.
_TORCH_VERSION = _pkg_version("torch")

# Per-request inference budget. Without this a wedged
# torch call holds the lock forever and the wrapper stops serving anything.


def _request_restart() -> None:
    """Ask uvicorn to shut down so the container restarts us.

    Sent as SIGTERM rather than os._exit so uvicorn drains in-flight work and
    the lifespan shutdown runs. Called from a background task, i.e. after the
    response has been delivered, so the chunk that tripped the ceiling is not
    lost. Requires a restart policy on the container, which the stack sets."""

    os.kill(os.getpid(), signal.SIGTERM)


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Cap matches the backend chunker's TTS_CHUNK_MAX_CHARS ceiling plus a
    # small headroom. An oversized payload would hold the asyncio.Lock for
    # the inference window and starve every other /generate call.
    text: str = Field(min_length=1, max_length=4000)
    # Path-safety: episode_id ends up in a filename; reject anything that
    # could escape data_dir/media. Backend uses MD5[:12] hex by default but
    # accept a slightly broader alphabet for hand-curated cases.
    episode_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    chunk_index: int = Field(ge=0, le=100000)
    # Per-request generation knobs (0.44.0: the wrapper's CHATTERBOX_* /
    # TTS_MAX_CHARS env vars are gone; the backend's runtime settings are the
    # single source and ride on every call). An omitted field falls back to the
    # GenerationParams default so a hand-curated curl still works. The backend
    # sends its baseline seed on attempt 0 and a distinct seed on a quality
    # regeneration so the re-gen produces different audio; seed 0 disables
    # seeding. GENERATION_BOUNDS rejects a bad value loudly here instead of
    # letting it degrade audio silently.
    seed: int | None = Field(default=None, **GENERATION_BOUNDS["seed"])
    temperature: float | None = Field(default=None, **GENERATION_BOUNDS["temperature"])
    repetition_penalty: float | None = Field(
        default=None, **GENERATION_BOUNDS["repetition_penalty"]
    )
    top_p: float | None = Field(default=None, **GENERATION_BOUNDS["top_p"])
    top_k: int | None = Field(default=None, **GENERATION_BOUNDS["top_k"])
    max_chars: int | None = Field(default=None, **GENERATION_BOUNDS["max_chars"])
    # When true and the wrapper has Whisper enabled, transcribe the produced
    # audio with faster-whisper and return it as `transcript`. Backward-compatible:
    # the backend only sends it when WHISPER_VERIFY_ENABLED is on.
    verify: bool = False
    # Reference-voice slot to narrate this chunk in. Selecting here rather than
    # via a preceding /select-voice makes the switch and the inference one
    # critical section, so a slot audition firing mid-episode cannot land
    # between them and narrate a chunk in the wrong voice. Omitted = use
    # whatever voice is already loaded (the pre-0.49.0 behaviour).
    slot: int | None = Field(default=None, ge=1, le=NUM_SLOTS)
    # Narration language; omitted keeps the engine default. A monolingual
    # engine 422s anything it cannot speak rather than ignoring it.
    language: str | None = Field(default=None, min_length=2, max_length=8)


class GenerateResponse(BaseModel):
    wav_path: str
    duration_secs: float
    sample_rate: int
    # faster-whisper transcript when verification ran; None otherwise.
    transcript: str | None = None
    # Pure synth time, matching tts_chunk_done.inference_ms.
    inference_ms: int | None = None
    # ASR verification time; None when verify was off (not just 0).
    verify_ms: int | None = None
    # Resident set size right after this chunk, for the caller's memory series.
    rss_mb: int | None = None


class TranscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wav_path: str = Field(min_length=1, max_length=4096)


class TranscribeResponse(BaseModel):
    transcript: str | None


class HealthResponse(BaseModel):
    ok: bool
    model_loaded: bool
    reference_loaded: bool
    version: str | None = None
    torch: str | None = None
    device: str | None = None
    sample_rate: int | None = None
    engine: str | None = None
    whisper_enabled: bool | None = None
    whisper_model: str | None = None
    whisper_loaded: bool | None = None
    # Idle wrapper restart (0.56.0): computed unconditionally, including in the
    # 503 (not-ready) body, so the worker can decide to restart even a wrapper
    # that never finished loading a reference voice.
    rss_mb: int
    restart_recommended: bool


def _turbo_factory() -> Engine:
    cfg = Config.from_env()
    if cfg.device == "mlx":
        from mlx_engine import MlxEngine  # lazy: keeps mlx out of every other device

        return MlxEngine(cfg)
    from chatterbox_engine import ChatterboxEngine  # lazy: heavy deps

    return ChatterboxEngine(cfg)


def _multilingual_factory() -> Engine:
    cfg = Config.from_env()
    if cfg.device == "mlx":
        from mlx_engine import MlxMultilingualEngine  # lazy: keeps mlx out of every other device

        return MlxMultilingualEngine(cfg)
    from chatterbox_engine import ChatterboxMultilingualEngine  # lazy: heavy deps

    return ChatterboxMultilingualEngine(cfg)


# name -> factory. Language tables come from the engine classes; constructing
# an engine is cheap, weights load in load().
ENGINE_REGISTRY: dict[str, Any] = {
    "chatterbox": _turbo_factory,
    "chatterbox-multilingual": _multilingual_factory,
}


class SelectVoiceRequest(BaseModel):
    """Pick one of the reference-voice slots for the next job."""

    slot: int = Field(ge=1, le=NUM_SLOTS)


class SelectModelRequest(BaseModel):
    """Swap the loaded TTS model. Loading holds GPU memory, so unlike
    language it cannot ride per request."""

    model: str = Field(min_length=1, max_length=64)


_RUNTIME_CONFIG_MAP = {
    "TTS_MEMORY_SOFT_LIMIT_MB": "memory_soft_limit_mb",
    "TTS_MEMORY_HARD_LIMIT_MB": "memory_hard_limit_mb",
    "TTS_VRAM_LIMIT_PERCENT": "vram_limit_percent",
    "TTS_IDLE_UNLOAD_SECONDS": "idle_unload_seconds",
    "WHISPER_ENABLED": "whisper_enabled",
    "WHISPER_MODEL": "whisper_model",
    "WHISPER_DEVICE": "whisper_device",
    "WHISPER_COMPUTE_TYPE": "whisper_compute_type",
    "TTS_REQUEST_TIMEOUT_SECONDS": "request_timeout_seconds",
    "LOG_LEVEL": "log_level",
    "LOG_FORMAT": "log_format",
}


class RuntimeConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any]


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_lock(request: Request) -> asyncio.Lock:
    return request.app.state.lock


EngineDep = Annotated[Engine, Depends(get_engine)]
LockDep = Annotated[asyncio.Lock, Depends(get_lock)]


SECRET_HEADER = "X-Audicle-Service-Secret"
_LIVENESS_PATH = "/health/live"


# Keep identical to the copy in render/main.py (separate Docker build contexts).
class ServiceSecretMiddleware:
    """Reject HTTP requests that lack the shared secret. Liveness stays open for the
    container healthcheck, which cannot send the header."""

    def __init__(self, app: ASGIApp, secret: str) -> None:
        self.app = app
        self._secret = secret.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != _LIVENESS_PATH:
            supplied = next(
                (value for name, value in scope["headers"] if name == SECRET_HEADER.lower().encode()),
                b"",
            )
            if not hmac.compare_digest(supplied, self._secret):
                response = JSONResponse({"detail": "invalid service secret"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    *,
    engine: Engine | None = None,
    data_dir: Path | None = None,
    verifier: WhisperVerifier | None = None,
    engine_registry: dict[str, Any] | None = None,
) -> FastAPI:
    """Build a FastAPI instance backed by ``engine``.

    Tests pass a fake :class:`Engine` so they exercise the HTTP contract
    without importing the TTS model library. Production calls this with no args
    and gets the :class:`ChatterboxEngine` via ``_turbo_factory``.

    ``verifier`` is the optional faster-whisper transcriber; when omitted it is
    built from the environment only if ``WHISPER_ENABLED`` is set, so the
    default path (and the tests) never import faster-whisper.
    """

    cfg = Config.from_env()
    apply_logging(cfg.log_level, cfg.log_format)
    chosen_engine = engine if engine is not None else _turbo_factory()
    # Tests inject {name: factory}; production uses ENGINE_REGISTRY.
    registry: dict[str, Any] = (
        engine_registry if engine_registry is not None else dict(ENGINE_REGISTRY)
    )
    # Advertised language table per selectable model, read once from the
    # (unloaded) engines so /models answers without loading weights.
    registry_languages: dict[str, tuple[str, ...]] = {
        name: tuple(factory().languages) for name, factory in registry.items()
    }
    chosen_data_dir = data_dir or Path(os.environ.get("DATA_DIR", "/data"))
    chosen_verifier = verifier
    if chosen_verifier is None and cfg.whisper_enabled:
        chosen_verifier = WhisperVerifier(
            cfg.whisper_model, cfg.whisper_device, cfg.whisper_compute_type
        )
    initial_runtime_overrides: dict[str, Any] = {}

    async def wait_for_gpu(app: FastAPI) -> None:
        task = app.state.active_gpu_task
        if task is None or task.done():
            return
        with suppress(Exception):
            await asyncio.shield(task)

    async def gpu_await(app: FastAPI, operation: Any) -> Any:
        await wait_for_gpu(app)
        task = asyncio.create_task(operation())
        app.state.active_gpu_task = task

        def finished(done: asyncio.Task) -> None:
            if app.state.active_gpu_task is done:
                app.state.active_gpu_task = None
            app.state.last_gpu_use = time.monotonic()
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def gpu_thread(app: FastAPI, call: Any) -> Any:
        return await gpu_await(app, lambda: asyncio.to_thread(call))

    async def ensure_verifier_loaded(app: FastAPI) -> None:
        if chosen_verifier is not None and not chosen_verifier.loaded:
            try:
                await gpu_thread(app, chosen_verifier.load)
            except Exception:
                logger.exception("Whisper load failed", extra={"event": "whisper_load_failed"})

    async def ensure_loaded(app: FastAPI, *, load_verifier: bool = False) -> Engine:
        current: Engine = app.state.engine
        if not current.model_loaded:
            app.state.intentionally_idle = False
            await gpu_thread(app, current.load)
        if load_verifier:
            await ensure_verifier_loaded(app)
        app.state.intentionally_idle = False
        app.state.last_gpu_use = time.monotonic()
        return current

    async def idle_unload(app: FastAPI) -> None:
        while True:
            interval = cfg.idle_unload_seconds / 2 if cfg.idle_unload_seconds else 5
            await asyncio.sleep(max(1, min(30, interval)))
            if cfg.idle_unload_seconds == 0:
                continue
            if app.state.intentionally_idle:
                continue
            if time.monotonic() - app.state.last_gpu_use < cfg.idle_unload_seconds:
                continue
            active = app.state.active_gpu_task
            if active is not None and not active.done():
                continue
            async with app.state.lock:
                if time.monotonic() - app.state.last_gpu_use < cfg.idle_unload_seconds:
                    continue
                active = app.state.active_gpu_task
                if active is not None and not active.done():
                    continue
                current: Engine = app.state.engine
                unload = getattr(current, "unload", None)
                did_unload = callable(unload) and current.model_loaded
                try:
                    if did_unload:
                        await gpu_thread(app, unload)
                    if chosen_verifier is not None:
                        await gpu_thread(app, chosen_verifier.unload)
                except Exception:
                    logger.exception("Idle model unload failed", extra={"event": "gpu_idle_unload_failed"})
                    app.state.last_gpu_use = time.monotonic()
                    continue
                if did_unload:
                    app.state.intentionally_idle = True
                    logger.info("Models unloaded after idle timeout", extra={"event": "gpu_idle_unload"})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            chosen_engine.load()
        except Exception:
            logger.exception(
                "TTS engine load failed",
                extra={"event": "tts_load_failed"},
            )
            # Re-raise so Starlette's lifespan protocol fires the documented
            # ``lifespan.startup.failed`` path; uvicorn then exits non-zero
            # via the supported Exception contract (not via SystemExit, which
            # bypasses it and can leak into the asyncio cancellation paths).
            raise
        # Warm the ASR model at startup (not inside the first /generate, where a
        # multi-GB download would blow the per-request timeout and leave early
        # chunks unverified). A whisper load failure must not take the wrapper
        # down -- verification is optional, so log and degrade to no transcript.
        if chosen_verifier is not None:
            try:
                await asyncio.to_thread(chosen_verifier.load)
                logger.info("Whisper model loaded", extra={"event": "whisper_ready"})
            except Exception:
                logger.exception("Whisper load failed", extra={"event": "whisper_load_failed"})
        unload_task = asyncio.create_task(idle_unload(app))
        yield
        unload_task.cancel()
        with suppress(asyncio.CancelledError):
            await unload_task
        logger.info("TTS wrapper shutting down")

    app = FastAPI(
        lifespan=lifespan,
        title="audicle-tts-wrapper",
        docs_url="/docs",
    )
    if secret := os.environ.get("TTS_SERVICE_SECRET"):
        app.add_middleware(ServiceSecretMiddleware, secret=secret)
    app.state.engine = chosen_engine

    def _vram() -> dict[str, int]:
        return vram_stats(getattr(app.state.engine, "torch_module", None), cfg.device)

    # asyncio.Lock can be constructed outside an event loop; it binds on first
    # acquire. Setting it here means ordering between app.state.engine and
    # app.state.lock is no longer split between module init and lifespan.
    app.state.lock = asyncio.Lock()
    app.state.data_dir = chosen_data_dir
    app.state.last_gpu_use = time.monotonic()
    app.state.intentionally_idle = False
    app.state.active_gpu_task = None
    app.state.vram_baseline_mb = None
    app.state.runtime_overrides = initial_runtime_overrides

    @app.get("/runtime-config")
    async def get_runtime_config() -> dict[str, Any]:
        defaults = Config.from_env()
        return {
            "defaults": _runtime_values(defaults),
            "values": dict(app.state.runtime_overrides),
            "effective": _runtime_values(cfg),
        }

    @app.put("/runtime-config")
    async def put_runtime_config(
        body: RuntimeConfigRequest,
        request: Request,
        lock: LockDep,
    ) -> dict[str, Any]:
        nonlocal cfg, chosen_verifier
        unknown = set(body.values) - set(_RUNTIME_CONFIG_MAP)
        if unknown:
            raise HTTPException(status_code=400, detail=f"unknown runtime config fields: {sorted(unknown)}")
        for key, value in body.values.items():
            if value is not None:
                _validate_runtime_setting(key, value)
        async with lock:
            await wait_for_gpu(request.app)
            # PUT replaces the desired overrides map. The app sends its full
            # saved map, so removing a DB override restores the env default.
            overrides = {key: value for key, value in body.values.items() if value is not None}
            defaults = Config.from_env()
            try:
                next_cfg = replace(
                    defaults,
                    **{_RUNTIME_CONFIG_MAP[key]: value for key, value in overrides.items()},
                )
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400, detail="runtime config combination is invalid"
                ) from exc
            old_whisper = (
                cfg.whisper_enabled,
                cfg.whisper_model,
                cfg.whisper_device,
                cfg.whisper_compute_type,
            )
            new_whisper = (
                next_cfg.whisper_enabled,
                next_cfg.whisper_model,
                next_cfg.whisper_device,
                next_cfg.whisper_compute_type,
            )
            if old_whisper != new_whisper:
                if chosen_verifier is not None and chosen_verifier.loaded:
                    await gpu_thread(request.app, chosen_verifier.unload)
                chosen_verifier = (
                    WhisperVerifier(
                        next_cfg.whisper_model,
                        next_cfg.whisper_device,
                        next_cfg.whisper_compute_type,
                    )
                    if next_cfg.whisper_enabled
                    else None
                )
            cfg = next_cfg
            request.app.state.runtime_overrides = overrides
            apply_logging(cfg.log_level, cfg.log_format)
        return {
            "defaults": _runtime_values(defaults),
            "values": overrides,
            "effective": _runtime_values(cfg),
        }

    @app.get("/health/live")
    async def health_live(engine: EngineDep) -> JSONResponse:
        # Liveness for orchestration (docker healthcheck, compose
        # depends_on). The wrapper is "up" once the model is loaded, even with
        # no reference voice -- otherwise the app would never start (its
        # depends_on gates on this) and the operator could never reach the UI
        # to upload a voice. /health (readiness) stays 503 until a voice loads.
        model_loaded = bool(engine.model_loaded)
        ok = model_loaded or bool(getattr(app.state, "intentionally_idle", False))
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"ok": ok, "model_loaded": model_loaded},
        )

    @app.get("/health")
    async def health(engine: EngineDep) -> JSONResponse:
        model_loaded = bool(engine.model_loaded)
        reference_loaded = bool(engine.reference_loaded)
        intentionally_idle = bool(getattr(app.state, "intentionally_idle", False))
        idle_reference_available = any(
            cfg.slot_path(slot).exists() for slot in range(1, NUM_SLOTS + 1)
        )
        ok = (model_loaded and reference_loaded) or (
            intentionally_idle and idle_reference_available
        )
        current_rss = rss_mb()
        body: dict[str, Any] = {
            "ok": ok,
            "model_loaded": model_loaded,
            "reference_loaded": reference_loaded,
            "version": __version__,
            "torch": _TORCH_VERSION,
            "device": engine.device,
            "sample_rate": engine.sample_rate,
            # getattr with default so a minimal fake/legacy engine still serves.
            "engine": getattr(engine, "name", None),
            "whisper_enabled": cfg.whisper_enabled,
            "whisper_model": chosen_verifier.model_name if chosen_verifier else None,
            "whisper_loaded": bool(chosen_verifier.loaded) if chosen_verifier else False,
            # Idle restart (0.56.0): the worker polls this between jobs and asks
            # a memory-heavy wrapper to restart itself via /maintenance/restart
            # rather than waiting for the mid-job hard-limit restart.
            "rss_mb": current_rss,
            "restart_recommended": over_soft_limit(cfg.memory_soft_limit_mb, current_rss),
            **_vram(),
        }
        if not ok:
            # 503 body includes a diagnostic "error".
            reasons = []
            if not model_loaded:
                reasons.append("model not loaded")
            if not reference_loaded:
                reasons.append("reference voice not loaded")
            body["error"] = "; ".join(reasons)
            return JSONResponse(status_code=503, content=body)
        return JSONResponse(status_code=200, content=body)

    @app.post("/maintenance/restart")
    async def maintenance_restart(
        background_tasks: BackgroundTasks,
        lock: LockDep,
    ) -> dict[str, Any]:
        """Opportunistic restart requested by the worker between jobs (queue
        empty, /health reported restart_recommended). Rejects while inference
        is running rather than waiting on the lock, so a between-jobs restart
        can never delay or interrupt a chunk in flight -- the worker just
        tries again on its next idle window."""

        if lock.locked():
            raise HTTPException(status_code=503, detail={"error": "inference busy"})
        logger.info(
            "Idle wrapper restart requested",
            extra={"event": "tts_idle_restart", "rss_mb": rss_mb()},
        )
        # Queued as a background task so the 200 response reaches the caller
        # before uvicorn starts draining for shutdown, same as the hard-limit
        # restart in /generate.
        background_tasks.add_task(_request_restart)
        return {"restarting": True}

    @app.post("/generate", response_model=GenerateResponse)
    async def generate(
        body: GenerateRequest,
        request: Request,
        background_tasks: BackgroundTasks,
        lock: LockDep,
    ) -> GenerateResponse:
        logger.info(
            "Generate request received",
            extra={
                "event": "tts_request_received",
                "episode_id": body.episode_id,
                "chunk_index": body.chunk_index,
                "text_chars": len(body.text),
            },
        )
        # Fields the request omitted fall back to the GenerationParams defaults.
        params = GenerationParams(**body.model_dump(include=_KNOB_FIELDS, exclude_none=True))
        # The lock serializes GPU inference; /health never takes it, and
        # synthesize offloads the blocking call, so /health stays responsive.
        async with lock:
            # Re-resolve under the lock: a /select-model that won the lock first
            # may have unloaded and replaced the engine this request captured at
            # dispatch time.
            engine = await ensure_loaded(request.app, load_verifier=body.verify)
            if not engine.reference_loaded:
                raise HTTPException(
                    status_code=503,
                    detail="no reference voice loaded; upload one via the UI first",
                )
            if body.language is not None and body.language not in engine.languages:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"language {body.language!r} is not supported by the "
                        f"{getattr(engine, 'name', 'active')} engine; "
                        f"supported: {sorted(engine.languages)}"
                    ),
                )
            if body.slot is not None:
                # Inside the lock, so /select-voice and /reload (which take the
                # same lock) cannot interleave between the switch and the
                # inference below. select_voice no-ops when the slot is already
                # active, so per-chunk cost is a comparison.
                try:
                    await gpu_await(
                        request.app, lambda: engine.select_voice(cfg.slot_path(body.slot))
                    )
                except FileNotFoundError as exc:
                    raise HTTPException(
                        status_code=404, detail=f"voice slot {body.slot} is empty"
                    ) from exc
                except InferenceBusyError as exc:
                    raise HTTPException(
                        status_code=503, detail={"error": "inference busy"}
                    ) from exc
                except Exception as exc:
                    logger.exception(
                        "select-voice during generate failed",
                        extra={"event": "tts_select_voice_failed", "slot": body.slot},
                    )
                    raise HTTPException(
                        status_code=500, detail=f"select-voice failed: {exc}"
                    ) from exc
                finally:
                    request.app.state.last_gpu_use = time.monotonic()
            inference_started = time.perf_counter()
            try:
                wav_bytes = await asyncio.wait_for(
                    gpu_await(request.app, lambda: engine.synthesize(body.text, params)),
                    timeout=cfg.request_timeout_seconds,
                )
            except TimeoutError as exc:
                logger.warning(
                    "Inference exceeded per-request timeout",
                    extra={
                        "event": "tts_inference_timeout",
                        "episode_id": body.episode_id,
                        "chunk_index": body.chunk_index,
                        "timeout_secs": cfg.request_timeout_seconds,
                    },
                )
                raise HTTPException(
                    status_code=504,
                    detail={
                        "error": "inference timeout",
                        "timeout_secs": cfg.request_timeout_seconds,
                    },
                ) from exc
            except GPUOutOfMemoryError as exc:
                logger.error(
                    "GPU OOM during synthesis; restarting",
                    extra={
                        "event": "tts_oom",
                        "episode_id": body.episode_id,
                        "chunk_index": body.chunk_index,
                        "cause": str(exc),
                        **_vram(),
                    },
                )
                # BackgroundTasks do not run on HTTPException; SIGTERM drains the 503, the delay is extra margin.
                asyncio.get_running_loop().call_later(0.5, _request_restart)
                raise HTTPException(
                    status_code=503,
                    detail={"error": "GPU OOM", "restarting": True, "cause": str(exc)},
                ) from exc
            except InferenceBusyError as exc:
                # A prior inference (often an orphaned thread left running after a
                # timeout) is still on the GPU. Reject with 503 rather than start
                # a second concurrent inference; the backend retries with backoff.
                logger.warning(
                    "Inference rejected; another is already running",
                    extra={
                        "event": "tts_inference_busy",
                        "episode_id": body.episode_id,
                        "chunk_index": body.chunk_index,
                    },
                )
                raise HTTPException(status_code=503, detail={"error": "inference busy"}) from exc
            finally:
                request.app.state.last_gpu_use = time.monotonic()

            # Measure synthesis latency before the optional ASR step so
            # tts_chunk_done.inference_ms stays pure synth time.
            inference_ms = int((time.perf_counter() - inference_started) * 1000)

            # Optional ASR verification, under the same lock so it never runs
            # GPU work concurrently with another chunk's synthesis. A failure
            # here must never fail the chunk -- the backend just gets no
            # transcript and skips its divergence check for this chunk.
            transcript: str | None = None
            verify_ms: int | None = None
            if body.verify and chosen_verifier is not None:
                verify_started = time.perf_counter()
                try:
                    transcript = await asyncio.wait_for(
                        gpu_thread(
                            request.app,
                            partial(chosen_verifier.transcribe, wav_bytes, cfg.language),
                        ),
                        timeout=cfg.request_timeout_seconds,
                    )
                except Exception as exc:
                    logger.warning(
                        "ASR verification failed; returning audio without transcript",
                        extra={
                            "event": "whisper_verify_error",
                            "episode_id": body.episode_id,
                            "chunk_index": body.chunk_index,
                            "error": str(exc),
                        },
                    )
                    transcript = None
                finally:
                    # Measured even on failure: the ASR call still spent this
                    # time before raising.
                    verify_ms = int((time.perf_counter() - verify_started) * 1000)
            request.app.state.last_gpu_use = time.monotonic()

        out_dir = chosen_data_dir / "media"
        out_dir.mkdir(parents=True, exist_ok=True)
        # episode_id is already constrained by the Pydantic pattern; the
        # containment check below is belt-and-braces against a future regex
        # regression (the validated realpath is what gets written, not the raw
        # user input). Normalize via os.path.realpath (also follows symlinks),
        # then verify the resolved path starts with the data dir -- the
        # realpath + startswith form is the barrier CodeQL's py/path-injection
        # query recognizes as a sanitizer. The root is terminated with os.sep
        # so a sibling like ".../media-evil" can't satisfy the prefix check
        # against ".../media".
        filename = f"{body.episode_id}_chunk_{body.chunk_index}.wav"
        out_real = os.path.realpath(out_dir)
        wav_real = os.path.realpath(os.path.join(out_real, filename))
        if not wav_real.startswith(out_real + os.sep):
            raise HTTPException(status_code=400, detail="resolved wav_path escapes data dir")
        wav_path = Path(wav_real)
        _atomic_write_bytes(wav_path, wav_bytes)
        duration = _wav_duration_seconds(wav_bytes)

        vram = _vram()
        logger.info(
            "Chunk synthesized",
            extra={
                "event": "tts_chunk_done",
                "episode_id": body.episode_id,
                "chunk_index": body.chunk_index,
                "inference_ms": inference_ms,
                "verify_ms": verify_ms,
                "duration_secs": duration,
                "wav_path": str(wav_path),
                # Per-chunk RSS, so the growth curve over a long job is visible
                # in the log rather than inferred after an OOM kill.
                "rss_mb": rss_mb(),
                **vram,
            },
        )

        # Drop the synthesized audio before cleaning up: it is the largest object
        # in this scope and holding it would blunt the trim.
        del wav_bytes

        # Cleanup runs after the response is built but before it is returned, so
        # it never overlaps another chunk's inference.
        maybe_cleanup(cfg.memory_soft_limit_mb, getattr(engine, "torch_module", None))
        vram_after = _vram()
        used = vram_after.get("vram_used_mb")
        if used is not None:
            baseline = request.app.state.vram_baseline_mb
            request.app.state.vram_baseline_mb = used if baseline is None else min(baseline, used)
        reason = (
            "tts_memory_restart"
            if over_hard_limit(cfg.memory_hard_limit_mb)
            else "tts_vram_restart"
            if over_vram_limit(vram_after, cfg.vram_limit_percent, request.app.state.vram_baseline_mb)
            else None
        )
        if reason:
            # Restart at this chunk boundary: the client gets this chunk's result and
            # only its next request meets a reloading wrapper, which the backend absorbs.
            # Queued as a background task so it runs after the response is delivered.
            message = (
                "Resident memory above the hard limit after cleanup; restarting"
                if reason == "tts_memory_restart"
                else "VRAM above the limit after cleanup; restarting"
            )
            logger.warning(
                message,
                extra={
                    "event": reason,
                    "rss_mb": rss_mb(),
                    "hard_limit_mb": cfg.memory_hard_limit_mb,
                    **vram_after,
                    "vram_limit_percent": cfg.vram_limit_percent,
                    "vram_baseline_mb": request.app.state.vram_baseline_mb,
                    "episode_id": body.episode_id,
                    "chunk_index": body.chunk_index,
                },
            )
            background_tasks.add_task(_request_restart)

        return GenerateResponse(
            wav_path=str(wav_path),
            duration_secs=duration,
            sample_rate=engine.sample_rate,
            transcript=transcript,
            inference_ms=inference_ms,
            verify_ms=verify_ms,
            rss_mb=rss_mb(),
        )

    @app.post("/transcribe", response_model=TranscribeResponse)
    async def transcribe_existing(
        body: TranscribeRequest,
        request: Request,
        lock: LockDep,
    ) -> TranscribeResponse:
        media_root = os.path.realpath(chosen_data_dir / "media")
        wav_real = os.path.realpath(body.wav_path)
        if not wav_real.startswith(media_root + os.sep):
            raise HTTPException(status_code=400, detail="wav_path escapes media directory")
        try:
            wav_bytes = await asyncio.to_thread(Path(wav_real).read_bytes)
        except OSError as exc:
            raise HTTPException(status_code=404, detail="wav_path is not readable") from exc
        async with lock:
            if chosen_verifier is None:
                raise HTTPException(status_code=503, detail="Whisper verification is disabled")
            await ensure_verifier_loaded(request.app)
            if not chosen_verifier.loaded:
                raise HTTPException(status_code=503, detail="Whisper verification is unavailable")
            try:
                transcript = await asyncio.wait_for(
                    gpu_thread(
                        request.app,
                        partial(chosen_verifier.transcribe, wav_bytes, cfg.language),
                    ),
                    timeout=cfg.request_timeout_seconds,
                )
            except TimeoutError as exc:
                raise HTTPException(status_code=504, detail="Whisper verification timed out") from exc
            except InferenceBusyError as exc:
                raise HTTPException(status_code=503, detail={"error": "inference busy"}) from exc
            except Exception as exc:
                logger.exception("Whisper verification failed", extra={"event": "whisper_verify_error"})
                raise HTTPException(status_code=500, detail="Whisper verification failed") from exc
        return TranscribeResponse(transcript=transcript)

    @app.post("/reload")
    async def reload(
        request: Request,
        lock: LockDep,
    ) -> dict[str, Any]:
        async with lock:
            # Re-resolve under the lock: /select-model may have swapped the
            # engine after this request was dispatched.
            engine = await ensure_loaded(request.app)
            try:
                await gpu_await(request.app, engine.reload_reference)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except InferenceBusyError as exc:
                # An inference (likely an orphaned post-timeout thread) still
                # holds the GPU; recomputing embeddings now would run concurrent
                # GPU work. 503 so the caller retries once the GPU frees.
                raise HTTPException(status_code=503, detail={"error": "inference busy"}) from exc
            except Exception as exc:
                logger.exception("reload failed", extra={"event": "tts_reload_failed"})
                raise HTTPException(status_code=500, detail=f"reload failed: {exc}") from exc
            finally:
                request.app.state.last_gpu_use = time.monotonic()
        # { ok: true }.
        return {"ok": True}

    @app.get("/models")
    async def models(engine: EngineDep) -> dict[str, Any]:
        active = getattr(engine, "name", None)
        listed: list[dict[str, Any]] = []
        for name, languages in registry_languages.items():
            if name == active:
                # The loaded engine may have refined its language table.
                languages = tuple(getattr(engine, "languages", languages))
            listed.append({"name": name, "languages": sorted(languages)})
        if active is not None and active not in registry_languages:
            listed.append({"name": active, "languages": sorted(getattr(engine, "languages", ()))})
        return {
            "active": active,
            "models": sorted(listed, key=lambda item: item["name"].casefold()),
        }

    @app.post("/select-model")
    async def select_model(
        body: SelectModelRequest,
        request: Request,
        lock: LockDep,
    ) -> dict[str, Any]:
        async with lock:
            await wait_for_gpu(request.app)
            current: Engine = request.app.state.engine
            request.app.state.last_gpu_use = time.monotonic()
            if getattr(current, "name", None) == body.model:
                await ensure_loaded(request.app)
                return {"ok": True, "model": body.model}
            factory = registry.get(body.model)
            if factory is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"unknown model {body.model!r}; available: {sorted(registry)}",
                )
            logger.info(
                "Switching TTS model",
                extra={
                    "event": "tts_model_switch",
                    "from": getattr(current, "name", None),
                    "to": body.model,
                },
            )
            # Free the old engine first: two loaded models cannot share the GPU.
            unload = getattr(current, "unload", None)
            if callable(unload):
                try:
                    unload()
                except InferenceBusyError as exc:
                    raise HTTPException(
                        status_code=503, detail={"error": "inference busy"}
                    ) from exc
            new_engine = factory()
            try:
                await gpu_thread(request.app, new_engine.load)
            except Exception as exc:
                logger.exception("Model switch failed", extra={"event": "tts_model_switch_failed"})
                # Rollback so the wrapper isn't left with a dead engine; if
                # this also fails, /health 503s and the healthcheck catches it.
                try:
                    await gpu_thread(request.app, current.load)
                except Exception:
                    logger.exception(
                        "Rollback reload of the previous model failed",
                        extra={"event": "tts_model_rollback_failed"},
                    )
                raise HTTPException(status_code=500, detail=f"model load failed: {exc}") from exc
            request.app.state.engine = new_engine
            request.app.state.last_gpu_use = time.monotonic()
            request.app.state.intentionally_idle = False
        return {"ok": True, "model": body.model}

    @app.post("/select-voice")
    async def select_voice(
        body: SelectVoiceRequest,
        request: Request,
        lock: LockDep,
    ) -> dict[str, Any]:
        # Slots live under voices/ next to reference_path, mounted read-only.
        ref_path = cfg.slot_path(body.slot)
        async with lock:
            # Re-resolve under the lock: /select-model may have swapped the
            # engine after this request was dispatched.
            engine = await ensure_loaded(request.app)
            try:
                await gpu_await(request.app, lambda: engine.select_voice(ref_path))
            except FileNotFoundError as exc:
                raise HTTPException(
                    status_code=404, detail=f"voice slot {body.slot} is empty"
                ) from exc
            except InferenceBusyError as exc:
                raise HTTPException(status_code=503, detail={"error": "inference busy"}) from exc
            except Exception as exc:
                logger.exception("select-voice failed", extra={"event": "tts_select_voice_failed"})
                raise HTTPException(status_code=500, detail=f"select-voice failed: {exc}") from exc
            finally:
                request.app.state.last_gpu_use = time.monotonic()
        return {"ok": True, "slot": body.slot}

    return app


def _runtime_values(cfg: Config) -> dict[str, Any]:
    values = asdict(cfg)
    return {key: values[field] for key, field in _RUNTIME_CONFIG_MAP.items()}


def _validate_runtime_setting(key: str, value: Any) -> None:
    bounds: dict[str, tuple[int | float, int | float, bool]] = {
        "TTS_MEMORY_SOFT_LIMIT_MB": (0, 100_000, True),
        "TTS_MEMORY_HARD_LIMIT_MB": (0, 100_000, True),
        "TTS_VRAM_LIMIT_PERCENT": (0, 100, True),
        "TTS_IDLE_UNLOAD_SECONDS": (0, 86_400, True),
        "TTS_REQUEST_TIMEOUT_SECONDS": (1, 3600, False),
    }
    if key in bounds:
        low, high, integer = bounds[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or (integer and not isinstance(value, int))
            or not low <= value <= high
        ):
            raise HTTPException(status_code=400, detail=f"{key} is outside its supported range")
    elif key == "WHISPER_ENABLED":
        if not isinstance(value, bool):
            raise HTTPException(status_code=400, detail="WHISPER_ENABLED must be boolean")
    elif key == "WHISPER_DEVICE":
        if not isinstance(value, str) or not WHISPER_DEVICE_RE.fullmatch(value):
            raise HTTPException(status_code=400, detail="WHISPER_DEVICE must be cuda, cuda:N, or cpu.")
    elif key == "LOG_LEVEL":
        if not isinstance(value, str) or value not in {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }:
            raise HTTPException(status_code=400, detail="LOG_LEVEL is invalid")
    elif key == "LOG_FORMAT":
        if not isinstance(value, str) or value not in {"json", "text"}:
            raise HTTPException(status_code=400, detail="LOG_FORMAT must be json or text")
    elif key in {"WHISPER_MODEL", "WHISPER_COMPUTE_TYPE"} and (
        not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value)
    ):
        raise HTTPException(status_code=400, detail=f"{key} is invalid")


def _wav_duration_seconds(wav_bytes: bytes) -> float:
    """Read WAV bytes header to compute duration without re-decoding samples."""

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return frames / float(rate) if rate else 0.0


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via tempfile + os.replace so consumers can
    never observe a partial WAV.

    The audio stage reads each chunk file as soon as it appears; a
    non-atomic ``path.write_bytes`` exposes a racing reader to a truncated
    file. The backend already ships ``services/atomic_write.py``; we keep
    the wrapper's helper inline so the container has no cross-package import.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise
