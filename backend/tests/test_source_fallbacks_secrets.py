"""Per-host cookie jars: encrypted at rest inside the source-fallbacks blob, masked in the API, refused without a key."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import runtime_settings, secrets_crypto
from app.services import settings_store as store
from app.services import source_fallbacks_store as sf
from fastapi.testclient import TestClient

API = "/api/v1/source-fallbacks"
COOKIES = "session=abc123; token=zzz"


def _rule(host: str, cookies: str = "") -> dict:
    return {"host": host, "proxy": "none", "custom_template": "", "cookies": cookies}


def _seed(env: Path, *rules: dict) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        store.set_(conn, "source_fallbacks", json.dumps({"default_proxy": "googlebot", "min_chars": 3000, "rules": list(rules)}))


def _blob(env: Path) -> str:
    with database.connection(env) as conn:
        return store.get(conn, "source_fallbacks")


def _no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUDICLE_MASTER_PASSPHRASE", raising=False)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


def _passphrase(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", value)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


def test_saved_cookies_are_stored_encrypted_and_load_back(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES), _rule("b.example")]})
        raw = json.loads(_blob(env))
        assert raw["rules"][0]["cookies"].startswith("enc:v1:") and COOKIES not in _blob(env)
        assert raw["rules"][1]["cookies"] == ""
        loaded = sf.load(conn)
    assert [r["cookies"] for r in loaded["rules"]] == [COOKIES, ""]


def test_a_rule_without_cookies_saves_with_no_key(env: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example")]})
        assert sf.load(conn)["rules"][0]["host"] == "a.example"


def test_saving_cookies_without_a_key_is_refused_and_nothing_is_written(env: Path) -> None:
    _seed(env, _rule("old.example"))
    before = _blob(env)
    with database.connection(env) as conn, pytest.raises(secrets_crypto.SecretWriteRejected):
        sf.save(conn, {"rules": [_rule("old.example", COOKIES)]})
    assert _blob(env) == before


def test_the_api_answers_409_without_a_key_and_200_for_a_rule_with_no_cookies(env: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        # An existing install (a stored secret), so startup generates no key.
        conn.execute("INSERT INTO runtime_settings (key, value) VALUES ('OPENAI_API_KEY', 'plain')")
    with TestClient(create_app()) as client:
        refused = client.put(API, json={"rules": [_rule("a.example", COOKIES)]})
        assert refused.status_code == 409 and "AUDICLE_MASTER_PASSPHRASE" in refused.json()["error"]
        assert client.put(API, json={"rules": [_rule("a.example")]}).status_code == 200


def test_the_api_masks_cookies_and_keeps_them_when_the_mask_is_sent_back(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with TestClient(create_app()) as client:
        put = client.put(API, json={"rules": [_rule("a.example", COOKIES)]}).json()
        assert put["rules"][0]["cookies"] == runtime_settings.MASK_SENTINEL
        assert COOKIES not in str(client.get(API).json())
        again = client.put(API, json={"rules": [_rule("a.example", runtime_settings.MASK_SENTINEL)]})
        assert again.status_code == 200
    with database.connection(env) as conn:
        assert sf.load(conn)["rules"][0]["cookies"] == COOKIES


def test_unreadable_cookies_read_as_none_warn_once_and_survive_a_save_without_cookies(
    env: Path, encrypted: str, monkeypatch, caplog
) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES), _rule("b.example", "other=1")]})
    stored = json.loads(_blob(env))["rules"]
    _no_key(monkeypatch)
    with database.connection(env) as conn, caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
        loaded = sf.load(conn)
        sf.load(conn)
        sf.save(conn, {"rules": [_rule("a.example"), _rule("c.example")]})
    assert [r["cookies"] for r in loaded["rules"]] == ["", ""] and [r["host"] for r in loaded["rules"]] == ["a.example", "b.example"]
    warnings = [r for r in caplog.records if r.name == "app.secrets_crypto"]
    assert len(warnings) == 1 and COOKIES not in caplog.text and stored[0]["cookies"] not in caplog.text
    # The unreadable ciphertext is kept for the host that is still listed, so a restored key reads it again.
    assert json.loads(_blob(env))["rules"][0]["cookies"] == stored[0]["cookies"]


def test_migration_encrypts_plain_cookies_after_a_snapshot_and_drops_no_rule(env: Path, encrypted: str) -> None:
    _seed(env, _rule("a.example", COOKIES), _rule("b.example"), _rule("c.example", "x=1"))
    with database.connection(env) as conn:
        assert secrets_crypto.count_plaintext_secrets(conn) == 2
        result = secrets_crypto.migrate_plaintext_secrets(conn)
        assert result["migrated"] == 2 and result["skipped"] == 0
        assert secrets_crypto.count_plaintext_secrets(conn) == 0
        loaded = sf.load(conn)
    assert [(r["host"], r["cookies"]) for r in loaded["rules"]] == [("a.example", COOKIES), ("b.example", ""), ("c.example", "x=1")]
    assert COOKIES not in _blob(env)
    snapshot = Path(result["backup_path"])
    assert COOKIES in snapshot.read_bytes().decode("latin-1")


def test_a_failed_snapshot_leaves_the_plain_cookies(env: Path, encrypted: str, monkeypatch) -> None:
    _seed(env, _rule("a.example", COOKIES))
    before = _blob(env)

    def boom(conn, tag):
        raise OSError("disk full")

    monkeypatch.setattr(database, "snapshot", boom)
    with database.connection(env) as conn:
        assert secrets_crypto.migrate_plaintext_secrets(conn)["migrated"] == 0
    assert _blob(env) == before


def test_rotation_reencrypts_cookies_with_the_other_secrets(env: Path, encrypted: str, monkeypatch) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES), _rule("b.example")]})
        before = json.loads(_blob(env))["rules"][0]["cookies"]
        assert secrets_crypto.rotate(conn, encrypted, "the-new-passphrase") == 1
        assert json.loads(_blob(env))["rules"][0]["cookies"] != before
        assert [r["host"] for r in sf.load(conn)["rules"]] == ["a.example", "b.example"]
        _passphrase(monkeypatch, "the-new-passphrase")
        assert sf.load(conn)["rules"][0]["cookies"] == COOKIES
        _passphrase(monkeypatch, encrypted)
        assert sf.load(conn)["rules"][0]["cookies"] == ""


def test_cookie_jars_count_as_stored_unreadable_and_block_key_generation(env: Path, monkeypatch) -> None:
    _seed(env, _rule("a.example", COOKIES))
    with database.connection(env) as conn:
        assert secrets_crypto.count_stored_secrets(conn) == 1 and secrets_crypto.count_plaintext_secrets(conn) == 1
        assert secrets_crypto.ensure_generated_key(conn) is False
    assert not (env / ".encryption_key").exists()
    _passphrase(monkeypatch, "first-passphrase")
    with database.connection(env) as conn:
        secrets_crypto.migrate_plaintext_secrets(conn)
        assert secrets_crypto.encryption_status(conn)["unreadable_secrets"] == 0
    _passphrase(monkeypatch, "second-passphrase")
    with database.connection(env) as conn:
        status = secrets_crypto.encryption_status(conn)
    assert status["unreadable_secrets"] == 1 and status["plaintext_secrets"] == 0
