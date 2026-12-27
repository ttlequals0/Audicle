"""One invalid stored rule is skipped for extraction, shown flagged in the editor, and never dropped by a save that carries it."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.core.masking import MASK_SENTINEL
from app.services import secrets_crypto
from app.services import settings_store as store
from app.services import source_fallbacks_store as sf

GOOD_A = {"id": "aa11", "host": "a.example", "proxy": "none", "custom_template": "", "cookies": ""}
BAD = {"id": "bb22", "host": "bad host", "proxy": "flaresolverr", "custom_template": "", "cookies": "secret=1"}
GOOD_C = {"id": "cc33", "host": "c.example", "proxy": "archive", "custom_template": "", "cookies": ""}


def _seed(env: Path) -> None:
    database.run_migrations(env)
    sf._invalid_warned.clear()
    with database.connection(env) as conn:
        store.set_(conn, "source_fallbacks", json.dumps({"rules": [GOOD_A, BAD, GOOD_C]}))


def _stored(env: Path) -> list[dict]:
    with database.connection(env) as conn:
        return json.loads(store.get(conn, "source_fallbacks"))["rules"]


def test_one_invalid_rule_leaves_the_others_for_extraction_and_warns_once_by_host(
    env: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _seed(env)
    with database.connection(env) as conn, caplog.at_level(logging.WARNING):
        first = sf.load(conn)
        sf.load(conn)
    assert [r["host"] for r in first["rules"]] == ["a.example", "c.example"]
    warnings = [r.getMessage() for r in caplog.records if "bad host" in r.getMessage()]
    assert len(warnings) == 1
    assert "secret=1" not in caplog.text


def test_the_view_returns_the_invalid_rule_flagged_with_its_reason(env: Path) -> None:
    _seed(env)
    with database.connection(env) as conn:
        rules = sf.load_view(conn)["rules"]
    assert [(r["host"], r["invalid"]) for r in rules] == [("a.example", False), ("bad host", True), ("c.example", False)]
    assert rules[1]["invalid_reason"] and rules[1]["cookies"] == MASK_SENTINEL and rules[1]["id"] == "bb22"
    assert rules[0]["invalid_reason"] == ""


def test_a_save_without_the_invalid_rule_is_the_only_way_it_goes(env: Path) -> None:
    _seed(env)
    with database.connection(env) as conn:
        view = sf.load_view(conn)["rules"]
        with pytest.raises(ValueError):
            sf.save(conn, {"min_chars": 4000, "rules": view})  # the editor sends the flagged rule back unchanged
    assert [r["id"] for r in _stored(env)] == ["aa11", "bb22", "cc33"]
    assert _stored(env)[1]["cookies"] == "secret=1"
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [view[0], view[2]]})  # the operator removed it
    assert [r["host"] for r in _stored(env)] == ["a.example", "c.example"]


def test_an_unreadable_jar_warns_once_even_when_its_rule_gets_an_id(
    env: Path, encrypted: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with database.connection(env) as conn:
        sf.save(conn, {"rules": [{"host": "a.example", "proxy": "flaresolverr", "cookies": "a=1"}]})
        blob = json.loads(store.get(conn, "source_fallbacks"))
        del blob["rules"][0]["id"]
        store.set_(conn, "source_fallbacks", json.dumps(blob))
    monkeypatch.setenv("AUDICLE_MASTER_PASSPHRASE", "some-other-passphrase")
    get_settings.cache_clear()
    secrets_crypto.reset_cache()
    with database.connection(env) as conn, caplog.at_level(logging.WARNING, logger="app.secrets_crypto"):
        sf.load(conn)
        sf.load_view(conn)  # assigns the id
        sf.load(conn)
    assert len([r for r in caplog.records if r.name == "app.secrets_crypto"]) == 1
