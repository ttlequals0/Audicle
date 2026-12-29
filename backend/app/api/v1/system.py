"""``GET /api/v1/system/status`` -- recorded and cached service health.

Cheap to poll: it reads what the worker recorded (last LLM call, last TTS job),
the Culvert status the worker publishes, and a TTS probe cached for 120 s. It
never makes an LLM call.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import sqlite3
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel

from app.api import health
from app.api.deps import get_conn
from app.config import Settings, get_settings
from app.culvert import identity, status
from app.culvert.state import culvert_state, settings_db
from app.services import llm, runtime_settings, service_events, sidecar_auth
from app.version import __version__

logger = logging.getLogger("app.api.system")
router = APIRouter(tags=["system"])

TTS_PROBE_TTL_SECONDS = 120.0
TTS_PROBE_MIN_INTERVAL_SECONDS = 5.0


class LastCall(BaseModel):
    at: str
    outcome: Literal["success", "failure"]
    provider: str | None
    model: str | None
    error_class: str | None


class LastJob(BaseModel):
    at: str
    outcome: Literal["success", "failure"]
    error_class: str | None


class LlmStatus(BaseModel):
    configured: bool
    provider: str | None
    model: str | None
    last_call: LastCall | None


class TtsStatus(BaseModel):
    backend: Literal["wrapper", "api"]
    configured: bool
    available: bool | None
    degraded: bool
    probed: bool
    detail: str | None
    model_loaded: bool | None
    reference_loaded: bool | None
    device: str | None
    checked_at: str | None
    last_job: LastJob | None


class CulvertStatus(BaseModel):
    enabled: bool
    status: dict[str, Any] | None


class SystemStatus(BaseModel):
    version: str
    uptime_seconds: int
    llm: LlmStatus
    tts: TtsStatus
    culvert: CulvertStatus


@dataclass(frozen=True)
class _Probe:
    key: tuple[str, str, str]
    monotonic_at: float
    checked_at: str
    available: bool
    detail: str | None
    model_loaded: bool | None
    reference_loaded: bool | None
    device: str | None


_probe: _Probe | None = None
_probe_lock = asyncio.Lock()
_probe_task: asyncio.Task[None] | None = None


def _now_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tts_target(settings: Settings) -> tuple[Literal["wrapper", "api"], str]:
    if settings.TTS_BACKEND == "openai-api":
        return "api", settings.TTS_API_BASE_URL
    return "wrapper", settings.TTS_URL


def _probe_key(settings: Settings, backend: str, url: str) -> tuple[str, str, str]:
    """Everything the probe reads, with the secrets folded into a digest."""

    auth = sidecar_auth.headers("tts_wrapper", settings, url)
    material = repr((settings.TTS_API_KEY, settings.TTS_API_ALLOW_PRIVATE, sorted(auth.items())))
    return backend, url, hashlib.sha256(material.encode()).hexdigest()


async def _run_probe(settings: Settings, key: tuple[str, str, str]) -> _Probe:
    result = await health.probe_speech(settings)
    return _Probe(
        key=key,
        monotonic_at=time.monotonic(),
        checked_at=_now_iso(),
        available=result.reachable,
        detail=result.detail,
        model_loaded=result.model_loaded,
        reference_loaded=result.reference_loaded,
        device=result.device,
    )


async def _refresh(settings: Settings, key: tuple[str, str, str]) -> None:
    global _probe
    async with _probe_lock:
        current = _probe
        if (
            current is not None
            and current.key == key
            and time.monotonic() - current.monotonic_at < TTS_PROBE_MIN_INTERVAL_SECONDS
        ):
            return
        try:
            _probe = await _run_probe(settings, key)
        except Exception as exc:
            # A probe bug is a failed reading, not an unknown one.
            logger.debug("TTS status probe failed", extra={"error_class": type(exc).__name__})
            _probe = _Probe(
                key=key,
                monotonic_at=time.monotonic(),
                checked_at=_now_iso(),
                available=False,
                detail="not reachable",
                model_loaded=None,
                reference_loaded=None,
                device=None,
            )


def _refresh_in_background(settings: Settings, key: tuple[str, str, str]) -> None:
    global _probe_task
    running = _probe_task
    if (
        running is not None
        and not running.done()
        and running.get_loop() is asyncio.get_running_loop()
    ):
        return
    if _probe_lock.locked():
        return
    _probe_task = asyncio.create_task(_refresh(settings, key))


async def stop_probe() -> None:
    """Cancel a running background probe; called from the app's shutdown hook."""

    global _probe_task
    task, _probe_task = _probe_task, None
    if task is not None and not task.done():
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def _cached_probe(
    settings: Settings, key: tuple[str, str, str], force: bool
) -> _Probe | None:
    """The cached reading for ``key``. A poll never waits on a request: a missing or
    expired reading starts a background probe. ``force`` waits for a fresh one."""

    if force:
        await _refresh(settings, key)
    current = _probe
    if current is not None and current.key != key:
        current = None
    expired = current is None or time.monotonic() - current.monotonic_at >= TTS_PROBE_TTL_SECONDS
    if expired and not force:
        _refresh_in_background(settings, key)
    return current


def _tts_status(probe: _Probe | None, backend: Literal["wrapper", "api"], url: str) -> TtsStatus:
    if not url:
        return TtsStatus(
            backend=backend,
            configured=False,
            available=False,
            degraded=False,
            probed=False,
            detail="not configured",
            model_loaded=None,
            reference_loaded=None,
            device=None,
            checked_at=None,
            last_job=None,
        )
    if probe is None:
        # No reading for the current settings yet: unknown, not healthy.
        return TtsStatus(
            backend=backend,
            configured=True,
            available=None,
            degraded=False,
            probed=False,
            detail=None,
            model_loaded=None,
            reference_loaded=None,
            device=None,
            checked_at=None,
            last_job=None,
        )
    return TtsStatus(
        backend=backend,
        configured=True,
        available=probe.available,
        degraded=probe.available and probe.detail is not None,
        probed=True,
        detail=probe.detail,
        model_loaded=probe.model_loaded,
        reference_loaded=probe.reference_loaded,
        device=probe.device,
        checked_at=probe.checked_at,
        last_job=None,
    )


@router.get("/system/status", response_model=SystemStatus, summary="System status")
async def system_status(
    request: Request,
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    probe: Annotated[
        int, Query(ge=0, le=1, description="1 forces a fresh TTS probe (at most one per 5 s).")
    ] = 0,
) -> SystemStatus:
    response.headers["Cache-Control"] = "no-store"
    effective = runtime_settings.overlay_from_conn(settings, conn)
    started_at = getattr(request.app.state, "started_at", None)
    uptime = int(time.monotonic() - started_at) if started_at is not None else 0

    llm_configured = llm.is_configured(effective)
    recorded = service_events.last_many(conn, (service_events.KIND_LLM, service_events.KIND_TTS))
    llm_last = recorded.get(service_events.KIND_LLM)
    llm_block = LlmStatus(
        configured=llm_configured,
        provider=effective.LLM_PROVIDER if llm_configured else None,
        model=effective.LLM_MODEL if llm_configured else None,
        last_call=LastCall(**llm_last) if llm_last else None,
    )

    backend, url = _tts_target(effective)
    key = _probe_key(effective, backend, url)
    cached = await _cached_probe(effective, key, bool(probe)) if url else None
    tts_block = _tts_status(cached, backend, url)
    tts_last = recorded.get(service_events.KIND_TTS)
    if tts_last:
        tts_block.last_job = LastJob(
            at=tts_last["at"], outcome=tts_last["outcome"], error_class=tts_last["error_class"]
        )

    db = settings_db(effective)
    state = culvert_state(effective, db, identity_when_off=True)
    culvert_block = CulvertStatus(
        enabled=state.enabled,
        status=status.status_view(db, True, identity.identity_exists(db))
        if state.enabled
        else None,
    )
    return SystemStatus(
        version=__version__,
        uptime_seconds=uptime,
        llm=llm_block,
        tts=tts_block,
        culvert=culvert_block,
    )
