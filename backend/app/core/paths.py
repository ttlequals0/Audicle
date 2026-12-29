"""Shared filesystem path helpers.

Single source of truth for the on-disk layout under ``DATA_DIR``. Stages and
The finalize stage uses these to avoid hard-coding ``settings.DATA_DIR /
"media"`` in multiple places and drifting when the layout changes.
"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings, get_settings

APP_DIR = Path(__file__).resolve().parent.parent


def reference_dir() -> Path:
    """Voice clips live under ``<reference>/voices``; legacy ``voice.wav`` sits beside them."""

    return get_settings().REFERENCE_DIR or APP_DIR / "reference"


def prompts_dir() -> Path:
    return get_settings().PROMPTS_DIR or APP_DIR / "prompts"


def corrections_dir() -> Path:
    return get_settings().CORRECTIONS_DIR or APP_DIR / "corrections"


def media_dir(settings: Settings) -> Path:
    return settings.DATA_DIR / "media"


def feed_artwork_path(settings: Settings, feed_id: str, version: str) -> Path:
    """Uploaded feed images are named by version, so a new upload never overwrites the live file."""

    return media_dir(settings) / "feed-art" / f"{feed_id}-{version}.jpg"


def books_dir(settings: Settings) -> Path:
    return settings.DATA_DIR / "books"


def book_dir(settings: Settings, book_id: str) -> Path:
    return books_dir(settings) / book_id


def default_artwork_path(settings: Settings) -> Path:
    return media_dir(settings) / "default.jpg"


def file_size_or_zero(path_str: str | None) -> int:
    """Best-effort byte size of ``path_str``; 0 when missing/unreadable.

    Used for the RSS enclosure ``length`` and the episodes API
    ``audio_size_bytes`` so both agree and neither 500s on a stale row.
    """

    if not path_str:
        return 0
    try:
        return Path(path_str).stat().st_size
    except OSError:
        return 0
