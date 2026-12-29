"""Consistent error envelope.

All 4xx/5xx responses use ``{error, status, details?}``. 5xx responses log
the underlying exception with traceback but never leak internal detail to the
client.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.access_log import safe_path
from app.services.books import BookBusyError
from app.services.feeds import CulvertAuthRequiredError, UnknownFeedError
from app.services.jobs import FeedConflictError
from app.services.secrets_crypto import SecretWriteRejected

logger = logging.getLogger("app.api.errors")


def envelope(*, status: int, error: str, details: dict[str, Any] | None = None) -> JSONResponse:
    body: dict[str, Any] = {"error": error, "status": status}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status, content=body)


def register(app: FastAPI) -> None:
    """Install the handlers that cover every error path."""

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        # FastAPI's HTTPException already carries a status + detail. If detail
        # is a dict, treat it as our envelope details; otherwise use the string
        # as the error message.
        details: dict[str, Any] | None = None
        if isinstance(exc.detail, dict):
            error = exc.detail.get("error", "HTTP error")
            details = exc.detail.get("details")
        else:
            error = str(exc.detail) if exc.detail else "HTTP error"
        response = envelope(status=exc.status_code, error=error, details=details)
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(SecretWriteRejected)
    async def _secret_write_handler(request: Request, exc: SecretWriteRejected) -> JSONResponse:
        # The message is written for the operator and names no secret. CryptoUnavailableError is a
        # server fault and falls through to the 500 handler, which logs it and sends a fixed message.
        return envelope(status=409, error=str(exc), details={"code": "crypto_unavailable"})

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Raw input and validator context can contain passwords or API keys.
        errors = [
            {key: issue[key] for key in ("type", "loc", "msg") if key in issue}
            for issue in exc.errors()
        ]
        return envelope(
            status=400,
            error="Validation failed",
            details={"errors": jsonable_encoder(errors)},
        )

    @app.exception_handler(FeedConflictError)
    async def _feed_conflict_handler(request: Request, exc: FeedConflictError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": (
                    f"this URL already has an episode in feed '{exc.title}'; "
                    "move it with PATCH /api/v1/episodes/{id} to publish it elsewhere"
                ),
                "feed": {"id": exc.feed_id, "slug": exc.slug, "title": exc.title},
            },
        )

    @app.exception_handler(CulvertAuthRequiredError)
    async def _culvert_auth_handler(
        request: Request, exc: CulvertAuthRequiredError
    ) -> JSONResponse:
        return envelope(status=409, error=str(exc))

    @app.exception_handler(BookBusyError)
    async def _book_busy_handler(request: Request, exc: BookBusyError) -> JSONResponse:
        return envelope(status=409, error=str(exc))

    @app.exception_handler(UnknownFeedError)
    async def _unknown_feed_handler(request: Request, exc: UnknownFeedError) -> JSONResponse:
        return envelope(status=404, error="feed not found")

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled exception",
            extra={
                "event": "unhandled_exception",
                "path": safe_path(request.url.path),
                "method": request.method,
            },
        )
        # Never leak details on 500.
        return envelope(status=500, error="Internal server error")
