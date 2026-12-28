from __future__ import annotations

import logging
from pathlib import Path

import pytest
from app.config import Settings, get_settings
from app.core import database
from app.main import create_app
from app.services import auth, runtime_settings, settings_store, setup_token
from fastapi.testclient import TestClient

PW = "first-password"
REMOTE = "203.0.113.9"
MARKERS = [
    "X-Forwarded-For",
    "Forwarded",
    "X-Forwarded-Proto",
    "X-Forwarded-Host",
    "X-Forwarded-Port",
    "X-Forwarded-Prefix",
    "X-Real-IP",
    "Via",
]
PEERS = {
    "loopback4": "127.0.0.1",
    "loopback6": "::1",
    "mapped-loopback": "::ffff:127.0.0.1",
    "private10": "10.1.2.3",
    "private172": "172.20.0.5",
    "private192": "192.168.1.20",
    "mapped-private": "::ffff:192.168.1.20",
    "ula": "fd00::5",
    "linklocal": "169.254.1.1",
    "cgnat": "100.64.1.1",
    "public": "203.0.113.5",
    "unparseable": "testclient",
}
LOOPBACK = {"loopback4", "loopback6", "mapped-loopback"}
PRIVATE = {"private10", "private172", "private192", "mapped-private", "ula", "linklocal"}


def _decide(peer, *, headers=(), host="localhost", source="generated", required=False, launcher_ok=False):
    return setup_token.decide(
        peer=peer,
        host=host,
        header_names=headers,
        token="tok",
        source=source,
        required=required,
        launcher_ok=launcher_ok,
    ).access


@pytest.mark.parametrize("name", sorted(PEERS))
@pytest.mark.parametrize("source", ["generated", "env"])
@pytest.mark.parametrize("required", [False, True])
def test_direct_peer_policy(name, source, required) -> None:
    tokenless = not required and (name in LOOPBACK or (name in PRIVATE and source == "generated"))
    got = _decide(PEERS[name], source=source, required=required)
    assert got == ("none" if tokenless else "token")


@pytest.mark.parametrize("marker", MARKERS)
def test_proxy_markers_require_a_token_even_on_loopback(marker) -> None:
    assert _decide("127.0.0.1", headers=[marker.upper()]) == "token"


@pytest.mark.parametrize(
    ("host", "local"),
    [
        ("localhost", True),
        ("localhost:8000", True),
        ("LOCALHOST.", True),
        ("127.0.0.1:8000", True),
        ("[::1]:8000", True),
        ("[::1]", True),
        ("::1", True),
        ("[::ffff:127.0.0.1]", True),
        ("audicle.example.test", False),
        ("192.168.1.2:8000", False),
        ("[::1", False),
        ("[::1].example.test", False),
        ("localhost:invalid", False),
        ("[::1]:65536", False),
        ("", False),
    ],
)
def test_host_must_be_local_for_tokenless_setup(host, local) -> None:
    assert setup_token.host_is_local(host) is local
    assert _decide("127.0.0.1", host=host) == ("none" if local else "token")


def test_launcher_secret_needs_no_token_even_when_required_and_proxied() -> None:
    assert _decide(REMOTE, headers=["Via"], required=True, launcher_ok=True) == "none"


def test_no_token_means_unavailable() -> None:
    got = setup_token.decide(
        peer=REMOTE, host="x", header_names=[], token=None, source=None, required=False
    )
    assert got.access == "unavailable"


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def caplog():
    """Attach to the module logger directly: app bootstrap resets the root handlers."""

    handler = _Records()
    logger = logging.getLogger("app.services.setup_token")
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


@pytest.fixture
def open_env(env: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("LOCKOUT_MAX_FAILED_ATTEMPTS", "3")
    monkeypatch.setenv("LOCKOUT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    setup_token._announced.clear()
    database.run_migrations(env)
    return env


def _client(peer: str = "127.0.0.1", host: str = "localhost") -> TestClient:
    return TestClient(create_app(), base_url=f"http://{host}", client=(peer, 50000))


def _stored_token(env: Path) -> str | None:
    with database.connection(env) as conn:
        return settings_store.get(conn, settings_store.GENERATED_SETUP_TOKEN_KEY)


def _put(client: TestClient, headers: dict[str, str] | None = None):
    return client.put("/api/v1/auth/password", json={"new_password": PW}, headers=headers or {})


def test_generated_token_is_created_once_and_logged_once(
    open_env: Path, caplog
) -> None:
    with _client():
        token = _stored_token(open_env)
    with _client():
        assert _stored_token(open_env) == token
    assert token and len(token) >= 40
    lines = [r for r in caplog.records if token in r.getMessage()]
    assert len(lines) == 1
    assert lines[0].levelno == logging.WARNING
    assert "setup" in lines[0].getMessage().lower()
    assert "docker compose logs app" in lines[0].getMessage()


def test_mac_app_token_log_names_the_launcher_log(
    open_env: Path, caplog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDICLE_MAC_APP", "true")
    get_settings.cache_clear()
    with _client():
        token = _stored_token(open_env)
    line = next(r.getMessage() for r in caplog.records if token in r.getMessage())
    assert "web.log" in line
    assert "docker" not in line


def test_token_is_never_returned_by_a_route(open_env: Path) -> None:
    with _client() as client:
        token = _stored_token(open_env)
        for path in (
            "/api/v1/setup/state",
            "/api/v1/auth/status",
            "/api/v1/settings",
            "/health/live",
        ):
            assert token not in client.get(path).text
        assert token not in _put(client).text


def test_first_password_over_loopback_needs_no_token_and_deletes_the_token(open_env: Path) -> None:
    with _client() as client:
        assert _stored_token(open_env)
        assert _put(client).status_code == 200
    assert _stored_token(open_env) is None


def test_no_token_is_generated_once_a_password_exists(open_env: Path, caplog) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client():
        assert _stored_token(open_env) is None
    assert not [r for r in caplog.records if "setup token" in r.getMessage()]


def test_proxied_request_without_token_is_refused_and_counts_toward_lockout(open_env: Path) -> None:
    with _client() as client:
        for _ in range(3):
            res = _put(client, {"X-Forwarded-For": REMOTE})
            assert res.status_code == 403
            assert "Setup token is missing or incorrect." in res.text
        locked = _put(client, {"X-Forwarded-For": REMOTE})
        assert locked.status_code == 423
        assert "Account locked until " in locked.text
        # Even the right token is refused while locked out.
        right = _put(client, {"X-Forwarded-For": REMOTE, "X-Audicle-Setup-Token": _stored_token(open_env)})
        assert right.status_code == 423
    with database.connection(open_env) as conn:
        rows = conn.execute("SELECT identifier, failed_attempts FROM auth_lockout").fetchall()
        assert not auth.is_password_set(conn)
    assert [r["identifier"] for r in rows] == ["setup:127.0.0.1"]


def test_login_lockout_and_setup_lockout_use_separate_keys(open_env: Path) -> None:
    with _client() as client:
        for _ in range(3):
            _put(client, {"X-Forwarded-For": REMOTE})
        # An unrelated login-keyed lookup is unaffected.
        with database.connection(open_env) as conn:
            auth.check_lockout(conn, "127.0.0.1")


def test_valid_token_sets_the_password_from_a_remote_peer(open_env: Path) -> None:
    with _client(REMOTE, "audicle.example.test") as client:
        assert _put(client).status_code == 403
        wrong = _put(client, {"X-Audicle-Setup-Token": "nope"})
        assert wrong.status_code == 403
        ok = _put(client, {"X-Audicle-Setup-Token": _stored_token(open_env)})
        assert ok.status_code == 200
    assert _stored_token(open_env) is None


def test_private_peer_needs_no_token_with_generated_token(open_env: Path) -> None:
    with _client("192.168.1.20") as client:
        assert _put(client).status_code == 200


def test_private_peer_with_non_local_host_needs_token(open_env: Path) -> None:
    with _client("192.168.1.20", "audicle.example.test") as client:
        assert _put(client).status_code == 403


def test_env_token_overrides_the_generated_one(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_SETUP_TOKEN", "operator-setup-token")
    get_settings.cache_clear()
    with _client(REMOTE, "audicle.example.test") as client:
        assert _stored_token(open_env) is None
        assert _put(client, {"X-Audicle-Setup-Token": "operator-setup-token"}).status_code == 200


def test_env_token_gates_private_peers_but_not_loopback(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_SETUP_TOKEN", "operator-setup-token")
    get_settings.cache_clear()
    with _client("192.168.1.20") as client:
        assert "operator-setup-token" not in repr(get_settings())
        assert _put(client).status_code == 403
        assert _put(client, {"X-Audicle-Setup-Token": "operator-setup-token"}).status_code == 200


def test_required_flag_asks_loopback_for_the_token_too(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_SETUP_TOKEN_REQUIRED", "true")
    get_settings.cache_clear()
    with _client() as client:
        assert _put(client).status_code == 403
        assert _put(client, {"X-Audicle-Setup-Token": _stored_token(open_env)}).status_code == 200


def test_launcher_secret_replaces_the_token(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_SETUP_TOKEN_REQUIRED", "true")
    monkeypatch.setenv("AUDICLE_APP_LAUNCHER_SECRET", "launch-secret")
    get_settings.cache_clear()
    with _client() as client:
        assert "launch-secret" not in get_settings().model_dump_json()
        assert _put(client, {"X-Audicle-Launcher-Secret": "wrong"}).status_code == 403
        assert _put(client, {"X-Audicle-Launcher-Secret": "launch-secret"}).status_code == 200


def test_launcher_secret_is_refused_from_a_non_loopback_peer(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDICLE_APP_LAUNCHER_SECRET", "launch-secret")
    get_settings.cache_clear()
    with _client(REMOTE, "audicle.example.test") as client:
        assert _put(client, {"X-Audicle-Launcher-Secret": "launch-secret"}).status_code == 403


def test_blank_launcher_secret_never_matches(open_env: Path) -> None:
    with _client(REMOTE, "audicle.example.test") as client:
        assert _put(client, {"X-Audicle-Launcher-Secret": ""}).status_code == 403


def test_clearing_the_password_makes_and_announces_a_new_token(
    open_env: Path, caplog
) -> None:
    with _client() as client:
        first = _put(client)
        csrf = first.json()["csrf_token"]
        assert _stored_token(open_env) is None
        cleared = client.put(
            "/api/v1/auth/password",
            json={"current_password": PW, "new_password": ""},
            headers={"X-CSRF-Token": csrf},
        )
        assert cleared.status_code == 200
        token = _stored_token(open_env)
    assert token
    assert len([r for r in caplog.records if token in r.getMessage()]) == 1


def test_changing_an_existing_password_is_not_gated(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        auth.set_password(conn, PW)
    with _client(REMOTE, "audicle.example.test") as client:
        login = client.post("/api/v1/auth/login", json={"password": PW})
        res = client.put(
            "/api/v1/auth/password",
            json={"current_password": PW, "new_password": "another-password"},
            headers={"X-CSRF-Token": login.json()["csrf_token"]},
        )
    assert res.status_code == 200


def test_forwarded_client_address_does_not_loosen_the_rule(open_env: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    get_settings.cache_clear()
    with _client(REMOTE, "audicle.example.test") as client:
        res = _put(client, {"X-Forwarded-For": "127.0.0.1"})
    assert res.status_code == 403


def test_overlay_cannot_loosen_the_setup_lockout(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        runtime_settings.apply(conn, {"LOCKOUT_MAX_FAILED_ATTEMPTS": 100})
    with _client() as client:
        for _ in range(3):
            assert _put(client, {"X-Forwarded-For": REMOTE}).status_code == 403
        assert _put(client, {"X-Forwarded-For": REMOTE}).status_code == 423


def test_short_operator_token_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least 16 characters") as error:
        Settings(AUDICLE_SETUP_TOKEN="short-token")
    assert "short-token" not in str(error.value)


def test_overlay_proxy_trust_cannot_rotate_the_setup_lockout_key(open_env: Path) -> None:
    with database.connection(open_env) as conn:
        runtime_settings.apply(conn, {"TRUST_PROXY_HEADERS": True})
    with _client() as client:
        for i in range(3):
            assert _put(client, {"X-Forwarded-For": f"203.0.113.{i + 1}"}).status_code == 403
        assert _put(client, {"X-Forwarded-For": "203.0.113.9"}).status_code == 423
