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
