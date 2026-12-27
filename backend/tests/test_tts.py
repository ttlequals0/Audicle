from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest
import tenacity
from app.config import RUNTIME_SETTING_BOUNDS, Settings, get_settings
from app.services import tts


def _patch_async_client(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    # _post/_get pull the shared client (module-level singleton), so patching
    # httpx.AsyncClient itself no longer reaches them once it's constructed.
    # Hand back a dedicated client wired to this test's transport instead.
    client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(tts, "shared_client", lambda: client)


def _capture_transport(*, response: httpx.Response):
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return response

    return httpx.MockTransport(handler), captured


def _server_disconnect(_request):
    """MockTransport handler for a wrapper killed mid-request (e.g. OOM)."""

    raise httpx.RemoteProtocolError("Server disconnected without sending a response.")


def _ok_generate(*, wav_path: str = "/data/media/abc_chunk_0.wav") -> httpx.Response:
    return httpx.Response(
        200,
        content=json.dumps(
            {"wav_path": wav_path, "duration_secs": 12.3, "sample_rate": 24000}
        ).encode(),
        headers={"content-type": "application/json"},
    )


# --- generate_chunk --------------------------------------------------------


async def test_generate_chunk_sends_expected_payload(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, captured = _capture_transport(response=_ok_generate())
    _patch_async_client(monkeypatch, transport)

    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings())

    assert result.wav_path == "/data/media/abc_chunk_0.wav"
    assert result.duration_secs == 12.3
    assert result.sample_rate == 24000
    req = captured["request"]
    assert req.url.path == "/generate"
    body = json.loads(req.content)
    # The generation knobs ride on every call (0.44.0), sourced from settings;
    # with no override the seed is the configured baseline.
    assert body == {
        "text": "hello",
        "episode_id": "ep-1",
        "chunk_index": 3,
        "verify": False,
        "temperature": 0.5,
        "repetition_penalty": 1.2,
        "top_p": 0.95,
        "top_k": 1000,
        "max_chars": 300,
        "seed": 1234,
        "language": "en",
    }
    # No transcript field in the response => None on the result.
    assert result.transcript is None


async def test_generate_chunk_seed_override_replaces_baseline(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, captured = _capture_transport(response=_ok_generate())
    _patch_async_client(monkeypatch, transport)

    await tts.generate_chunk("hello", "ep-1", 3, get_settings(), seed=999)

    body = json.loads(captured["request"].content)
    assert body["seed"] == 999


# Backend runtime-setting name -> wrapper GenerationParams / bounds field name.
_KNOB_NAME_MAP = {
    "CHATTERBOX_TEMPERATURE": "temperature",
    "CHATTERBOX_REPETITION_PENALTY": "repetition_penalty",
    "CHATTERBOX_TOP_P": "top_p",
    "CHATTERBOX_TOP_K": "top_k",
    "CHATTERBOX_SEED": "seed",
    "CHATTERBOX_MAX_CHARS": "max_chars",
}


def _load_wrapper_engine():
    """Import tts-wrapper/engine.py (stdlib-only at import time; torch and
    numpy imports are deferred) so cross-service tables can be pinned."""

    engine_path = Path(__file__).resolve().parents[2] / "tts-wrapper" / "engine.py"
    spec = importlib.util.spec_from_file_location("wrapper_engine", engine_path)
    assert spec is not None and spec.loader is not None
    wrapper_engine = importlib.util.module_from_spec(spec)
    # dataclasses resolves the module's string annotations via sys.modules.
    sys.modules["wrapper_engine"] = wrapper_engine
    try:
        spec.loader.exec_module(wrapper_engine)
    finally:
        del sys.modules["wrapper_engine"]
    return wrapper_engine


def test_generation_param_defaults_and_bounds_match_wrapper() -> None:
    # The backend Settings defaults/bounds and the wrapper's GenerationParams/
    # GENERATION_BOUNDS are maintained separately, and the backend always sends
    # every field, so a drift on either side would be silent (a widened backend
    # bound would 422 at the wrapper on every chunk). Pin both tables together.
    wrapper_engine = _load_wrapper_engine()
    params = wrapper_engine.GenerationParams()
    fields = Settings.model_fields
    for backend_key, wrapper_key in _KNOB_NAME_MAP.items():
        assert getattr(params, wrapper_key) == fields[backend_key].default, backend_key
        assert (
            RUNTIME_SETTING_BOUNDS[backend_key] == wrapper_engine.GENERATION_BOUNDS[wrapper_key]
        ), backend_key


def test_cache_identity_wrapper_needs_model_and_slot(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_MODEL", "chatterbox-turbo")
    get_settings.cache_clear()
    settings = get_settings()

    identity = tts.cache_identity(settings, 1)
    assert identity is not None
    assert identity[:2] == ("wrapper", "chatterbox-turbo")

    assert tts.cache_identity(settings, None) is None  # no resolved slot
    monkeypatch.setenv("TTS_MODEL", "")
    get_settings.cache_clear()
    assert tts.cache_identity(get_settings(), 1) is None  # model never selected
    get_settings.cache_clear()


def test_cache_identity_none_when_seed_is_unset(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Seed 0 means the wrapper rolls a random seed per call, so a stored take
    # would freeze one re-roll for the whole retention window.
    monkeypatch.setenv("TTS_MODEL", "chatterbox-turbo")
    monkeypatch.setenv("CHATTERBOX_SEED", "0")
    get_settings.cache_clear()

    assert tts.cache_identity(get_settings(), 1) is None
    get_settings.cache_clear()


def test_cache_identity_remote_backend_needs_model_and_voice(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_BACKEND", "openai-api")
    monkeypatch.setenv("TTS_API_BASE_URL", "http://remote.test")
    monkeypatch.setenv("TTS_API_MODEL", "tts-1")
    monkeypatch.setenv("TTS_API_VOICE", "alloy")
    get_settings.cache_clear()
    settings = get_settings()

    # The base URL is part of the fingerprint: two providers can advertise the
    # same model and voice names without producing the same voice.
    assert tts.cache_identity(settings, None) == (
        "openai-api",
        "tts-1",
        "http://remote.test:tts-1:alloy",
    )
    monkeypatch.setenv("TTS_API_BASE_URL", "http://other.test")
    get_settings.cache_clear()
    assert tts.cache_identity(get_settings(), None)[2] == "http://other.test:tts-1:alloy"

    monkeypatch.setenv("TTS_API_BASE_URL", "http://remote.test")
    monkeypatch.setenv("TTS_API_MODEL", "")
    get_settings.cache_clear()
    assert tts.cache_identity(get_settings(), None) is None  # blank model, not an identity
    get_settings.cache_clear()


async def test_generate_chunk_verify_flag_sets_payload_field(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, captured = _capture_transport(response=_ok_generate())
    _patch_async_client(monkeypatch, transport)

    await tts.generate_chunk("hello", "ep-1", 3, get_settings(), verify=True)

    body = json.loads(captured["request"].content)
    assert body["verify"] is True


async def test_wrapper_synthesis_dispatches_verification_to_remote_asr(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav_path = env / "media" / "chunk.wav"
    wav_path.parent.mkdir()
    wav_path.write_bytes(b"wav data")
    transport, captured = _capture_transport(response=_ok_generate(wav_path=str(wav_path)))
    _patch_async_client(monkeypatch, transport)
    monkeypatch.setenv("WHISPER_BACKEND", "openai-api")
    monkeypatch.setenv("WHISPER_API_BASE_URL", "https://asr.example/v1")
    monkeypatch.setenv("WHISPER_API_MODEL", "whisper-1")
    get_settings.cache_clear()

    async def transcribe(audio: bytes, _settings: Settings) -> str:
        assert audio == b"wav data"
        return "remote transcript"

    monkeypatch.setattr(tts.tts_remote, "transcribe", transcribe)
    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings(), verify=True)

    assert json.loads(captured["request"].content)["verify"] is False
    assert result.transcript == "remote transcript"


async def test_generate_chunk_parses_transcript(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    response = httpx.Response(
        200,
        content=json.dumps(
            {
                "wav_path": "/data/media/abc_chunk_0.wav",
                "duration_secs": 12.3,
                "sample_rate": 24000,
                "transcript": "the spoken words",
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )
    transport, _captured = _capture_transport(response=response)
    _patch_async_client(monkeypatch, transport)

    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings(), verify=True)
    assert result.transcript == "the spoken words"


async def test_generate_chunk_parses_instrumentation_fields(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = httpx.Response(
        200,
        content=json.dumps(
            {
                "wav_path": "/data/media/abc_chunk_0.wav",
                "duration_secs": 12.3,
                "sample_rate": 24000,
                "inference_ms": 450,
                "verify_ms": 80,
                "rss_mb": 2048,
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )
    transport, _captured = _capture_transport(response=response)
    _patch_async_client(monkeypatch, transport)

    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings())
    assert result.inference_ms == 450
    assert result.verify_ms == 80
    assert result.rss_mb == 2048


async def test_generate_chunk_instrumentation_fields_absent_default_none(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An older wrapper (or the remote backend) omits these fields entirely.
    transport, _captured = _capture_transport(response=_ok_generate())
    _patch_async_client(monkeypatch, transport)

    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings())
    assert result.inference_ms is None
    assert result.verify_ms is None
    assert result.rss_mb is None


async def test_generate_chunk_uncoercible_instrumentation_is_dropped_not_fatal(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Diagnostics are logging fodder: a wrapper reporting one oddly must not
    # fail the chunk with a non-retryable request error.
    response = httpx.Response(
        200,
        content=json.dumps(
            {
                "wav_path": "/data/media/abc_chunk_0.wav",
                "duration_secs": 12.3,
                "sample_rate": 24000,
                "inference_ms": 450,
                "rss_mb": "unknown",
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )
    transport, _captured = _capture_transport(response=response)
    _patch_async_client(monkeypatch, transport)

    result = await tts.generate_chunk("hello", "ep-1", 3, get_settings())
    assert result.rss_mb is None
    assert result.inference_ms == 450
    assert result.wav_path == "/data/media/abc_chunk_0.wav"


async def test_generate_chunk_5xx_raises_provider_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_async_client(
        monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(500, text="boom"))
    )
    with pytest.raises(tts.TTSProviderError, match="500"):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_generate_chunk_4xx_raises_request_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_async_client(
        monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(400, text="bad"))
    )
    with pytest.raises(tts.TTSRequestError, match="400"):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_generate_chunk_timeout_raises_timeout_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise(_request):
        raise httpx.ReadTimeout("slow")

    _patch_async_client(monkeypatch, httpx.MockTransport(_raise))
    with pytest.raises(tts.TTSTimeoutError):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_generate_chunk_network_error_classified_as_provider_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise(_request):
        raise httpx.ConnectError("refused")

    _patch_async_client(monkeypatch, httpx.MockTransport(_raise))
    with pytest.raises(tts.TTSProviderError, match="unreachable"):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda s: tts.generate_chunk("hi", "ep", 0, s), id="generate_chunk"),
        pytest.param(lambda s: tts.reload(s), id="reload"),
        pytest.param(lambda s: tts.select_voice(s, 1), id="select_voice"),
        pytest.param(lambda s: tts.select_model(s, "chatterbox"), id="select_model"),
        pytest.param(lambda s: tts.list_models(s), id="list_models"),
    ],
)
async def test_server_disconnect_classified_as_provider_error(
    env: Path, monkeypatch: pytest.MonkeyPatch, call
) -> None:
    # RemoteProtocolError is not a NetworkError; it must still classify
    # retryable instead of escaping as a raw httpx exception.
    _patch_async_client(monkeypatch, httpx.MockTransport(_server_disconnect))
    with pytest.raises(tts.TTSProviderError):
        await call(get_settings())


async def test_generate_chunk_unsupported_protocol_escapes_raw(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Client-side transport errors (bad TTS_URL, malformed request) are
    # permanent misconfiguration; they must NOT classify as retryable
    # TTSProviderError or every chunk burns the full retry budget on them.
    def _raise(_request):
        raise httpx.UnsupportedProtocol("Request URL is missing an 'http://' protocol.")

    _patch_async_client(monkeypatch, httpx.MockTransport(_raise))
    with pytest.raises(httpx.UnsupportedProtocol):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_generate_chunk_non_json_raises_request_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_async_client(
        monkeypatch,
        httpx.MockTransport(lambda _r: httpx.Response(200, text="not json")),
    )
    with pytest.raises(tts.TTSRequestError, match="non-JSON"):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_generate_chunk_unexpected_shape_raises_request_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_async_client(
        monkeypatch,
        httpx.MockTransport(lambda _r: httpx.Response(200, json={"weird": True})),
    )
    with pytest.raises(tts.TTSRequestError, match="Unexpected"):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


# --- reload ----------------------------------------------------------------


async def test_reload_posts_and_returns_body(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    transport, captured = _capture_transport(response=httpx.Response(200, json={"ok": True}))
    _patch_async_client(monkeypatch, transport)

    result = await tts.reload(get_settings())
    assert result == {"ok": True}
    assert captured["request"].url.path == "/reload"
    assert captured["request"].method == "POST"


async def test_reload_5xx_raises_provider_error(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_async_client(
        monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(503, text="oom"))
    )
    with pytest.raises(tts.TTSProviderError, match="503"):
        await tts.reload(get_settings())


# --- generate_chunk_with_retry ---------------------------------------------


async def test_retry_succeeds_after_transient_5xx(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5xx then 200: retry returns the successful result, never raises."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    get_settings.cache_clear()

    responses = iter([httpx.Response(500, text="boom"), _ok_generate()])

    def handler(_request):
        return next(responses)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    # Strip the exponential wait so the test doesn't sleep.
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    result = await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert result.wav_path == "/data/media/abc_chunk_0.wav"


async def test_retry_succeeds_after_server_disconnect(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wrapper killed mid-request (OOM) then back up: retry rides it out."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    get_settings.cache_clear()

    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            _server_disconnect(request)
        return _ok_generate()

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    result = await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert result.wav_path == "/data/media/abc_chunk_0.wav"
    assert calls["n"] == 2


async def test_select_voice_retry_succeeds_after_server_disconnect(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Voice selection must ride out a wrapper restart like generate does;
    otherwise the episode silently renders in the wrapper's resting voice."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    get_settings.cache_clear()

    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            _server_disconnect(request)
        return httpx.Response(200, json={"ok": True})

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    await tts.select_voice_with_retry(get_settings(), 1)
    assert calls["n"] == 2


async def test_default_retry_backoff_spans_wrapper_restart(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an OOM kill the wrapper needs ~40s to restart and reload its
    models. The default policy's cumulative backoff must exceed that window
    with margin, or every wrapper restart still fails the episode."""

    _patch_async_client(monkeypatch, httpx.MockTransport(_server_disconnect))

    waits: list[float] = []
    real_call = tenacity.wait_exponential.__call__

    def spy(self, retry_state):
        waits.append(real_call(self, retry_state))
        return 0

    monkeypatch.setattr(tenacity.wait_exponential, "__call__", spy)

    with pytest.raises(tts.TTSProviderError):
        await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert sum(waits) >= 60


async def test_retry_does_not_retry_on_4xx(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """4xx is non-retryable; first attempt raises and propagates."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    get_settings.cache_clear()

    attempts = {"n": 0}

    def handler(_request):
        attempts["n"] += 1
        return httpx.Response(400, text="bad")

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))

    with pytest.raises(tts.TTSRequestError, match="400"):
        await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert attempts["n"] == 1


async def test_retry_exhausts_then_raises_provider_error(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    get_settings.cache_clear()

    attempts = {"n": 0}

    def handler(_request):
        attempts["n"] += 1
        return httpx.Response(500, text="still down")

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    with pytest.raises(tts.TTSProviderError):
        await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert attempts["n"] == 3


# --- model/language switching (section 5) -----------------------------------


async def test_generate_payload_carries_language(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, captured = _capture_transport(response=_ok_generate())
    _patch_async_client(monkeypatch, transport)
    await tts.generate_chunk("hello", "ep1", 0, get_settings())
    body = json.loads(captured["request"].content)
    assert body["language"] == get_settings().TTS_LANGUAGE


async def test_select_model_posts_model_name(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok = httpx.Response(
        200,
        content=json.dumps({"ok": True, "model": "chatterbox-multilingual"}).encode(),
        headers={"content-type": "application/json"},
    )
    transport, captured = _capture_transport(response=ok)
    _patch_async_client(monkeypatch, transport)
    await tts.select_model(get_settings(), "chatterbox-multilingual")
    request = captured["request"]
    assert request.url.path == "/select-model"
    assert json.loads(request.content) == {"model": "chatterbox-multilingual"}


async def test_list_models_gets_wrapper_models(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok = httpx.Response(
        200,
        content=json.dumps(
            {"active": "chatterbox", "models": [{"name": "chatterbox", "languages": ["en"]}]}
        ).encode(),
        headers={"content-type": "application/json"},
    )
    transport, captured = _capture_transport(response=ok)
    _patch_async_client(monkeypatch, transport)
    body = await tts.list_models(get_settings())
    assert captured["request"].url.path == "/models"
    assert body["active"] == "chatterbox"


# --- connect-failure retry budget (0.55.0) ---------------------------------


async def test_connect_error_classifies_as_unreachable(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ConnectError is TTSUnreachableError, the subclass that earns the long
    elapsed-time budget, rather than a plain provider error."""

    get_settings.cache_clear()

    def handler(request):
        raise httpx.ConnectError("All connection attempts failed", request=request)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    with pytest.raises(tts.TTSUnreachableError):
        await tts.generate_chunk("hi", "ep", 0, get_settings())


async def test_connect_retry_outlasts_a_wrapper_cold_start(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The regression this fixes: an OOM-killed wrapper takes 60-99 s to reload,
    while the 7-attempt budget only covered 61 s of backoff, so the job died.
    More attempts than TTS_RETRY_COUNT must be allowed while the elapsed-time
    budget lasts."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "7")
    monkeypatch.setenv("TTS_CONNECT_RETRY_MAX_SECONDS", "180")
    get_settings.cache_clear()

    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        # Refuse for more attempts than the attempt budget would ever allow.
        if calls["n"] <= 9:
            raise httpx.ConnectError("All connection attempts failed", request=request)
        return _ok_generate()

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    result = await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert result.wav_path == "/data/media/abc_chunk_0.wav"
    assert calls["n"] == 10, "connect failures must not stop at TTS_RETRY_COUNT"


async def test_connect_retry_gives_up_once_the_time_budget_expires(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The long budget is a budget, not an infinite loop: a wrapper that never
    returns still surfaces a failure."""

    monkeypatch.setenv("TTS_CONNECT_RETRY_MAX_SECONDS", "0")
    get_settings.cache_clear()

    def handler(request):
        raise httpx.ConnectError("All connection attempts failed", request=request)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    with pytest.raises(tts.TTSUnreachableError):
        await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())


async def test_provider_error_still_bounded_by_attempt_count(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 5xx means the wrapper answered, so it keeps the attempt budget and must
    not inherit the connect-failure leash."""

    monkeypatch.setenv("TTS_RETRY_COUNT", "3")
    monkeypatch.setenv("TTS_CONNECT_RETRY_MAX_SECONDS", "180")
    get_settings.cache_clear()

    calls = {"n": 0}

    def handler(_request):
        calls["n"] += 1
        return httpx.Response(500, text="boom")

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    monkeypatch.setattr(tenacity.wait_exponential, "__call__", lambda self, rs: 0)

    with pytest.raises(tts.TTSProviderError):
        await tts.generate_chunk_with_retry("hi", "ep", 0, get_settings())
    assert calls["n"] == 3


def test_cache_identity_remote_extra_body(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_BACKEND", "openai-api")
    monkeypatch.setenv("TTS_API_BASE_URL", "https://tts.example.test/v1")
    monkeypatch.setenv("WHISPER_BACKEND", "off")

    def fingerprint(extra: str) -> str:
        monkeypatch.setenv("TTS_API_EXTRA_BODY", extra)
        get_settings.cache_clear()
        identity = tts.cache_identity(get_settings(), None)
        assert identity is not None
        return identity[2]

    empty = fingerprint("")
    assert empty == "https://tts.example.test/v1:tts-1:alloy"
    a = fingerprint('{"speed": 1.1, "lang": "en"}')
    assert a != empty
    assert a == fingerprint('{ "lang": "en",  "speed": 1.1 }')
    assert a != fingerprint('{"speed": 1.2, "lang": "en"}')
    get_settings.cache_clear()


async def test_restarting_503_is_unreachable(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    body = {"detail": {"error": "GPU OOM", "restarting": True, "cause": "x" * 500}}
    _patch_async_client(monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(503, json=body)))
    with pytest.raises(tts.TTSUnreachableError) as info:
        await tts.generate_chunk("hi", "ep", 0, get_settings())
    assert "x" * 500 in str(info.value)


async def test_plain_503_and_500_stay_provider_errors(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_settings.cache_clear()
    for response in (
        httpx.Response(503, json={"detail": {"error": "inference busy"}}),
        httpx.Response(500, json={"detail": {"error": "GPU OOM", "restarting": True}}),
        httpx.Response(503, text="not json"),
    ):
        _patch_async_client(monkeypatch, httpx.MockTransport(lambda _r, r=response: r))
        with pytest.raises(tts.TTSProviderError) as info:
            await tts.generate_chunk("hi", "ep", 0, get_settings())
        assert not isinstance(info.value, tts.TTSUnreachableError)
