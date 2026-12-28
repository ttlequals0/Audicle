"""``/api/v1/setup/*`` -- first-run setup progress.

Mounted under ``require_admin``, so the state is readable without a session
only while no admin password exists; afterwards it needs a session like every
other admin route (and the writes need CSRF). The encryption key routes also
refuse until a password exists, so the key is never handed to an open instance.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from app.api.deps import SESSION_KEY_USER, get_conn
from app.api.v1.auth import _LOGIN_LIMITER
from app.config import Settings, get_settings
from app.culvert import control
from app.services import auth, csrf, runtime_settings, secrets_crypto, setup, setup_token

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
    crypto_ready: bool
    key_source: Literal["env", "generated", "none"]
    key_acknowledged: bool


class EncryptionKey(BaseModel):
    key: str


class KeyAcknowledged(BaseModel):
    key_acknowledged: bool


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
    _, key_source = secrets_crypto.master_passphrase()
    return SetupState(
        complete=setup.is_complete(conn, password_set),
        password_set=password_set,
        token_required=token_required,
        steps=SetupSteps(**setup.steps(conn, effective, password_set)),
        is_mac_app=base.AUDICLE_MAC_APP,
        crypto_ready=key_source != secrets_crypto.SOURCE_NONE,
        key_source=key_source,
        key_acknowledged=setup.key_acknowledged(conn),
    )


def _generated_key(request: Request, conn: sqlite3.Connection) -> str:
    """The generated key for a verified admin session.

    Checked here and not inherited from ``require_admin``: that dependency lets a
    caller through in open mode, and a password set since then must not expose the key.
    404 when the key does not come from the generated file, 409 while no password
    exists, 401 without a current session, 403 on a write without a valid CSRF token.
    """

    passphrase, source = secrets_crypto.master_passphrase()
    password_set = auth.is_password_set(conn)
    if password_set and not auth.session_is_current(conn, request.session.get(SESSION_KEY_USER)):
        raise HTTPException(status_code=401, detail="login required")
    if passphrase is None or source != secrets_crypto.SOURCE_GENERATED:
        raise HTTPException(status_code=404, detail="No generated encryption key")
    if not password_set:
        raise HTTPException(
            status_code=409, detail="Set the admin password before viewing the encryption key"
        )
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not csrf.verify_token(
        request.headers.get(csrf.CSRF_HEADER_NAME), request.cookies.get(csrf.CSRF_COOKIE_NAME)
    ):
        raise HTTPException(status_code=403, detail="csrf token mismatch")
    return passphrase


@router.get("/state", response_model=SetupState, summary="First-run setup progress")
def get_state(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupState:
    return _state(request, conn, settings)


@router.put("/feed-access", response_model=SetupState, summary="Store the feed access choice")
async def put_feed_access(
    request: Request,
    payload: FeedAccessRequest,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupState:
    try:
        await control.update(settings, enabled=payload.choice == "culvert")
    except control.CulvertUpdateError as exc:
        raise exc.to_http() from exc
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


@router.get("/encryption-key", response_model=EncryptionKey, summary="The generated encryption key")
@_LOGIN_LIMITER.limit("30/hour")
def get_encryption_key(
    request: Request,
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> EncryptionKey:
    key = _generated_key(request, conn)
    response.headers["Cache-Control"] = "no-store"
    return EncryptionKey(key=key)


@router.post(
    "/encryption-key/acknowledge", response_model=KeyAcknowledged, summary="Record that the key was saved"
)
@_LOGIN_LIMITER.limit("30/hour")
def post_acknowledge_key(
    request: Request, conn: Annotated[sqlite3.Connection, Depends(get_conn)]
) -> KeyAcknowledged:
    _generated_key(request, conn)
    setup.acknowledge_key(conn)
    return KeyAcknowledged(key_acknowledged=True)
