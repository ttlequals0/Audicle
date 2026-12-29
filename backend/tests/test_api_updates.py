from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import auth, pinned_fetch, update_check
from fastapi.testclient import TestClient

from tests.test_update_check import dmg, rel

UPDATES = "/api/v1/system/updates"
SETTINGS = "/api/v1/settings/update-check"
LAUNCHER = "/api/v1/app/update"
PW = "s3cret-pass"
SECRET = "launcher-secret-value"
HEADER = "X-Audicle-Launcher-Secret"


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    update_check._memo = None


class Fetch(list):
    """URLs requested; ``body`` is what the next fetch returns (or raises)."""

    body: str | Exception = ""


@pytest.fixture
def fetch(monkeypatch: pytest.MonkeyPatch) -> Fetch:
    calls = Fetch()
    calls.body = json.dumps([rel("v9.0.0", assets=[dmg("9.0.0")])])

    async def fake(url, settings, **kw):
        calls.append(url)
        if isinstance(calls.body, Exception):
            raise calls.body
        return calls.body

    monkeypatch.setattr(pinned_fetch, "get_text", fake)
    return calls


def _fail(fetch: Fetch) -> None:
    fetch.body = RuntimeError("secret internal detail")


def _client(env: Path, *, password: bool = False, peer: str = "127.0.0.1") -> TestClient:
    database.run_migrations(env)
    if password:
        with database.connection(env) as conn:
            auth.set_password(conn, PW)
    return TestClient(create_app(), client=(peer, 50000))


def _login(client: TestClient) -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"password": PW})
    return {"X-CSRF-Token": res.json()["csrf_token"]}


def test_routes_need_a_session_when_a_password_is_set(env: Path, fetch) -> None:
    client = _client(env, password=True)
    assert client.get(UPDATES).status_code == 401
    assert client.get(SETTINGS).status_code == 401
    assert client.put(SETTINGS, json={"enabled": False}).status_code == 401
    assert fetch == []


def test_status_payload(env: Path, fetch) -> None:
    client = _client(env, password=True)
    _login(client)
    res = client.get(UPDATES)
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"current", "stable", "edge", "channel", "update_available", "enabled"}
    assert body["update_available"] is True
    assert body["enabled"] is True
    assert body["stable"]["version"] == "9.0.0"
    assert "mac_download_url" not in body


def test_refresh_param_and_failure(env: Path, fetch) -> None:
    client = _client(env)
    assert client.get(UPDATES).status_code == 200
    assert len(fetch) == 1
    assert client.get(UPDATES + "?refresh=true").status_code == 200
    assert len(fetch) == 1  # throttled to one live fetch per 30 s


def test_failure_is_502_with_a_fixed_message(env: Path, fetch) -> None:
    _fail(fetch)
    res = _client(env).get(UPDATES)
    assert res.status_code == 502
    assert "Update check failed; GitHub may be unreachable" in res.text
    assert "secret internal detail" not in res.text


def test_rate_limit_is_sixty_per_hour(env: Path, fetch) -> None:
    client = _client(env)
    codes = [client.get(UPDATES).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60
    assert codes[60] == 429


def test_settings_get_put(env: Path, fetch) -> None:
    client = _client(env, password=True)
    headers = _login(client)
    assert client.get(SETTINGS).json() == {"enabled": True, "channel": "stable"}
    res = client.put(SETTINGS, json={"channel": "edge"}, headers=headers)
    assert res.json() == {"enabled": True, "channel": "edge"}
    res = client.put(SETTINGS, json={"enabled": False}, headers=headers)
    assert res.json() == {"enabled": False, "channel": "edge"}
    assert client.get(SETTINGS).json() == {"enabled": False, "channel": "edge"}
    res = client.put(SETTINGS, json={"enabled": True, "channel": "stable"}, headers=headers)
    assert res.json() == {"enabled": True, "channel": "stable"}


def test_settings_put_validation_and_csrf(env: Path, fetch) -> None:
    client = _client(env, password=True)
    headers = _login(client)
    res = client.put(SETTINGS, json={"channel": "nightly"}, headers=headers)
    assert res.status_code == 400
    assert "channel must be stable or edge" in res.text
    assert client.put(SETTINGS, json={"enabled": "maybe"}, headers=headers).status_code == 400
    assert client.put(SETTINGS, json={"enabled": False}).status_code == 403


def test_disabled_status_does_not_fetch(env: Path, fetch) -> None:
    client = _client(env)
    client.put(SETTINGS, json={"enabled": False})
    body = client.get(UPDATES).json()
    assert body["update_available"] is False
    assert body["enabled"] is False
    assert fetch == []


# Launcher route


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch, env: Path) -> None:
    monkeypatch.setenv("AUDICLE_MAC_APP", "1")
    monkeypatch.setenv("AUDICLE_APP_LAUNCHER_SECRET", SECRET)
    get_settings.cache_clear()


def test_launcher_route_is_404_off_the_mac(env: Path, fetch) -> None:
    res = _client(env).get(LAUNCHER, headers={HEADER: SECRET})
    assert res.status_code == 404
    assert "Not found" in res.text


def test_launcher_route_is_404_without_a_configured_secret(env: Path, fetch, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_MAC_APP", "1")
    get_settings.cache_clear()
    assert _client(env).get(LAUNCHER, headers={HEADER: SECRET}).status_code == 404


def test_launcher_route_needs_the_secret(env: Path, fetch, mac) -> None:
    client = _client(env)
    assert client.get(LAUNCHER).status_code == 403
    assert client.get(LAUNCHER, headers={HEADER: "wrong"}).status_code == 403
    assert fetch == []


def test_launcher_route_refuses_a_network_peer_even_with_the_secret(env: Path, fetch, mac) -> None:
    client = _client(env, peer="192.168.1.20")
    res = client.get(LAUNCHER, headers={HEADER: SECRET})
    assert res.status_code == 403
    assert "Forbidden" in res.text


def test_launcher_route_refuses_proxy_headers(env: Path, fetch, mac) -> None:
    client = _client(env)
    for extra in ({"X-Forwarded-For": "1.2.3.4"}, {"Forwarded": "for=1.2.3.4"}, {"Via": "1.1 p"}):
        res = client.get(LAUNCHER, headers={HEADER: SECRET, **extra})
        assert res.status_code == 403


def test_launcher_route_works_with_the_secret(env: Path, fetch, mac, caplog) -> None:
    client = _client(env, password=True)  # no session needed
    with caplog.at_level(logging.DEBUG):
        res = client.get(LAUNCHER, headers={HEADER: SECRET})
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert res.json() == {
        "update_available": True,
        "version": "9.0.0",
        "release_url": "https://github.com/ttlequals0/Audicle/releases/tag/v9.0.0",
        "mac_download_url": "https://github.com/ttlequals0/Audicle/releases/download/v9.0.0/Audicle-9.0.0-arm64.dmg",
    }
    assert SECRET not in res.text
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(dict(res.headers))


def test_launcher_route_without_a_dmg_is_not_available(env: Path, fetch, mac) -> None:
    fetch.body = json.dumps([rel("v9.0.0")])
    res = _client(env).get(LAUNCHER, headers={HEADER: SECRET})
    assert res.json() == {
        "update_available": False,
        "version": None,
        "release_url": None,
        "mac_download_url": None,
    }


def test_launcher_route_never_forces_and_502s_on_failure(env: Path, fetch, mac, caplog) -> None:
    client = _client(env)
    assert client.get(LAUNCHER + "?refresh=true", headers={HEADER: SECRET}).status_code == 200
    _fail(fetch)
    update_check._memo = None
    from app.services import settings_store

    with database.connection(env) as conn:
        settings_store.delete(conn, update_check.CACHE_KEY)
    update_check._memo = None
    with caplog.at_level(logging.DEBUG):
        res = client.get(LAUNCHER, headers={HEADER: SECRET})
    assert res.status_code == 502
    assert "Update check failed; GitHub may be unreachable" in res.text
    assert res.headers["cache-control"] == "no-store"
    assert SECRET not in res.text and SECRET not in caplog.text


def test_launcher_route_rate_limit(env: Path, fetch, mac) -> None:
    client = _client(env)
    codes = [client.get(LAUNCHER, headers={HEADER: SECRET}).status_code for _ in range(61)]
    assert codes[60] == 429
