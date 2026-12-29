from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.api import health
from app.api.v1 import system
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import llm, runtime_settings, service_events
from fastapi.testclient import TestClient

from tests.conftest import _patch_async_client

URL = "/api/v1/system/status"


@pytest.fixture(autouse=True)
def _reset_probe_cache() -> None:
    system._probe = None


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _count_wrapper_probes(monkeypatch: pytest.MonkeyPatch, result: str, detail: dict[str, Any]):
    calls: list[str | None] = []

    async def fake(base, timeout, headers=None):
        calls.append(base)
        return result, detail

    monkeypatch.setattr(health, "_fetch_wrapper_health", fake)
    return calls


def _first_probe(client: TestClient) -> dict[str, Any]:
    """A bare poll starts a background probe; wait for its reading."""
    body = client.get(URL).json()
    for _ in range(100):
        if body["tts"]["probed"]:
            return body
        time.sleep(0.02)
        body = client.get(URL).json()
    raise AssertionError("background probe never completed")


def test_requires_a_session(locked: TestClient) -> None:
    assert locked.get(URL).status_code == 401


def test_fresh_install_shape(env: Path) -> None:
    with _client(env) as client:
        response = client.get(URL)
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["version"]
    assert isinstance(body["uptime_seconds"], int)
    assert body["llm"] == {
        "configured": True,
        "provider": "openai-compatible",
        "model": "qwen-test",
        "last_call": None,
    }
    assert body["tts"] == {
        "backend": "wrapper",
        "configured": True,
        "available": True,
        "probed": False,
        "detail": None,
        "model_loaded": None,
        "reference_loaded": None,
        "device": None,
        "checked_at": None,
        "last_job": None,
    }
    assert body["culvert"] == {"enabled": False, "status": None}


def test_llm_not_configured(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "")
    get_settings.cache_clear()
    with _client(env) as client:
        body = client.get(URL).json()
    assert body["llm"] == {"configured": False, "provider": None, "model": None, "last_call": None}


def _llm_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})


def test_llm_success_is_recorded_and_visible(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_async_client(monkeypatch, httpx.MockTransport(_llm_ok))
    with _client(env) as client:
        text = asyncio.run(llm.generate("sys", "secret prompt", get_settings()))
        last = client.get(URL).json()["llm"]["last_call"]
    assert text == "hello"
    assert last["outcome"] == "success"
    assert last["provider"] == "openai-compatible"
    assert last["model"] == "qwen-test"
    assert last["error_class"] is None
    assert last["at"].endswith("Z")


def test_llm_failure_records_class_name_only(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request with test-key inside")

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    with _client(env) as client:
        with pytest.raises(llm.LLMRequestError):
            asyncio.run(llm.generate("sys", "secret prompt", get_settings()))
        last = client.get(URL).json()["llm"]["last_call"]
    assert last["outcome"] == "failure"
    assert last["error_class"] == "LLMRequestError"
    dump = repr(last)
    assert "test-key" not in dump
    assert "secret prompt" not in dump


def test_connection_test_probe_is_not_recorded(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_async_client(
        monkeypatch, httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []}))
    )
    with _client(env) as client:
        response = client.post("/api/v1/llm/test", json={"provider": "openai-compatible"})
        assert response.status_code == 200
        assert client.get(URL).json()["llm"]["last_call"] is None


def test_recording_failure_does_not_break_the_call(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_async_client(monkeypatch, httpx.MockTransport(_llm_ok))
    database.run_migrations(env)

    def boom(*_a, **_kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(service_events.database, "connection", boom)
    assert asyncio.run(llm.generate("sys", "user", get_settings())) == "hello"


def test_tts_job_outcome_is_visible(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _count_wrapper_probes(monkeypatch, "ok", {})
    with _client(env) as client:
        service_events.record(env, service_events.KIND_TTS, success=False, error=TimeoutError())
        job = client.get(URL).json()["tts"]["last_job"]
    assert job["outcome"] == "failure"
    assert job["error_class"] == "TimeoutError"


def test_tts_probe_is_cached_and_forced(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _count_wrapper_probes(
        monkeypatch, "ok", {"model_loaded": True, "reference_loaded": True, "device": "cuda"}
    )
    with _client(env) as client:
        body = _first_probe(client)
        assert body["tts"]["available"] is True
        assert body["tts"]["device"] == "cuda"
        assert body["tts"]["model_loaded"] is True
        assert body["tts"]["checked_at"].endswith("Z")
        assert len(calls) == 1
        client.get(URL)
        client.get(URL)
        assert len(calls) == 1
        # Inside the 5 s floor a forced probe still reuses the reading.
        client.get(f"{URL}?probe=1")
        assert len(calls) == 1
        system._probe = system._Probe(**{**system._probe.__dict__, "monotonic_at": 0.0})
        client.get(f"{URL}?probe=1")
        assert len(calls) == 2


def test_tts_probe_expires_after_ttl(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _count_wrapper_probes(monkeypatch, "ok", {"model_loaded": True})
    with _client(env) as client:
        _first_probe(client)
        stale = system._Probe(**{**system._probe.__dict__, "monotonic_at": 0.0})
        system._probe = stale
        body = client.get(URL).json()
        assert body["tts"]["probed"] is True
        for _ in range(100):
            if len(calls) == 2:
                break
            time.sleep(0.02)
    assert len(calls) == 2


def test_tts_wrapper_down(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _count_wrapper_probes(monkeypatch, "unreachable_ConnectError", {})
    with _client(env) as client:
        tts = _first_probe(client)["tts"]
    assert tts["available"] is False
    assert tts["probed"] is True
    assert tts["detail"] == "not reachable"


def test_tts_wrapper_model_not_loaded(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _count_wrapper_probes(
        monkeypatch, "http_503", {"model_loaded": False, "reference_loaded": False, "device": "cpu"}
    )
    with _client(env) as client:
        tts = _first_probe(client)["tts"]
    assert tts["available"] is False
    assert tts["detail"] == "model not loaded"
    assert tts["device"] == "cpu"


def test_tts_wrapper_no_reference_voice(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _count_wrapper_probes(monkeypatch, "http_503", {"model_loaded": True, "reference_loaded": False})
    with _client(env) as client:
        tts = _first_probe(client)["tts"]
    assert tts["detail"] == "no reference voice"


def test_tts_wrapper_probe_requests_the_health_path(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"ok": True, "model_loaded": True, "reference_loaded": True, "device": "cuda"}
        )

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    with _client(env) as client:
        tts = client.get(f"{URL}?probe=1").json()["tts"]
    assert [r.url.path for r in seen] == ["/health"]
    assert tts["available"] is True
    assert tts["reference_loaded"] is True


def test_tts_remote_api_uses_the_guarded_probe(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_BACKEND", "openai-api")
    monkeypatch.setenv("TTS_API_BASE_URL", "http://127.0.0.1:9/v1")
    get_settings.cache_clear()
    with _client(env) as client:
        # The conftest resolver stub is bypassed: the real guard must block loopback.
        from app.services import ssrf

        async def blocked(_h, *, allow_private=False):
            raise ssrf.BlockedHostError(_h, "private address", blocked=True)

        monkeypatch.setattr(ssrf, "resolve_public_host", blocked)
        tts = client.get(f"{URL}?probe=1").json()["tts"]
    assert tts["backend"] == "api"
    assert tts["available"] is False
    assert tts["detail"] == "address not allowed"
    assert tts["model_loaded"] is None


def test_culvert_enabled_returns_status_view(env: Path, encrypted: str) -> None:
    with _client(env) as client:
        assert client.put("/api/v1/culvert", json={"enabled": True}).status_code == 200
        culvert = client.get(URL).json()["culvert"]
    assert culvert["enabled"] is True
    assert culvert["status"]["state"]
    assert "idleExpiryDays" in culvert["status"]


def test_overlay_provider_is_reported(env: Path) -> None:
    with _client(env) as client:
        conn = database.connect(database.db_path(env))
        try:
            runtime_settings.set_value(conn, "LLM_MODEL", "overlay-model")
        finally:
            conn.close()
        assert client.get(URL).json()["llm"]["model"] == "overlay-model"


def test_observe_does_not_record_cancellation(env: Path) -> None:
    database.run_migrations(env)

    async def run() -> None:
        async with service_events.observe(env, service_events.KIND_TTS):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    with database.connection(env) as conn:
        assert service_events.last(conn, service_events.KIND_TTS) is None
