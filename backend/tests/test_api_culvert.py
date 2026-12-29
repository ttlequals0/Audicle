from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.culvert import identity, status
from app.culvert.slug import slug_hash
from app.culvert.state import settings_db
from app.main import create_app
from app.services import feeds, runtime_settings
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

API = "/api/v1"
CULVERT = f"{API}/culvert"
DEFAULT_URL = "https://culvert.minuspod.app"

_ROUTES = [
    ("GET", CULVERT, None),
    ("PUT", CULVERT, {"enabled": True}),
    ("POST", f"{CULVERT}/rotate", None),
    ("POST", f"{CULVERT}/reset?confirm=true", None),
]


@pytest.fixture(autouse=True)
def _keyed(request: pytest.FixtureRequest, env: Path) -> None:
    """Culvert needs secret encryption; tests that exercise its absence ask for ``unkeyed``."""
    if "unkeyed" not in request.fixturenames:
        request.getfixturevalue("encrypted")


@pytest.fixture
def unkeyed() -> None:
    """Marker: leave encryption unset."""


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _enable(client: TestClient, **body) -> dict:
    response = client.put(CULVERT, json={"enabled": True, **body})
    assert response.status_code == 200, response.text
    return response.json()


def _ident() -> identity.Identity:
    result = identity.load_identity(settings_db(get_settings()))
    assert result.state is identity.IdentityState.OK
    return result.identity


def _default_id(client: TestClient) -> str:
    return client.get(f"{API}/feeds").json()[0]["id"]


def _make_feed(client: TestClient, title: str = "Second Show", **fields) -> dict:
    response = client.post(f"{API}/feeds", json={"title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def _connected() -> None:
    db = settings_db(get_settings())
    snapshot = status.Snapshot(status.State.CONNECTED, None, status.utc_now_iso(), 30)
    status.StatusPublisher(db).publish(snapshot, status.fingerprint(_ident()))


@pytest.mark.parametrize(("method", "url", "body"), _ROUTES)
def test_culvert_routes_require_a_session(locked: TestClient, method, url, body) -> None:
    assert locked.request(method, url, json=body).status_code == 401


@pytest.mark.parametrize(
    ("method", "url", "body"), [route for route in _ROUTES if route[0] != "GET"]
)
def test_culvert_mutations_require_csrf(locked: TestClient, method, url, body) -> None:
    locked.post(f"{API}/auth/login", json={"password": "s3cret-pass"})
    assert locked.request(method, url, json=body).status_code == 403


def test_get_when_off_has_the_documented_shape(env: Path) -> None:
    with _client(env) as client:
        body = client.get(CULVERT).json()
    assert set(body) == {
        "enabled",
        "server_url",
        "default_server_url",
        "status",
        "rotation",
        "identity_exists",
        "crypto_ready",
        "feed_auth_enabled",
    }
    assert body["crypto_ready"] is True
    assert body["enabled"] is False
    assert body["server_url"] == body["default_server_url"] == DEFAULT_URL
    assert body["identity_exists"] is False
    assert body["rotation"] is None
    assert body["status"]["state"] == "disabled"


def test_enable_creates_the_identity_and_applies_the_auth_rule(env: Path) -> None:
    with _client(env) as client:
        second = _make_feed(client)
        client.put(f"{API}/feeds/{second['id']}/auth", json={"enabled": False})
        conn = database.connect(database.db_path(env))
        assert feeds.get(conn, second["id"]).auth_enabled is False
        assert client.get(f"{API}/feeds/{_default_id(client)}").json()["auth_enabled"] is False

        body = _enable(client)
        again = client.get(CULVERT).json()

        default = feeds.get_default(conn)
        assert default.auth_enabled is True and len(default.auth_key) == 64
        assert feeds.get(conn, second["id"]).auth_enabled is None  # back to inherit
        conn.close()
    assert body["enabled"] is True and body["identity_exists"] is True
    assert body["feed_auth_enabled"] is True
    assert body["feed_auth_turned_on"] is True
    assert body["status"]["state"] in {"unknown", "connecting"}  # no worker in API tests
    assert again == {k: v for k, v in body.items() if k != "feed_auth_turned_on"}


def test_enable_keeps_an_existing_key(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        key = client.put(f"{API}/feeds/{default_id}/auth", json={"enabled": True}).json()["key"]
        client.put(f"{API}/feeds/{default_id}/auth", json={"enabled": False})
        _enable(client)
        assert client.get(f"{API}/feed-auth").json()["key"] == key


def _turn_off_paths(client: TestClient, feed_id: str, default_id: str) -> dict[str, int]:
    return {
        "patch": client.patch(f"{API}/feeds/{feed_id}", json={"auth_enabled": False}).status_code,
        "per_feed": client.put(f"{API}/feeds/{feed_id}/auth", json={"enabled": False}).status_code,
        "legacy": client.post(f"{API}/feed-auth", json={"enabled": False}).status_code,
        "settings": client.put(f"{API}/settings", json={"FEED_AUTH_ENABLED": False}).status_code,
        "reset_default": client.patch(
            f"{API}/feeds/{default_id}", json={"auth_enabled": None}
        ).status_code,
        "create": client.post(
            f"{API}/feeds", json={"title": "Open", "auth_enabled": False}
        ).status_code,
    }


def test_auth_cannot_be_turned_off_while_culvert_is_on(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        _enable(client)

        refused = _turn_off_paths(client, feed["id"], default_id)
        # the generic settings route never writes the auth keys at all
        assert refused.pop("settings") == 400
        assert refused == dict.fromkeys(refused, 409)
        detail = client.put(f"{API}/feeds/{feed['id']}/auth", json={"enabled": False}).json()
        assert "Culvert" in detail["error"]
        # nothing changed, and turning auth on or leaving it alone still works
        assert client.get(f"{API}/feed-auth").json()["enabled"] is True
        assert client.patch(f"{API}/feeds/{feed['id']}", json={"author": "x"}).status_code == 200
        assert (
            client.put(f"{API}/feeds/{feed['id']}/auth", json={"enabled": True}).status_code == 200
        )

        assert client.put(CULVERT, json={"enabled": False}).status_code == 200
        assert client.get(f"{API}/feed-auth").json()["enabled"] is True  # off keeps auth on
        assert (
            client.put(f"{API}/feeds/{feed['id']}/auth", json={"enabled": False}).status_code == 200
        )
        assert (
            client.patch(f"{API}/feeds/{feed['id']}", json={"auth_enabled": False}).status_code
            == 200
        )
        assert client.post(f"{API}/feed-auth", json={"enabled": False}).status_code == 200
        assert (
            client.patch(f"{API}/feeds/{default_id}", json={"auth_enabled": None}).status_code
            == 200
        )
        assert (
            client.post(f"{API}/feeds", json={"title": "Open", "auth_enabled": False}).status_code
            == 201
        )


def test_resetting_default_auth_to_follow_env_is_allowed_when_env_is_on(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FEED_AUTH_ENABLED", "true")
    get_settings.cache_clear()
    with _client(env) as client:
        _enable(client)
        default_id = _default_id(client)
        assert (
            client.patch(f"{API}/feeds/{default_id}", json={"auth_enabled": None}).status_code
            == 200
        )


def test_server_url_change_rotates_the_identity(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        before = _ident()
        same = client.put(CULVERT, json={"server_url": f"{DEFAULT_URL}/"}).json()
        assert _ident() == before and same["identity_exists"] is True

        moved = client.put(
            CULVERT, json={"server_url": "https://relay.example.test", "confirm": True}
        ).json()
        after = _ident()
    assert moved["server_url"] == "https://relay.example.test"
    assert after.route_token != before.route_token
    assert after.slug_key != before.slug_key


def test_server_url_change_while_off_rotates_and_keeps_it_off(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        before = _ident()
        client.put(CULVERT, json={"enabled": False})
        assert _ident() == before  # turning off keeps the identity
        body = client.put(
            CULVERT, json={"server_url": "https://relay.example.test", "confirm": True}
        ).json()
    assert body["enabled"] is False
    assert _ident().route_token != before.route_token


@pytest.mark.parametrize(
    "url",
    [
        "http://relay.example.test",
        "https://relay.example.test/path",
        "relay.example.test",
        "https://",
        "https://user:pw@relay.example.test",
        "",
    ],
)
def test_bad_server_url_is_rejected(env: Path, url: str) -> None:
    with _client(env) as client:
        assert client.put(CULVERT, json={"server_url": url}).status_code == 400
        assert client.get(CULVERT).json()["server_url"] == DEFAULT_URL


def test_rotate_needs_a_connection_then_reports_busy(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        refused = client.post(f"{CULVERT}/rotate")
        assert refused.status_code == 409 and "connected" in refused.json()["error"]
        _connected()
        accepted = client.post(f"{CULVERT}/rotate")
        assert accepted.status_code == 202
        assert accepted.json()["rotation"]["status"] == "pending"
        busy = client.post(f"{CULVERT}/rotate")
        assert busy.status_code == 409 and "progress" in busy.json()["error"]


def test_reset_needs_confirm_and_changes_the_address(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        before = _ident()
        assert client.post(f"{CULVERT}/reset").status_code == 400
        assert client.post(f"{CULVERT}/reset?confirm=false").status_code == 400
        assert _ident() == before
        body = client.post(f"{CULVERT}/reset?confirm=true").json()
    after = _ident()
    assert after.route_token != before.route_token
    assert after.route_token not in json.dumps(body)


def test_remote_feed_url_uses_the_slug_hash_and_the_feeds_own_key(env: Path) -> None:
    with _client(env) as client:
        second = _make_feed(client)
        assert all(row["remote_feed_url"] is None for row in client.get(f"{API}/feeds").json())
        _enable(client)
        ident = _ident()
        rows = client.get(f"{API}/feeds").json()
        keys = {
            row["id"]: client.get(f"{API}/feeds/{row['id']}/auth").json()["key"] for row in rows
        }
        single = client.get(f"{API}/feeds/{second['id']}").json()

        assert len({keys[row["id"]] for row in rows}) == 2
        for row in rows:
            expected = (
                f"{DEFAULT_URL}/r/{ident.route_token}/rss/"
                f"{slug_hash(ident.slug_key, row['slug'])}.xml"
            )
            assert row["remote_feed_url"] == f"{expected}?key={keys[row['id']]}"
        assert single["remote_feed_url"] == next(
            row["remote_feed_url"] for row in rows if row["id"] == second["id"]
        )
        assert second["slug"] not in single["remote_feed_url"]

        client.put(CULVERT, json={"enabled": False})
        assert client.get(f"{API}/feeds/{second['id']}").json()["remote_feed_url"] is None


def test_secrets_never_appear_in_any_response(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        _enable(client)
        _connected()
        ident = _ident()
        secrets = {ident.instance_secret, ident.slug_key}
        responses = [
            client.get(CULVERT),
            client.put(CULVERT, json={"enabled": True}),
            client.post(f"{CULVERT}/rotate"),
            client.get(f"{API}/feeds"),
            client.get(f"{API}/feeds/{feed['id']}"),
            client.get(f"{API}/settings"),
            client.get(f"{API}/feed-auth"),
            client.get(f"{API}/status"),
        ]
        for response in responses:
            assert response.status_code < 500
            for secret in secrets:
                assert secret not in response.text
        assert ident.route_token not in responses[0].text
        pending = identity.begin_rotation(settings_db(get_settings()))
        for response in (client.get(CULVERT), client.get(f"{API}/settings")):
            assert pending not in response.text


def test_generic_settings_api_cannot_read_or_write_culvert_rows(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        ident = _ident()
        body = client.get(f"{API}/settings").json()
        text = client.get(f"{API}/settings").text
        for value in (ident.route_token, ident.instance_secret, ident.slug_key):
            assert value not in text
        assert not any(key.startswith("culvert_") for key in body["allowlist"])
        assert not any(key.startswith("culvert_") for key in body["values"])
        for key in (*identity.IDENTITY_KEYS, status.STATUS_SETTING, status.ROTATE_SETTING):
            put = client.put(f"{API}/settings", json={key: "x" * 64})
            assert put.status_code == 400
            assert _ident() == ident
        for payload in (
            {"CULVERT_ENABLED": False},
            {"CULVERT_SERVER_URL": "https://x.example.test"},
        ):
            assert client.put(f"{API}/settings", json=payload).status_code == 400
        assert client.get(CULVERT).json()["enabled"] is True


def test_server_url_change_needs_confirm_when_an_identity_exists(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        before = _ident()
        refused = client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        assert refused.status_code == 409
        assert "remote URL" in refused.json()["error"] and "confirm" in refused.json()["error"]
        assert refused.json()["details"] == {"code": "relay_address_exists"}
        refused = client.put(
            CULVERT, json={"server_url": "https://relay.example.test", "confirm": False}
        )
        assert refused.status_code == 409
        assert _ident() == before
        assert client.get(CULVERT).json()["server_url"] == DEFAULT_URL


def test_server_url_change_needs_no_confirm_without_identity_or_for_same_url(env: Path) -> None:
    with _client(env) as client:
        moved = client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        assert moved.status_code == 200 and moved.json()["identity_exists"] is False
        _enable(client)
        before = _ident()
        same = client.put(CULVERT, json={"server_url": "https://relay.example.test/"})
        assert same.status_code == 200
        assert _ident() == before


@pytest.mark.parametrize(
    "variant", ["https://RELAY.example.test", "https://relay.example.test:443", "https://relay.example.test/"]
)
def test_a_case_or_default_port_difference_is_not_a_move(env: Path, variant: str) -> None:
    with _client(env) as client:
        client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        _enable(client)
        before = _ident()
        same = client.put(CULVERT, json={"server_url": variant})
        assert same.status_code == 200 and _ident() == before


def test_a_failed_settings_write_leaves_the_address_unchanged(env: Path, monkeypatch) -> None:
    with _client(env) as client:
        _enable(client)
        before = _ident()

        def boom(*args, **kwargs):
            raise RuntimeError("write failed")

        monkeypatch.setattr(runtime_settings, "apply", boom)
        with pytest.raises(RuntimeError):
            client.put(CULVERT, json={"server_url": "https://relay.example.test", "confirm": True})
        assert _ident() == before


BAD_URL = "http://relay.example.test/path"


def _bad_env_client(env: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CULVERT_SERVER_URL", BAD_URL)
    get_settings.cache_clear()
    return _client(env)


def test_enabling_with_an_invalid_current_url_is_refused_and_the_app_keeps_serving(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _bad_env_client(env, monkeypatch) as client:
        refused = client.put(CULVERT, json={"enabled": True})
        assert refused.status_code == 400 and "https URL" in refused.json()["error"]
        state = client.get(CULVERT)
        assert state.status_code == 200 and state.json()["enabled"] is False
        assert not identity.identity_exists(settings_db(get_settings()))
        assert client.get("/health/live").status_code == 200


def test_enabling_with_a_valid_url_in_the_same_request_stores_it(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _bad_env_client(env, monkeypatch) as client:
        done = client.put(CULVERT, json={"enabled": True, "server_url": "https://relay.example.test"})
        assert done.status_code == 200
        assert done.json()["enabled"] is True and done.json()["server_url"] == "https://relay.example.test"


def test_a_case_only_change_is_stored_without_reset_or_confirm(env: Path) -> None:
    with _client(env) as client:
        client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        _enable(client)
        before = _ident()
        done = client.put(CULVERT, json={"server_url": "https://RELAY.example.test"})
        assert done.status_code == 200 and done.json()["server_url"] == "https://RELAY.example.test"
        assert _ident() == before


def test_the_backstop_rolls_back_a_state_the_app_cannot_load(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.culvert import control as culvert_api

    with _bad_env_client(env, monkeypatch) as client:
        monkeypatch.setattr(culvert_api, "valid_setting_url", lambda value: True)
        refused = client.put(CULVERT, json={"enabled": True})
        assert refused.status_code == 400 and "https URL" in refused.json()["error"]
        assert client.get(CULVERT).json()["enabled"] is False
        assert not identity.identity_exists(settings_db(get_settings()))


def test_the_backstop_names_an_unrelated_failing_setting(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Model(BaseModel):
        UPLOAD_MAX_MB: int

    try:
        Model(UPLOAD_MAX_MB="not-a-number")
    except ValidationError as exc:
        failure = exc

    real = runtime_settings.validated_overlay

    def fail(settings, stored):
        if "CULVERT_ENABLED" in stored:
            raise failure
        return real(settings, stored)

    client = _client(env)
    monkeypatch.setattr(runtime_settings, "validated_overlay", fail)
    refused = client.put(CULVERT, json={"enabled": True})
    assert refused.status_code == 400
    detail = refused.json()["error"]
    assert "UPLOAD_MAX_MB" in detail and "https URL" not in detail and "not-a-number" not in detail


def test_the_generic_settings_route_cannot_write_the_culvert_keys(env: Path) -> None:
    with _client(env) as client:
        for key, value in (("CULVERT_ENABLED", True), ("CULVERT_SERVER_URL", "https://relay.example.test")):
            assert client.put(f"{API}/settings", json={key: value}).status_code == 400


def test_an_enabled_environment_with_a_bad_url_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    with pytest.raises(ValueError, match="CULVERT_SERVER_URL must be an https URL"):
        Settings(CULVERT_ENABLED=True, CULVERT_SERVER_URL=BAD_URL)


def test_replacing_an_unreadable_url_with_an_identity_needs_confirm(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _bad_env_client(env, monkeypatch) as client:
        identity.ensure_identity(settings_db(get_settings()))
        before = _ident()
        refused = client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        assert refused.status_code == 409 and "confirm" in refused.json()["error"]
        assert _ident() == before
        assert client.get(CULVERT).json()["server_url"] == BAD_URL

        done = client.put(CULVERT, json={"server_url": "https://relay.example.test", "confirm": True})
        assert done.status_code == 200 and done.json()["server_url"] == "https://relay.example.test"
        assert _ident().route_token != before.route_token


def test_replacing_an_unreadable_url_without_an_identity_needs_no_confirm(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _bad_env_client(env, monkeypatch) as client:
        done = client.put(CULVERT, json={"server_url": "https://relay.example.test"})
        assert done.status_code == 200 and done.json()["server_url"] == "https://relay.example.test"


_CRYPTO_DETAIL = "Secret encryption must be set up before Culvert can store its address."


def test_enabling_without_encryption_is_refused_and_changes_nothing(env: Path, unkeyed: None) -> None:
    client = _client(env)
    assert client.get(CULVERT).json()["crypto_ready"] is False
    refused = client.put(CULVERT, json={"enabled": True})
    assert refused.status_code == 409 and refused.json()["error"] == _CRYPTO_DETAIL
    body = client.get(CULVERT).json()
    assert body["enabled"] is False and body["identity_exists"] is False
    assert not identity.identity_exists(settings_db(get_settings()))


def test_changing_server_and_reset_without_encryption_are_refused(env: Path, unkeyed: None) -> None:
    client = _client(env)
    db = settings_db(get_settings())
    for key in identity.IDENTITY_KEYS:
        db.set_setting(key, "a" * 64)
    moved = client.put(CULVERT, json={"server_url": "https://relay.example.test", "confirm": True})
    reset = client.post(f"{CULVERT}/reset?confirm=true")
    assert moved.status_code == reset.status_code == 409
    assert moved.json()["error"] == reset.json()["error"] == _CRYPTO_DETAIL
    assert {key: db.get_setting(key) for key in identity.IDENTITY_KEYS} == dict.fromkeys(identity.IDENTITY_KEYS, "a" * 64)


def test_disabling_works_without_encryption(env: Path, unkeyed: None) -> None:
    client = _client(env)
    assert client.put(CULVERT, json={"enabled": False}).status_code == 200


def test_the_identity_is_stored_encrypted_through_the_api(env: Path) -> None:
    client = _client(env)
    assert _enable(client)["crypto_ready"] is True
    db = settings_db(get_settings())
    assert all(db.get_setting(key).startswith("enc:v1:") for key in identity.IDENTITY_KEYS)


_HEX64 = re.compile(r"[0-9a-f]{64}")


def test_no_response_has_a_remote_base_or_a_64_hex_token(env: Path) -> None:
    with _client(env) as client:
        _enable(client)
        _connected()
        ident = _ident()
        bodies = [
            client.get(CULVERT).json(),
            client.put(CULVERT, json={"enabled": True}).json(),
            client.post(f"{CULVERT}/rotate").json(),
            client.post(f"{CULVERT}/reset?confirm=true").json(),
        ]
    for body in bodies:
        text = json.dumps(body)
        assert "remote_base" not in body
        assert _HEX64.search(text) is None
        assert ident.route_token not in text and ident.slug_key not in text


def test_put_reports_when_feed_keys_were_turned_on(env: Path) -> None:
    with _client(env) as client:
        first = client.put(CULVERT, json={"enabled": True}).json()
        again = client.put(CULVERT, json={"enabled": True}).json()
        off = client.put(CULVERT, json={"enabled": False}).json()
    assert first["feed_auth_turned_on"] is True
    assert again["feed_auth_turned_on"] is False
    assert off["feed_auth_turned_on"] is False
