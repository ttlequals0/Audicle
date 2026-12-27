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


@pytest.mark.parametrize("omit", ["absent", "null"])
def test_a_rule_without_a_cookies_field_keeps_its_stored_jar(env: Path, encrypted: str, omit: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES), _rule("b.example")]})
        sealed = json.loads(_blob(env))["rules"][0]["cookies"]
        bare = {"host": "a.example", "proxy": "none", "custom_template": ""}
        sf.save(conn, {"rules": [bare if omit == "absent" else {**bare, "cookies": None}, _rule("b.example")]})
        assert json.loads(_blob(env))["rules"][0]["cookies"] == sealed
        assert sf.load(conn)["rules"][0]["cookies"] == COOKIES
        sf.save(conn, {"rules": [_rule("a.example", ""), _rule("b.example")]})
        assert json.loads(_blob(env))["rules"][0]["cookies"] == ""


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


def test_unreadable_cookies_read_as_none_to_extraction_and_warn_once(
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
    assert [r["cookies"] for r in loaded["rules"]] == ["", ""] and [r["host"] for r in loaded["rules"]] == ["a.example", "b.example"]
    warnings = [r for r in caplog.records if r.name == "app.secrets_crypto"]
    assert len(warnings) == 1 and COOKIES not in caplog.text and stored[0]["cookies"] not in caplog.text


def _seal_with_a_key_then_lose_it(env: Path, encrypted: str, monkeypatch) -> list[str]:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES), _rule("b.example")]})
    jars = [r["cookies"] for r in json.loads(_blob(env))["rules"]]
    _no_key(monkeypatch)
    return jars


def test_the_api_reports_an_unreadable_jar_as_present_and_flagged(env: Path, encrypted: str, monkeypatch) -> None:
    _seal_with_a_key_then_lose_it(env, encrypted, monkeypatch)
    with TestClient(create_app()) as client:
        rules = client.get(API).json()["rules"]
    assert [(r["host"], r["cookies"], r["cookies_unreadable"]) for r in rules] == [
        ("a.example", runtime_settings.MASK_SENTINEL, True),
        ("b.example", "", False),
    ]


def test_a_readable_jar_is_not_flagged_unreadable(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with TestClient(create_app()) as client:
        client.put(API, json={"rules": [_rule("a.example", COOKIES)]})
        rule = client.get(API).json()["rules"][0]
    assert rule["cookies"] == runtime_settings.MASK_SENTINEL and rule["cookies_unreadable"] is False


def test_an_unreadable_jar_is_kept_when_unchanged_and_deleted_when_cleared(env: Path, encrypted: str, monkeypatch) -> None:
    jars = _seal_with_a_key_then_lose_it(env, encrypted, monkeypatch)
    mask = runtime_settings.MASK_SENTINEL
    with TestClient(create_app()) as client:
        kept = client.put(API, json={"min_chars": 4000, "rules": [_rule("a.example", mask), _rule("b.example", "")]})
        assert kept.status_code == 200 and [r["cookies_unreadable"] for r in kept.json()["rules"]] == [True, False]
        assert json.loads(_blob(env))["rules"][0]["cookies"] == jars[0]
        cleared = client.put(API, json={"rules": [_rule("a.example", ""), _rule("b.example", "")]})
        assert cleared.status_code == 200 and cleared.json()["rules"][0]["cookies_unreadable"] is False
    assert json.loads(_blob(env))["rules"][0]["cookies"] == ""


def _existing_install(env: Path) -> None:
    # A stored plain jar and no key anywhere: an install from before encryption.
    _seed(env, _rule("a.example", COOKIES), _rule("b.example"))


def test_a_save_that_leaves_a_legacy_jar_alone_needs_no_key(env: Path) -> None:
    _existing_install(env)
    mask = runtime_settings.MASK_SENTINEL
    with TestClient(create_app()) as client:
        got = client.get(API).json()
        assert [r["cookies"] for r in got["rules"]] == [mask, ""]
        done = client.put(API, json={**got, "min_chars": 4000})
        assert done.status_code == 200 and done.json()["min_chars"] == 4000
    stored = json.loads(_blob(env))
    assert stored["min_chars"] == 4000 and [r["cookies"] for r in stored["rules"]] == [COOKIES, ""]
    assert not (env / ".encryption_key").exists()


def test_with_no_key_a_new_jar_is_refused_and_a_cleared_jar_is_deleted(env: Path) -> None:
    _existing_install(env)
    before = _blob(env)
    with TestClient(create_app()) as client:
        refused = client.put(API, json={"rules": [_rule("a.example", "new=1"), _rule("b.example")]})
        assert refused.status_code == 409 and _blob(env) == before
        cleared = client.put(API, json={"rules": [_rule("a.example", ""), _rule("b.example")]})
        assert cleared.status_code == 200
    assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == ["", ""]
    assert not (env / ".encryption_key").exists()


def test_an_unchanged_readable_envelope_is_kept_byte_for_byte(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES)]})
        jar = json.loads(_blob(env))["rules"][0]["cookies"]
        sf.save(conn, {"min_chars": 4000, "rules": [_rule("a.example", runtime_settings.MASK_SENTINEL)]})
    assert json.loads(_blob(env))["rules"][0]["cookies"] == jar


def test_a_changed_jar_is_encrypted_with_a_key(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES)]})
        sf.save(conn, {"rules": [_rule("a.example", "other=2")]})
        assert sf.load(conn)["rules"][0]["cookies"] == "other=2"
    assert "other=2" not in _blob(env)


def test_unchanged_jars_match_by_position_among_rules_with_the_same_host(env: Path) -> None:
    _seed(env, _rule("x.example", "first=1"), _rule("x.example", "second=2"))
    mask = runtime_settings.MASK_SENTINEL
    with TestClient(create_app()) as client:
        assert client.put(API, json={"rules": [_rule("x.example", mask), _rule("x.example", mask)]}).status_code == 200
        assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == ["first=1", "second=2"]
        assert client.put(API, json={"rules": [_rule("x.example", ""), _rule("x.example", mask)]}).status_code == 200
        assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == ["", "second=2"]


def test_an_unchanged_marker_with_no_stored_rule_clears_the_jar(env: Path) -> None:
    _seed(env, _rule("a.example", COOKIES))
    with TestClient(create_app()) as client:
        done = client.put(API, json={"rules": [_rule("a.example", runtime_settings.MASK_SENTINEL), _rule("z.example", runtime_settings.MASK_SENTINEL)]})
    assert done.status_code == 200
    assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == [COOKIES, ""]


def test_a_server_side_crypto_fault_is_a_500_with_a_generic_message(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", COOKIES)]})
        conn.execute("DELETE FROM settings WHERE key = ?", (secrets_crypto.SALT_KEY,))
    secrets_crypto.reset_cache()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        failed = client.put(API, json={"rules": [_rule("a.example", "new=1")]})
    assert failed.status_code == 500
    assert failed.json() == {"error": "Internal server error", "status": 500}
    assert "salt" not in failed.text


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
