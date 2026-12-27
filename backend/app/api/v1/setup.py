"""``/api/v1/setup/*`` -- first-run setup progress.

Mounted under ``require_admin``, so the state is readable without a session
only while no admin password exists; afterwards it needs a session like every
other admin route (and the writes need CSRF).
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_conn
from app.api.v1.culvert import disable_culvert
from app.config import Settings, get_settings
from app.culvert.state import culvert_state, settings_db
from app.services import auth, runtime_settings, setup, setup_token

router = APIRouter(prefix="/setup", tags=["setup"])


class SetupSteps(BaseModel):
    password: bool
    ai_provider: bool
    voice: bool
    feed: bool
    feed_access: bool


class SetupState(BaseModel):
    complete: bool
    password_set: bool
    token_required: bool
    steps: SetupSteps
    is_mac_app: bool


class FeedAccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["culvert", "own_address", "local_only"]


def _state(request: Request, conn: sqlite3.Connection, base: Settings) -> SetupState:
    password_set = auth.is_password_set(conn)
    token_required = False
    if not password_set:
        decision = setup_token.decision_for(
            conn,
            base,
            peer=request.client.host if request.client else None,
            host=request.headers.get("host", ""),
            headers=dict(request.headers),
        )
        token_required = decision.access != setup_token.SETUP_NONE
    effective = runtime_settings.overlay_from_conn(base, conn)
    return SetupState(
        complete=setup.is_complete(conn, password_set),
        password_set=password_set,
        token_required=token_required,
        steps=SetupSteps(**setup.steps(conn, effective, password_set)),
        is_mac_app=base.AUDICLE_MAC_APP,
    )


@router.get("/state", response_model=SetupState, summary="First-run setup progress")
def get_state(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupState:
    return _state(request, conn, settings)


@router.put("/feed-access", response_model=SetupState, summary="Store the feed access choice")
def put_feed_access(
    request: Request,
    payload: FeedAccessRequest,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupState:
    if payload.choice == "culvert" and not culvert_state(settings, settings_db(settings)).enabled:
        raise HTTPException(status_code=409, detail="Turn Culvert on before choosing it for feed access")
    if payload.choice != "culvert":
        disable_culvert(settings)
    setup.set_feed_access(conn, payload.choice)
    return _state(request, conn, settings)


@router.post("/complete", response_model=SetupState, summary="Mark setup finished")
def post_complete(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupState:
    setup.mark_complete(conn)
    return _state(request, conn, settings)
