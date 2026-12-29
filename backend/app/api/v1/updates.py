"""Update checks: ``GET /system/updates``, ``GET|PUT /settings/update-check``,
and the launcher-only ``GET /app/update``.

The release data comes from ``services.update_check`` (GitHub Releases, cached
in the settings table). ``launcher_router`` is mounted outside the admin gate:
the Mac launcher has no session, so that route checks its own secret.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_conn
from app.api.v1.auth import _LOGIN_LIMITER
from app.config import Settings, get_settings
from app.services import setup_token, update_check

logger = logging.getLogger("app.api.updates")

router = APIRouter(tags=["system"])
launcher_router = APIRouter(tags=["app"])

CHECK_FAILED = "Update check failed; GitHub may be unreachable"
_PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class ReleaseInfo(BaseModel):
    version: str
    release_date: str | None
    url: str | None
    notes: str


class CurrentVersion(BaseModel):
    version: str
    release_date: str | None = None


class UpdateStatus(BaseModel):
    current: CurrentVersion
    stable: ReleaseInfo | None
    edge: ReleaseInfo | None
    channel: Literal["stable", "edge"]
    update_available: bool
    mac_download_url: str | None = None


class UpdateCheckSettings(BaseModel):
    enabled: bool
    channel: Literal["stable", "edge"]


class UpdateCheckSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    channel: str | None = None


class AppUpdate(BaseModel):
    update_available: bool
    version: str | None
    release_url: str | None
    mac_download_url: str | None


def _status(conn: sqlite3.Connection, settings: Settings, *, force: bool) -> dict[str, Any]:
    try:
        return update_check.get_update_status(conn, settings, force=force)
    except Exception as exc:
        logger.warning(
            "Update check failed",
            extra={"event": "update_check_failed", "error_class": type(exc).__name__},
        )
        raise HTTPException(status_code=502, detail=CHECK_FAILED) from exc


@router.get(
    "/system/updates",
    response_model=UpdateStatus,
    response_model_exclude_unset=True,
    summary="Latest stable and edge releases",
)
@_LOGIN_LIMITER.limit("60/hour")
def get_updates(
    request: Request,
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    refresh: bool = False,
) -> dict[str, Any]:
    """Release info from GitHub, cached 6 h. ``refresh=true`` forces a live fetch."""

    response.headers["Cache-Control"] = "no-store"
    return _status(conn, settings, force=refresh)


def _settings_payload(conn: sqlite3.Connection) -> UpdateCheckSettings:
    return UpdateCheckSettings(
        enabled=update_check.is_enabled(conn), channel=update_check.get_channel(conn)
    )


@router.get("/settings/update-check", response_model=UpdateCheckSettings)
def get_update_check_settings(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> UpdateCheckSettings:
    return _settings_payload(conn)


@router.put("/settings/update-check", response_model=UpdateCheckSettings)
def put_update_check_settings(
    body: UpdateCheckSettingsIn,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> UpdateCheckSettings:
    if body.channel is not None and body.channel not in update_check.CHANNELS:
        raise HTTPException(status_code=400, detail="channel must be stable or edge")
    if body.enabled is not None:
        update_check.set_enabled(conn, body.enabled)
    if body.channel is not None:
        update_check.set_channel(conn, body.channel)
    return _settings_payload(conn)


def _launcher_refusal(request: Request, settings: Settings) -> HTTPException | None:
    if (
        not settings.AUDICLE_MAC_APP
        or not settings.AUDICLE_APP_LAUNCHER_SECRET.get_secret_value().strip()
    ):
        return HTTPException(status_code=404, detail="Not found", headers=_PRIVATE)
    peer = request.client.host if request.client else None
    allowed = not setup_token.has_proxy_headers(request.headers.keys()) and (
        setup_token.launcher_secret_valid(
            peer, request.headers.get(setup_token.LAUNCHER_HEADER), settings
        )
    )
    return None if allowed else HTTPException(status_code=403, detail="Forbidden", headers=_PRIVATE)


@launcher_router.get(
    "/app/update",
    response_model=AppUpdate,
    summary="Update notice for the Mac launcher",
)
@_LOGIN_LIMITER.limit("60/minute")
def get_app_update(
    request: Request,
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AppUpdate:
    """The channel's newer release and its DMG, for the launcher. Never forces a refresh."""

    refusal = _launcher_refusal(request, settings)
    if refusal is not None:
        raise refusal
    response.headers.update(_PRIVATE)
    try:
        status = update_check.get_update_status(conn, settings)
    except Exception as exc:
        logger.warning(
            "Update check failed",
            extra={"event": "update_check_failed", "error_class": type(exc).__name__},
        )
        raise HTTPException(status_code=502, detail=CHECK_FAILED, headers=_PRIVATE) from exc
    available = bool(status["update_available"])
    target = status[status["channel"]] or {}
    return AppUpdate(
        update_available=available,
        version=target.get("version") if available else None,
        release_url=target.get("url") if available else None,
        mac_download_url=status.get("mac_download_url") if available else None,
    )
