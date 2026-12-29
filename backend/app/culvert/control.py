"""Change the Culvert switch and relay server URL; shared by the API routes."""

from __future__ import annotations

import contextlib
import logging
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import ValidationError

from app.config import Settings
from app.culvert import identity, status
from app.culvert.state import settings_db
from app.culvert.urls import valid_setting_url
from app.services import feeds, runtime_settings, secrets_crypto, setup

logger = logging.getLogger("app.culvert.control")

RELAY_ADDRESS_EXISTS = "relay_address_exists"
_DEFAULT_PORTS = {"https": 443, "http": 80}
_BAD_SERVER_URL = "server_url must be an https URL with a host and no path"

_IDENTITY_MESSAGES = {
    identity.IdentityState.PARTIAL: (
        "the stored Culvert address is incomplete; reset the address to create a new one"
    ),
    identity.IdentityState.UNREADABLE: (
        "the stored Culvert address cannot be read; reset the address to create a new one"
    ),
}


class CulvertUpdateError(Exception):
    def __init__(self, status_code: int, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code

    def to_http(self) -> HTTPException:
        if self.code is None:
            return HTTPException(status_code=self.status_code, detail=self.message)
        return HTTPException(
            status_code=self.status_code,
            detail={"error": self.message, "details": {"code": self.code}},
        )


async def warm_crypto(db: identity.SettingsDb) -> None:
    """Derive the key off the event loop when cold; a missing key surfaces later as a 409."""
    with contextlib.suppress(secrets_crypto.CryptoUnavailableError):
        await secrets_crypto.run_when_cold(db.warm_crypto)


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


async def update(
    settings: Settings,
    *,
    enabled: bool | None = None,
    server_url: str | None = None,
    confirm: bool | None = None,
    feed_access: str | None = None,
) -> bool:
    """Apply the change in one settings transaction.

    Returns whether feed keys were required before the change, read in that transaction."""
    db = settings_db(settings)
    if feed_access is not None:
        enabled = feed_access == "culvert"
    if enabled is not False or server_url is not None:
        await warm_crypto(db)
    with db.settings_transaction() as txn:
        keys_before = feeds.default_auth_enabled(txn)
        current = runtime_settings.overlay_from_conn(settings, txn)
        if feed_access is not None:
            setup.set_feed_access(txn, feed_access)
        was_enabled = current.CULVERT_ENABLED
        want_enabled = was_enabled if enabled is None else enabled
        supplied = server_url is not None
        if not want_enabled and not was_enabled and not supplied:
            return keys_before

        old_url = current.CULVERT_SERVER_URL
        new_url = old_url if server_url is None else server_url
        if (supplied or want_enabled) and not valid_setting_url(new_url):
            raise CulvertUpdateError(400, _BAD_SERVER_URL)
        current_valid = valid_setting_url(old_url)
        # An unreadable current URL cannot be compared, so a replacement counts as a move.
        moved = supplied and (not current_valid or not _same_server(new_url, old_url))
        store_url = supplied and (server_url != old_url or not current_valid)
        if moved and identity.identity_exists(db):
            if confirm is not True:
                raise CulvertUpdateError(
                    409,
                    "A different relay server needs a new address, so every remote URL "
                    "changes and listeners must re-subscribe. Send confirm: true to continue.",
                    RELAY_ADDRESS_EXISTS,
                )
            identity.reset_identity(db)
        if want_enabled:
            result = identity.ensure_identity(db)
            if result.state is not identity.IdentityState.OK:
                raise CulvertUpdateError(409, _IDENTITY_MESSAGES[result.state])
        runtime_settings.apply(
            txn,
            {"CULVERT_ENABLED": want_enabled, **({"CULVERT_SERVER_URL": new_url} if store_url else {})},
            manage_transaction=False,
        )
        if want_enabled:
            feeds.apply_culvert_auth_rule(txn)
        # Never commit a state the app cannot load.
        try:
            runtime_settings.validated_overlay(settings, runtime_settings.get_all(txn))
        except ValidationError as exc:
            raise CulvertUpdateError(400, _backstop_message(exc)) from exc
    if want_enabled or moved or was_enabled:
        status.request_reconnect(db)
    logger.info("culvert updated", extra={"enabled": want_enabled, "relay_moved": moved})
    return keys_before
