"""Mac app in open mode (no admin password): only the app's own loopback page and native client get admin access."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from app.api.deps import MAC_OPEN_MODE_REMOTE_CODE, mac_open_mode_untrusted
from app.api.v1.auth import _LOGIN_LIMITER
from app.config import Settings, get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import auth, episodes, feeds, setup_token
from fastapi.testclient import TestClient

PW = "first-password"
API = "/api/v1"
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
REMOTE = ("192.168.1.20", "203.0.113.9", "fe80::1")
ALL_PEERS = LOOPBACK + REMOTE


@pytest.fixture
def mac_env(env: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    setup_token._announced.clear()
    _LOGIN_LIMITER.reset()
    database.run_migrations(env)
    return env


def _env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def _client(peer: str, **headers: str) -> TestClient:
    return TestClient(create_app(), base_url="http://localhost", client=(peer, 50000), headers=headers)


def _set_password(env: Path) -> None:
    with database.connection(env) as conn:
        auth.set_password(conn, PW)


def _is_mac_refusal(res) -> bool:
    body = res.json()
    return res.status_code == 403 and body["details"]["code"] == MAC_OPEN_MODE_REMOTE_CODE


@pytest.mark.parametrize("mac", [True, False])
@pytest.mark.parametrize("peer", ALL_PEERS)
def test_admin_routes_in_open_mode(mac_env: Path, monkeypatch, mac: bool, peer: str) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1" if mac else "0")
    blocked = mac and peer in REMOTE
    with _client(peer) as client:
        get = client.get(f"{API}/feeds")
        post = client.post(f"{API}/auth/revoke-sessions")
        state = client.get(f"{API}/setup/state")
        complete = client.post(f"{API}/setup/complete")
        status = client.get(f"{API}/system/status")
        culvert = client.get(f"{API}/culvert")
        updates = client.get(f"{API}/settings/update-check")
    for res in (get, post, state, complete, status, culvert, updates):
        assert _is_mac_refusal(res) if blocked else res.status_code == 200


@pytest.mark.parametrize("mac", [True, False])
@pytest.mark.parametrize("peer", ALL_PEERS)
def test_admin_routes_with_a_password_are_unchanged(mac_env: Path, monkeypatch, mac: bool, peer: str) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1" if mac else "0")
    _set_password(mac_env)
    with _client(peer) as client:
        assert client.get(f"{API}/feeds").status_code == 401
        assert client.get(f"{API}/setup/state").status_code == 401
        res = client.post(f"{API}/auth/login", json={"password": PW})
        assert res.status_code == 200
        assert client.get(f"{API}/feeds").status_code == 200


@pytest.mark.parametrize("peer", ALL_PEERS)
def test_first_password_is_refused_remotely_on_the_mac_even_with_a_token(
    mac_env: Path, monkeypatch, peer: str
) -> None:
    _env(
        monkeypatch,
        AUDICLE_MAC_APP="1",
        AUDICLE_SETUP_TOKEN="operator-token-0123456789",
        AUDICLE_APP_LAUNCHER_SECRET="launch-secret",
    )
    headers = {
        setup_token.TOKEN_HEADER: "operator-token-0123456789",
        setup_token.LAUNCHER_HEADER: "launch-secret",
    }
    with _client(peer, **headers) as client:
        res = client.put(f"{API}/auth/password", json={"new_password": PW})
    if peer in REMOTE:
        assert _is_mac_refusal(res)
        with database.connection(mac_env) as conn:
            assert not auth.is_password_set(conn)
    else:
        assert res.status_code == 200


@pytest.mark.parametrize("peer", REMOTE)
def test_first_password_off_the_mac_still_takes_a_token(mac_env: Path, monkeypatch, peer: str) -> None:
    _env(monkeypatch, AUDICLE_SETUP_TOKEN="operator-token-0123456789")
    with _client(peer) as client:
        assert client.put(f"{API}/auth/password", json={"new_password": PW}).status_code == 403
    with _client(peer, **{setup_token.TOKEN_HEADER: "operator-token-0123456789"}) as client:
        assert client.put(f"{API}/auth/password", json={"new_password": PW}).status_code == 200


@pytest.mark.parametrize("peer", ALL_PEERS)
def test_forwarded_headers_never_open_the_mac_app(
    mac_env: Path, monkeypatch, peer: str
) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1", TRUST_PROXY_HEADERS="true")
    forged = {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1"}
    with _client(peer, **forged) as client:
        res = client.get(f"{API}/feeds")
    assert _is_mac_refusal(res)


@pytest.mark.parametrize("mac", [True, False])
@pytest.mark.parametrize("peer", ALL_PEERS)
def test_public_surfaces_stay_reachable(mac_env: Path, monkeypatch, mac: bool, peer: str) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1" if mac else "0")
    remote_mac = mac and peer in REMOTE
    with _client(peer) as client:
        assert client.get("/health/live").status_code == 200
        status = client.get(f"{API}/auth/status")
        assert status.status_code == 200
        body = status.json()
        assert body["password_set"] is False
        assert body["authenticated"] is not remote_mac
        assert (body["csrf_token"] is None) or not remote_mac
        assert client.post(f"{API}/auth/login", json={"password": PW}).status_code == 400
        assert client.get("/").status_code in (200, 404)


@pytest.mark.parametrize("mac", [True, False])
@pytest.mark.parametrize("peer", ALL_PEERS)
def test_keyed_media_needs_the_key_and_public_feeds_stay_public(
    mac_env: Path, monkeypatch, mac: bool, peer: str
) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1" if mac else "0")
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / "0000000000a1.mp3").write_bytes(b"ID3fake")
    with database.connection(mac_env) as conn:
        default = feeds.get_default(conn)
        feeds.update(conn, default.id, {"auth_enabled": True})
        key = feeds.regenerate_key(conn, default.id)
        episodes.upsert(
            conn,
            id="0000000000a1",
            job_id=None,
            original_url="https://example.test/a1",
            title="a1",
            author="A",
            audio_path=str(media / "0000000000a1.mp3"),
            artwork_path=None,
            transcript_vtt="WEBVTT\n",
            duration_secs=10,
            cleaned_text="text",
            chapters_json="{}",
        )
    with _client(peer) as client:
        assert client.get("/media/0000000000a1.mp3").status_code == 401
        assert client.get(f"/rss/{default.slug}.xml").status_code == 401
        assert client.get(f"/media/0000000000a1.mp3?key={key}").status_code == 200
    with database.connection(mac_env) as conn:
        feeds.update(conn, default.id, {"auth_enabled": False})
    with _client(peer) as client:
        assert client.get("/media/0000000000a1.mp3").status_code == 200
        assert client.get(f"/rss/{default.slug}.xml").status_code == 200


@pytest.mark.parametrize(
    ("client", "expected"),
    [
        (SimpleNamespace(host="127.0.0.1"), False),
        (SimpleNamespace(host="::ffff:127.0.0.1"), False),
        (SimpleNamespace(host="10.0.0.5"), True),
        (SimpleNamespace(host="testclient"), True),
        (None, True),
    ],
)
def test_helper_peer_cases(client, expected: bool) -> None:
    request = SimpleNamespace(client=client, headers={"host": "127.0.0.1:53981"})
    on = Settings(AUDICLE_MAC_APP=True, _env_file=None)
    off = Settings(AUDICLE_MAC_APP=False, _env_file=None)
    assert mac_open_mode_untrusted(request, on, False) is expected
    assert mac_open_mode_untrusted(request, on, True) is False
    assert mac_open_mode_untrusted(request, off, False) is False


PORT = 53981
LOCAL_HOST = f"127.0.0.1:{PORT}"
ALLOWED = [
    {"host": LOCAL_HOST},
    {"host": f"localhost:{PORT}"},
    {"host": f"[::1]:{PORT}"},
    {"host": "localhost"},
    {"host": LOCAL_HOST, "sec-fetch-site": "same-origin"},
    {"host": LOCAL_HOST, "sec-fetch-site": "none"},
    {"host": LOCAL_HOST, "origin": f"http://127.0.0.1:{PORT}"},
    {"host": LOCAL_HOST, "origin": f"http://localhost:{PORT}"},
]
REFUSED = [
    {"host": f"evil.example:{PORT}"},
    {"host": "127.0.0.1.evil.example"},
    {"host": ""},
    {"host": LOCAL_HOST, "x-forwarded-for": "203.0.113.9"},
    {"host": LOCAL_HOST, "forwarded": "for=203.0.113.9"},
    {"host": LOCAL_HOST, "x-forwarded-host": "evil.example"},
    {"host": LOCAL_HOST, "x-real-ip": "203.0.113.9"},
    {"host": LOCAL_HOST, "via": "1.1 proxy"},
    {"host": LOCAL_HOST, "sec-fetch-site": "cross-site"},
    {"host": LOCAL_HOST, "sec-fetch-site": "same-site"},
    {"host": LOCAL_HOST, "origin": "http://evil.example"},
    {"host": LOCAL_HOST, "origin": f"http://127.0.0.1:{PORT + 1}"},
    {"host": LOCAL_HOST, "origin": "null"},
    {"host": LOCAL_HOST, "origin": f"https://127.0.0.1:{PORT}"},
    {"host": LOCAL_HOST, "origin": f"http://127.0.0.1@evil.example:{PORT}"},
]


def _exercise(headers: dict[str, str]) -> dict[str, object]:
    with _client("127.0.0.1", **headers) as client:
        return {
            "admin_get": client.get(f"{API}/feeds"),
            "admin_post": client.post(f"{API}/auth/revoke-sessions"),
            "password": client.put(f"{API}/auth/password", json={"new_password": PW}),
            "status": client.get(f"{API}/auth/status"),
        }


def _check(results: dict[str, object], trusted: bool) -> None:
    for name in ("admin_get", "admin_post", "password"):
        res = results[name]
        assert (res.status_code == 200) if trusted else _is_mac_refusal(res), name
    status = results["status"]
    assert status.status_code == 200
    assert status.json()["authenticated"] is trusted


@pytest.mark.parametrize("headers", ALLOWED)
def test_own_page_and_native_client_pass(mac_env: Path, monkeypatch, headers: dict[str, str]) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1")
    _check(_exercise(headers), True)


@pytest.mark.parametrize("headers", REFUSED)
def test_rebinding_proxy_and_cross_site_are_refused(
    mac_env: Path, monkeypatch, headers: dict[str, str]
) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1")
    results = _exercise(headers)
    _check(results, False)
    assert results["status"].json()["csrf_token"] is None
    with database.connection(mac_env) as conn:
        assert not auth.is_password_set(conn)


@pytest.mark.parametrize("headers", ALLOWED + REFUSED)
def test_flag_off_ignores_host_and_fetch_metadata(mac_env: Path, monkeypatch, headers: dict[str, str]) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="0", AUDICLE_SETUP_TOKEN_REQUIRED="0")
    with _client("127.0.0.1", **headers) as client:
        assert client.get(f"{API}/feeds").status_code == 200
        assert client.get(f"{API}/auth/status").json()["authenticated"] is True


@pytest.mark.parametrize("headers", ALLOWED + REFUSED)
def test_password_set_ignores_host_and_fetch_metadata(
    mac_env: Path, monkeypatch, headers: dict[str, str]
) -> None:
    _env(monkeypatch, AUDICLE_MAC_APP="1")
    _set_password(mac_env)
    with _client("127.0.0.1", **headers) as client:
        res = client.get(f"{API}/feeds")
        assert res.status_code == 401
        assert not _is_mac_refusal(res)
