"""Shared-secret header for calls to the TTS wrapper and the render sidecar.

Both sidecars check ``X-Audicle-Service-Secret`` when a secret is configured on
their side. The secrets are env-only and never leave the process, and they are
sent only to the origin the environment configures: ``TTS_URL`` and ``RENDER_URL``
can be changed at runtime, and a changed URL must not receive the secret.
"""

from __future__ import annotations

import logging
from typing import Literal
from urllib.parse import urlsplit

from app.config import Settings, get_settings

logger = logging.getLogger("app.services.sidecar_auth")

SECRET_HEADER = "X-Audicle-Service-Secret"

Sidecar = Literal["tts_wrapper", "render"]

_DEFAULT_PORTS = {"http": 80, "https": 443}
_warned: set[str] = set()


def _origin(url: str) -> tuple[str, str, int | None]:
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        return scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(scheme)
    except ValueError:
        return "", "", None


def _label(origin: tuple[str, str, int | None]) -> str:
    return f"{origin[1]}:{origin[2]}"


def _secret_and_env_url(sidecar: Sidecar, settings: Settings) -> tuple[str, str]:
    if sidecar == "tts_wrapper":
        return settings.TTS_SERVICE_SECRET.get_secret_value(), get_settings().TTS_URL
    return settings.RENDER_SERVICE_SECRET.get_secret_value(), get_settings().RENDER_URL


def withheld_note(sidecar: Sidecar, settings: Settings, url: str) -> str | None:
    """Plain-language reason the secret is not sent to ``url`` (hosts only), or None."""

    secret, env_url = _secret_and_env_url(sidecar, settings)
    if not secret:
        return None
    target, configured = _origin(url), _origin(env_url)
    if target == configured and target[1]:
        return None
    return (
        f"The service secret is not sent because the URL ({_label(target)}) differs "
        f"from the environment value ({_label(configured)}), so the service will refuse requests."
    )


def headers(sidecar: Sidecar, settings: Settings, url: str) -> dict[str, str]:
    """The auth header for a request to ``url``, or an empty dict when no secret is
    set or ``url`` is not the origin the environment configured for ``sidecar``."""

    secret, env_url = _secret_and_env_url(sidecar, settings)
    if not secret:
        return {}
    target, configured = _origin(url), _origin(env_url)
    if target != configured or not target[1]:
        if sidecar not in _warned:
            _warned.add(sidecar)
            logger.warning(
                "Service secret withheld: URL differs from the environment-configured one",
                extra={
                    "event": "sidecar_secret_withheld",
                    "sidecar": sidecar,
                    "target": _label(target),
                    "configured": _label(configured),
                },
            )
        return {}
    return {SECRET_HEADER: secret}
