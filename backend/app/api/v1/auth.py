"""``/api/v1/auth/*`` -- status, login, logout, set/change password.

Password-only admin auth (MinusPod pattern). The bcrypt hash lives in the
settings DB table, set via ``PUT /auth/password``. No password set = open
convenience mode (all admin endpoints allowed). Login is rate-limited by
slowapi and IP-lockout-protected. A CSRF token (double-submit cookie) is
issued on login/status for the UI to echo on mutating requests.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from slowapi import Limiter

from app.api.deps import (
    SESSION_KEY_USER,
    get_conn,
    get_effective_settings,
    limiter_key,
    mac_open_mode_untrusted,
    reject_mac_open_mode_remote,
    require_admin,
)
from app.config import Settings, get_settings
from app.services import auth, csrf, runtime_settings, setup, setup_token


def _client_id(request: Request) -> str:
    # Proxy-aware client identity, shared by the rate-limit bucket key and the
    # lockout identifier (see config.TRUST_PROXY_HEADERS), so the two can't drift.
    settings = getattr(request.state, "effective_settings", None)
    if settings is None:
        settings = runtime_settings.overlay(get_settings())
        request.state.effective_settings = settings
    return limiter_key(request, settings)


def _login_rate_limit() -> str:
    # Resolved per request (slowapi dynamic limit) so the LOGIN_RATE_LIMIT setting
    # (env / .env) actually drives the limiter instead of a hardcoded decorator value.
    return runtime_settings.overlay(get_settings()).LOGIN_RATE_LIMIT


# Per-IP rate limit fronting the bcrypt + lockout machinery.
_LOGIN_LIMITER = Limiter(key_func=_client_id)

router = APIRouter(prefix="/auth", tags=["auth"])


async def _verify_or_raise(conn, *, password, request, settings, invalid_detail) -> int:
    """Run the password + lockout check, mapping failures to HTTP responses
    (423 Locked / 401 with ``invalid_detail``). Shared by login and the
    change-password flow."""

    try:
        settings = getattr(request.state, "effective_settings", None) or runtime_settings.overlay(
            settings
        )
        request.state.effective_settings = settings
        return await auth.verify_login_async(
            conn, password=password, identifier=_client_id(request), settings=settings
        )
    except auth.LockedOutError as exc:
        raise HTTPException(
            status_code=423, detail=f"Account locked until {exc.locked_until.isoformat()}."
        ) from exc
    except auth.InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail=invalid_detail) from exc


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=200)


class PasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Required (verified) only when a password is already set. Empty new_password
    # removes the password (back to convenience mode).
    current_password: str | None = Field(default=None, max_length=200)
    new_password: str = Field(max_length=200)


class StatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password_set: bool
    authenticated: bool
    csrf_token: str | None = None
    is_mac_app: bool = False
    setup_complete: bool = False
    setup_needed: bool = False
    setup_token_required: bool = False


class AuthActionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authenticated: bool
    password_set: bool
    csrf_token: str | None = None


def setup_token_required(request: Request, conn: sqlite3.Connection, password_set: bool) -> bool:
    if password_set:
        return False
    decision = setup_token.decision_for(
        conn,
        get_settings(),
        peer=request.client.host if request.client else None,
        host=request.headers.get("host", ""),
        headers=dict(request.headers),
    )
    return decision.access != setup_token.SETUP_NONE


def _enforce_setup_token(request: Request, conn: sqlite3.Connection) -> None:
    """Gate setting the first password: 403 without the setup token, 423 while locked out."""

    # Env settings, not the overlay: a caller in open mode must not loosen the lockout
    # or turn on proxy trust to rotate its lockout key.
    settings = get_settings()

    # The decision reads the socket peer, never the proxy-resolved client address, so
    # forwarded headers can only tighten the rule.
    try:
        setup_token.enforce_first_password(
            conn,
            settings,
            peer=request.client.host if request.client else None,
            host=request.headers.get("host", ""),
            headers=dict(request.headers),
            identifier=limiter_key(request, settings),
        )
    except setup_token.SetupTokenRefused as exc:
        raise HTTPException(status_code=403, detail="Setup token is missing or incorrect.") from exc
    except auth.LockedOutError as exc:
        raise HTTPException(
            status_code=423, detail=f"Account locked until {exc.locked_until.isoformat()}."
        ) from exc


@router.get("/status", response_model=StatusResponse)
async def get_status(
    request: Request,
    effective: Annotated[Settings, Depends(get_effective_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> StatusResponse:
    password_set = auth.is_password_set(conn)
    # Convenience mode (no password) reports authenticated=true, except to an untrusted Mac caller.
    authenticated = (
        not password_set and not mac_open_mode_untrusted(request, get_settings(), password_set)
    ) or auth.session_is_current(conn, request.session.get(SESSION_KEY_USER))
    csrf_token = request.cookies.get(csrf.CSRF_COOKIE_NAME) if authenticated else None
    complete = setup.is_complete(conn, password_set)
    return StatusResponse(
        password_set=password_set,
        authenticated=authenticated,
        csrf_token=csrf_token,
        is_mac_app=effective.AUDICLE_MAC_APP,
        setup_complete=complete,
        setup_needed=setup.needs_setup(conn, effective, password_set, complete),
        setup_token_required=setup_token_required(request, conn, password_set),
    )


@router.post("/login", response_model=AuthActionResponse)
@_LOGIN_LIMITER.limit(_login_rate_limit)
async def post_login(
    request: Request,
    response: Response,
    payload: LoginRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> AuthActionResponse:
    settings = getattr(request.state, "effective_settings", None) or runtime_settings.overlay(
        settings
    )
    request.state.effective_settings = settings
    if not auth.is_password_set(conn):
        raise HTTPException(status_code=400, detail="no password is set; auth is open")
    if not auth.password_fits_bcrypt(payload.password):
        raise HTTPException(status_code=400, detail="password must be at most 72 UTF-8 bytes")
    generation = await _verify_or_raise(
        conn,
        password=payload.password,
        request=request,
        settings=settings,
        invalid_detail="invalid password",
    )

    request.session[SESSION_KEY_USER] = {"user": "admin", "generation": generation}
    token = _set_csrf_cookie(response, getattr(request.state, "effective_settings", settings))
    return AuthActionResponse(authenticated=True, password_set=True, csrf_token=token)


@router.post("/logout")
async def post_logout(request: Request, response: Response) -> dict[str, bool]:
    request.session.clear()
    response.delete_cookie(csrf.CSRF_COOKIE_NAME)
    return {"authenticated": False}


@router.put("/password", response_model=AuthActionResponse)
async def put_password(
    request: Request,
    response: Response,
    payload: PasswordRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> AuthActionResponse:
    settings = getattr(request.state, "effective_settings", None) or runtime_settings.overlay(
        settings
    )
    request.state.effective_settings = settings
    already_set = auth.is_password_set(conn)
    verified_generation: int | None = None
    if not already_set:
        # On the Mac the owner sets the first password in the app window; no token opens it remotely.
        if mac_open_mode_untrusted(request, settings, already_set):
            raise reject_mac_open_mode_remote()
        _enforce_setup_token(request, conn)
    # Changing an existing password requires the current one; first-time set
    # in convenience mode does not.
    if already_set:
        if not payload.current_password:
            raise HTTPException(status_code=400, detail="current_password is required")
        if not auth.password_fits_bcrypt(payload.current_password):
            raise HTTPException(status_code=400, detail="password must be at most 72 UTF-8 bytes")
        verified_generation = await _verify_or_raise(
            conn,
            password=payload.current_password,
            request=request,
            settings=settings,
            invalid_detail="current password is incorrect",
        )

    new_password = payload.new_password
    if new_password == "":
        try:
            auth.clear_password(conn, verified_generation, require_unset=not already_set)
        except auth.CredentialsChangedError as exc:
            raise HTTPException(status_code=409, detail="credentials changed; try again") from exc
        request.session.clear()
        response.delete_cookie(csrf.CSRF_COOKIE_NAME)
        if already_set:
            # Back to open mode: a new one-time token guards the next first password.
            setup_token.announce_generated_token(conn, settings)
        return AuthActionResponse(authenticated=True, password_set=False)

    if len(new_password) < auth.MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"password must be at least {auth.MIN_PASSWORD_LENGTH} characters",
        )
    if not auth.password_fits_bcrypt(new_password):
        raise HTTPException(status_code=400, detail="password must be at most 72 UTF-8 bytes")
    try:
        generation = await auth.set_password_async(
            conn,
            new_password,
            verified_generation,
            require_unset=not already_set,
        )
    except auth.CredentialsChangedError as exc:
        raise HTTPException(status_code=409, detail="credentials changed; try again") from exc

    # Setting a password logs this session in.
    request.session[SESSION_KEY_USER] = {"user": "admin", "generation": generation}
    token = _set_csrf_cookie(response, getattr(request.state, "effective_settings", settings))
    return AuthActionResponse(authenticated=True, password_set=True, csrf_token=token)


@router.post("/revoke-sessions", dependencies=[Depends(require_admin)])
async def revoke_sessions(
    request: Request,
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> dict[str, bool]:
    auth.revoke_all_sessions(conn)
    request.session.clear()
    response.delete_cookie(csrf.CSRF_COOKIE_NAME)
    return {"revoked": True}


def _set_csrf_cookie(response: Response, settings: Settings) -> str:
    token = csrf.issue_token()
    response.set_cookie(
        key=csrf.CSRF_COOKIE_NAME,
        value=token,
        max_age=settings.SESSION_COOKIE_MAX_AGE_SECONDS,
        secure=settings.SESSION_COOKIE_SECURE,
        # Deliberately readable by JS: the double-submit CSRF pattern requires the
        # SPA to read this token and echo it into the X-CSRF-Token header. Not a leak.
        httponly=False,
        samesite="lax",
    )
    return token
