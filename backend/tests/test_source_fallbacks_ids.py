"""Cookie jars follow a rule's stable id, never its position or host; locked and unreadable jars are told apart."""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.core.masking import MASK_SENTINEL
from app.main import create_app
from app.services import secrets_crypto
from app.services import settings_store as store
from app.services import source_fallbacks_store as sf
from fastapi.testclient import TestClient

API = "/api/v1/source-fallbacks"


def _rule(host: str, cookies: str | None = "", **extra: object) -> dict:
    rule = {"host": host, "proxy": "flaresolverr", "custom_template": "", **extra}
    if cookies is not None:
        rule["cookies"] = cookies
    return rule


def _put(client: TestClient, rules: list[dict]):
    return client.put(API, json={"rules": rules})


def _jars(env: Path) -> list[tuple[str, str]]:
    with database.connection(env) as conn:
        return [(r["host"], r["cookies"]) for r in sf.load(conn)["rules"]]


def _blob(env: Path) -> str:
    with database.connection(env) as conn:
        return store.get(conn, "source_fallbacks")


def _two_same_host(client: TestClient) -> list[dict]:
    done = _put(client, [_rule("x.example", "first=1"), _rule("x.example", "second=2")])
    assert done.status_code == 200
    return done.json()["rules"]


def _masked(rule: dict, **over: object) -> dict:
    return {**rule, "cookies": MASK_SENTINEL, **over}


def test_deleting_the_first_of_two_same_host_rules_keeps_the_survivors_own_jar(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        _first, second = _two_same_host(client)
        assert _put(client, [_masked(second)]).status_code == 200
    assert _jars(env) == [("x.example", "second=2")]


def test_reordering_rules_keeps_each_jar_with_its_rule(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        first, second = _two_same_host(client)
        assert _put(client, [_masked(second), _masked(first)]).status_code == 200
    assert _jars(env) == [("x.example", "second=2"), ("x.example", "first=1")]


def test_renaming_the_host_of_an_unchanged_jar_is_refused_and_nothing_changes(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        first, second = _two_same_host(client)
        before = _blob(env)
        for marker in (MASK_SENTINEL, None):
            refused = _put(client, [{**first, "host": "other.example", "cookies": marker}, _masked(second)])
            assert refused.status_code == 400
            assert "host" in refused.json()["error"] and "enter the cookies again" in refused.json()["error"]
        sub = _put(client, [_masked(first, host="www.x.example"), _masked(second)])
        assert sub.status_code == 400
    assert _blob(env) == before


def test_renaming_a_host_with_a_new_value_or_a_clear_is_saved(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        first, second = _two_same_host(client)
        done = _put(client, [{**first, "host": "new.example", "cookies": "fresh=9"}, {**second, "host": "gone.example", "cookies": ""}])
        assert done.status_code == 200
        assert [r["id"] for r in done.json()["rules"]] == [first["id"], second["id"]]
    assert _jars(env) == [("new.example", "fresh=9"), ("gone.example", "")]


def test_a_client_without_ids_keeps_jars_when_each_host_is_unique(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        assert _put(client, [_rule("a.example", "a=1"), _rule("b.example", "b=2")]).status_code == 200
        done = _put(client, [_rule("b.example", MASK_SENTINEL), _rule("a.example", None)])
        assert done.status_code == 200
    assert _jars(env) == [("b.example", "b=2"), ("a.example", "a=1")]


def test_an_unknown_id_falls_back_to_the_only_rule_for_that_host(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        _put(client, [_rule("a.example", "a=1")])
        assert _put(client, [_rule("a.example", MASK_SENTINEL, id="ffffffff")]).status_code == 200
    assert _jars(env) == [("a.example", "a=1")]


@pytest.mark.parametrize("marker", [MASK_SENTINEL, None])
def test_an_unchanged_rule_that_could_take_either_jar_is_refused_and_nothing_changes(
    env: Path, encrypted: str, marker: str | None
) -> None:
    with TestClient(create_app()) as client:
        _two_same_host(client)
        before = _blob(env)
        refused = _put(client, [_rule("x.example", marker), _rule("x.example", marker)])
        assert refused.status_code == 400
        assert "id" in refused.json()["error"] and "x.example" in refused.json()["error"]
    assert _blob(env) == before


def test_a_rule_with_an_id_the_other_claims_takes_the_only_remaining_jar(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        _first, second = _two_same_host(client)
        assert _put(client, [_rule("x.example", None), _masked(second)]).status_code == 200
    assert _jars(env) == [("x.example", "first=1"), ("x.example", "second=2")]


def test_ids_are_stable_across_saves_and_unique_within_a_config(env: Path, encrypted: str) -> None:
    with TestClient(create_app()) as client:
        rules = [_rule(f"h{i}.example") for i in range(40)]
        once = _put(client, rules).json()["rules"]
        ids = [r["id"] for r in once]
        assert len(set(ids)) == 40 and all(isinstance(i, str) and i for i in ids)
        twice = _put(client, [_masked(r) for r in once] + [_rule("new.example")]).json()["rules"]
        assert [r["id"] for r in twice[:40]] == ids and twice[40]["id"] not in ids
        assert [r["id"] for r in client.get(API).json()["rules"]] == [r["id"] for r in twice]
    assert [r["id"] for r in json.loads(_blob(env))["rules"]] == [r["id"] for r in twice]


def test_stored_rules_without_an_id_get_one_that_is_persisted_before_it_is_returned(env: Path, encrypted: str) -> None:
    database.run_migrations(env)
    legacy = {"default_proxy": "googlebot", "min_chars": 3000, "rules": [_rule("a.example", "a=1"), _rule("a.example", "")]}
    with database.connection(env) as conn:
        store.set_(conn, "source_fallbacks", json.dumps(legacy))
    with TestClient(create_app()) as client:
        returned = [r["id"] for r in client.get(API).json()["rules"]]
        assert len(set(returned)) == 2 and all(returned)
        assert [r["id"] for r in client.get(API).json()["rules"]] == returned
    assert [r["id"] for r in json.loads(_blob(env))["rules"]] == returned


def test_two_writers_cannot_drop_each_others_jar(env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch) -> None:
    database.run_migrations(env)
    real_encrypt = secrets_crypto.encrypt
    outcome: dict[str, object] = {}

    def encrypt_while_the_other_writer_tries(conn, plaintext):
        # Writer one is mid-save; a second writer starting now must be held off, not interleave.
        if outcome:
            return real_encrypt(conn, plaintext)
        outcome["second"] = "started"
        other = database.connect(database.db_path(env), timeout=0.2)
        try:
            sf.save(other, {"rules": [_rule("b.example", "b=2")]})
            outcome["second"] = "saved"
        except sqlite3.OperationalError as exc:
            outcome["second"] = str(exc)
        finally:
            other.close()
        return real_encrypt(conn, plaintext)

    monkeypatch.setattr(secrets_crypto, "encrypt", encrypt_while_the_other_writer_tries)
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", "a=1")]})
    assert outcome["second"] == "database is locked"
    monkeypatch.undo()
    with database.connection(env) as conn:
        loaded = sf.load(conn)["rules"]
    assert [(r["host"], r["cookies"]) for r in loaded] == [("a.example", "a=1")]


def _seal_two_then(env: Path, monkeypatch: pytest.MonkeyPatch, passphrase: str | None) -> None:
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [_rule("a.example", "a=1"), _rule("b.example", "b=2"), _rule("c.example")]})
    if passphrase is None:
        monkeypatch.delenv("AUDICLE_MASTER_PASSPHRASE", raising=False)
    else:
        monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", passphrase)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


def test_with_no_key_an_encrypted_jar_is_present_and_not_flagged_unreadable(
    env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seal_two_then(env, monkeypatch, None)
    before = _blob(env)
    with TestClient(create_app()) as client:
        rules = client.get(API).json()["rules"]
        assert [(r["host"], r["cookies"], r["cookies_unreadable"]) for r in rules] == [
            ("a.example", MASK_SENTINEL, False),
            ("b.example", MASK_SENTINEL, False),
            ("c.example", "", False),
        ]
        again = client.put(API, json={"min_chars": 4000, "rules": [_masked(r) if r["cookies"] else r for r in rules]})
        assert again.status_code == 200
    assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == [r["cookies"] for r in json.loads(before)["rules"]]


def test_with_a_wrong_key_an_encrypted_jar_is_flagged_unreadable(
    env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seal_two_then(env, monkeypatch, "some-other-passphrase")
    with TestClient(create_app()) as client:
        rules = client.get(API).json()["rules"]
    assert [(r["host"], r["cookies"], r["cookies_unreadable"]) for r in rules] == [
        ("a.example", MASK_SENTINEL, True),
        ("b.example", MASK_SENTINEL, True),
        ("c.example", "", False),
    ]


def test_an_unreadable_jar_is_kept_when_unchanged_and_deleted_when_cleared(
    env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seal_two_then(env, monkeypatch, "some-other-passphrase")
    sealed = [r["cookies"] for r in json.loads(_blob(env))["rules"]]
    with TestClient(create_app()) as client:
        rules = client.get(API).json()["rules"]
        kept = client.put(API, json={"min_chars": 4000, "rules": [_masked(r) if r["cookies"] else r for r in rules]})
        assert kept.status_code == 200 and [r["cookies_unreadable"] for r in kept.json()["rules"]] == [True, True, False]
        assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == sealed
        cleared = client.put(API, json={"rules": [{**rules[0], "cookies": ""}, _masked(rules[1]), rules[2]]})
        assert cleared.status_code == 200 and cleared.json()["rules"][0]["cookies_unreadable"] is False
    assert [r["cookies"] for r in json.loads(_blob(env))["rules"]] == ["", sealed[1], ""]


def test_each_unreadable_jar_is_warned_once_naming_its_host_and_never_its_value(
    env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _seal_two_then(env, monkeypatch, "some-other-passphrase")
    sealed = [r["cookies"] for r in json.loads(_blob(env))["rules"]]
    with database.connection(env) as conn, caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
        loaded = sf.load(conn)
        sf.load(conn)
    assert [r["cookies"] for r in loaded["rules"]] == ["", "", ""]
    messages = [r.getMessage() for r in caplog.records if r.name == "app.secrets_crypto"]
    assert len(messages) == 2
    assert "a.example" in messages[0] and "b.example" in messages[1]
    assert not any(value in caplog.text for value in [*sealed[:2], "a=1", "b=2"])
