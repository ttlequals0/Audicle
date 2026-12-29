from __future__ import annotations

import re
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import auth, runtime_settings
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

PASSWORD = "correct-horse"


def _set_password(env: Path, plaintext: str) -> None:
    conn = database.connect(database.db_path(env))
    try:
        auth.set_password(conn, plaintext)
    finally:
        conn.close()


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch, env: Path) -> dict[str, str]:
    """Password-protected mode: a bcrypt hash stored in the settings table."""

    monkeypatch.setenv("LOCKOUT_MAX_FAILED_ATTEMPTS", "3")
    monkeypatch.setenv("LOCKOUT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    database.run_migrations(env)
    _set_password(env, PASSWORD)
    return {"password": PASSWORD}


@pytest.fixture
def open_env(env: Path) -> Path:
    """Convenience mode: no password set, migrations applied."""

    database.run_migrations(env)
    return env


def _client() -> TestClient:
    return TestClient(create_app())


def _local_client() -> TestClient:
    """A direct loopback caller: the only kind that may set the first password without a token."""

    return TestClient(create_app(), base_url="http://localhost", client=("127.0.0.1", 50000))


def _enable_feed_auth(env: Path) -> None:
    conn = database.connect(database.db_path(env))
    try:
        runtime_settings.set_value(conn, "FEED_AUTH_KEY", "a" * 64)
        runtime_settings.set_value(conn, "FEED_AUTH_ENABLED", True)
    finally:
        conn.close()


def test_login_rate_limit_uses_config_value(monkeypatch: pytest.MonkeyPatch, env: Path) -> None:
    """LOGIN_RATE_LIMIT now drives the limiter: a 2/minute limit blocks the third
    attempt with 429 (the limiter fronts the route before the password check)."""

    monkeypatch.setenv("LOGIN_RATE_LIMIT", "2/minute")
    get_settings.cache_clear()
    database.run_migrations(env)
    _set_password(env, PASSWORD)
    with _client() as client:
        first = client.post("/api/v1/auth/login", json={"password": "wrong"})
        second = client.post("/api/v1/auth/login", json={"password": "wrong"})
        third = client.post("/api/v1/auth/login", json={"password": "wrong"})
    assert first.status_code == 401
    assert second.status_code == 401
    assert third.status_code == 429


def test_login_rate_limit_runtime_override_is_live(env: Path) -> None:
    database.run_migrations(env)
    _set_password(env, PASSWORD)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, "LOGIN_RATE_LIMIT", "1/minute")
    with _client() as client:
        first = client.post("/api/v1/auth/login", json={"password": "wrong"})
        second = client.post("/api/v1/auth/login", json={"password": "wrong"})
    assert first.status_code == 401
    assert second.status_code == 429


def test_runtime_proxy_and_lockout_settings_reach_auth_path(env: Path) -> None:
    database.run_migrations(env)
    _set_password(env, PASSWORD)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, "TRUST_PROXY_HEADERS", True)
        runtime_settings.set_value(conn, "TRUSTED_PROXY_HOPS", 1)
        runtime_settings.set_value(conn, "LOCKOUT_MAX_FAILED_ATTEMPTS", 1)
        runtime_settings.set_value(conn, "LOCKOUT_WINDOW_SECONDS", 120)
    with _client() as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        )
    assert response.status_code == 401
    with database.connection(env) as conn:
        row = conn.execute(
            "SELECT lockout_until FROM auth_lockout WHERE identifier = ?", ("203.0.113.9",)
        ).fetchone()
    assert row is not None and row["lockout_until"]


def test_ipv6_failures_in_one_slash_64_share_a_lockout_bucket(env: Path) -> None:
    database.run_migrations(env)
    _set_password(env, PASSWORD)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, "TRUST_PROXY_HEADERS", True)
        runtime_settings.set_value(conn, "TRUSTED_PROXY_HOPS", 1)
        runtime_settings.set_value(conn, "LOCKOUT_MAX_FAILED_ATTEMPTS", 5)
    with _client() as client:
        for addr in ("2001:db8:1:2::1", "2001:db8:1:2::2"):
            client.post(
                "/api/v1/auth/login",
                json={"password": "wrong"},
                headers={"X-Forwarded-For": addr},
            )
    with database.connection(env) as conn:
        rows = conn.execute("SELECT identifier, failed_attempts FROM auth_lockout").fetchall()
    assert [(r["identifier"], r["failed_attempts"]) for r in rows] == [("2001:db8:1:2::/64", 2)]


def test_runtime_cookie_policy_applies_to_new_session(env: Path) -> None:
    database.run_migrations(env)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, "SESSION_COOKIE_SECURE", False)
        runtime_settings.set_value(conn, "SESSION_COOKIE_MAX_AGE_SECONDS", 60)
    with _local_client() as client:
        response = client.put(
            "/api/v1/auth/password", json={"new_password": "fresh-password"}
        )
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(value for value in cookies if value.startswith("audicle_session="))
    csrf_cookie = next(value for value in cookies if value.startswith("audicle_csrf="))
    assert "Max-Age=60" in session_cookie
    assert "; secure" not in session_cookie.lower()
    assert "Max-Age=60" in csrf_cookie
    assert "; secure" not in csrf_cookie.lower()


def test_login_returns_200_and_csrf_token_on_success(auth_env) -> None:
    with _client() as client:
        response = client.post("/api/v1/auth/login", json=auth_env)
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["password_set"] is True
    assert isinstance(body["csrf_token"], str) and body["csrf_token"]
    cookies = {c.name for c in response.cookies.jar}
    assert "audicle_session" in cookies
    assert "audicle_csrf" in cookies


def test_validation_failure_omits_the_submitted_password(auth_env) -> None:
    with _client() as client:
        response = client.post("/api/v1/auth/login", json={"password": ["private-password"]})
    assert response.status_code == 400
    assert response.json()["details"]["errors"][0]["loc"] == ["body", "password"]
    assert "private-password" not in response.text


def test_login_returns_401_on_wrong_password(auth_env) -> None:
    with _client() as client:
        response = client.post("/api/v1/auth/login", json={"password": "wrong"})
    assert response.status_code == 401


def test_password_over_bcrypt_byte_limit_is_controlled(open_env) -> None:
    with _local_client() as client:
        response = client.put("/api/v1/auth/password", json={"new_password": "x" * 73})
    assert response.status_code == 400


def test_multibyte_password_uses_utf8_byte_limit(open_env) -> None:
    with _local_client() as client:
        response = client.put("/api/v1/auth/password", json={"new_password": "\u00e9" * 37})
    assert response.status_code == 400


def test_password_rotation_revokes_other_session(auth_env) -> None:
    _enable_feed_auth(get_settings().DATA_DIR)
    with _client() as first, _client() as second:
        first_login = first.post("/api/v1/auth/login", json=auth_env)
        second_login = second.post("/api/v1/auth/login", json=auth_env)
        response = first.put(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "replacement-password"},
            headers={"X-CSRF-Token": first_login.json()["csrf_token"]},
        )
        assert response.status_code == 200
        assert second_login.status_code == 200
        assert second.get("/api/v1/settings").status_code == 401
        assert second.get("/rss/test_feed.xml").status_code == 401


def test_revoke_all_sessions_revokes_every_cookie(auth_env) -> None:
    _enable_feed_auth(get_settings().DATA_DIR)
    with _client() as first, _client() as second:
        first_login = first.post("/api/v1/auth/login", json=auth_env)
        second_login = second.post("/api/v1/auth/login", json=auth_env)
        response = first.post(
            "/api/v1/auth/revoke-sessions",
            headers={"X-CSRF-Token": first_login.json()["csrf_token"]},
        )
        assert response.status_code == 200
        assert second_login.status_code == 200
        assert first.get("/api/v1/settings").status_code == 401
        assert second.get("/api/v1/settings").status_code == 401
        assert first.get("/rss/test_feed.xml").status_code == 401
        assert second.get("/rss/test_feed.xml").status_code == 401


def test_login_returns_423_after_lockout_threshold(auth_env) -> None:
    with _client() as client:
        for _ in range(3):
            client.post("/api/v1/auth/login", json={"password": "wrong"})
        response = client.post("/api/v1/auth/login", json=auth_env)
    assert response.status_code == 423
    assert "Account locked until " in response.text


def test_logout_clears_session(auth_env) -> None:
    with _client() as client:
        client.post("/api/v1/auth/login", json=auth_env)
        response = client.post("/api/v1/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"authenticated": False}


def test_status_when_logged_out(auth_env) -> None:
    with _client() as client:
        response = client.get("/api/v1/auth/status")
    body = response.json()
    assert body["password_set"] is True
    assert body["authenticated"] is False


def test_status_when_logged_in(auth_env) -> None:
    with _client() as client:
        client.post("/api/v1/auth/login", json=auth_env)
        response = client.get("/api/v1/auth/status")
    body = response.json()
    assert body["password_set"] is True
    assert body["authenticated"] is True
    assert body["csrf_token"]


def test_lockdown_gates_all_admin_routes_when_password_set(auth_env) -> None:
    """With a password set and no session, every /api/v1 route except the auth
    bootstrap is closed -- including the read-only job status that used to be
    open. The auth status endpoint stays reachable so the UI can bootstrap."""

    with _client() as client:
        assert client.get("/api/v1/status/job-xyz").status_code == 401
        assert client.get("/api/v1/jobs").status_code == 401
        assert client.get("/api/v1/episodes").status_code == 401
        assert client.get("/api/v1/auth/status").status_code == 200


def test_every_v1_get_route_is_gated_when_password_set(auth_env) -> None:
    """Default-closed guarantee: every GET under /api/v1 -- except the auth
    bootstrap and FastAPI's own docs/schema -- requires a session. Walks the
    live route table so a future router added outside the require_admin group
    fails here instead of silently shipping unauthenticated."""

    exempt = {
        "/api/v1/openapi.json",
        "/api/v1/docs",
        "/api/v1/docs/oauth2-redirect",
        "/api/v1/redoc",
        # Launcher-only: no session, gated by the launcher secret (covered in test_api_updates).
        "/api/v1/app/update",
    }
    app = create_app()
    get_paths = {
        route.path
        for route in iter_route_contexts(app.routes)
        if getattr(route, "path", "").startswith("/api/v1/")
        and "GET" in (getattr(route, "methods", None) or set())
        and not route.path.startswith("/api/v1/auth")
        and route.path not in exempt
    }
    assert get_paths, "no /api/v1 GET routes discovered -- introspection broke"
    with _client() as client:
        for path in get_paths:
            concrete = re.sub(r"\{[^}]+\}", "x", path)
            assert client.get(concrete).status_code == 401, f"{concrete} is not gated"


def test_lockdown_keeps_public_podcast_and_ops_routes_open(auth_env) -> None:
    """The feed, media, and health surfaces must stay public even with a
    password set, or podcast apps and probes break. A missing media file 404s
    (not 401), proving the route is reachable without a session."""

    with _client() as client:
        assert client.get("/rss/test_feed.xml").status_code == 200
        assert client.get("/health/live").status_code == 200
        assert client.get("/media/nope.mp3").status_code == 404


def test_status_convenience_mode_reports_authenticated(open_env) -> None:
    """No password set -> open convenience mode, authenticated reported true."""

    with _client() as client:
        response = client.get("/api/v1/auth/status")
    body = response.json()
    assert body["password_set"] is False
    assert body["authenticated"] is True


def test_login_returns_400_when_no_password_set(open_env) -> None:
    with _client() as client:
        response = client.post("/api/v1/auth/login", json={"password": "y"})
    assert response.status_code == 400


def test_set_password_first_time_in_convenience_mode(open_env: Path) -> None:
    """PUT /auth/password with no current_password sets the first password and
    logs the session in."""

    with _local_client() as client:
        response = client.put("/api/v1/auth/password", json={"new_password": "s3cret-pass"})
        assert response.status_code == 200
        body = response.json()
        assert body["password_set"] is True
        assert body["authenticated"] is True
        # The password now gates the API.
        status = client.get("/api/v1/auth/status").json()
        assert status["password_set"] is True


def test_set_password_rejects_short(open_env) -> None:
    with _local_client() as client:
        response = client.put("/api/v1/auth/password", json={"new_password": "short"})
    assert response.status_code == 400


def test_change_password_requires_current(auth_env) -> None:
    with _client() as client:
        login = client.post("/api/v1/auth/login", json=auth_env)
        token = login.json()["csrf_token"]
        # Missing current_password -> 400.
        missing = client.put(
            "/api/v1/auth/password",
            json={"new_password": "another-secret"},
            headers={"X-CSRF-Token": token},
        )
        assert missing.status_code == 400
        # Wrong current_password -> 401.
        wrong = client.put(
            "/api/v1/auth/password",
            json={"current_password": "nope", "new_password": "another-secret"},
            headers={"X-CSRF-Token": token},
        )
        assert wrong.status_code == 401
        # Correct current_password -> 200.
        ok = client.put(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "another-secret"},
            headers={"X-CSRF-Token": token},
        )
        assert ok.status_code == 200


def test_clear_password_reverts_to_convenience_mode(auth_env) -> None:
    with _client() as client:
        login = client.post("/api/v1/auth/login", json=auth_env)
        token = login.json()["csrf_token"]
        response = client.put(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": ""},
            headers={"X-CSRF-Token": token},
        )
        assert response.status_code == 200
        assert response.json()["password_set"] is False
        status = client.get("/api/v1/auth/status").json()
        assert status["password_set"] is False
        assert status["authenticated"] is True


def test_mutating_endpoint_rejects_unauthenticated_when_password_set(auth_env) -> None:
    with _client() as client:
        response = client.put("/api/v1/prompt", json={"prompt": "x" * 200})
    assert response.status_code == 401


def test_mutating_endpoint_rejects_without_csrf_after_login(auth_env) -> None:
    with _client() as client:
        client.post("/api/v1/auth/login", json=auth_env)
        response = client.put("/api/v1/prompt", json={"prompt": "x" * 200})
    assert response.status_code == 403


def test_mutating_endpoint_succeeds_with_session_and_csrf(auth_env) -> None:
    with _client() as client:
        login = client.post("/api/v1/auth/login", json=auth_env)
        token = login.json()["csrf_token"]
        response = client.put(
            "/api/v1/prompt",
            json={"prompt": "x" * 200},
            headers={"X-CSRF-Token": token},
        )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "method,url,body",
    [
        ("GET", "/api/v1/prompt", None),
        ("GET", "/api/v1/corrections", None),
        ("GET", "/api/v1/settings", None),
        ("GET", "/api/v1/episodes", None),
        ("GET", "/api/v1/jobs", None),
        ("PUT", "/api/v1/settings", {"FEED_TITLE": "x"}),
        ("PUT", "/api/v1/prompt", {"prompt": "x" * 200}),
        ("DELETE", "/api/v1/episodes/abc123", None),
        ("POST", "/api/v1/submit", {"url": "https://example.test/x"}),
        ("POST", "/api/v1/purge?confirm=true", None),
    ],
)
def test_admin_routes_require_session_when_password_set(auth_env, method, url, body) -> None:
    with _client() as client:
        response = client.request(method, url, json=body)
    assert response.status_code == 401, f"{method} {url} leaked without a session"


@pytest.mark.parametrize(
    "method,url,body",
    [
        ("PUT", "/api/v1/settings", {"FEED_TITLE": "x"}),
        ("PUT", "/api/v1/prompt", {"prompt": "x" * 200}),
        ("DELETE", "/api/v1/episodes/abc123", None),
        ("POST", "/api/v1/submit", {"url": "https://example.test/x"}),
        ("POST", "/api/v1/purge?confirm=true", None),
    ],
)
def test_admin_mutating_routes_require_csrf_after_login(auth_env, method, url, body) -> None:
    with _client() as client:
        client.post("/api/v1/auth/login", json=auth_env)
        response = client.request(method, url, json=body)
    assert response.status_code == 403, f"{method} {url} accepted without X-CSRF-Token"


def test_admin_get_route_is_allowed_with_session_no_csrf(auth_env) -> None:
    with _client() as client:
        client.post("/api/v1/auth/login", json=auth_env)
        response = client.get("/api/v1/prompt")
    assert response.status_code == 200


def test_mutating_endpoint_unrestricted_in_convenience_mode(open_env) -> None:
    """No password set: the operator can hit admin endpoints without login."""

    with _client() as client:
        response = client.put("/api/v1/prompt", json={"prompt": "x" * 200})
    assert response.status_code == 200
