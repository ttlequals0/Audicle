from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.culvert import control
from app.main import create_app
from app.services import auth, feeds, runtime_settings, secrets_crypto, setup, setup_token, voices
from fastapi.testclient import TestClient

PW = "first-password"
STATE = "/api/v1/setup/state"


@pytest.fixture
def open_env(env: Path) -> Path:
    setup_token._announced.clear()
    database.run_migrations(env)
    return env


def _client(peer: str = "127.0.0.1", host: str = "localhost") -> TestClient:
    return TestClient(create_app(), base_url=f"http://{host}", client=(peer, 50000))


def _login(client: TestClient) -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"password": PW})
    return {"X-CSRF-Token": res.json()["csrf_token"]}


def test_state_is_public_before_a_password_and_shapes_the_response(open_env: Path) -> None:
    with _client() as client:
        body = client.get(STATE).json()
    assert set(body) == {
        "complete",
        "password_set",
        "token_required",
        "steps",
        "is_mac_app",
        "crypto_ready",
        "key_source",
    }
    assert set(body["steps"]) == {"password", "ai_provider", "voice", "feed", "feed_access"}
    assert body["password_set"] is False
    assert body["complete"] is False
    assert body["is_mac_app"] is False


def test_state_requires_a_session_once_a_password_exists(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client() as client:
        assert client.get(STATE).status_code == 401
        client.post("/api/v1/auth/login", json={"password": PW})
        assert client.get(STATE).status_code == 200


@pytest.mark.parametrize(
    ("peer", "host", "headers", "expected"),
    [
        ("127.0.0.1", "localhost", {}, False),
        ("192.168.1.20", "localhost", {}, False),
        ("127.0.0.1", "localhost", {"X-Forwarded-For": "1.2.3.4"}, True),
        ("203.0.113.9", "audicle.example.test", {}, True),
    ],
)
def test_token_required_reflects_the_caller(open_env, peer, host, headers, expected) -> None:
    with _client(peer, host) as client:
        body = client.get(STATE, headers=headers).json()
    assert body["token_required"] is expected


def test_state_never_contains_the_token(open_env: Path) -> None:
    with _client("203.0.113.9", "audicle.example.test") as client:
        with database.connection(open_env) as conn:
            stored = setup_token.effective_token(conn, get_settings())[0]
        assert stored and stored not in client.get(STATE).text


def test_mac_app_flag_is_reported(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_MAC_APP", "1")
    get_settings.cache_clear()
    with _client() as client:
        assert client.get(STATE).json()["is_mac_app"] is True
        assert client.get("/api/v1/auth/status").json()["is_mac_app"] is True


def test_upgraded_install_with_a_password_is_complete(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client() as client:
        _login(client)
        body = client.get(STATE).json()
    assert body["complete"] is True
    assert body["password_set"] is True


def test_open_mode_install_is_not_complete_and_still_open(open_env: Path) -> None:
    with _client() as client:
        assert client.get(STATE).json()["complete"] is False
        assert client.get("/api/v1/settings").status_code == 200


def test_fresh_install_stays_open_until_complete(open_env: Path) -> None:
    with _client() as client:
        first = client.put("/api/v1/auth/password", json={"new_password": PW})
        assert first.status_code == 200
        headers = {"X-CSRF-Token": first.json()["csrf_token"]}
        body = client.get(STATE).json()
        assert body["password_set"] is True
        assert body["complete"] is False
        done = client.post("/api/v1/setup/complete", headers=headers)
        assert done.status_code == 200
        assert done.json()["complete"] is True
        again = client.post("/api/v1/setup/complete", headers=headers)
        assert again.json()["complete"] is True
        assert client.get(STATE).json()["complete"] is True


def test_writes_need_a_session_and_csrf_once_a_password_exists(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client() as client:
        assert client.post("/api/v1/setup/complete").status_code == 401
        assert client.put("/api/v1/setup/feed-access", json={"choice": "culvert"}).status_code == 401
        _login(client)
        assert client.post("/api/v1/setup/complete").status_code == 403
        assert client.put("/api/v1/setup/feed-access", json={"choice": "culvert"}).status_code == 403


def test_password_step_flips_with_the_password(open_env: Path) -> None:
    with _client() as client:
        assert client.get(STATE).json()["steps"]["password"] is False
        client.put("/api/v1/auth/password", json={"new_password": PW})
        assert client.get(STATE).json()["steps"]["password"] is True


@pytest.mark.parametrize(
    ("env_values", "expected"),
    [
        ({}, True),
        ({"LLM_MODEL": ""}, False),
        ({"OPENAI_BASE_URL": ""}, False),
        ({"LLM_PROVIDER": "anthropic"}, False),
        ({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"}, True),
        ({"LLM_PROVIDER": "openrouter"}, False),
        ({"LLM_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "k"}, True),
        ({"LLM_PROVIDER": "ollama"}, True),
    ],
)
def test_ai_provider_step(open_env: Path, monkeypatch, env_values, expected) -> None:
    for key, value in env_values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with _client() as client:
        assert client.get(STATE).json()["steps"]["ai_provider"] is expected


def test_ai_provider_step_follows_saved_settings(open_env: Path) -> None:
    with _client() as client:
        assert client.get(STATE).json()["steps"]["ai_provider"] is True
        with database.connection(open_env) as conn:
            runtime_settings.set_value(conn, "LLM_MODEL", "")
        assert client.get(STATE).json()["steps"]["ai_provider"] is False


def test_voice_step(open_env: Path, monkeypatch) -> None:
    monkeypatch.setattr(voices, "filled_slots", lambda: [])
    with _client() as client:
        assert client.get(STATE).json()["steps"]["voice"] is False
        monkeypatch.setattr(voices, "filled_slots", lambda: [2])
        assert client.get(STATE).json()["steps"]["voice"] is True


def test_voice_step_is_true_for_the_remote_tts_backend(open_env: Path, monkeypatch) -> None:
    monkeypatch.setattr(voices, "filled_slots", lambda: [])
    monkeypatch.setenv("TTS_BACKEND", "openai-api")
    monkeypatch.setenv("TTS_API_BASE_URL", "http://tts.test/v1")
    get_settings.cache_clear()
    with _client() as client:
        assert client.get(STATE).json()["steps"]["voice"] is True


def test_feed_step_follows_the_default_feed(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        default = feeds.get_default(conn)
        feeds.update(conn, default.id, {"title": "Audicle", "author": ""})
        conn.commit()
        feed_id = default.id
    with _client() as client:
        assert client.get(STATE).json()["steps"]["feed"] is False
        with database.connection(open_env) as conn:
            feeds.update(conn, feed_id, {"author": "Someone"})
            conn.commit()
        assert client.get(STATE).json()["steps"]["feed"] is True
        with database.connection(open_env) as conn:
            feeds.update(conn, feed_id, {"title": "My Reads", "author": ""})
            conn.commit()
        assert client.get(STATE).json()["steps"]["feed"] is True


def test_feed_access_choice(open_env: Path) -> None:
    with _client() as client:
        assert client.get(STATE).json()["steps"]["feed_access"] is False
        for choice in ("culvert", "own_address", "local_only"):
            res = client.put("/api/v1/setup/feed-access", json={"choice": choice})
            assert res.status_code == 200
            assert res.json()["steps"]["feed_access"] is True
    with database.connection(open_env) as conn:
        assert conn.execute(
            "SELECT value FROM settings WHERE key = ?", (setup.FEED_ACCESS_KEY,)
        ).fetchone()["value"] == "local_only"


def test_state_reports_the_generated_key_without_its_material(open_env: Path) -> None:
    with _client() as client:
        res = client.get(STATE)
    body = res.json()
    assert (body["crypto_ready"], body["key_source"]) == (True, "generated")
    assert (open_env / ".encryption_key").read_text().strip() not in res.text


def test_state_reports_no_key(open_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secrets_crypto, "ensure_generated_key", lambda _conn: False)
    with _client() as client:
        body = client.get(STATE).json()
    assert (body["crypto_ready"], body["key_source"]) == (False, "none")


def test_culvert_choice_without_a_key_is_refused_and_stores_nothing(
    open_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secrets_crypto, "ensure_generated_key", lambda _conn: False)
    with _client() as client:
        res = client.put("/api/v1/setup/feed-access", json={"choice": "culvert"})
        assert res.status_code == 409
        assert res.json()["details"] == {"code": "crypto_unavailable"}
        assert client.get(STATE).json()["steps"]["feed_access"] is False
        assert client.get("/api/v1/culvert").json()["enabled"] is False
        assert client.put("/api/v1/setup/feed-access", json={"choice": "local_only"}).status_code == 200


def test_culvert_choice_turns_culvert_on(open_env: Path) -> None:
    with _client() as client:
        res = client.put("/api/v1/setup/feed-access", json={"choice": "culvert"})
        assert res.status_code == 200
        assert res.json()["steps"]["feed_access"] is True
        assert client.get("/api/v1/culvert").json()["enabled"] is True


def test_other_choice_turns_culvert_off(open_env: Path) -> None:
    with _client() as client:
        assert client.put("/api/v1/culvert", json={"enabled": True}).status_code == 200
        assert client.put("/api/v1/setup/feed-access", json={"choice": "local_only"}).status_code == 200
        assert client.get("/api/v1/culvert").json()["enabled"] is False


def test_choice_not_stored_when_the_culvert_update_fails(open_env: Path, monkeypatch) -> None:
    async def boom(_settings, **_kw) -> None:
        raise RuntimeError("update failed")

    monkeypatch.setattr(control, "update", boom)
    with _client() as client:
        with pytest.raises(RuntimeError):
            client.put("/api/v1/setup/feed-access", json={"choice": "local_only"})
        assert client.get(STATE).json()["steps"]["feed_access"] is False


def test_culvert_choice_with_an_invalid_relay_url_stores_nothing(
    open_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CULVERT_SERVER_URL", "http://relay.example.test/path")
    get_settings.cache_clear()
    with _client() as client:
        res = client.put("/api/v1/setup/feed-access", json={"choice": "culvert"})
        assert res.status_code == 400
        assert "https URL" in res.json()["error"]
        assert client.get(STATE).json()["steps"]["feed_access"] is False


def test_update_to_off_while_off_changes_nothing(open_env: Path) -> None:
    asyncio.run(control.update(get_settings(), enabled=False))
    with database.connection(open_env) as conn:
        assert conn.execute("SELECT 1 FROM settings WHERE key = 'CULVERT_ENABLED'").fetchone() is None


@pytest.mark.parametrize("body", [{"choice": "elsewhere"}, {"choice": ""}, {}, {"choice": "culvert", "x": 1}])
def test_feed_access_rejects_bad_input(open_env: Path, body) -> None:
    with _client() as client:
        assert client.put("/api/v1/setup/feed-access", json=body).status_code == 400
        assert client.get(STATE).json()["steps"]["feed_access"] is False


def test_open_mode_can_finish_setup_without_a_password(open_env: Path) -> None:
    with _client() as client:
        assert client.get("/api/v1/auth/status").json()["setup_complete"] is False
        done = client.post("/api/v1/setup/complete")
        assert done.status_code == 200
        body = done.json()
        assert body["complete"] is True
        assert body["password_set"] is False
        assert client.get(STATE).json()["complete"] is True
        assert client.get("/api/v1/auth/status").json()["setup_complete"] is True


def test_auth_status_setup_complete_follows_the_marker(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client() as client:
        _login(client)
        assert client.get("/api/v1/auth/status").json()["setup_complete"] is True
