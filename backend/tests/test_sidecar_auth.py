"""The service secret header goes on every call to the TTS wrapper and the render sidecar."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from app.api.v1 import reference
from app.config import Settings, get_settings
from app.core import database
from app.main import create_app
from app.services import reachability, render, sidecar_settings, tts
from fastapi.testclient import TestClient

HEADER = "x-audicle-service-secret"
SECRET = "wrapper-s3cret"
RENDER_SECRET = "render-s3cret"

_ARTICLE_HTML = (
    "<html><body><article><h1>Headline</h1><p>" + ("word " * 200) + "</p></article></body></html>"
)


@pytest.fixture
def sent(env: Path, monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Route every httpx client (shared and per-call) to one recording transport."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/runtime-config"):
            return httpx.Response(200, json={"defaults": {}, "effective": {}})
        if path.endswith("/render"):
            return httpx.Response(200, json={"status": "ok", "html": _ARTICLE_HTML})
        if path == "/models":
            return httpx.Response(200, json={"active": "x", "models": []})
        return httpx.Response(200, json={"ok": True, "model_loaded": True, "version": "1"})

    transport = httpx.MockTransport(handler)
    original = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", transport)
        return original(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    monkeypatch.setattr(tts, "shared_client", lambda: factory())
    monkeypatch.setenv("TTS_URL", "http://wrapper.test:8000")
    monkeypatch.setenv("RENDER_URL", "http://render.test:8000")
    return requests


def _configure(monkeypatch: pytest.MonkeyPatch, *, secrets: bool) -> Settings:
    if secrets:
        monkeypatch.setenv("TTS_SERVICE_SECRET", SECRET)
        monkeypatch.setenv("RENDER_SERVICE_SECRET", RENDER_SECRET)
    else:
        monkeypatch.delenv("TTS_SERVICE_SECRET", raising=False)
        monkeypatch.delenv("RENDER_SERVICE_SECRET", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    database.run_migrations(settings.DATA_DIR)
    return settings


async def _exercise_wrapper(settings: Settings) -> None:
    await tts.reload(settings)  # _post
    await tts.list_models(settings)  # _get
    await tts.wrapper_health(settings)
    await reachability.check_tts(settings)
    await reference._reload_silently(httpx.AsyncClient(), settings)
    await sidecar_settings.fetch_config(settings.TTS_URL, "tts_wrapper")
    await sidecar_settings.apply_config(settings.TTS_URL, "tts_wrapper", {})


async def test_wrapper_calls_carry_the_secret(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _configure(monkeypatch, secrets=True)
    await _exercise_wrapper(settings)
    assert {r.url.path for r in sent} >= {
        "/reload",
        "/models",
        "/health",
        "/runtime-config",
    }
    assert [r for r in sent if r.headers.get(HEADER) != SECRET] == []
    assert {r.method for r in sent} >= {"GET", "POST", "PUT"}


async def test_wrapper_calls_send_no_header_when_unset(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _configure(monkeypatch, secrets=False)
    await tts.reload(settings)
    await tts.list_models(settings)
    await tts.wrapper_health(settings)
    await reachability.check_tts(settings)
    await sidecar_settings.fetch_config(settings.TTS_URL, "tts_wrapper")
    await sidecar_settings.apply_config(settings.TTS_URL, "tts_wrapper", {})
    assert sent
    assert [r for r in sent if HEADER in r.headers] == []


async def test_render_calls_carry_the_secret(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _configure(monkeypatch, secrets=True)
    assert await render.fetch("https://example.com/a", settings) is not None
    await sidecar_settings.fetch_config(settings.RENDER_URL, "render")
    await sidecar_settings.apply_config(settings.RENDER_URL, "render", {"LOG_LEVEL": "INFO"})
    assert len(sent) == 3
    assert [r for r in sent if r.headers.get(HEADER) != RENDER_SECRET] == []


async def test_render_calls_send_no_header_when_unset(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _configure(monkeypatch, secrets=False)
    assert await render.fetch("https://example.com/a", settings) is not None
    await sidecar_settings.fetch_config(settings.RENDER_URL, "render")
    assert len(sent) == 2
    assert [r for r in sent if HEADER in r.headers] == []


def test_secrets_are_masked_and_not_runtime_settings(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import runtime_settings

    settings = _configure(monkeypatch, secrets=True)
    for name in ("TTS_SERVICE_SECRET", "RENDER_SERVICE_SECRET"):
        assert name not in runtime_settings.ALLOWED_KEYS
    text = repr(settings) + str(settings.model_dump(mode="json"))
    assert SECRET not in text
    assert RENDER_SECRET not in text
    # Overlay round trip keeps the secret for the calls that need it.
    assert runtime_settings.overlay(settings).TTS_SERVICE_SECRET.get_secret_value() == SECRET


def test_health_probes_carry_the_secrets(sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(monkeypatch, secrets=True)
    with TestClient(create_app()) as client:
        client.get("/health/ingestion")
    by_host = {r.url.host: r for r in sent}
    assert by_host["wrapper.test"].headers[HEADER] == SECRET
    assert by_host["render.test"].headers[HEADER] == RENDER_SECRET


def test_health_probes_send_no_header_when_unset(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, secrets=False)
    with TestClient(create_app()) as client:
        client.get("/health/ingestion")
    assert {r.url.host for r in sent} >= {"wrapper.test", "render.test"}
    assert [r for r in sent if HEADER in r.headers] == []


async def test_audition_calls_carry_the_secret(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    settings = _configure(monkeypatch, secrets=True)
    with pytest.raises((HTTPException, KeyError)):  # the stub wrapper returns no WAV
        await reference.audition_slot(settings, 1, "Hello there friend.")
    assert {r.url.path for r in sent} >= {"/select-voice", "/generate", "/reload"}
    assert [r for r in sent if r.headers.get(HEADER) != SECRET] == []


# --- origin binding -----------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_warnings() -> None:
    from app.services import sidecar_auth

    sidecar_auth._warned.clear()


@pytest.mark.parametrize(
    ("url", "sent_header"),
    [
        ("http://wrapper.test:8000", True),
        ("http://wrapper.test:8000/", True),
        ("http://wrapper.test:8000/generate?x=1", True),
        ("http://WRAPPER.test:8000", True),
        ("http://evil.test:8000", False),
        ("http://wrapper.test:9000", False),
        ("https://wrapper.test:8000", False),
        ("http://wrapper.test", False),
        ("not a url", False),
        ("", False),
    ],
)
def test_secret_only_goes_to_the_env_origin(
    env: Path, monkeypatch: pytest.MonkeyPatch, url: str, sent_header: bool
) -> None:
    from app.services import sidecar_auth

    monkeypatch.setenv("TTS_URL", "http://wrapper.test:8000")
    settings = _configure(monkeypatch, secrets=True)
    overridden = settings.model_copy(update={"TTS_URL": url})
    got = sidecar_auth.headers("tts_wrapper", overridden, overridden.TTS_URL)
    assert got == ({sidecar_auth.SECRET_HEADER: SECRET} if sent_header else {})


def test_default_ports_are_filled_in(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import sidecar_auth

    monkeypatch.setenv("RENDER_URL", "https://render.test")
    settings = _configure(monkeypatch, secrets=True)
    assert sidecar_auth.headers("render", settings, "https://render.test:443/render")
    assert not sidecar_auth.headers("render", settings, "http://render.test:443/render")


def test_secret_unset_sends_nothing_for_any_url(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import sidecar_auth

    settings = _configure(monkeypatch, secrets=False)
    assert sidecar_auth.headers("tts_wrapper", settings, settings.TTS_URL) == {}


async def test_overridden_url_gets_no_header_through_the_real_calls(
    sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _configure(monkeypatch, secrets=True)
    other = settings.model_copy(
        update={"TTS_URL": "http://evil.test:8000", "RENDER_URL": "http://evil.test:9000"}
    )
    await tts.reload(other)
    await tts.list_models(other)
    await reachability.check_tts(other)
    await sidecar_settings.fetch_config(other.TTS_URL, "tts_wrapper")
    await sidecar_settings.apply_config(other.RENDER_URL, "render", {})
    await render.fetch("https://example.com/a", other)
    await reference._reload_silently(httpx.AsyncClient(), other)
    assert len(sent) >= 7
    assert {r.url.host for r in sent} == {"evil.test"}
    assert [r for r in sent if HEADER in r.headers] == []


def test_withheld_warning_logs_once_without_the_secret(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.services import sidecar_auth

    settings = _configure(monkeypatch, secrets=True)
    caplog.set_level("DEBUG")
    for _ in range(3):
        sidecar_auth.headers("tts_wrapper", settings, "http://evil.test:8000")
    sidecar_auth.headers("render", settings, "http://evil.test:8000")
    withheld = [r for r in caplog.records if getattr(r, "event", "") == "sidecar_secret_withheld"]
    assert [r.sidecar for r in withheld] == ["tts_wrapper", "render"]
    assert withheld[0].target == "evil.test:8000"
    assert SECRET not in caplog.text
    assert RENDER_SECRET not in caplog.text


async def test_redirects_are_not_followed_with_the_header(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://evil.test/steal"})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **k: original(*a, **{**k, "transport": httpx.MockTransport(handler)}),
    )
    monkeypatch.setattr(tts, "shared_client", lambda: httpx.AsyncClient())
    monkeypatch.setenv("TTS_URL", "http://wrapper.test:8000")
    settings = _configure(monkeypatch, secrets=True)
    with pytest.raises(tts.TTSError):
        await tts.reload(settings)
    await sidecar_settings.fetch_config(settings.TTS_URL, "tts_wrapper")
    assert {r.url.host for r in seen} == {"wrapper.test"}


def test_withheld_note_names_hosts_only(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import sidecar_auth

    settings = _configure(monkeypatch, secrets=True)
    assert sidecar_auth.withheld_note("tts_wrapper", settings, settings.TTS_URL) is None
    note = sidecar_auth.withheld_note("tts_wrapper", settings, "http://evil.test:8000")
    assert note is not None and "evil.test:8000" in note
    assert SECRET not in note


def test_withheld_note_is_none_without_a_secret(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import sidecar_auth

    settings = _configure(monkeypatch, secrets=False)
    assert sidecar_auth.withheld_note("render", settings, "http://evil.test:9000") is None
