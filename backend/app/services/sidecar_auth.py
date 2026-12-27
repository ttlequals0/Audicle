"""Shared-secret header for calls to the TTS wrapper and the render sidecar.

Both sidecars check ``X-Audicle-Service-Secret`` when a secret is configured on
their side. The secrets are env-only and never leave the process.
"""

from __future__ import annotations

from typing import Literal

from app.config import Settings

SECRET_HEADER = "X-Audicle-Service-Secret"

Sidecar = Literal["tts_wrapper", "render"]


def headers(sidecar: Sidecar, settings: Settings) -> dict[str, str]:
    """The auth header for ``sidecar``, or an empty dict when no secret is set."""

    secret = (
        settings.TTS_SERVICE_SECRET if sidecar == "tts_wrapper" else settings.RENDER_SERVICE_SECRET
    ).get_secret_value()
    return {SECRET_HEADER: secret} if secret else {}
