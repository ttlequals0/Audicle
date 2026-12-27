#!/usr/bin/env python3
"""Rotate the master passphrase with the Audicle app and worker stopped."""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

# The repository keeps the package under backend/; the image keeps it beside scripts/.
for candidate in (Path(__file__).resolve().parents[1] / "backend", Path(__file__).resolve().parents[1]):
    if (candidate / "app").is_dir():
        sys.path.insert(0, str(candidate))
        break

from app.config import get_settings  # noqa: E402
from app.core import database  # noqa: E402
from app.core.runtime_lock import ServiceRunningError, acquire_offline_lock, release_lock  # noqa: E402
from app.services import secrets_crypto  # noqa: E402


def main() -> int:
    old, source = secrets_crypto.master_passphrase()
    if source != secrets_crypto.SOURCE_GENERATED:
        old = getpass.getpass("Current master passphrase: ")
    new = getpass.getpass("New master passphrase: ")
    confirm = getpass.getpass("Confirm new master passphrase: ")
    if not old or not new or new != confirm:
        print("passphrases are empty or do not match", file=sys.stderr)
        return 2
    lock_fd = None
    try:
        data_dir = get_settings().DATA_DIR
        lock_fd = acquire_offline_lock(data_dir)
        os.environ[secrets_crypto.PASSPHRASE_ENV] = old
        get_settings.cache_clear()
        secrets_crypto.reset_cache()
        with database.connection(data_dir) as conn:
            count = secrets_crypto.rotate(conn, old, new)
            os.environ[secrets_crypto.PASSPHRASE_ENV] = new
            get_settings.cache_clear()
            secrets_crypto.reset_cache()
            for _table, _key, value in secrets_crypto.secret_rows(conn):
                if secrets_crypto.is_ciphertext(value):
                    secrets_crypto.decrypt(conn, value)
        # Only after every row decrypts under the new passphrase; renamed, never deleted.
        retired = secrets_crypto.retire_generated_key() if source == secrets_crypto.SOURCE_GENERATED else None
    except ServiceRunningError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print(
            "rotation failed; the database was left unchanged or must be restored from the pre-rotation backup",
            file=sys.stderr,
        )
        return 1
    finally:
        if lock_fd is not None:
            release_lock(lock_fd)
    print(f"rotated {count} encrypted secrets")
    print("Set AUDICLE_MASTER_PASSPHRASE to the new value before starting Audicle")
    if retired is not None:
        print(f"The generated key file was renamed to {retired.name}; keep it to read backups made before this rotation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
