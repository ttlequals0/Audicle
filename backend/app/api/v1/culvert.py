"""``/api/v1/culvert`` -- the Culvert relay switch, server URL and address.

The worker owns the connection; these routes change the settings and read the
status it publishes. The route token is part of ``remote_base`` by design (it is
the address); the instance secret and slug key are never returned. Admin session
+ CSRF come from the router-level ``require_admin`` gate.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, ValidationError

from app.api.deps import get_conn
from app.api.v1.feed import require_confirm
from app.config import Settings, get_settings
from app.culvert import identity, status
from app.culvert.state import culvert_state, settings_db
from app.culvert.urls import valid_setting_url
from app.services import feeds, runtime_settings, secrets_crypto

logger = logging.getLogger("app.api.culvert")

router = APIRouter(tags=["culvert"])

_DEFAULT_PORTS = {"https": 443, "http": 80}
_BAD_SERVER_URL = "server_url must be an https URL with a host and no path"

_CRYPTO_MESSAGE = "Secret encryption must be set up before Culvert can store its address."

_IDENTITY_MESSAGES = {
    identity.IdentityState.PARTIAL: (
        "the stored Culvert address is incomplete; reset the address to create a new one"
    ),
    identity.IdentityState.UNREADABLE: (
        "the stored Culvert address cannot be read; reset the address to create a new one"
    ),
}


class CulvertOut(BaseModel):
    enabled: bool
    server_url: str
    default_server_url: str
    status: dict[str, Any]
    rotation: dict[str, Any] | None
    identity_exists: bool
    crypto_ready: bool
    feed_auth_enabled: bool
    remote_base: str | None


class CulvertPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    server_url: str | None = None
    confirm: bool | None = None


def _view(settings: Settings, conn: sqlite3.Connection) -> CulvertOut:
    db = settings_db(settings)
    state = culvert_state(settings, db, identity_when_off=True)
    exists = identity.identity_exists(db)
    address = state.address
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
        remote_base=None if address is None else address.base,
    )


async def _warm_crypto(db: identity.SettingsDb) -> None:
    """Derive the encryption key in a thread; a missing or damaged key surfaces where it is used."""
    with contextlib.suppress(secrets_crypto.CryptoUnavailableError):
        await asyncio.to_thread(db.warm_crypto)


def _crypto_unavailable() -> HTTPException:
    return HTTPException(status_code=409, detail=_CRYPTO_MESSAGE)


def _server_key(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(scheme)


def _same_server(a: str, b: str) -> bool:
    return _server_key(a) == _server_key(b)


def _backstop_message(exc: ValidationError) -> str:
    """The server URL message only when that setting failed; else the failing names, no values."""
    errors = exc.errors()
    if any(
        err["loc"] == ("CULVERT_SERVER_URL",) or "CULVERT_SERVER_URL" in err["msg"] for err in errors
    ):
        return _BAD_SERVER_URL
    names = sorted({str(err["loc"][0]) for err in errors if err["loc"]})
    if not names:
        return "the stored settings are invalid"
    return "the stored settings are invalid: " + ", ".join(names)


@router.get("/culvert", response_model=CulvertOut, summary="Culvert state and status")
async def get_culvert(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CulvertOut:
    return _view(settings, conn)


@router.put("/culvert", response_model=CulvertOut, summary="Enable, disable or move Culvert")
async def put_culvert(
    body: CulvertPut,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CulvertOut:
    db = settings_db(settings)
    current = culvert_state(settings, db)
    enabled = current.enabled if body.enabled is None else body.enabled
    server_url = current.server_url if body.server_url is None else body.server_url
    supplied = body.server_url is not None
    if (supplied or enabled) and not valid_setting_url(server_url):
        raise HTTPException(status_code=400, detail=_BAD_SERVER_URL)
    current_valid = valid_setting_url(current.server_url)
    # An unreadable current URL cannot be compared, so a replacement counts as a move.
    moved = supplied and (not current_valid or not _same_server(server_url, current.server_url))
    store_url = supplied and (body.server_url != current.server_url or not current_valid)

    await _warm_crypto(db)
    # One transaction: a failed settings write must not leave the address rotated.
    try:
        with db.settings_transaction() as txn:
            if moved and identity.identity_exists(db):
                if body.confirm is not True:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "A different relay server needs a new address, so every remote URL "
                            "changes and listeners must re-subscribe. Send confirm: true to continue."
                        ),
                    )
                identity.reset_identity(db)
            if enabled:
                result = identity.ensure_identity(db)
                if result.state is not identity.IdentityState.OK:
                    raise HTTPException(status_code=409, detail=_IDENTITY_MESSAGES[result.state])
            runtime_settings.apply(
                txn,
                {"CULVERT_ENABLED": enabled, **({"CULVERT_SERVER_URL": server_url} if store_url else {})},
                manage_transaction=False,
            )
            if enabled:
                feeds.apply_culvert_auth_rule(txn)
            # Never commit a state the app cannot load.
            try:
                runtime_settings.validated_overlay(settings, runtime_settings.get_all(txn))
            except ValidationError as exc:
                raise HTTPException(status_code=400, detail=_backstop_message(exc)) from exc
    except identity.CryptoUnavailableError as exc:
        raise _crypto_unavailable() from exc
    if enabled or moved or current.enabled:
        status.request_reconnect(db)
    logger.info("culvert updated", extra={"enabled": enabled, "relay_moved": moved})
    return _view(settings, conn)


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
    await _warm_crypto(db)
    try:
        identity.reset_identity(db)
    except identity.CryptoUnavailableError as exc:
        raise _crypto_unavailable() from exc
    status.request_reconnect(db)
    logger.info("culvert address reset")
    return _view(settings, conn)
