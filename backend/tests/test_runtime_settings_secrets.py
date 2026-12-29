"""Stored API keys: encrypted at rest, decrypted on read, masked in the API, refused without a key."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.core.masking import MASK_SENTINEL
from app.main import create_app
from app.services import runtime_settings, secrets_crypto, setup
from fastapi.testclient import TestClient

API = "/api/v1/settings"
SECRET = "sk-stored-secret-123"


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _raw(env: Path, key: str) -> str | None:
    with database.connection(env) as conn:
        row = conn.execute("SELECT value FROM runtime_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _seed_plain(env: Path, key: str = "OPENAI_API_KEY", value: str = SECRET) -> None:
    """A plain stored secret: an existing install, so no key file is generated at startup."""
    database.run_migrations(env)
    with database.connection(env) as conn:
        conn.execute("INSERT INTO runtime_settings (key, value) VALUES (?, ?)", (key, value))


def _no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUDICLE_MASTER_PASSPHRASE", raising=False)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


def test_a_saved_key_is_stored_encrypted_and_reads_back(env: Path, encrypted: str) -> None:
    with _client(env) as client:
        assert client.put(API, json={"OPENAI_API_KEY": SECRET, "LLM_MODEL": "m2"}).status_code == 200
        body = client.get(API).json()
    stored = _raw(env, "OPENAI_API_KEY")
    assert stored.startswith("enc:v1:") and SECRET not in stored
    assert body["values"]["OPENAI_API_KEY"] == MASK_SENTINEL
    assert SECRET not in str(body)
    with database.connection(env) as conn:
        assert runtime_settings.get_all(conn)["OPENAI_API_KEY"] == SECRET
    assert runtime_settings.overlay(get_settings()).OPENAI_API_KEY == SECRET


def test_non_secret_settings_stay_plain(env: Path, encrypted: str) -> None:
    with _client(env) as client:
        client.put(API, json={"LLM_MODEL": "m2", "TTS_RETRY_COUNT": 4})
    assert _raw(env, "LLM_MODEL") == "m2" and _raw(env, "TTS_RETRY_COUNT") == "4"


def test_resaving_the_mask_leaves_the_secret_alone(env: Path, encrypted: str) -> None:
    with _client(env) as client:
        client.put(API, json={"OPENAI_API_KEY": SECRET})
        before = _raw(env, "OPENAI_API_KEY")
        client.put(API, json={"OPENAI_API_KEY": MASK_SENTINEL, "LLM_MODEL": "m3"})
    assert _raw(env, "OPENAI_API_KEY") == before


def test_saving_a_secret_without_encryption_is_refused_with_409(env: Path, monkeypatch) -> None:
    _seed_plain(env, "ANTHROPIC_API_KEY", "existing-plain")
    _no_key(monkeypatch)
    with _client(env) as client:
        refused = client.put(API, json={"OPENAI_API_KEY": SECRET, "LLM_MODEL": "m2"})
        assert refused.status_code == 409
        assert "AUDICLE_MASTER_PASSPHRASE" in refused.json()["error"]
        body = client.get(API).json()
    assert _raw(env, "OPENAI_API_KEY") is None and _raw(env, "LLM_MODEL") is None
    assert _raw(env, "ANTHROPIC_API_KEY") == "existing-plain"
    assert body["encryption"] == {"crypto_ready": False, "key_source": "none", "plaintext_secrets": 1, "unreadable_secrets": 0, "key_acknowledged": False}


def test_clearing_a_secret_works_without_encryption(env: Path, monkeypatch) -> None:
    _seed_plain(env)
    _no_key(monkeypatch)
    with _client(env) as client:
        assert client.put(API, json={"OPENAI_API_KEY": None}).status_code == 200
        assert client.put(API, json={"ANTHROPIC_API_KEY": ""}).status_code == 200
    assert _raw(env, "OPENAI_API_KEY") is None and _raw(env, "ANTHROPIC_API_KEY") == ""


def test_non_secret_settings_save_without_encryption(env: Path, monkeypatch) -> None:
    _seed_plain(env)
    _no_key(monkeypatch)
    with _client(env) as client:
        assert client.put(API, json={"LLM_MODEL": "m2"}).status_code == 200
    assert _raw(env, "LLM_MODEL") == "m2"


def test_apply_and_set_value_refuse_a_secret_without_encryption(env: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        with pytest.raises(secrets_crypto.SecretWriteRejected):
            runtime_settings.apply(conn, {"OPENAI_API_KEY": SECRET})
        with pytest.raises(secrets_crypto.SecretWriteRejected):
            runtime_settings.set_value(conn, "READER_API_KEY", SECRET)
        assert not conn.in_transaction
    assert _raw(env, "OPENAI_API_KEY") is None and _raw(env, "READER_API_KEY") is None


def test_a_plain_legacy_value_still_reads(env: Path) -> None:
    _seed_plain(env)
    with database.connection(env) as conn:
        assert runtime_settings.get_all(conn)["OPENAI_API_KEY"] == SECRET


def test_an_undecryptable_value_falls_back_to_the_environment(env: Path, encrypted: str, monkeypatch, caplog) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, "OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", "another-passphrase")
    get_settings.cache_clear()
    secrets_crypto.reset_cache()
    with caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
        for _ in range(3):
            effective = runtime_settings.overlay(get_settings())
    assert effective.OPENAI_API_KEY == "test-key"
    warnings = [r for r in caplog.records if r.name == "app.secrets_crypto"]
    assert len(warnings) == 1 and SECRET not in caplog.text
    with _client(env) as client:
        assert "OPENAI_API_KEY" not in client.get(API).json()["values"]
    assert _raw(env, "OPENAI_API_KEY").startswith("enc:v1:")


def test_startup_encrypts_a_plain_key_once_a_passphrase_is_set(env: Path, encrypted: str) -> None:
    _seed_plain(env)
    with _client(env) as client:
        body = client.get(API).json()
    assert _raw(env, "OPENAI_API_KEY").startswith("enc:v1:")
    assert body["encryption"] == {"crypto_ready": True, "key_source": "env", "plaintext_secrets": 0, "unreadable_secrets": 0, "key_acknowledged": False}
    assert len(list(env.glob("podcast.db.backup-pre-secret-migration-*"))) == 1
    with database.connection(env) as conn:
        assert runtime_settings.get_all(conn)["OPENAI_API_KEY"] == SECRET


def test_a_fresh_install_reports_a_generated_key(env: Path) -> None:
    with _client(env) as client:
        body = client.get(API).json()
    assert body["encryption"] == {"crypto_ready": True, "key_source": "generated", "plaintext_secrets": 0, "unreadable_secrets": 0, "key_acknowledged": False}
    assert (env / ".encryption_key").exists()


def test_the_settings_status_reports_the_key_acknowledgement(env: Path) -> None:
    with _client(env) as client:
        assert client.get(API).json()["encryption"]["key_acknowledged"] is False
        with database.connection(env) as conn:
            setup.acknowledge_key(conn)
        assert client.get(API).json()["encryption"]["key_acknowledged"] is True


def test_the_status_never_carries_key_material(env: Path, encrypted: str) -> None:
    with _client(env) as client:
        text = client.get(API).text
    assert encrypted not in text


def test_set_if_absent_encrypts_a_masked_key_and_returns_the_plain_value(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        assert runtime_settings.set_if_absent(conn, "OPENAI_API_KEY", SECRET) == SECRET
        assert runtime_settings.set_if_absent(conn, "OPENAI_API_KEY", "second") == SECRET
    assert _raw(env, "OPENAI_API_KEY").startswith("enc:v1:") and SECRET not in _raw(env, "OPENAI_API_KEY")


def test_set_if_absent_never_writes_a_masked_key_in_plain_text(env: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn, pytest.raises(secrets_crypto.SecretWriteRejected):
        runtime_settings.set_if_absent(conn, "OPENAI_API_KEY", SECRET)
    assert _raw(env, "OPENAI_API_KEY") is None


def test_the_settings_status_counts_secrets_the_key_cannot_open(env: Path, encrypted: str, monkeypatch) -> None:
    with _client(env) as client:
        client.put(API, json={"OPENAI_API_KEY": SECRET})
        assert client.get(API).json()["encryption"]["unreadable_secrets"] == 0
        before = _raw(env, "OPENAI_API_KEY")
        monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", "a-different-passphrase")
        get_settings.cache_clear()
        secrets_crypto.reset_cache()
        status = client.get(API).json()["encryption"]
    assert status == {
        "crypto_ready": True,
        "key_source": "env",
        "plaintext_secrets": 0,
        "unreadable_secrets": 1,
        "key_acknowledged": False,
    }
    assert _raw(env, "OPENAI_API_KEY") == before


def _status_runs_on_the_event_loop(monkeypatch) -> list[bool]:
    seen: list[bool] = []
    real = secrets_crypto.encryption_status

    def spy(conn):
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)
        return real(conn)

    monkeypatch.setattr(secrets_crypto, "encryption_status", spy)
    return seen


def test_a_cold_key_computes_the_settings_status_off_the_event_loop(env: Path, encrypted: str, monkeypatch) -> None:
    client = _client(env)
    seen = _status_runs_on_the_event_loop(monkeypatch)
    with client:
        secrets_crypto.reset_cache()  # startup warmed the key
        seen.clear()
        assert client.get(API).status_code == 200
    assert seen == [False]


def test_a_warm_key_computes_the_settings_status_directly(env: Path, encrypted: str, monkeypatch) -> None:
    client = _client(env)
    seen = _status_runs_on_the_event_loop(monkeypatch)
    with client:
        assert secrets_crypto.is_warm()
        seen.clear()
        assert client.get(API).status_code == 200
    assert seen == [True]
