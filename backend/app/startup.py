"""Shared startup helpers used by both the FastAPI lifespan and the worker.

Keeping these in one place means future startup additions (metrics init, schema
version logging, sentry, ...) only have to be wired up once.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
from pathlib import Path
from urllib.parse import urlsplit

from app.config import Settings
from app.core import database, paths, runtime_lock
from app.core.paths import default_artwork_path
from app.services import runtime_settings, secrets_crypto, setup_token
from app.utils.logging import apply_format, apply_level, setup_logging
from app.version import __version__

_APP_DIR = Path(__file__).resolve().parent


def bootstrap(settings: Settings, *, process_label: str) -> None:
    """Configure logging, log the banner, and apply pending migrations.

    Safe to call from every process in the supervised pair: ``run_migrations``
    serializes itself via the .migration.lock file.
    """

    setup_logging(level=settings.LOG_LEVEL, fmt=settings.LOG_FORMAT)
    logger = logging.getLogger("app.startup")
    logger.info(
        "Audicle starting",
        extra={
            "event": "app_starting",
            "version": __version__,
            "python": platform.python_version(),
            "hostname": socket.gethostname(),
            "pid": os.getpid(),
            "process_label": process_label,
        },
    )
    try:
        # First, so offline rotation is refused for the whole life of the process, migrations included.
        runtime_lock.hold_runtime_lock(settings.DATA_DIR)
    except OSError:
        logger.warning("Could not take the runtime lock; offline maintenance will not be refused", exc_info=True)
    applied = database.run_migrations(settings.DATA_DIR)
    _prepare_secrets(settings, logger)
    try:
        effective = runtime_settings.overlay(settings)
        apply_level(effective.LOG_LEVEL)
        apply_format(effective.LOG_FORMAT)
    except Exception:
        logger.warning("Stored log level could not be applied", exc_info=True)
    logger.info(
        "Migrations complete",
        extra={"event": "migrations_complete", "count": len(applied)},
    )
    _warn_if_open_mode(settings, logger)
    if process_label == "web":
        _announce_setup_token(settings)
    _sync_base_lexicon(settings, logger)
    _seed_defaults(settings, logger)


def _prepare_secrets(settings: Settings, logger: logging.Logger) -> None:
    """Create the key on a fresh install, derive it, encrypt plain-text secrets and warn about unreadable ones; never stops startup."""

    try:
        with database.connection(settings.DATA_DIR) as conn:
            secrets_crypto.ensure_generated_key(conn)
            secrets_crypto.warm(conn)
            secrets_crypto.migrate_plaintext_secrets(conn)
            unreadable = secrets_crypto.encryption_status(conn)["unreadable_secrets"]
        if unreadable:
            # No count in the message: the scanner treats a value read from the secrets status as sensitive.
            logger.warning(
                "stored secrets cannot be decrypted with the current key and read as not set (Settings shows "
                "how many); restore the previous AUDICLE_MASTER_PASSPHRASE or key file, or rotate from it"
            )
    except Exception:
        logger.warning("Secret encryption setup failed; stored secrets are unchanged", exc_info=True)


def _is_local_base_url(base_url: str) -> bool:
    host = (urlsplit(base_url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1", ""} or host.endswith(".localhost")


def _warn_if_open_mode(settings: Settings, logger: logging.Logger) -> None:
    """Convenience mode (no admin password) leaves every admin endpoint open.

    Warn loudly so an operator who exposes the app notices, and escalate when the
    deployment looks non-local (secure cookies or a non-localhost BASE_URL), where
    open mode is far more likely to be a mistake than a localhost convenience.
    """

    from app.services import auth

    with database.connection(settings.DATA_DIR) as conn:
        if auth.is_password_set(conn):
            return
    if settings.SESSION_COOKIE_SECURE or not _is_local_base_url(settings.BASE_URL):
        logger.warning(
            "Convenience mode is active on a non-local deployment: every admin "
            "endpoint is unauthenticated. Set an admin password in Settings now.",
            extra={"event": "convenience_mode_exposed", "base_url": settings.BASE_URL},
        )
    else:
        logger.warning(
            "Convenience mode is active: no admin password set, so admin endpoints "
            "are open. Fine for localhost; set a password before exposing the app.",
            extra={"event": "convenience_mode_active"},
        )


def _announce_setup_token(settings: Settings) -> None:
    """Create the one-time first-password token and log it once, while no password exists."""

    with database.connection(settings.DATA_DIR) as conn:
        setup_token.announce_generated_token(conn, settings)


def _sync_base_lexicon(settings: Settings, logger: logging.Logger) -> None:
    """Import the bundled base-lexicon artifact (read-only rows) if its version
    changed. No-op when the artifact is absent (normal checkout). Tied to the app
    version so a release refreshes the read-only layer without touching user rows."""

    # Tests set this so a fresh per-test DB doesn't import the full ~1.3M-row
    # bundled artifact on every app/worker startup (the migration's seed layer is
    # enough for tests; the base layer is exercised directly in test_lexicon).
    if os.environ.get("AUDICLE_SKIP_LEXICON_SYNC") == "1":
        return

    import threading

    from app.services import lexicon

    def _run() -> None:
        # The import can take minutes to tens of minutes on slow disks, so it
        # runs in a daemon thread rather than blocking app/worker startup (the
        # app serves with the seed layer immediately and the base layer lights
        # up when this finishes). It holds its OWN lock, never migration_lock:
        # holding that one for the whole import blocked the other process's
        # startup migration check, and the web process never bound :8000
        # (#126). The version gate inside sync makes the later acquirer no-op.
        try:
            with (
                database.lexicon_sync_lock(settings.DATA_DIR),
                database.connection(settings.DATA_DIR) as conn,
            ):
                lexicon.sync_base_artifact(conn, lexicon.default_artifact_path(), __version__)
        except Exception:
            logger.warning("Base lexicon sync failed; continuing", exc_info=True)

    threading.Thread(target=_run, name="lexicon-sync", daemon=True).start()


def _seed_defaults(settings: Settings, logger: logging.Logger) -> None:
    """Copy packaged defaults into their writable runtime locations when missing.

    A bind-mount over ``/app/app/prompts`` or ``/app/app/corrections`` shadows
    the shipped files, so an empty mount would otherwise hide the default prompt
    and pronunciation corrections; the default podcast artwork lands in
    ``DATA_DIR/media`` so the feed's channel image resolves until the operator
    sets ``FEED_ARTWORK_URL``. Idempotent: an existing target (even one the
    operator edited or emptied) is left alone.
    """

    defaults = _APP_DIR / "defaults"
    for src, dst in (
        (defaults / "script.txt", paths.prompts_dir() / "script.txt"),
        (defaults / "summary.txt", paths.prompts_dir() / "summary.txt"),
        (defaults / "pronunciation.json", paths.corrections_dir() / "pronunciation.json"),
        (_APP_DIR / "assets" / "default-artwork.jpg", default_artwork_path(settings)),
    ):
        _seed_if_missing(src, dst, logger)


def _seed_if_missing(src: Path, dst: Path, logger: logging.Logger) -> None:
    if dst.exists() or not src.exists():
        return
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        logger.info("Seeded default", extra={"event": "seed_default", "path": str(dst)})
    except OSError:
        logger.warning(
            "Could not seed default file",
            extra={"event": "seed_default_failed", "path": str(dst)},
            exc_info=True,
        )
