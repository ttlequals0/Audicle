"""Authenticated encryption for the secrets Audicle stores in its database.

A stored secret is ``enc:v1:<b64 nonce>:<b64 ciphertext+tag>``. The key is derived once per
process (PBKDF2-HMAC-SHA256) from a passphrase and a random 16-byte salt kept in the settings
row ``provider_crypto_salt``. The passphrase is ``AUDICLE_MASTER_PASSPHRASE``, else a key file
generated once on a fresh install. Without either, encryption is unavailable: check
``is_available()`` or handle ``CryptoUnavailableError``. A value without the prefix is legacy
plain text and reads through unchanged until the startup migration encrypts it.
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.config import get_settings
from app.core import database
from app.services import settings_store

logger = logging.getLogger("app.secrets_crypto")

ENVELOPE_PREFIX = "enc:v1:"
SALT_KEY = "provider_crypto_salt"
PASSPHRASE_ENV = "AUDICLE_MASTER_PASSPHRASE"
KEY_FILE_NAME = ".encryption_key"
KEY_LOCK_NAME = ".encryption_key.lock"
SOURCE_ENV = "env"
SOURCE_GENERATED = "generated"
SOURCE_NONE = "none"

PBKDF2_ITERATIONS = 600_000
_PBKDF2_ITERATIONS = PBKDF2_ITERATIONS  # tests lower it to keep the KDF fast
_KEY_LEN = 32
_SALT_LEN = 16
_NONCE_LEN = 12
_MISS_TTL_SECONDS = 2.0

# Secrets kept in the ``settings`` table. The Culvert identity values and the pending rotation secret.
SETTINGS_SECRET_KEYS = frozenset(
    {"culvert_route_token", "culvert_instance_secret", "culvert_slug_key", "culvert_pending_secret"}
)
# Secrets kept in the ``runtime_settings`` table: every credential the Settings form accepts.
# Not covered, on purpose:
#   session_secret      read before the database and crypto are up, to sign the first session cookie
#   app_password        a bcrypt hash, not a recoverable secret
#   FEED_AUTH_KEY and feeds.auth_key   the operator must read them, and they travel in feed URLs
RUNTIME_SECRET_KEYS = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "FIRECRAWL_API_KEY",
        "READER_API_KEY",
        "TTS_API_KEY",
        "WHISPER_API_KEY",
    }
)
SECRET_SETTING_KEYS = SETTINGS_SECRET_KEYS | RUNTIME_SECRET_KEYS

_SECRET_TABLES = (("settings", SETTINGS_SECRET_KEYS), ("runtime_settings", RUNTIME_SECRET_KEYS))
_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"

_lock = threading.Lock()
_dek_cache: tuple[str, bytes] | None = None
# (path, key or None for a miss, monotonic expiry): a hit never expires; a miss does, so another process's key is seen.
_key_file_cache: tuple[Path, str | None, float] | None = None
_warned: set[str] = set()


class CryptoUnavailableError(RuntimeError):
    """Encryption is needed but not set up, or its stored state cannot be trusted."""


class SecretWriteRejected(Exception):
    """A secret write was refused because encryption is unavailable; callers answer 409."""


def key_file_path() -> Path:
    return get_settings().DATA_DIR / KEY_FILE_NAME


def _read_key_file() -> str | None:
    global _key_file_cache
    path = key_file_path()
    cached = _key_file_cache
    if cached is not None and cached[0] == path and (cached[1] is not None or time.monotonic() < cached[2]):
        return cached[1]
    try:
        value = path.read_text(encoding="utf-8").strip() or None
    except OSError:
        value = None
    _key_file_cache = (path, value, time.monotonic() + _MISS_TTL_SECONDS)
    return value


def master_passphrase() -> tuple[str | None, str]:
    """The passphrase and its source; the environment always wins over the generated key file."""
    env = get_settings().AUDICLE_MASTER_PASSPHRASE
    if env:
        return env, SOURCE_ENV
    generated = _read_key_file()
    if generated:
        return generated, SOURCE_GENERATED
    return None, SOURCE_NONE


def passphrase_source() -> str:
    return master_passphrase()[1]


def is_available() -> bool:
    return master_passphrase()[0] is not None


def is_ciphertext(value: str | None) -> bool:
    return bool(value) and value.startswith(ENVELOPE_PREFIX)


def reset_cache() -> None:
    """Test hook: forget the derived key, the key-file read and the warnings already logged."""
    global _dek_cache, _key_file_cache
    with _lock:
        _dek_cache = None
        _key_file_cache = None
        _warned.clear()


def retire_generated_key() -> Path | None:
    """Rename the key file aside, never deleting it; None when there is none."""
    global _key_file_cache
    path = key_file_path()
    if not path.exists():
        return None
    retired = path.with_name(f"{KEY_FILE_NAME}.retired-{datetime.now(UTC):%Y%m%dT%H%M%SZ}")
    os.replace(path, retired)
    _key_file_cache = None
    return retired


def secret_rows(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """(table, key, value) for every registered secret that holds a value."""
    rows = []
    for table, keys in _SECRET_TABLES:
        marks = ",".join("?" * len(keys))
        found = conn.execute(f"SELECT key, value FROM {table} WHERE key IN ({marks})", sorted(keys)).fetchall()
        rows.extend((table, row[0], row[1]) for row in found if row[1])
    return rows


def count_stored_secrets(conn: sqlite3.Connection) -> int:
    """Registered secrets with any stored value, plain or encrypted."""
    return len(secret_rows(conn))


def count_plaintext_secrets(conn: sqlite3.Connection) -> int:
    """Registered secrets still stored as plain text."""
    return sum(1 for _table, _key, value in secret_rows(conn) if not is_ciphertext(value))


def _has_ciphertext_secrets(conn: sqlite3.Connection) -> bool:
    return any(is_ciphertext(value) for _table, _key, value in secret_rows(conn))


def _blocks_generation(conn: sqlite3.Connection) -> bool:
    """An existing install (a password or a stored secret) never gets a key generated behind its back."""
    return bool(settings_store.get(conn, settings_store.APP_PASSWORD_KEY)) or count_stored_secrets(conn) > 0


def ensure_generated_key(conn: sqlite3.Connection) -> bool:
    """Create the key file on a fresh install; skipped with an env passphrase, a key file, a password or a stored secret."""
    global _key_file_cache
    if is_available():
        return True
    if _blocks_generation(conn):
        return False
    path = key_file_path()
    try:
        with database._flock_exclusive(path.parent, KEY_LOCK_NAME):
            # Re-check under the lock, past any cached miss: another process may have won, or a secret was saved.
            _key_file_cache = None
            if is_available():
                return True
            if _blocks_generation(conn):
                return False
            tmp = path.with_name(f".{KEY_FILE_NAME}.{uuid.uuid4().hex}.tmp")
            try:
                fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(secrets.token_urlsafe(32) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
                _key_file_cache = None
            finally:
                tmp.unlink(missing_ok=True)
    except OSError:
        logger.warning("could not create the encryption key file; secrets stay unencrypted", exc_info=True)
        return False
    logger.info("generated an encryption key in the data directory")
    return True


def _read_salt_row(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SALT_KEY,)).fetchone()
    return row[0] if row else None


def _decode_salt(value: str | None) -> bytes | None:
    try:
        salt = base64.b64decode(value or "", validate=True)
    except ValueError:
        return None
    return salt if len(salt) == _SALT_LEN else None


def _load_or_create_salt(conn: sqlite3.Connection) -> bytes:
    existing = _read_salt_row(conn)
    replace_corrupt = False
    if existing:
        salt = _decode_salt(existing)
        if salt is not None:
            return salt
        # A new salt would derive a different key and orphan existing ciphertext, so fail closed while any exists.
        if _has_ciphertext_secrets(conn):
            raise CryptoUnavailableError("the stored encryption salt is corrupt while encrypted secrets exist")
        logger.warning("the stored encryption salt is corrupt and no secret is encrypted; creating a new one")
        replace_corrupt = True
    elif _has_ciphertext_secrets(conn):
        raise CryptoUnavailableError("encrypted secrets exist but the encryption salt is missing")
    if conn.in_transaction:
        # A salt written inside a transaction that later rolls back would leave a cached key nothing can reproduce.
        raise CryptoUnavailableError("encryption is not initialised yet; restart so the salt is stored first")
    candidate = base64.b64encode(secrets.token_bytes(_SALT_LEN)).decode("ascii")
    if replace_corrupt:
        conn.execute(
            f"UPDATE settings SET value = ?, updated_at = {_NOW} WHERE key = ? AND value = ?",
            (candidate, SALT_KEY, existing),
        )
    else:
        conn.execute(
            f"INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, {_NOW})",
            (SALT_KEY, candidate),
        )
    salt = _decode_salt(_read_salt_row(conn))
    if salt is None:
        raise CryptoUnavailableError("the stored encryption salt is invalid")
    return salt


def _derive_dek(conn: sqlite3.Connection) -> bytes:
    global _dek_cache
    passphrase = master_passphrase()[0]
    if not passphrase:
        raise CryptoUnavailableError("no encryption passphrase: set AUDICLE_MASTER_PASSPHRASE")
    cached = _dek_cache
    if cached is not None and cached[0] == passphrase:
        return cached[1]
    with _lock:
        cached = _dek_cache
        if cached is not None and cached[0] == passphrase:
            return cached[1]
        salt = _load_or_create_salt(conn)
        dek = _kdf(passphrase, salt)
        _dek_cache = (passphrase, dek)
    return dek


def _kdf(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=_KEY_LEN, salt=salt, iterations=_PBKDF2_ITERATIONS)
    return kdf.derive(passphrase.encode("utf-8"))


def warm(conn: sqlite3.Connection) -> None:
    """Derive the key now, when one is available, so no request pays the PBKDF2 cost. Call off the event loop."""
    if is_available():
        _derive_dek(conn)


def _seal(dek: bytes, plaintext: str) -> str:
    nonce = secrets.token_bytes(_NONCE_LEN)
    sealed = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), None)
    return f"{ENVELOPE_PREFIX}{base64.b64encode(nonce).decode('ascii')}:{base64.b64encode(sealed).decode('ascii')}"


def _open(dek: bytes, envelope: str) -> str:
    try:
        nonce_b64, sealed_b64 = envelope[len(ENVELOPE_PREFIX) :].split(":", 1)
        nonce = base64.b64decode(nonce_b64)
        sealed = base64.b64decode(sealed_b64)
    except ValueError as exc:
        raise ValueError("malformed ciphertext envelope") from exc
    return AESGCM(dek).decrypt(nonce, sealed, None).decode("utf-8")


def encrypt(conn: sqlite3.Connection, plaintext: str) -> str:
    return _seal(_derive_dek(conn), plaintext)


def decrypt(conn: sqlite3.Connection, envelope: str) -> str:
    if not is_ciphertext(envelope):
        raise ValueError("not a v1 ciphertext envelope")
    return _open(_derive_dek(conn), envelope)


def decode_secret(conn: sqlite3.Connection, raw: str | None, key: str = "") -> str | None:
    """The plain text of a stored secret value already read; None when unset or unreadable.

    Plain text passes through. Ciphertext that cannot be opened (no key, wrong key, damage)
    reads as unset, with one warning per key that names the key but never the value.
    """
    if not raw:
        return None
    if not is_ciphertext(raw):
        return raw
    try:
        return decrypt(conn, raw)
    except (CryptoUnavailableError, InvalidTag, ValueError):
        if key not in _warned:
            _warned.add(key)
            logger.warning("a stored secret cannot be decrypted and is treated as not set: %s", key or "unnamed")
        return None


def migrate_plaintext_secrets(conn: sqlite3.Connection) -> dict:
    """Encrypt every registered secret still stored as plain text.

    Idempotent. With no key it logs one warning and does nothing. Otherwise a database snapshot
    is written first and the run aborts, leaving every row untouched, if that fails. Each row is
    verified to decrypt to its original before its transaction commits.
    """
    result = {"migrated": 0, "skipped": 0, "backup_path": None}
    if not is_available():
        logger.warning(
            "plain-text secrets are not encrypted: set %s and restart to encrypt them at rest", PASSPHRASE_ENV
        )
        return result
    if not _plain_rows(conn):
        return result
    data_dir = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    # The migration lock makes the web and worker processes take one snapshot, not two.
    with database.migration_lock(data_dir):
        rows = _plain_rows(conn)
        if not rows:
            return result
        try:
            result["backup_path"] = database.snapshot(conn, "pre-secret-migration-")
        except Exception:
            logger.exception("snapshot before encrypting secrets failed; leaving every secret as it is")
            return result
        for table, key, value in rows:
            try:
                if _encrypt_row(conn, table, key, value):
                    result["migrated"] += 1
            except Exception:
                # Nothing identifying is logged; the Settings status shows how many rows remain plain.
                logger.exception("failed to encrypt one stored secret")
                result["skipped"] += 1
    logger.warning(
        "secret encryption finished: migrated=%d skipped=%d backup=%s",
        result["migrated"],
        result["skipped"],
        result["backup_path"],
    )
    return result


def _plain_rows(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [row for row in secret_rows(conn) if not is_ciphertext(row[2])]


def _encrypt_row(conn: sqlite3.Connection, table: str, key: str, value: str) -> bool:
    """Replace one plain row with its envelope if it still holds ``value``; True when it did."""
    envelope = encrypt(conn, value)
    conn.execute("BEGIN IMMEDIATE")
    try:
        changed = conn.execute(
            f"UPDATE {table} SET value = ?, updated_at = {_NOW} WHERE key = ? AND value = ?",
            (envelope, key, value),
        ).rowcount
        if changed:
            stored = conn.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()[0]
            if decrypt(conn, stored) != value:
                raise ValueError("the encrypted row does not decrypt to the original")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return bool(changed)


def rotate(conn: sqlite3.Connection, old_passphrase: str, new_passphrase: str) -> int:
    """Re-encrypt every encrypted row under a new passphrase and a fresh salt, in one transaction.

    Offline only: the caller sets the environment passphrase to the old value first, and to the
    new one before the next start. A snapshot is written first and its failure aborts the rotation.
    """
    global _dek_cache
    current, source = master_passphrase()
    if not current:
        raise CryptoUnavailableError(f"{PASSPHRASE_ENV} is not set")
    # Rotating while the key file is the source would leave it stale and the ciphertext unreadable at the next start.
    if source != SOURCE_ENV:
        raise CryptoUnavailableError(f"rotation needs {PASSPHRASE_ENV} set to the current passphrase")
    if old_passphrase != current:
        raise ValueError("current passphrase mismatch")
    if not new_passphrase:
        raise ValueError("new passphrase required")
    if new_passphrase == old_passphrase:
        raise ValueError("new passphrase must differ from current")

    backup = database.snapshot(conn, "pre-secret-rotation-")
    logger.info("rotation snapshot written: %s", backup.name)

    plaintexts = {
        (table, key): decrypt(conn, value) for table, key, value in secret_rows(conn) if is_ciphertext(value)
    }
    new_salt = secrets.token_bytes(_SALT_LEN)
    new_dek = _kdf(new_passphrase, new_salt)
    fresh = {row: _seal(new_dek, plain) for row, plain in plaintexts.items()}

    conn.execute("BEGIN IMMEDIATE")
    try:
        for (table, key), envelope in fresh.items():
            conn.execute(
                f"UPDATE {table} SET value = ?, updated_at = {_NOW} WHERE key = ?",
                (envelope, key),
            )
        conn.execute(
            f"INSERT INTO settings (key, value, updated_at) VALUES (?, ?, {_NOW}) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (SALT_KEY, base64.b64encode(new_salt).decode("ascii")),
        )
        for (table, key), plain in plaintexts.items():
            stored = conn.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()[0]
            if _open(new_dek, stored) != plain:
                raise ValueError("a re-encrypted row does not decrypt to the original")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    with _lock:
        _dek_cache = (new_passphrase, new_dek)
    return len(fresh)


def encryption_status(conn: sqlite3.Connection) -> dict:
    """Key source and the count of secrets still stored as plain text; never key material."""
    return {
        "crypto_ready": is_available(),
        "key_source": passphrase_source(),
        "plaintext_secrets": count_plaintext_secrets(conn),
    }
