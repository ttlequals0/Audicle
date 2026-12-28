"""Last outcome of each external service call, shared between worker and web.

One row per kind in ``service_events``. The pipeline runs in the worker process,
so the status endpoint in the web process reads what the worker wrote. Only the
outcome, the provider and model names and the exception class name are stored:
never a prompt, a response, a key or a URL.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import database

logger = logging.getLogger("app.services.service_events")

KIND_LLM = "llm"
KIND_TTS = "tts"
_WRITE_TIMEOUT_SECONDS = 2.0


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
    except Exception:
        logger.debug("Recording service event failed", extra={"kind": kind}, exc_info=True)


def last(conn: sqlite3.Connection, kind: str) -> dict[str, Any] | None:
    """The recorded last outcome for ``kind``, or None when nothing was recorded."""

    row = conn.execute(
        "SELECT at, outcome, provider, model, error_class FROM service_events WHERE kind = ?",
        (kind,),
    ).fetchone()
    if row is None:
        return None
    return {
        "at": row["at"],
        "outcome": row["outcome"],
        "provider": row["provider"],
        "model": row["model"],
        "error_class": row["error_class"],
    }
