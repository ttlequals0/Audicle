"""``/api/v1/culvert`` -- the Culvert relay switch, server URL and address.

The worker owns the connection; these routes change the settings and read the
status it publishes. The route token, the instance secret and the slug key are
never returned, so the bare relay address cannot be copied by mistake. Admin
session + CSRF come from the router-level ``require_admin`` gate.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_conn
from app.api.v1.feed import require_confirm
from app.config import Settings, get_settings
from app.culvert import control, identity, status
from app.culvert.state import culvert_state, settings_db
from app.services import feeds, secrets_crypto

logger = logging.getLogger("app.api.culvert")

router = APIRouter(tags=["culvert"])


class CulvertOut(BaseModel):
    enabled: bool
    server_url: str
    default_server_url: str
    status: dict[str, Any]
    rotation: dict[str, Any] | None
    identity_exists: bool
    crypto_ready: bool
    feed_auth_enabled: bool


class CulvertPutOut(CulvertOut):
    feed_auth_turned_on: bool


class CulvertPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    server_url: str | None = None
    confirm: bool | None = None


def _view(settings: Settings, conn: sqlite3.Connection) -> CulvertOut:
    db = settings_db(settings)
    state = culvert_state(settings, db, identity_when_off=True)
    exists = identity.identity_exists(db)
    default = feeds.get_default(conn)
    return CulvertOut(
        enabled=state.enabled,
        server_url=state.server_url,
        default_server_url=Settings.model_fields["CULVERT_SERVER_URL"].default,
        status=status.status_view(db, state.enabled, exists),
        rotation=status.rotation_view(db),
        identity_exists=exists,
        crypto_ready=secrets_crypto.is_available(),
        feed_auth_enabled=bool(feeds.effective(default, default).auth_enabled),
    )


@router.get("/culvert", response_model=CulvertOut, summary="Culvert state and status")
async def get_culvert(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CulvertOut:
    return _view(settings, conn)


@router.put("/culvert", response_model=CulvertPutOut, summary="Enable, disable or move Culvert")
async def put_culvert(
    body: CulvertPut,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CulvertPutOut:
    keys_before = _view(settings, conn).feed_auth_enabled
    try:
        await control.update(
            settings, enabled=body.enabled, server_url=body.server_url, confirm=body.confirm
        )
    except control.CulvertUpdateError as exc:
        raise exc.to_http() from exc
    view = _view(settings, conn)
    return CulvertPutOut(**view.model_dump(), feed_auth_turned_on=view.feed_auth_enabled and not keys_before)


@router.post(
    "/culvert/rotate",
    response_model=CulvertOut,
    status_code=202,
    summary="Rotate the instance secret",
)
async def rotate_culvert(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CulvertOut:
    result = status.request_rotation(settings_db(settings))
    if result == "not_connected":
        raise HTTPException(
            status_code=409, detail="Culvert must be connected to rotate the secret"
        )
    if result == "busy":
        raise HTTPException(status_code=409, detail="a secret rotation is already in progress")
    return _view(settings, conn)


@router.post("/culvert/reset", response_model=CulvertOut, summary="Create a new address")
async def reset_culvert(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    confirm: Annotated[bool, Query(description="Must be true: every remote URL changes.")] = False,
) -> CulvertOut:
    require_confirm(confirm)
    db = settings_db(settings)
    await control.warm_crypto(db)
    identity.reset_identity(db)
    status.request_reconnect(db)
    logger.info("culvert address reset")
    return _view(settings, conn)
