"""Whether Culvert is on and usable, and the address it serves; shared by the worker service and the API."""

from __future__ import annotations

from typing import NamedTuple

from app.config import Settings
from app.core import database
from app.culvert.identity import IdentityResult, IdentityState, SettingsDb, load_identity
from app.culvert.urls import RemoteAddress, valid_server_url
from app.services import runtime_settings


class CulvertState(NamedTuple):
    """The switch, server URL and identity, read once; every consumer derives its answer from this."""

    enabled: bool
    identity: IdentityResult | None  # None while off, unless the caller asked for it
    server_url: str
    url_valid: bool

    @property
    def address(self) -> RemoteAddress | None:
        """The address when Culvert is on with a readable identity and a valid server URL."""
        if not (
            self.enabled
            and self.url_valid
            and self.identity is not None
            and self.identity.state is IdentityState.OK
        ):
            return None
        ident = self.identity.identity
        return RemoteAddress(self.server_url, ident.route_token, ident.slug_key)


def settings_db(settings: Settings) -> SettingsDb:
    """A SettingsDb on the data directory; each call opens its own connection."""
    return SettingsDb(lambda: database.connect(database.db_path(settings.DATA_DIR)))


def culvert_state(settings: Settings, db: SettingsDb, *, identity_when_off: bool = False) -> CulvertState:
    """Read CULVERT_ENABLED and CULVERT_SERVER_URL from the runtime-settings overlay, plus the identity."""
    return culvert_state_from(runtime_settings.overlay(settings), db, identity_when_off=identity_when_off)


def culvert_state_from(effective: Settings, db: SettingsDb, *, identity_when_off: bool = False) -> CulvertState:
    """The same state from an overlay the caller already holds."""
    enabled = bool(effective.CULVERT_ENABLED)
    url = effective.CULVERT_SERVER_URL
    identity = load_identity(db) if (enabled or identity_when_off) else None
    return CulvertState(enabled, identity, url, valid_server_url(url))


def build_remote_address(settings: Settings, db: SettingsDb) -> RemoteAddress | None:
    """The address when Culvert is on and its identity is complete; None otherwise."""
    return culvert_state(settings, db).address


def culvert_active(settings: Settings, db: SettingsDb) -> bool:
    """True only when Culvert is enabled and its identity is usable."""
    return build_remote_address(settings, db) is not None
