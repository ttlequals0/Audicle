"""``GET/PUT /api/v1/settings`` -- operator-tunable runtime overrides.

Only the allowlisted subset (``runtime_settings.ALLOWED_KEYS``) is exposed.
Unknown keys on PUT return 400 with a list of accepted keys. Values are
type-coerced against the ``Settings`` field annotations so a stored string
``"450"`` for ``RETENTION_DAYS`` round-trips as an int.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import operator
import re
import sqlite3
import types
from typing import Annotated, Any, Literal, Union, get_args, get_origin
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException
from limits.util import parse as parse_rate_limit
from pydantic import BaseModel, ConfigDict, ValidationError

from app.api.deps import get_conn
from app.config import RUNTIME_SETTING_BOUNDS, Settings, get_settings, parse_extra_body
from app.services import (
    chapters,
    feed,
    feed_revision,
    feeds,
    runtime_settings,
    secrets_crypto,
    sidecar_settings,
    slug,
)
from app.services.ocr import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES
from app.utils.logging import apply_format, apply_level

router = APIRouter(tags=["settings"])

# In ALLOWED_KEYS (so the overlay reads them) but write-only through their own
# endpoint; the generic form must not set them. See put_settings_overrides.
_ENDPOINT_MANAGED_KEYS = frozenset({"FEED_AUTH_ENABLED", "FEED_AUTH_KEY"})

# Read through the overlay, written only by /api/v1/culvert so enabling always
# runs the auth rule and creates the identity.
_CULVERT_KEYS = frozenset({"CULVERT_ENABLED", "CULVERT_SERVER_URL"})


class EncryptionStatus(BaseModel):
    crypto_ready: bool
    key_source: Literal["env", "generated", "none"]
    plaintext_secrets: int  # stored secrets not yet encrypted
    unreadable_secrets: int  # encrypted secrets the current key cannot open


class SettingsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowlist: list[str]
    # Stored operator overrides only (empty until something is saved).
    values: dict[str, Any]
    # Effective env/code default for each allowlisted key, so the UI can show
    # editable defaults instead of blank fields. Secret keys are masked.
    defaults: dict[str, Any]
    # The public feed URL, slug-derived from the effective FEED_TITLE, so the UI
    # shows the real subscribe URL without reimplementing slugify client-side.
    feed_url: str
    encryption: EncryptionStatus


@router.get(
    "/settings",
    response_model=SettingsResponse,
)
async def get_settings_overrides(
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> SettingsResponse:
    stored = runtime_settings.get_all(conn)
    effective = runtime_settings.validated_overlay(settings, stored)
    return _masked_response(
        stored,
        effective,
        await _encryption_status(conn),
        _effective_feed_key(conn, effective),
        defaults_settings=settings,
    )


class OcrLanguagesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    languages: list[str]
    default: str


@router.get(
    "/settings/ocr/languages",
    response_model=OcrLanguagesResponse,
)
async def get_ocr_languages() -> OcrLanguagesResponse:
    """Languages the shipped OCR model packs cover; drives the Settings dropdown."""

    return OcrLanguagesResponse(languages=list(SUPPORTED_LANGUAGES), default=DEFAULT_LANGUAGE)


@router.get("/settings/sidecars")
async def get_sidecar_settings(
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> dict[str, Any]:
    effective = runtime_settings.validated_overlay(settings, runtime_settings.get_all(conn))
    render_values = sidecar_settings.get_saved(conn, "render")
    tts_values = sidecar_settings.get_saved(conn, "tts_wrapper")
    render_config = await sidecar_settings.fetch_config(effective.RENDER_URL, "render")
    tts_config = await sidecar_settings.fetch_config(effective.TTS_URL, "tts_wrapper")
    return {
        "render": _sidecar_response(render_config, render_values, "render"),
        "tts_wrapper": _sidecar_response(tts_config, tts_values, "tts_wrapper"),
    }


@router.put("/settings/sidecars")
async def put_sidecar_settings(
    payload: Annotated[dict[str, dict[str, Any | None]], Body()],
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> dict[str, Any]:
    unknown = set(payload) - {"render", "tts_wrapper"}
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown sidecars: {sorted(unknown)}")
    for sidecar, updates in payload.items():
        allowed = sidecar_settings.RENDER_KEYS if sidecar == "render" else sidecar_settings.TTS_KEYS
        keys = set(updates) - allowed
        if keys:
            raise HTTPException(
                status_code=400, detail=f"unknown {sidecar} settings: {sorted(keys)}"
            )
        for key, value in updates.items():
            if value is not None:
                sidecar_settings._validate(key, value)
    effective = runtime_settings.overlay(settings)
    tts_config = (
        await sidecar_settings.fetch_config(effective.TTS_URL, "tts_wrapper")
        if "tts_wrapper" in payload
        else None
    )
    if "tts_wrapper" in payload:
        candidate = sidecar_settings.get_saved(conn, "tts_wrapper")
        for key, value in payload["tts_wrapper"].items():
            if value is None:
                candidate.pop(key, None)
            else:
                candidate[key] = value
        defaults = tts_config.get("defaults") if tts_config else None
        sidecar_settings.validate_memory_limits(candidate, defaults)
    saved = sidecar_settings.save_many(conn, payload)
    if "render" in payload and set(payload["render"]) & {"LOG_LEVEL", "LOG_FORMAT"}:
        await sidecar_settings.apply_config(
            effective.RENDER_URL, "render", saved["render"]
        )
    if "tts_wrapper" in payload:
        await sidecar_settings.apply_config(
            effective.TTS_URL, "tts_wrapper", saved["tts_wrapper"]
        )
    render_config = await sidecar_settings.fetch_config(effective.RENDER_URL, "render")
    tts_config = await sidecar_settings.fetch_config(effective.TTS_URL, "tts_wrapper")
    render_values = sidecar_settings.get_saved(conn, "render")
    tts_values = sidecar_settings.get_saved(conn, "tts_wrapper")
    return {
        "render": _sidecar_response(render_config, render_values, "render"),
        "tts_wrapper": _sidecar_response(tts_config, tts_values, "tts_wrapper"),
    }


def _sidecar_response(
    config: dict[str, Any] | None, saved: dict[str, Any], sidecar: str
) -> dict[str, Any]:
    defaults = config.get("defaults", {}) if config else {}
    pending = not sidecar_settings.config_matches_desired(config, sidecar, saved)
    return {
        "available": config is not None,
        "values": saved,
        "defaults": defaults,
        "pending": pending,
    }


@router.put(
    "/settings",
    response_model=SettingsResponse,
)
async def put_settings_overrides(
    payload: Annotated[dict[str, Any], Body()],
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> SettingsResponse:
    unknown = [k for k in payload if k not in runtime_settings.ALLOWED_KEYS]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown setting keys: {unknown}; allowed: {sorted(runtime_settings.ALLOWED_KEYS)}"
            ),
        )
    # FEED_AUTH_ENABLED/FEED_AUTH_KEY are in ALLOWED_KEYS so the overlay reads
    # them, but they must only be written through /api/v1/feed-auth: that path
    # lazily mints a valid 64-hex key on enable. Writing them here would let a
    # caller enable auth with no/invalid key and fail-closed 401 the whole feed.
    culvert_keys = sorted(_CULVERT_KEYS.intersection(payload))
    if culvert_keys:
        raise HTTPException(
            status_code=400,
            detail=f"{culvert_keys} are managed via /api/v1/culvert, not the settings form",
        )
    managed = sorted(_ENDPOINT_MANAGED_KEYS.intersection(payload))
    if managed:
        raise HTTPException(
            status_code=400,
            detail=f"{managed} are managed via /api/v1/feed-auth, not the settings form",
        )
    # The current feed slug, before applying, so a FEED_TITLE rename can be
    # detected below. Derived live from the effective title (no stored copy
    # to drift from the live FEED_TITLE the feed is actually served at).
    if runtime_settings.MASKED_KEYS & payload.keys() and not secrets_crypto.is_warm():
        # The key first appears after startup only when it was added later; derive it off the event loop.
        # get_conn opens with check_same_thread=False and the handler awaits, so the thread has the connection alone.
        with contextlib.suppress(secrets_crypto.CryptoUnavailableError):
            await asyncio.to_thread(secrets_crypto.warm, conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        stored_before = runtime_settings.get_all(conn)
        old_slug = slug.feed_slug(_effective_title(stored_before, settings))
        updates: dict[str, Any | None] = {}
        proposed = dict(stored_before)
        for key, value in payload.items():
            if key in runtime_settings.MASKED_KEYS and value == runtime_settings.MASK_SENTINEL:
                continue
            if value is None:
                updates[key] = None
                proposed.pop(key, None)
                continue
            _validate_value(key, value, settings)
            updates[key] = value
            proposed[key] = runtime_settings.serialize(value)

        try:
            effective = runtime_settings.validated_overlay(settings, proposed)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=_validation_errors(exc)) from exc
        if any(key.startswith("CHAPTERS_") for key in updates):
            try:
                chapters.validate_geometry(effective)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            runtime_settings.apply(conn, updates, manage_transaction=False)
        except feeds.InvalidFeedValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        stored = runtime_settings.get_all(conn)
        if (
            "FEED_TITLE" in payload
            and slug.feed_slug(_effective_title(stored, effective)) != old_slug
        ):
            feeds.rotate_guids(conn, feeds.get_default(conn), effective.BASE_URL)
        if any(
            key.startswith("FEED_") or key in {"BASE_URL", "DEFAULT_ARTWORK_URL"}
            for key in updates
        ):
            default_id = feeds.get_default(conn).id
            feed_revision.bump_with_inheritors(conn, default_id, effective)
        conn.commit()
    except feeds.SlugConflictError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        conn.rollback()
        raise
    if "LOG_LEVEL" in updates:
        apply_level(effective.LOG_LEVEL)
    if "LOG_FORMAT" in updates:
        apply_format(effective.LOG_FORMAT)

    effective = runtime_settings.validated_overlay(settings, stored)
    return _masked_response(
        stored,
        effective,
        await _encryption_status(conn),
        _effective_feed_key(conn, effective),
        defaults_settings=settings,
    )


def _validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {"type": error["type"], "loc": error["loc"], "msg": error["msg"]} for error in exc.errors()
    ]


def _effective_feed_key(conn: sqlite3.Connection, settings: Settings) -> str | None:
    """The feed key to advertise in ``feed_url``: the active key when auth is on,
    else None so the URL stays keyless."""

    default = feeds.get_default(conn)
    enabled, key = feeds.effective_auth(default, default)
    return key if enabled else None


async def _encryption_status(conn: sqlite3.Connection) -> dict:
    """The status, derived in a thread when the key is cold so the 600000-round PBKDF2 never blocks the loop."""
    if secrets_crypto.is_warm():
        return secrets_crypto.encryption_status(conn)
    # get_conn opens with check_same_thread=False and the handler awaits, so the thread has the connection alone.
    return await asyncio.to_thread(secrets_crypto.encryption_status, conn)


def _masked_response(
    stored: dict[str, str],
    settings: Settings,
    encryption: dict,
    feed_key: str | None = None,
    *,
    defaults_settings: Settings | None = None,
) -> SettingsResponse:
    """Build the GET/PUT response, masking secret-bearing keys so their stored
    value is never echoed to the client. ``feed_url`` carries the auth key when
    authenticated feeds are on, so the Feed page's copy button matches."""

    values = {}
    env_defaults = defaults_settings or settings
    for key, value in stored.items():
        # Feed-backed keys always have a value (the default feed's); only a value
        # that differs from the environment default counts as an override.
        if runtime_settings.is_env_default(key, value, env_defaults):
            continue
        if key in runtime_settings.MASKED_KEYS:
            values[key] = runtime_settings.MASK_SENTINEL if value else ""
        else:
            values[key] = _coerce(key, value, settings)
    return SettingsResponse(
        allowlist=sorted(runtime_settings.ALLOWED_KEYS),
        values=values,
        defaults=_defaults_map(defaults_settings or settings),
        feed_url=feed.feed_url_with_key(settings.BASE_URL, _effective_title(stored, settings), feed_key),
        encryption=EncryptionStatus(**encryption),
    )


def _effective_title(stored: dict[str, str], settings: Settings) -> str | None:
    """The FEED_TITLE in effect: the stored override, else the env/code value.
    ``slug.feed_slug``/``feed_url`` apply the default when this is empty."""

    return stored.get("FEED_TITLE") or settings.FEED_TITLE


def _defaults_map(settings: Settings) -> dict[str, Any]:
    """The effective env/code value for each allowlisted key (what the app uses
    when there is no override). Secret keys are masked so an env-set credential
    is never echoed -- the sentinel just signals 'a key is configured'."""

    defaults: dict[str, Any] = {}
    for key in runtime_settings.ALLOWED_KEYS:
        value = getattr(settings, key, None)
        if key in runtime_settings.MASKED_KEYS:
            defaults[key] = runtime_settings.MASK_SENTINEL if value else ""
        else:
            defaults[key] = value
    return defaults


# Shape checks for free-text keys whose value is handed to something else later
# (the TTS wrapper, a publisher's signup form), so a hand-crafted PUT cannot store
# one that only fails far from here. The wrapper stays the authority on model names.
_STRING_SHAPES: dict[str, re.Pattern[str]] = {
    "TTS_MODEL": re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$"),
    "TTS_LANGUAGE": re.compile(r"^[a-z]{2,3}$"),
    # A typo here would be typed into publishers' signup forms, so check the shape.
    "REGISTRATION_EMAIL": re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    "LOGIN_RATE_LIMIT": re.compile(r"^\s*[1-9][0-9]*\s*/\s*(second|minute|hour|day)s?\s*$"),
}

_HTTP_URL_KEYS = frozenset(
    {
        "BASE_URL",
        "UI_BASE_URL",
        "DEFAULT_ARTWORK_URL",
        "FEED_ARTWORK_URL",
        "FIRECRAWL_URL",
        "TTS_URL",
        "RENDER_URL",
        "FLARESOLVERR_URL",
        "OPENAI_BASE_URL",
        "OLLAMA_BASE_URL",
        "TTS_API_BASE_URL",
        "WHISPER_API_BASE_URL",
    }
)


def _validate_value(key: str, value: Any, settings: Settings) -> None:
    """Reject a value that doesn't fit its ``Settings`` field, with a 400.

    Enum (``Literal``) fields must be one of their allowed members; int/float fields
    must be coercible and inside any ``RUNTIME_SETTING_BOUNDS`` range. Unknown
    fields and string/bool fields pass through (bool coercion is intentionally
    lenient). Runs before anything is stored, so a bad value never reaches the DB
    to crash or mis-route at overlay time -- or, for a bounded knob like
    CHATTERBOX_TEMPERATURE, to fail far away on every TTS call.
    """

    shape = _STRING_SHAPES.get(key)
    if shape is not None:
        if value == "" and key != "LOGIN_RATE_LIMIT":
            return
        if key == "LOGIN_RATE_LIMIT":
            if not shape.fullmatch(str(value)):
                raise HTTPException(status_code=400, detail="LOGIN_RATE_LIMIT is invalid")
            try:
                parse_rate_limit(str(value))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="LOGIN_RATE_LIMIT is invalid") from exc
            return
        if not shape.fullmatch(str(value)):
            raise HTTPException(
                status_code=400,
                detail=f"{key} must match {shape.pattern} (or be empty), got {value!r}",
            )
        return
    if key in _HTTP_URL_KEYS:
        if value == "" and key != "BASE_URL":
            return
        try:
            parsed = urlsplit(str(value))
            valid = (
                parsed.scheme in {"http", "https"}
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and (parsed.port is None or 1 <= parsed.port <= 65535)
            )
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(status_code=400, detail=f"{key} must be an absolute HTTP(S) URL")
        return
    if key == "TTS_API_EXTRA_BODY":
        if not isinstance(value, str):
            raise HTTPException(
                status_code=400,
                detail="TTS_API_EXTRA_BODY must be a JSON object encoded as a string",
            )
        try:
            parse_extra_body(value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return
    if key in ("READER_PROXY_TEMPLATE", "WALLHOP_PROXY_TEMPLATE"):
        if value == "":
            return
        if "{url}" not in str(value):
            raise HTTPException(status_code=400, detail=f"{key} must contain {{url}}")
        try:
            parsed = urlsplit(str(value).replace("{url}", "article"))
            valid = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and parsed.port != 0
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(status_code=400, detail=f"{key} must use an HTTP(S) URL")
        return
    field = settings.__class__.model_fields.get(key)
    if field is None:
        return
    annotation = field.annotation
    if get_origin(annotation) is Literal:
        allowed = [str(arg) for arg in get_args(annotation)]
        if str(value) not in allowed:
            raise HTTPException(
                status_code=400, detail=f"{key} must be one of {allowed}, got {value!r}"
            )
        return
    if get_origin(annotation) in (types.UnionType, Union):
        annotation = next((arg for arg in get_args(annotation) if arg is not type(None)), annotation)
    if annotation in (int, float):
        coerced = _coerce(key, value if isinstance(value, str) else json.dumps(value), settings)
        if not isinstance(coerced, annotation):
            raise HTTPException(status_code=400, detail=f"{key} must be a {annotation.__name__}")
        _enforce_bounds(key, coerced)


# Bound name -> (comparison, symbol for the error message).
_BOUND_OPS: dict[str, tuple[Any, str]] = {
    "gt": (operator.gt, ">"),
    "ge": (operator.ge, ">="),
    "lt": (operator.lt, "<"),
    "le": (operator.le, "<="),
}


def _enforce_bounds(key: str, value: float) -> None:
    """Enforce the ``RUNTIME_SETTING_BOUNDS`` range declared for ``key``, if any."""

    for name, bound in RUNTIME_SETTING_BOUNDS.get(key, {}).items():
        compare, symbol = _BOUND_OPS[name]
        if not compare(value, bound):
            raise HTTPException(
                status_code=400,
                detail=f"{key} must be {symbol} {bound}, got {value}",
            )


def _coerce(key: str, value: str, settings: Settings) -> Any:
    """Coerce the stored string back to the declared field type.

    Falls back to the raw string if the field isn't found (forward-compat
    so a future config rename doesn't 500 an existing GET).
    """

    field = settings.__class__.model_fields.get(key)
    if field is None:
        return value
    return runtime_settings._coerce_for_field(value, field.annotation)
