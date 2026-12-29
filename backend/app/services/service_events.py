"""Last outcome of each external service call, shared between worker and web.

One row per kind in ``service_events``. The pipeline runs in the worker process,
so the status endpoint in the web process reads what the worker wrote. Only the
outcome, the provider and model names and the exception class name are stored:
never a prompt, a response, a key or a URL.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import database

logger = logging.getLogger("app.services.service_events")

KIND_LLM = "llm"
KIND_TTS = "tts"
_WRITE_TIMEOUT_SECONDS = 2.0
_warned_kinds: set[str] = set()


def _log_write_failure(kind: str, exc: Exception) -> None:
    if kind in _warned_kinds:
        return
    _warned_kinds.add(kind)
    logger.warning(
        "Recording service event failed",
        extra={"kind": kind, "error_class": type(exc).__name__},
    )


def record(
    data_dir: Path,
    kind: str,
    *,
    success: bool,
    provider: str | None = None,
    model: str | None = None,
    error: BaseException | None = None,
) -> None:
    """Upsert the last outcome for ``kind``. Never raises: it must not break the call it observes."""

    try:
        at = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        error_class = None if success or error is None else type(error).__name__
        with database.connection(data_dir, timeout=_WRITE_TIMEOUT_SECONDS) as conn:
            conn.execute(
                "INSERT INTO service_events (kind, at, outcome, provider, model, error_class) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(kind) DO UPDATE SET at = excluded.at, outcome = excluded.outcome, "
                "provider = excluded.provider, model = excluded.model, "
                "error_class = excluded.error_class",
                (kind, at, "success" if success else "failure", provider, model, error_class),
            )
    except Exception as exc:
        _log_write_failure(kind, exc)


async def record_off_loop(data_dir: Path, kind: str, **fields: Any) -> None:
    try:
        await asyncio.to_thread(record, data_dir, kind, **fields)
    except Exception as exc:
        _log_write_failure(kind, exc)


@contextlib.asynccontextmanager
async def observe(
    data_dir: Path, kind: str, *, provider: str | None = None, model: str | None = None
) -> AsyncIterator[None]:
    """Record success on a clean exit, failure on an exception (then re-raise).

    Cancellation is not an outcome of the service and is not recorded.
    """

    try:
        yield
    except Exception as exc:
        await record_off_loop(
            data_dir, kind, success=False, provider=provider, model=model, error=exc
        )
        raise
    await record_off_loop(data_dir, kind, success=True, provider=provider, model=model)


def last(conn: sqlite3.Connection, kind: str) -> dict[str, Any] | None:
    """The recorded last outcome for ``kind``, or None when nothing was recorded."""

    return last_many(conn, (kind,)).get(kind)


def last_many(conn: sqlite3.Connection, kinds: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    """The recorded last outcomes for ``kinds`` in one query, keyed by kind."""

    marks = ", ".join("?" for _ in kinds)
    rows = conn.execute(
        "SELECT kind, at, outcome, provider, model, error_class FROM service_events "
        f"WHERE kind IN ({marks})",
        kinds,
    ).fetchall()
    return {
        row["kind"]: {
            "at": row["at"],
            "outcome": row["outcome"],
            "provider": row["provider"],
            "model": row["model"],
            "error_class": row["error_class"],
        }
        for row in rows
    }
