"""Secret encryption: key sources, derivation, envelope, migration, rotation and the registry."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import logging
import os
import stat
import threading
from pathlib import Path

import pytest
from app import startup
from app.config import Settings, get_settings
from app.core import database, runtime_lock
from app.culvert import identity as ident
from app.services import runtime_settings, secrets_crypto
from app.services import settings_store as store

DEFAULT_ITERATIONS = secrets_crypto.PBKDF2_ITERATIONS  # read before the autouse fixture lowers it

SECRET = "sk-test-0123456789"
ROW = ("runtime_settings", "OPENAI_API_KEY")
CULVERT_ROW = ("settings", "culvert_route_token")


def _conn(env: Path):
    database.run_migrations(env)
    return database.connect(database.db_path(env))


def _put(conn, row, value) -> None:
    table, key = row
    conn.execute(
        f"INSERT OR REPLACE INTO {table} (key, value, updated_at) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%SZ','now'))",
        (key, value),
    )


def _get(conn, row) -> str | None:
    table, key = row
    found = conn.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
    return found[0] if found else None


def _set_passphrase(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("AUDICLE_MASTER_PASSPHRASE", raising=False)
    else:
        monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", value)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


def _key_file(env: Path) -> Path:
    return env / ".encryption_key"


# --- envelope ---------------------------------------------------------------


def test_round_trip_and_nonce_variance(env, encrypted):
    with _conn(env) as conn:
        first = secrets_crypto.encrypt(conn, SECRET)
        second = secrets_crypto.encrypt(conn, SECRET)
        assert first != second
        assert first.startswith("enc:v1:") and SECRET not in first
        nonce_b64, sealed_b64 = first[len("enc:v1:") :].split(":")
        assert len(base64.b64decode(nonce_b64)) == 12 and len(base64.b64decode(sealed_b64)) == len(SECRET) + 16
        assert secrets_crypto.decrypt(conn, first) == secrets_crypto.decrypt(conn, second) == SECRET


def test_missing_passphrase_raises(env):
    with _conn(env) as conn:
        assert not secrets_crypto.is_available()
        with pytest.raises(secrets_crypto.CryptoUnavailableError):
            secrets_crypto.encrypt(conn, SECRET)
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) is None


def test_kdf_is_pbkdf2_sha256_with_600000_iterations(monkeypatch):
    monkeypatch.setattr(secrets_crypto, "PBKDF2_ITERATIONS", DEFAULT_ITERATIONS)
    salt = bytes(range(16))
    assert DEFAULT_ITERATIONS == 600_000
    assert secrets_crypto._kdf("pass", salt) == hashlib.pbkdf2_hmac("sha256", b"pass", salt, 600_000, 32)


def test_salt_is_stored_once_and_reused(env, encrypted):
    with _conn(env) as conn:
        salt = _get(conn, ("settings", secrets_crypto.SALT_KEY))
        assert salt and len(base64.b64decode(salt)) == 16
        envelope = secrets_crypto.encrypt(conn, SECRET)
        secrets_crypto.reset_cache()
        assert secrets_crypto.decrypt(conn, envelope) == SECRET
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) == salt


def test_wrong_passphrase_cannot_decrypt(env, encrypted, monkeypatch):
    with _conn(env) as conn:
        envelope = secrets_crypto.encrypt(conn, SECRET)
        _set_passphrase(monkeypatch, "another-passphrase")
        assert secrets_crypto.decode_secret(conn, envelope, "k") is None


def test_legacy_plain_text_reads_through(env):
    with _conn(env) as conn:
        assert secrets_crypto.decode_secret(conn, SECRET) == SECRET
        assert secrets_crypto.decode_secret(conn, "") is None
        assert secrets_crypto.decode_secret(conn, None) is None


def test_undecryptable_value_warns_once_without_the_value(env, encrypted, monkeypatch, caplog):
    with _conn(env) as conn:
        envelope = secrets_crypto.encrypt(conn, SECRET)
        _set_passphrase(monkeypatch, None)
        with caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
            assert secrets_crypto.decode_secret(conn, envelope, "OPENAI_API_KEY") is None
            assert secrets_crypto.decode_secret(conn, envelope, "OPENAI_API_KEY") is None
    warnings = [r for r in caplog.records if r.name == "app.secrets_crypto"]
    assert len(warnings) == 1 and "OPENAI_API_KEY" in warnings[0].getMessage()
    assert SECRET not in caplog.text and envelope not in caplog.text


@pytest.mark.parametrize("bad", ["not-base64!!", base64.b64encode(b"short").decode()])
def test_corrupt_salt_with_ciphertext_fails_closed(env, encrypted, bad):
    with _conn(env) as conn:
        _put(conn, CULVERT_ROW, secrets_crypto.encrypt(conn, SECRET))
        _put(conn, ("settings", secrets_crypto.SALT_KEY), bad)
        secrets_crypto.reset_cache()
        with pytest.raises(secrets_crypto.CryptoUnavailableError):
            secrets_crypto.encrypt(conn, "x")
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) == bad


def test_missing_salt_with_ciphertext_fails_closed(env, encrypted):
    with _conn(env) as conn:
        _put(conn, CULVERT_ROW, secrets_crypto.encrypt(conn, SECRET))
        conn.execute("DELETE FROM settings WHERE key = ?", (secrets_crypto.SALT_KEY,))
        secrets_crypto.reset_cache()
        with pytest.raises(secrets_crypto.CryptoUnavailableError):
            secrets_crypto.encrypt(conn, "x")
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) is None


def test_corrupt_salt_without_ciphertext_is_regenerated(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ("settings", secrets_crypto.SALT_KEY), "garbage")
        secrets_crypto.reset_cache()
        assert secrets_crypto.decrypt(conn, secrets_crypto.encrypt(conn, SECRET)) == SECRET
        assert len(base64.b64decode(_get(conn, ("settings", secrets_crypto.SALT_KEY)))) == 16


def test_salt_is_never_created_inside_a_transaction(env, encrypted):
    with _conn(env) as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (secrets_crypto.SALT_KEY,))
        secrets_crypto.reset_cache()
        conn.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(secrets_crypto.CryptoUnavailableError):
                secrets_crypto.encrypt(conn, SECRET)
        finally:
            conn.execute("ROLLBACK")
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) is None


# --- generated key file -----------------------------------------------------


def test_fresh_install_generates_a_private_key_file(env):
    with _conn(env) as conn:
        assert secrets_crypto.ensure_generated_key(conn) is True
    path = _key_file(env)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    text = path.read_text()
    assert len(text.strip()) >= 32 and text.endswith("\n")
    assert secrets_crypto.master_passphrase()[1] == "generated" and secrets_crypto.is_available()
    assert list(env.glob(".encryption_key.*.tmp")) == []


def test_next_start_reuses_the_key_and_never_replaces_it(env):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
        first = _key_file(env).read_text()
        secrets_crypto.reset_cache()
        assert secrets_crypto.ensure_generated_key(conn) is True
    assert _key_file(env).read_text() == first


def test_environment_passphrase_wins_over_the_key_file(env, monkeypatch):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
    _set_passphrase(monkeypatch, "from-the-environment")
    assert secrets_crypto.master_passphrase() == ("from-the-environment", "env")


def _block_env(monkeypatch, env, conn):
    _set_passphrase(monkeypatch, "env-pass")


def _block_file(monkeypatch, env, conn):
    _key_file(env).write_text("existing-key\n")


def _block_password(monkeypatch, env, conn):
    store.set_(conn, store.APP_PASSWORD_KEY, "$2b$hash")


def _block_secret(monkeypatch, env, conn):
    _put(conn, ROW, SECRET)


@pytest.mark.parametrize("block", [_block_env, _block_file, _block_password, _block_secret])
def test_four_blockers_prevent_generation(env, monkeypatch, block):
    with _conn(env) as conn:
        block(monkeypatch, env, conn)
        before = _key_file(env).read_text() if _key_file(env).exists() else None
        secrets_crypto.reset_cache()
        result = secrets_crypto.ensure_generated_key(conn)
    # An env passphrase or an existing key file already supplies a key; a password or secret means no new one.
    assert result is (block in (_block_env, _block_file))
    assert (_key_file(env).read_text() if _key_file(env).exists() else None) == before


def test_missing_key_file_with_ciphertext_fails_closed(env, encrypted, monkeypatch):
    with _conn(env) as conn:
        _put(conn, ROW, secrets_crypto.encrypt(conn, SECRET))
        _set_passphrase(monkeypatch, None)
        assert not secrets_crypto.is_available()
        assert secrets_crypto.ensure_generated_key(conn) is False
        assert not _key_file(env).exists()
        assert secrets_crypto.decode_secret(conn, _get(conn, ROW), "k") is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_unwritable_data_directory_returns_false_and_writes_nothing(env, caplog):
    with _conn(env) as conn:
        env.chmod(0o500)
        try:
            with caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
                assert secrets_crypto.ensure_generated_key(conn) is False
        finally:
            env.chmod(0o700)
    assert not _key_file(env).exists() and "could not create" in caplog.text


def test_racing_creators_agree_on_one_key(env):
    database.run_migrations(env)
    seen: list[str | None] = []
    barrier = threading.Barrier(8)

    def worker() -> None:
        conn = database.connect(database.db_path(env))
        try:
            barrier.wait()
            secrets_crypto.ensure_generated_key(conn)
            seen.append(secrets_crypto.master_passphrase()[0])
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(seen) == 8 and len(set(seen)) == 1 and seen[0] == _key_file(env).read_text().strip()


def test_key_file_misses_are_cached_briefly_and_hits_kept(env, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(secrets_crypto.time, "monotonic", lambda: clock[0])
    assert not secrets_crypto.is_available()
    _key_file(env).write_text("late-key\n")
    assert not secrets_crypto.is_available()
    clock[0] += 3
    assert secrets_crypto.is_available()
    _key_file(env).unlink()
    clock[0] += 60
    assert secrets_crypto.master_passphrase() == ("late-key", "generated")


def test_empty_key_file_counts_as_missing(env):
    _key_file(env).write_text("\n")
    assert not secrets_crypto.is_available()


# --- migration --------------------------------------------------------------


def test_migration_snapshots_first_then_encrypts(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        _put(conn, CULVERT_ROW, "a" * 64)
        result = secrets_crypto.migrate_plaintext_secrets(conn)
        assert result["migrated"] == 2 and result["skipped"] == 0
        assert secrets_crypto.is_ciphertext(_get(conn, ROW)) and secrets_crypto.is_ciphertext(_get(conn, CULVERT_ROW))
        assert secrets_crypto.decrypt(conn, _get(conn, ROW)) == SECRET
        assert secrets_crypto.decrypt(conn, _get(conn, CULVERT_ROW)) == "a" * 64
        assert secrets_crypto.count_plaintext_secrets(conn) == 0
    backups = list(env.glob("podcast.db.backup-pre-secret-migration-*"))
    assert len(backups) == 1 and Path(result["backup_path"]) == backups[0]
    import sqlite3

    snap = sqlite3.connect(backups[0])
    try:
        assert snap.execute("SELECT value FROM runtime_settings WHERE key = 'OPENAI_API_KEY'").fetchone()[0] == SECRET
    finally:
        snap.close()


def test_migration_is_idempotent(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        secrets_crypto.migrate_plaintext_secrets(conn)
        stored = _get(conn, ROW)
        again = secrets_crypto.migrate_plaintext_secrets(conn)
        assert again["migrated"] == 0 and _get(conn, ROW) == stored
    assert len(list(env.glob("podcast.db.backup-pre-secret-migration-*"))) == 1


def test_migration_without_a_key_warns_and_changes_nothing(env, caplog):
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        with caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
            result = secrets_crypto.migrate_plaintext_secrets(conn)
        assert result["migrated"] == 0 and _get(conn, ROW) == SECRET
    assert "AUDICLE_MASTER_PASSPHRASE" in caplog.text and SECRET not in caplog.text
    assert list(env.glob("podcast.db.backup-*")) == []


def test_failed_snapshot_aborts_and_leaves_every_row(env, encrypted, monkeypatch):
    def boom(conn, tag):
        raise OSError("disk full")

    monkeypatch.setattr(database, "snapshot", boom)
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        _put(conn, CULVERT_ROW, "b" * 64)
        result = secrets_crypto.migrate_plaintext_secrets(conn)
        assert result["migrated"] == 0 and result["backup_path"] is None
        assert _get(conn, ROW) == SECRET and _get(conn, CULVERT_ROW) == "b" * 64


def test_a_row_that_does_not_verify_is_rolled_back_and_counted(env, encrypted, monkeypatch, caplog):
    monkeypatch.setattr(secrets_crypto, "decrypt", lambda conn, envelope: "something else")
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        with caplog.at_level(logging.ERROR, logger="app.secrets_crypto"):
            result = secrets_crypto.migrate_plaintext_secrets(conn)
        assert result["migrated"] == 0 and result["skipped"] == 1
        assert _get(conn, ROW) == SECRET and not conn.in_transaction
    assert SECRET not in caplog.text


def test_empty_values_are_not_secrets(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ROW, "")
        assert secrets_crypto.count_stored_secrets(conn) == 0
        assert secrets_crypto.migrate_plaintext_secrets(conn)["migrated"] == 0
        assert _get(conn, ROW) == ""


# --- rotation ---------------------------------------------------------------


def _rotation_setup(conn):
    _put(conn, ROW, secrets_crypto.encrypt(conn, SECRET))
    _put(conn, CULVERT_ROW, secrets_crypto.encrypt(conn, "c" * 64))


def test_rotate_reencrypts_under_a_new_passphrase_and_salt(env, encrypted, monkeypatch):
    with _conn(env) as conn:
        _rotation_setup(conn)
        old_salt = _get(conn, ("settings", secrets_crypto.SALT_KEY))
        old_row = _get(conn, ROW)
        assert secrets_crypto.rotate(conn, encrypted, "the-new-passphrase") == 2
        assert _get(conn, ROW) != old_row
        assert _get(conn, ("settings", secrets_crypto.SALT_KEY)) != old_salt
        _set_passphrase(monkeypatch, "the-new-passphrase")
        assert secrets_crypto.decrypt(conn, _get(conn, ROW)) == SECRET
        assert secrets_crypto.decrypt(conn, _get(conn, CULVERT_ROW)) == "c" * 64
        _set_passphrase(monkeypatch, encrypted)
        assert secrets_crypto.decode_secret(conn, _get(conn, ROW), "k") is None
    assert len(list(env.glob("podcast.db.backup-pre-secret-rotation-*"))) == 1


def test_rotate_refuses_a_wrong_current_passphrase(env, encrypted):
    with _conn(env) as conn:
        _rotation_setup(conn)
        before = (_get(conn, ROW), _get(conn, ("settings", secrets_crypto.SALT_KEY)))
        with pytest.raises(ValueError, match="mismatch"):
            secrets_crypto.rotate(conn, "not-the-current", "new-one")
        assert (_get(conn, ROW), _get(conn, ("settings", secrets_crypto.SALT_KEY))) == before


def test_rotate_refuses_the_same_or_an_empty_passphrase(env, encrypted):
    with _conn(env) as conn:
        _rotation_setup(conn)
        with pytest.raises(ValueError, match="differ"):
            secrets_crypto.rotate(conn, encrypted, encrypted)
        with pytest.raises(ValueError, match="required"):
            secrets_crypto.rotate(conn, encrypted, "")


def test_rotate_needs_the_environment_passphrase_not_the_key_file(env):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
        current = secrets_crypto.master_passphrase()[0]
        with pytest.raises(secrets_crypto.CryptoUnavailableError):
            secrets_crypto.rotate(conn, current, "new-one")


def test_failed_snapshot_stops_a_rotation(env, encrypted, monkeypatch):
    def boom(conn, tag):
        raise OSError("disk full")

    with _conn(env) as conn:
        _rotation_setup(conn)
        before = _get(conn, ROW)
        monkeypatch.setattr(database, "snapshot", boom)
        with pytest.raises(OSError):
            secrets_crypto.rotate(conn, encrypted, "new-one")
        assert _get(conn, ROW) == before


def test_retire_renames_and_never_deletes(env):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
    key = _key_file(env).read_text()
    retired = secrets_crypto.retire_generated_key()
    assert retired is not None and retired.read_text() == key
    assert retired.name.startswith(".encryption_key.retired-") and not _key_file(env).exists()
    assert not secrets_crypto.is_available()
    assert secrets_crypto.retire_generated_key() is None


# --- registry and wiring ----------------------------------------------------


def test_registry_matches_the_stored_secret_surface():
    assert {
        ident.ROUTE_TOKEN_KEY,
        ident.INSTANCE_SECRET_KEY,
        ident.SLUG_KEY_KEY,
        ident.PENDING_SECRET_KEY,
    } == secrets_crypto.SETTINGS_SECRET_KEYS
    assert secrets_crypto.RUNTIME_SECRET_KEYS == runtime_settings.MASKED_KEYS
    assert runtime_settings.MASKED_KEYS <= runtime_settings.ALLOWED_KEYS
    excluded = {"session_secret", "app_password", "FEED_AUTH_KEY", "feeds.auth_key"}
    assert not excluded & (secrets_crypto.SETTINGS_SECRET_KEYS | secrets_crypto.RUNTIME_SECRET_KEYS)
    assert "AUDICLE_MASTER_PASSPHRASE" not in runtime_settings.ALLOWED_KEYS


def test_the_passphrase_is_not_dumped_or_shown(monkeypatch):
    monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", "dump-me-not")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.AUDICLE_MASTER_PASSPHRASE == "dump-me-not"
    assert "dump-me-not" not in repr(settings) and "AUDICLE_MASTER_PASSPHRASE" not in settings.model_dump()
    assert "AUDICLE_MASTER_PASSPHRASE" in Settings.model_fields


def test_startup_generates_a_key_on_a_fresh_install(env):
    database.run_migrations(env)
    startup._prepare_secrets(get_settings(), logging.getLogger("test"))
    assert _key_file(env).exists() and secrets_crypto.is_available()


def test_startup_encrypts_plain_secrets_once_a_passphrase_is_set(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
    startup._prepare_secrets(get_settings(), logging.getLogger("test"))
    with _conn(env) as conn:
        assert secrets_crypto.is_ciphertext(_get(conn, ROW))
    assert not _key_file(env).exists()


def test_startup_never_fails_on_a_crypto_error(env, monkeypatch, caplog):
    database.run_migrations(env)

    def boom(conn):
        raise RuntimeError("boom")

    monkeypatch.setattr(secrets_crypto, "ensure_generated_key", boom)
    with caplog.at_level(logging.WARNING):
        startup._prepare_secrets(get_settings(), logging.getLogger("test"))
    assert "Secret encryption setup failed" in caplog.text


def test_existing_install_with_a_password_gets_no_key(env):
    with _conn(env) as conn:
        store.set_(conn, store.APP_PASSWORD_KEY, "$2b$hash")
        _put(conn, ROW, SECRET)
    startup._prepare_secrets(get_settings(), logging.getLogger("test"))
    assert not _key_file(env).exists()
    with _conn(env) as conn:
        assert _get(conn, ROW) == SECRET


# --- offline rotation script ------------------------------------------------


def _load_script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "rotate_master_passphrase.py"
    spec = importlib.util.spec_from_file_location("rotate_master_passphrase", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _answers(monkeypatch, module, *answers):
    queue = list(answers)
    monkeypatch.setattr(module.getpass, "getpass", lambda prompt="": queue.pop(0))


def test_script_rotates_with_the_service_stopped(env, encrypted, monkeypatch, capsys):
    with _conn(env) as conn:
        _rotation_setup(conn)
    script = _load_script()
    _answers(monkeypatch, script, encrypted, "brand-new-pass", "brand-new-pass")
    assert script.main() == 0
    assert "rotated 2 encrypted secrets" in capsys.readouterr().out
    _set_passphrase(monkeypatch, "brand-new-pass")
    with _conn(env) as conn:
        assert secrets_crypto.decrypt(conn, _get(conn, ROW)) == SECRET


def test_script_moves_from_a_generated_key_and_retires_the_file(env, monkeypatch, capsys):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
        _rotation_setup(conn)
    script = _load_script()
    _answers(monkeypatch, script, "brand-new-pass", "brand-new-pass")
    assert script.main() == 0
    assert not _key_file(env).exists() and len(list(env.glob(".encryption_key.retired-*"))) == 1
    _set_passphrase(monkeypatch, "brand-new-pass")
    with _conn(env) as conn:
        assert secrets_crypto.decrypt(conn, _get(conn, ROW)) == SECRET


def test_script_refuses_while_the_app_is_running(env, encrypted, monkeypatch, capsys):
    with _conn(env) as conn:
        _rotation_setup(conn)
        before = _get(conn, ROW)
    runtime_lock.hold_runtime_lock(env)
    script = _load_script()
    _answers(monkeypatch, script, encrypted, "brand-new-pass", "brand-new-pass")
    assert script.main() == 1
    assert "stop the app and the worker" in capsys.readouterr().err
    with _conn(env) as conn:
        assert _get(conn, ROW) == before


def test_script_rejects_mismatched_passphrases(env, encrypted, monkeypatch):
    script = _load_script()
    _answers(monkeypatch, script, encrypted, "one", "two")
    assert script.main() == 2


# --- review follow-ups -------------------------------------------------------


def test_script_reports_the_rotation_when_only_the_key_file_cannot_be_retired(env, monkeypatch, capsys):
    with _conn(env) as conn:
        secrets_crypto.ensure_generated_key(conn)
        _rotation_setup(conn)

    def denied():
        raise OSError("permission denied")

    monkeypatch.setattr(secrets_crypto, "retire_generated_key", denied)
    script = _load_script()
    _answers(monkeypatch, script, "brand-new-pass", "brand-new-pass")
    assert script.main() != 0
    captured = capsys.readouterr()
    assert "rotated 2 encrypted secrets" in captured.out and "AUDICLE_MASTER_PASSPHRASE" in captured.out
    assert ".encryption_key" in captured.err and "by hand" in captured.err
    assert "unchanged" not in captured.err and "rotation failed" not in captured.err
    assert "brand-new-pass" not in captured.out + captured.err
    _set_passphrase(monkeypatch, "brand-new-pass")
    with _conn(env) as conn:
        assert secrets_crypto.decrypt(conn, _get(conn, ROW)) == SECRET


def test_script_failure_of_rotate_itself_says_unchanged_and_names_the_error(env, encrypted, monkeypatch, capsys):
    with _conn(env) as conn:
        _rotation_setup(conn)

    def boom(conn, old, new):
        raise ValueError("boom")

    monkeypatch.setattr(secrets_crypto, "rotate", boom)
    script = _load_script()
    _answers(monkeypatch, script, encrypted, "brand-new-pass", "brand-new-pass")
    assert script.main() == 1
    err = capsys.readouterr().err
    assert "rotation failed (ValueError: boom)" in err and "unchanged" in err
    assert "brand-new-pass" not in err and encrypted not in err


def test_bootstrap_takes_the_runtime_lock_before_migrations(env, monkeypatch):
    real = database.run_migrations
    seen = {}

    def probe(data_dir):
        try:
            runtime_lock.release_lock(runtime_lock.acquire_offline_lock(data_dir))
            seen["refused"] = False
        except runtime_lock.ServiceRunningError:
            seen["refused"] = True
        return real(data_dir)

    monkeypatch.setattr(database, "run_migrations", probe)
    startup.bootstrap(get_settings(), process_label="test")
    assert seen == {"refused": True}


def test_startup_warns_with_a_count_only_when_the_key_cannot_open_a_secret(env, encrypted, monkeypatch, caplog):
    with _conn(env) as conn:
        _put(conn, ROW, secrets_crypto.encrypt(conn, SECRET))
        before = _get(conn, ROW)
    _set_passphrase(monkeypatch, "a-different-passphrase")
    with caplog.at_level(logging.WARNING):
        startup._prepare_secrets(get_settings(), logging.getLogger("test"))
    assert "1 stored secrets cannot be decrypted" in caplog.text
    assert SECRET not in caplog.text and before not in caplog.text and "a-different-passphrase" not in caplog.text
    with _conn(env) as conn:
        assert _get(conn, ROW) == before
        status = secrets_crypto.encryption_status(conn)
    assert status["unreadable_secrets"] == 1 and status["plaintext_secrets"] == 0


def test_status_counts_nothing_unreadable_without_a_key_or_with_the_right_key(env, encrypted, monkeypatch):
    with _conn(env) as conn:
        _put(conn, ROW, secrets_crypto.encrypt(conn, SECRET))
        assert secrets_crypto.encryption_status(conn)["unreadable_secrets"] == 0
        _set_passphrase(monkeypatch, None)
        status = secrets_crypto.encryption_status(conn)
    assert status["unreadable_secrets"] == 0 and status["crypto_ready"] is False


def test_the_migration_snapshot_is_private_whatever_the_database_mode(env, encrypted):
    with _conn(env) as conn:
        _put(conn, ROW, SECRET)
        database.db_path(env).chmod(0o644)
        result = secrets_crypto.migrate_plaintext_secrets(conn)
    assert stat.S_IMODE(Path(result["backup_path"]).stat().st_mode) == 0o600


def test_is_warm_follows_the_derived_key_and_the_passphrase(env, encrypted, monkeypatch):
    assert secrets_crypto.is_warm()
    _set_passphrase(monkeypatch, encrypted)
    assert not secrets_crypto.is_warm()
    with _conn(env) as conn:
        secrets_crypto.warm(conn)
    assert secrets_crypto.is_warm()
    _set_passphrase(monkeypatch, "another-passphrase")
    assert not secrets_crypto.is_warm()


def test_a_rejected_write_is_409_and_a_crypto_fault_is_a_generic_500():
    from app.api import errors
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    errors.register(app)

    @app.get("/rejected")
    def rejected():
        raise secrets_crypto.SecretWriteRejected("set it up first")

    @app.get("/unavailable")
    def unavailable():
        raise secrets_crypto.CryptoUnavailableError("the stored salt is corrupt")

    with TestClient(app, raise_server_exceptions=False) as client:
        first, second = client.get("/rejected"), client.get("/unavailable")
    assert (first.status_code, first.json()["error"]) == (409, "set it up first")
    assert first.json()["details"] == {"code": "crypto_unavailable"}
    assert (second.status_code, second.json()["error"]) == (500, "Internal server error")
    assert "salt" not in second.text
