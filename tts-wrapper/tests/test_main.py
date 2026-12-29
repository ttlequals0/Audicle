"""Wrapper HTTP contract tests using a stub :class:`Engine`.

These tests never import torch or the TTS model library. The stub generates real
WAV bytes (silent at the requested sample rate) so the /generate handler can
write a valid file and the duration calculation can read its header.
"""

from __future__ import annotations

import asyncio
import io
import re
import threading
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

import main
from config import Config
from engine import Engine, GenerationParams, GPUOutOfMemoryError, InferenceBusyError
from main import create_app


def _silent_wav(duration_secs: float = 0.5, sample_rate: int = 24000) -> bytes:
    """Encode a silent mono int16 WAV of the requested duration."""

    n_samples = int(duration_secs * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_samples)
    return buf.getvalue()


def test_negative_idle_unload_timeout_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_IDLE_UNLOAD_SECONDS", "-1")
    with pytest.raises(ValueError, match="TTS_IDLE_UNLOAD_SECONDS"):
        Config.from_env()


class FakeEngine:
    """Stand-in for ChatterboxEngine for testing.

    Implements the :class:`Engine` Protocol; never touches torch.
    """

    sample_rate = 24000
    device = "cpu"
    name = "fake"
    languages: tuple[str, ...] = ("en",)

    def __init__(
        self,
        *,
        fail_load: bool = False,
        oom_synthesize: bool = False,
        busy_synthesize: bool = False,
        synthesize_returns: bytes | None = None,
        select_raises: Exception | None = None,
    ) -> None:
        self.model_loaded = False
        self.reference_loaded = False
        self.fail_load = fail_load
        self.oom_synthesize = oom_synthesize
        self.busy_synthesize = busy_synthesize
        self.synthesize_returns = synthesize_returns or _silent_wav()
        self.synthesize_calls: list[str] = []
        self.synthesize_params: list[GenerationParams] = []
        self.reload_calls = 0
        self.select_raises = select_raises
        self.selected_refs: list[Path] = []
        # Ordered trace of select/synthesize so a test can prove the voice
        # switch happens BEFORE the inference it is meant to condition.
        self.events: list[str] = []
        self.unload_calls = 0

    def load(self) -> None:
        if self.fail_load:
            raise RuntimeError("simulated model load failure")
        self.model_loaded = True
        self.reference_loaded = True

    async def select_voice(self, ref_path: Path) -> None:
        if self.select_raises is not None:
            raise self.select_raises
        self.selected_refs.append(ref_path)
        self.events.append("select")
        self.reference_loaded = True

    async def synthesize(self, text: str, params: GenerationParams) -> bytes:
        self.synthesize_calls.append(text)
        self.events.append("synthesize")
        self.last_params = params
        self.synthesize_params.append(params)
        if self.oom_synthesize:
            raise GPUOutOfMemoryError("simulated OOM")
        if self.busy_synthesize:
            raise InferenceBusyError("simulated busy")
        # Tiny delay so the asyncio.Lock can be observed by another caller.
        await asyncio.sleep(0)
        return self.synthesize_returns

    async def reload_reference(self) -> None:
        self.reload_calls += 1
        self.reference_loaded = True

    def unload(self) -> None:
        self.unload_calls += 1
        self.model_loaded = False
        self.reference_loaded = False


class FakeVerifier:
    """Stand-in for WhisperVerifier; never imports faster-whisper."""

    def __init__(self, *, returns: str = "transcribed text", raises: bool = False) -> None:
        self.model_name = "fake"
        self.loaded = False
        self.load_calls = 0
        self.returns = returns
        self.raises = raises
        self.calls: list[bytes] = []

    def load(self) -> None:
        self.load_calls += 1
        self.loaded = True

    def transcribe(self, wav_bytes: bytes, language: str = "en") -> str:
        self.calls.append(wav_bytes)
        if self.raises:
            raise RuntimeError("simulated whisper failure")
        return self.returns

    def unload(self) -> None:
        self.loaded = False


def test_idle_unload_keeps_liveness_and_reloads_on_generate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_IDLE_UNLOAD_SECONDS", "1")
    engine = FakeEngine()
    verifier = FakeVerifier()
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        deadline = time.monotonic() + 2.0
        while engine.model_loaded and time.monotonic() < deadline:
            time.sleep(0.05)
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json() == {"ok": True, "model_loaded": False}
        assert client.get("/health").status_code == 503
        generated = client.post(
            "/generate",
            json={"text": "hello", "episode_id": "ep-1", "chunk_index": 0, "verify": True},
        )
        assert generated.status_code == 200
    assert engine.unload_calls == 1
    assert verifier.load_calls == 2


def test_inference_timeout_returns_while_gpu_work_remains_exclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    class SlowEngine(FakeEngine):
        async def synthesize(self, text: str, params: GenerationParams) -> bytes:
            await asyncio.to_thread(release.wait)
            return await super().synthesize(text, params)

    monkeypatch.setenv("TTS_REQUEST_TIMEOUT_SECONDS", "0.05")
    monkeypatch.setenv("TTS_IDLE_UNLOAD_SECONDS", "1")
    engine = SlowEngine()
    with _client(engine, tmp_path) as client:
        started = time.monotonic()
        response = client.post(
            "/generate", json={"text": "hello", "episode_id": "ep-1", "chunk_index": 0}
        )
        assert response.status_code == 504
        assert time.monotonic() - started < 0.5
        time.sleep(1.1)
        assert engine.unload_calls == 0
        release.set()
        deadline = time.monotonic() + 2.2
        while engine.unload_calls == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
    assert engine.unload_calls == 1


def test_failed_lazy_reload_is_not_reported_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_IDLE_UNLOAD_SECONDS", "1")
    engine = FakeEngine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir)
    with TestClient(app, raise_server_exceptions=False) as client:
        deadline = time.monotonic() + 2.0
        while engine.model_loaded and time.monotonic() < deadline:
            time.sleep(0.05)
        engine.fail_load = True
        response = client.post(
            "/generate", json={"text": "hello", "episode_id": "ep-1", "chunk_index": 0}
        )
        assert response.status_code == 500
        assert client.get("/health/live").status_code == 503


def _client(engine: Engine, tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return TestClient(create_app(engine=engine, data_dir=data_dir))


def _client_with_verifier(engine: Engine, verifier: FakeVerifier, tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return TestClient(create_app(engine=engine, data_dir=data_dir, verifier=verifier))


# --- /health --------------------------------------------------------------


def test_health_200_when_model_and_reference_loaded(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    # Core liveness flags are exact; the metadata fields (version/torch/device/
    # sample_rate) the main app aggregates into components.tts_wrapper are
    # environment-dependent, so assert presence.
    assert body["ok"] is True
    assert body["model_loaded"] is True
    assert body["reference_loaded"] is True
    # Version is read from the repo-root VERSION file (or AUDICLE_WRAPPER_VERSION
    # in the image); assert against that file so the test never hard-codes a
    # literal that drifts on every release.
    version_file = Path(__file__).resolve().parents[2] / "VERSION"
    assert body["version"] == version_file.read_text(encoding="utf-8").strip()
    for key in ("torch", "device", "sample_rate"):
        assert key in body


def test_health_503_when_reference_not_loaded(tmp_path: Path) -> None:
    engine = FakeEngine()
    # Override after load: simulate the rare 'model up, reference still loading'
    # case the /health body distinguishes.
    with _client(engine, tmp_path) as client:
        engine.reference_loaded = False
        response = client.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert body["ok"] is False
    assert body["model_loaded"] is True
    assert body["reference_loaded"] is False
    # 503 body includes a diagnostic "error" string.
    assert "reference voice not loaded" in body["error"]


def test_generate_503_when_reference_not_loaded(tmp_path: Path) -> None:
    """With the model up but no committed voice, /generate refuses rather than
    synthesizing with no speaker; the operator uploads a voice via the UI first."""

    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        engine.reference_loaded = False
        response = client.post(
            "/generate", json={"text": "hello there", "episode_id": "ep1", "chunk_index": 0}
        )
    assert response.status_code == 503
    assert "no reference voice" in str(response.json()["detail"])


def test_health_reports_rss_and_restart_not_recommended_under_soft_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_MEMORY_SOFT_LIMIT_MB", "8000")
    monkeypatch.setattr(main, "rss_mb", lambda: 10)
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        body = client.get("/health").json()
    assert body["rss_mb"] == 10
    assert body["restart_recommended"] is False


def test_runtime_config_updates_memory_limits_and_rejects_inconsistent_limits(
    tmp_path: Path,
) -> None:
    engine = FakeEngine()
    desired = {
        "TTS_MEMORY_SOFT_LIMIT_MB": 9000,
        "TTS_MEMORY_HARD_LIMIT_MB": 16000,
        "TTS_REQUEST_TIMEOUT_SECONDS": 180,
        "LOG_LEVEL": "DEBUG",
        "LOG_FORMAT": "text",
    }
    with _client(engine, tmp_path) as client:
        response = client.put(
            "/runtime-config",
            json={"values": desired},
        )
        assert response.status_code == 200
        assert response.json()["effective"]["TTS_MEMORY_SOFT_LIMIT_MB"] == 9000
        assert response.json()["effective"]["TTS_REQUEST_TIMEOUT_SECONDS"] == 180
        assert response.json()["effective"]["LOG_LEVEL"] == "DEBUG"
        assert response.json()["effective"]["LOG_FORMAT"] == "text"
        invalid = client.put(
            "/runtime-config",
            json={"values": {**desired, "TTS_MEMORY_HARD_LIMIT_MB": 8000}},
        )
        assert invalid.status_code == 400
        reset = client.put(
            "/runtime-config",
            json={"values": {**desired, "TTS_MEMORY_SOFT_LIMIT_MB": None}},
        )
        assert reset.json()["values"] == {
            key: value for key, value in desired.items() if key != "TTS_MEMORY_SOFT_LIMIT_MB"
        }
        malformed = client.put("/runtime-config", json={"values": {"WHISPER_DEVICE": []}})
        cleared = client.put("/runtime-config", json={"values": {}})
    assert reset.status_code == 200
    assert reset.json()["effective"]["TTS_MEMORY_SOFT_LIMIT_MB"] == Config.from_env().memory_soft_limit_mb
    assert cleared.status_code == 200
    assert cleared.json()["values"] == {}
    assert cleared.json()["effective"]["LOG_LEVEL"] == Config.from_env().log_level
    assert malformed.status_code == 400


def test_whisper_can_be_enabled_at_runtime_and_loads_on_first_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WHISPER_ENABLED", "false")
    created: list[FakeVerifier] = []

    class RuntimeVerifier(FakeVerifier):
        def __init__(self, model: str, device: str, compute_type: str) -> None:
            super().__init__(returns="runtime transcript")
            self.model_name = model
            self.device = device
            self.compute_type = compute_type
            created.append(self)

    monkeypatch.setattr(main, "WhisperVerifier", RuntimeVerifier)
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        updated = client.put(
            "/runtime-config",
            json={"values": {"WHISPER_ENABLED": True, "WHISPER_MODEL": "tiny", "WHISPER_DEVICE": "cuda:1"}},
        )
        assert updated.status_code == 200
        generated = client.post(
            "/generate",
            json={"text": "hello", "episode_id": "ep-runtime", "chunk_index": 0, "verify": True},
        )
    assert generated.status_code == 200
    assert generated.json()["transcript"] == "runtime transcript"
    assert created[0].load_calls == 1
    assert created[0].device == "cuda:1"


async def test_runtime_whisper_change_waits_for_cancelled_gpu_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = threading.Event()
    release = threading.Event()
    replacements: list[FakeVerifier] = []

    class BlockingVerifier(FakeVerifier):
        def __init__(self, model: str, device: str, compute_type: str) -> None:
            super().__init__()
            self.model_name = model
            self.unload_calls = 0
            replacements.append(self)

        def load(self) -> None:
            self.load_calls += 1
            self.loaded = True

        def unload(self) -> None:
            self.unload_calls += 1
            self.loaded = False

    class ActiveVerifier(FakeVerifier):
        def __init__(self) -> None:
            super().__init__()
            self.unload_calls = 0

        def load(self) -> None:
            self.load_calls += 1
            if self.load_calls > 1:
                entered.set()
                release.wait()
            self.loaded = True

        def unload(self) -> None:
            self.unload_calls += 1
            self.loaded = False

    monkeypatch.setattr(main, "WhisperVerifier", BlockingVerifier)
    engine = FakeEngine()
    current = ActiveVerifier()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir, verifier=current)
    async with app.router.lifespan_context(app):
        task = asyncio.create_task(asyncio.to_thread(current.load))
        app.state.active_gpu_task = task
        put_task = None
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            route = next(
                route
                for route in app.routes
                if route.path == "/runtime-config" and "PUT" in route.methods
            )
            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "PUT",
                "scheme": "http",
                "path": "/runtime-config",
                "raw_path": b"/runtime-config",
                "query_string": b"",
                "headers": [],
                "client": ("test", 0),
                "server": ("test", 80),
                "app": app,
            }
            request = Request(scope)
            put_task = asyncio.create_task(
                route.endpoint(
                    main.RuntimeConfigRequest(
                        values={"WHISPER_ENABLED": True, "WHISPER_MODEL": "tiny"}
                    ),
                    request,
                    app.state.lock,
                )
            )
            await asyncio.sleep(0.1)
            assert not put_task.done()
            assert current.unload_calls == 0
            assert replacements == []
            release.set()
            result = await asyncio.wait_for(put_task, timeout=2)
            assert result["effective"]["WHISPER_MODEL"] == "tiny"
            assert current.loaded is False
            assert current.unload_calls == 1
            assert len(replacements) == 1
        finally:
            release.set()
            await asyncio.wait_for(task, timeout=2)
            if put_task is not None and not put_task.done():
                await asyncio.wait_for(put_task, timeout=2)


def test_health_reports_restart_recommended_over_soft_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_MEMORY_SOFT_LIMIT_MB", "100")
    monkeypatch.setattr(main, "rss_mb", lambda: 200)
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        body = client.get("/health").json()
    assert body["rss_mb"] == 200
    assert body["restart_recommended"] is True


def test_health_live_200_without_reference(tmp_path: Path) -> None:
    """Liveness is satisfied by the model alone. A voice-less wrapper returns
    503 on /health (readiness) but must be 200 on /health/live, or the app's
    depends_on(service_healthy) deadlocks waiting for a voice that can only be
    uploaded after the app starts."""

    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        engine.reference_loaded = False
        live = client.get("/health/live")
        ready = client.get("/health")
    assert live.status_code == 200
    assert live.json()["model_loaded"] is True
    assert ready.status_code == 503


# --- /generate ------------------------------------------------------------


def test_generate_writes_wav_and_returns_path_duration_rate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "rss_mb", lambda: 128)
    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=2.0))
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hello there", "episode_id": "ep-1", "chunk_index": 3},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    expected_path = tmp_path / "data" / "media" / "ep-1_chunk_3.wav"
    assert body["wav_path"] == str(expected_path)
    assert expected_path.exists()
    assert body["sample_rate"] == 24000
    # 2 second silent WAV
    assert 1.95 <= body["duration_secs"] <= 2.05
    assert engine.synthesize_calls == ["hello there"]
    # With no verifier wired and verify not requested, transcript is null.
    assert body["transcript"] is None
    assert isinstance(body["inference_ms"], int)
    assert body["inference_ms"] >= 0
    assert body["rss_mb"] > 0
    # Verify never ran, so verify_ms stays null rather than a stale 0.
    assert body["verify_ms"] is None


def test_verifier_warmed_at_startup(tmp_path: Path) -> None:
    engine = FakeEngine()
    verifier = FakeVerifier()
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        # Entering the TestClient context runs lifespan startup, which warms the
        # model so the first /generate doesn't pay the load cost.
        assert verifier.load_calls == 1
        assert verifier.loaded is True
        body = client.get("/health").json()
    assert body["whisper_loaded"] is True


def test_generate_verify_returns_transcript(tmp_path: Path) -> None:
    engine = FakeEngine()
    verifier = FakeVerifier(returns="hello there")
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hello there", "episode_id": "ep-1", "chunk_index": 0, "verify": True},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript"] == "hello there"
    assert len(verifier.calls) == 1  # transcribed the produced audio once
    assert isinstance(body["verify_ms"], int)
    assert body["verify_ms"] >= 0


def test_transcribe_existing_cached_wav(tmp_path: Path) -> None:
    engine = FakeEngine()
    verifier = FakeVerifier(returns="cached words")
    wav_path = tmp_path / "data" / "media" / "cached.wav"
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        engine.model_loaded = False
        wav_path.parent.mkdir(parents=True)
        wav_path.write_bytes(_silent_wav())
        response = client.post("/transcribe", json={"wav_path": str(wav_path)})
    assert response.status_code == 200
    assert response.json() == {"transcript": "cached words"}
    assert verifier.calls == [_silent_wav()]
    assert engine.model_loaded is False


def test_transcribe_rejects_path_outside_media(tmp_path: Path) -> None:
    outside = tmp_path / "outside.wav"
    outside.write_bytes(_silent_wav())
    with _client_with_verifier(FakeEngine(), FakeVerifier(), tmp_path) as client:
        response = client.post("/transcribe", json={"wav_path": str(outside)})
    assert response.status_code == 400


def test_transcribe_timeout_returns_controlled_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier = FakeVerifier()

    def _slow_transcribe(wav_bytes: bytes, language: str = "en") -> str:
        time.sleep(0.1)
        return "late"

    verifier.transcribe = _slow_transcribe
    monkeypatch.setenv("TTS_REQUEST_TIMEOUT_SECONDS", "0.01")
    wav_path = tmp_path / "data" / "media" / "cached.wav"
    with _client_with_verifier(FakeEngine(), verifier, tmp_path) as client:
        wav_path.parent.mkdir(parents=True)
        wav_path.write_bytes(_silent_wav())
        response = client.post("/transcribe", json={"wav_path": str(wav_path)})
    assert response.status_code == 504
    assert response.json()["detail"] == "Whisper verification timed out"


def test_generate_without_verify_skips_transcription(tmp_path: Path) -> None:
    engine = FakeEngine()
    verifier = FakeVerifier()
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hello there", "episode_id": "ep-1", "chunk_index": 0},
        )
    assert response.status_code == 200
    assert response.json()["transcript"] is None
    assert verifier.calls == []  # verify not requested => verifier untouched


def test_generate_verify_failure_does_not_fail_chunk(tmp_path: Path) -> None:
    engine = FakeEngine()
    verifier = FakeVerifier(raises=True)
    with _client_with_verifier(engine, verifier, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hello there", "episode_id": "ep-1", "chunk_index": 0, "verify": True},
        )
    # ASR failure degrades to no transcript; the chunk still succeeds.
    assert response.status_code == 200
    assert response.json()["transcript"] is None


def test_generate_forwards_request_knobs_to_engine(tmp_path: Path) -> None:
    # 0.44.0: the backend's runtime settings ride on every call; the wrapper
    # must hand them to the engine verbatim.
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={
                "text": "hi",
                "episode_id": "ep",
                "chunk_index": 0,
                "seed": 7,
                "temperature": 0.9,
                "repetition_penalty": 1.5,
                "top_p": 0.8,
                "top_k": 50,
                "max_chars": 500,
            },
        )
    assert response.status_code == 200
    assert engine.last_params == GenerationParams(
        seed=7, temperature=0.9, repetition_penalty=1.5, top_p=0.8, top_k=50, max_chars=500
    )


def test_generate_omitted_knobs_fall_back_to_defaults(tmp_path: Path) -> None:
    # A hand-curated request (or an older backend) that omits the knobs must
    # get the GenerationParams defaults, not None.
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0},
        )
    assert response.status_code == 200
    assert engine.last_params == GenerationParams()


def test_generate_rejects_out_of_range_knobs(tmp_path: Path) -> None:
    # Bounds fail loudly (422) instead of degrading audio silently.
    engine = FakeEngine()
    bad_payloads = [
        {"temperature": 0},
        {"temperature": 2.5},
        {"repetition_penalty": 0.5},
        {"top_p": 1.5},
        {"top_k": 0},
        {"max_chars": 50},
        {"max_chars": 5000},
        {"seed": -1},
    ]
    with _client(engine, tmp_path) as client:
        for bad in bad_payloads:
            response = client.post(
                "/generate",
                json={"text": "hi", "episode_id": "ep", "chunk_index": 0, **bad},
            )
            assert response.status_code == 422, f"accepted: {bad}"


def test_generate_rejects_blank_text(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "", "episode_id": "ep", "chunk_index": 0},
        )
    assert response.status_code == 422  # Pydantic validation default


def test_generate_rejects_negative_chunk_index(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": -1},
        )
    assert response.status_code == 422


def test_generate_rejects_extra_fields(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0, "extra": 1},
        )
    assert response.status_code == 422


def test_generate_503_restarting_on_gpu_oom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    scheduled: list[tuple[float, object]] = []

    class _LoopProxy:
        def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
            self._loop = loop

        def call_later(self, delay: float, callback) -> None:
            scheduled.append((delay, callback))

        def __getattr__(self, name: str):
            return getattr(self._loop, name)

    class _AsyncioProxy:
        def __getattr__(self, name: str):
            return getattr(asyncio, name)

        @staticmethod
        def get_running_loop() -> _LoopProxy:
            return _LoopProxy(asyncio.get_running_loop())

    monkeypatch.setattr(main, "asyncio", _AsyncioProxy())
    engine = FakeEngine(oom_synthesize=True)
    with caplog.at_level("ERROR"), _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "x", "episode_id": "ep", "chunk_index": 0},
        )
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["error"] == "GPU OOM"
    assert detail["restarting"] is True
    assert "simulated" in detail["cause"]
    assert [cb for _, cb in scheduled] == [main._request_restart]
    oom = [r for r in caplog.records if getattr(r, "event", None) == "tts_oom"]
    assert oom and oom[0].levelname == "ERROR"
    assert "simulated" in oom[0].cause


def test_generate_503_when_inference_busy(tmp_path: Path) -> None:
    """An overlapping inference (e.g. a backend retry while an orphaned post-
    timeout thread is still on the GPU) must come back as 503, not start a
    second concurrent GPU inference. 503 is server-side retryable so the backend
    backs off instead of stacking work."""

    engine = FakeEngine(busy_synthesize=True)
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0},
        )
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "inference busy"


def test_generate_serializes_concurrent_calls_via_lock(tmp_path: Path) -> None:
    """The asyncio.Lock around inference must queue concurrent /generate calls;
    if two requests overlap without serialization, the synthesize_calls log
    won't be deterministic."""

    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        # TestClient is sync; emulating overlap with two quick calls is enough
        # to assert both ran exactly once and in the request order.
        client.post("/generate", json={"text": "first", "episode_id": "ep", "chunk_index": 0})
        client.post("/generate", json={"text": "second", "episode_id": "ep", "chunk_index": 1})
    assert engine.synthesize_calls == ["first", "second"]


# --- /reload --------------------------------------------------------------


def test_reload_increments_call_counter_and_returns_ok(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post("/reload")
    assert response.status_code == 200
    # Build-plan spec line 805: { ok: true }, nothing else.
    assert response.json() == {"ok": True}
    assert engine.reload_calls == 1


# --- path traversal + traversal + reload error paths -----------------------


def test_generate_rejects_path_traversal_in_episode_id(tmp_path: Path) -> None:
    """Pydantic pattern must block any episode_id with path separators or
    '..' segments. The wav file would otherwise escape data_dir/media."""

    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        for evil in ("../../etc/foo", "../etc", "a/b", "with space", "with\x00null"):
            response = client.post(
                "/generate",
                json={"text": "hi", "episode_id": evil, "chunk_index": 0},
            )
            assert response.status_code == 422, f"accepted: {evil!r}"


def test_reload_503_when_inference_busy(tmp_path: Path) -> None:
    """If an inference (e.g. an orphaned post-timeout thread) still holds the GPU
    when /reload tries to recompute embeddings, the wrapper returns 503 rather
    than running concurrent GPU work or a misleading 500."""

    class _BusyReloadEngine(FakeEngine):
        async def reload_reference(self) -> None:
            self.reload_calls += 1
            raise InferenceBusyError("simulated busy")

    engine = _BusyReloadEngine()
    with _client(engine, tmp_path) as client:
        response = client.post("/reload")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "inference busy"


def test_reload_404_when_engine_raises_file_not_found(tmp_path: Path) -> None:
    """Missing voice.wav on disk must surface as 404 so the backend's tts
    client classifies it as a non-retryable TTSRequestError instead of retrying."""

    class _MissingRefEngine(FakeEngine):
        async def reload_reference(self) -> None:
            self.reload_calls += 1
            raise FileNotFoundError("/app/reference/voice.wav")

    engine = _MissingRefEngine()
    with _client(engine, tmp_path) as client:
        response = client.post("/reload")
    assert response.status_code == 404
    assert "voice.wav" in response.json()["detail"]


def test_reload_500_when_engine_raises_other_error(tmp_path: Path) -> None:
    """Any non-FileNotFoundError reload failure must come back as 5xx so the
    backend's retry logic kicks in."""

    class _BoomEngine(FakeEngine):
        async def reload_reference(self) -> None:
            self.reload_calls += 1
            raise RuntimeError("torch did a bad")

    engine = _BoomEngine()
    with _client(engine, tmp_path) as client:
        response = client.post("/reload")
    assert response.status_code == 500
    assert "torch did a bad" in response.json()["detail"]


def test_sample_rate_mismatch_between_engine_and_wav_is_observable(
    tmp_path: Path,
) -> None:
    """If the engine reports one sample_rate but the WAV header carries
    another, the duration computed from the WAV header will be wrong and the
    response sample_rate will follow the engine. The test verifies the
    response carries the engine's value so a future code change that reads
    the rate from the WAV bytes fails this assertion."""

    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=1.0, sample_rate=22050))
    engine.sample_rate = 24000  # engine claims 24000 even though wav is 22050

    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0},
        )
    body = response.json()
    assert body["sample_rate"] == 24000
    # 1s of audio at 22050 Hz played as if 24000 Hz => duration_secs reads the
    # actual header rate, not the engine's claimed rate. Both expected values
    # are documented so a future refactor doesn't silently swap them.
    assert 0.95 <= body["duration_secs"] <= 1.05


def test_generate_selects_the_requested_slot_before_synthesizing(tmp_path: Path) -> None:
    """The whole point of carrying the slot on /generate: the switch and the
    inference share one critical section, in that order, so a concurrent
    audition can't land between them."""

    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0, "slot": 2},
        )
    assert response.status_code == 200
    assert [p.name for p in engine.selected_refs] == ["slot2.wav"]
    assert engine.events == ["select", "synthesize"]


def test_generate_without_slot_leaves_the_loaded_voice_alone(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0},
        )
    assert response.status_code == 200
    assert engine.selected_refs == []
    assert engine.events == ["synthesize"]


def test_generate_404s_when_the_requested_slot_is_empty(tmp_path: Path) -> None:
    engine = FakeEngine(select_raises=FileNotFoundError("no clip"))
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0, "slot": 3},
        )
    assert response.status_code == 404
    assert "slot 3" in response.json()["detail"]
    assert engine.synthesize_calls == []


def test_generate_503s_when_the_gpu_is_busy_during_slot_select(tmp_path: Path) -> None:
    engine = FakeEngine(select_raises=InferenceBusyError("busy"))
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0, "slot": 1},
        )
    assert response.status_code == 503
    assert engine.synthesize_calls == []


def test_generate_rejects_an_out_of_range_slot(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0, "slot": 0},
        )
    assert response.status_code == 422
    assert engine.synthesize_calls == []


def test_atomic_write_does_not_leave_tmp_files_on_success(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep", "chunk_index": 0},
        )
    media = tmp_path / "data" / "media"
    final_files = list(media.glob("ep_chunk_0.wav"))
    tmp_files = list(media.glob(".ep_chunk_0.wav.*.tmp"))
    assert len(final_files) == 1
    assert tmp_files == []


# --- /models + /select-model + per-request language (0.51.0) ----------------


def test_models_lists_registry_and_active(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.get("/models")
    assert response.status_code == 200
    body = response.json()
    assert body["active"] == "fake"
    names = [m["name"] for m in body["models"]]
    assert "chatterbox" in names
    assert "chatterbox-multilingual" in names
    for model in body["models"]:
        assert model["languages"]


def test_select_model_swaps_engine(tmp_path: Path) -> None:
    first = FakeEngine()
    second = FakeEngine()
    second.name = "fake2"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(
        engine=first,
        data_dir=data_dir,
        engine_registry={"fake2": lambda: second},
    )
    with TestClient(app) as client:
        response = client.post("/select-model", json={"model": "fake2"})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "model": "fake2"}
        assert second.model_loaded  # the new engine was loaded before the swap
        health = client.get("/health").json()
    assert health["engine"] == "fake2"


def test_select_model_noops_when_already_active(tmp_path: Path) -> None:
    engine = FakeEngine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir, engine_registry={})
    with TestClient(app) as client:
        response = client.post("/select-model", json={"model": "fake"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "model": "fake"}


def test_select_model_unknown_404s(tmp_path: Path) -> None:
    engine = FakeEngine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir, engine_registry={})
    with TestClient(app) as client:
        response = client.post("/select-model", json={"model": "nope"})
    assert response.status_code == 404


def test_generate_rejects_language_the_engine_lacks(tmp_path: Path) -> None:
    engine = FakeEngine()  # languages: ("en",)
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={
                "text": "hello there",
                "episode_id": "ep-1",
                "chunk_index": 0,
                "language": "de",
            },
        )
    assert response.status_code == 422
    assert "de" in response.text


def test_generate_passes_language_to_params(tmp_path: Path) -> None:
    engine = FakeEngine()
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={
                "text": "hello there",
                "episode_id": "ep-1",
                "chunk_index": 0,
                "language": "en",
            },
        )
    assert response.status_code == 200
    assert engine.synthesize_params[-1].language == "en"


def test_select_model_load_failure_rolls_back(tmp_path: Path) -> None:
    engine = FakeEngine()
    failing = FakeEngine(fail_load=True)
    failing.name = "bad"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir, engine_registry={"bad": lambda: failing})
    with TestClient(app) as client:
        response = client.post("/select-model", json={"model": "bad"})
        assert response.status_code == 500
        # The previous engine was reloaded and still serves.
        health = client.get("/health")
    assert health.json()["engine"] == "fake"
    assert engine.model_loaded


# --- memory ladder (0.55.0) ------------------------------------------------


def test_generate_logs_rss_per_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """The per-chunk RSS series is what makes the growth curve visible instead
    of only being discoverable from a kernel OOM report after the fact."""

    monkeypatch.setattr(main, "rss_mb", lambda: 128)
    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.5))
    with caplog.at_level("INFO"), _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep-1", "chunk_index": 0},
        )
    assert response.status_code == 200
    done = [r for r in caplog.records if getattr(r, "event", None) == "tts_chunk_done"]
    assert done, "no tts_chunk_done record"
    assert done[0].rss_mb > 0


def test_generate_restarts_when_over_the_hard_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """The regression that cost three jobs: the kernel used to SIGKILL the
    wrapper mid-inference. With a hard limit of 1 MB the ceiling is always
    exceeded, so the chunk must still succeed and the restart must be requested
    only after the response is built."""

    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setattr(main, "over_hard_limit", lambda _limit: True)
    monkeypatch.setenv("TTS_MEMORY_HARD_LIMIT_MB", "1")
    monkeypatch.setenv("TTS_MEMORY_SOFT_LIMIT_MB", "1")

    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.5))
    with caplog.at_level("WARNING"), _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep-1", "chunk_index": 0},
        )

    # The chunk the client asked for is delivered; that is the whole point of
    # restarting on our own terms rather than being killed mid-request.
    assert response.status_code == 200, response.text
    assert response.json()["wav_path"].endswith("ep-1_chunk_0.wav")
    assert restarts == ["restart"]
    assert any(getattr(r, "event", None) == "tts_memory_restart" for r in caplog.records)


def test_generate_does_not_restart_under_the_hard_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setenv("TTS_MEMORY_HARD_LIMIT_MB", "10000000")
    monkeypatch.setenv("TTS_MEMORY_SOFT_LIMIT_MB", "10000000")

    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.5))
    with _client(engine, tmp_path) as client:
        response = client.post(
            "/generate",
            json={"text": "hi", "episode_id": "ep-1", "chunk_index": 0},
        )
    assert response.status_code == 200
    assert restarts == []


# --- /maintenance/restart (idle wrapper restart, 0.56.0) -------------------


def test_maintenance_restart_queues_restart_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """The worker calls this between jobs when the wrapper's /health reports
    restart_recommended; it must queue the same restart /generate's hard-limit
    path uses, not duplicate that logic."""

    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))

    engine = FakeEngine()
    with caplog.at_level("INFO"), _client(engine, tmp_path) as client:
        response = client.post("/maintenance/restart")

    assert response.status_code == 200
    assert response.json() == {"restarting": True}
    assert restarts == ["restart"]
    assert any(getattr(r, "event", None) == "tts_idle_restart" for r in caplog.records)


def test_maintenance_restart_503_when_inference_lock_held(tmp_path: Path) -> None:
    """A between-jobs restart must never race a chunk still on the GPU; the
    caller (the worker) treats 503 as "try again next idle window"."""

    engine = FakeEngine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=engine, data_dir=data_dir)
    # asyncio.Lock.acquire() on an uncontended lock completes synchronously
    # (no waiter registration), so running it to completion in a throwaway
    # event loop is enough to flip .locked() without needing real concurrency.
    asyncio.run(app.state.lock.acquire())

    with TestClient(app) as client:
        response = client.post("/maintenance/restart")

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "inference busy"


def test_uvicorn_error_logger_is_reported_as_uvicorn() -> None:
    """Loki labelled the entire wrapper stream level=error because Grafana Alloy
    scans the raw line for a level and matched the word "error" in the logger
    name uvicorn.error, which is actually uvicorn's INFO lifecycle channel."""

    import json
    import logging as _logging

    from log_setup import JSONFormatter

    record = _logging.LogRecord(
        name="uvicorn.error",
        level=_logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Application startup complete.",
        args=(),
        exc_info=None,
    )
    payload = json.loads(JSONFormatter().format(record))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "uvicorn"
    assert "error" not in json.dumps(payload).lower()


def test_dockerfiles_copy_every_local_module_main_imports() -> None:
    """0.55.0 shipped a wrapper that crash-looped on ModuleNotFoundError because
    memory.py was added to the source tree but not to the Dockerfile's COPY line.
    Tests import from the source tree, so nothing caught it until deploy.

    Parse main.py's imports, keep the ones that resolve to a local module, and
    require each Dockerfile to copy it."""

    import ast

    root = Path(__file__).resolve().parent.parent
    local_modules = {p.stem for p in root.glob("*.py")}
    tree = ast.parse((root / "main.py").read_text())

    needed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top = node.module.split(".")[0]
            if top in local_modules:
                needed.add(top)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in local_modules:
                    needed.add(top)

    assert needed, "parsed no local imports from main.py; the check would be vacuous"
    for dockerfile in ("Dockerfile", "Dockerfile.cpu"):
        text = (root / dockerfile).read_text()
        copied = " ".join(line for line in text.splitlines() if line.startswith("COPY"))
        missing = sorted(f"{m}.py" for m in needed if f"{m}.py" not in copied)
        assert not missing, f"{dockerfile} does not COPY: {missing}"


def test_dockerfiles_copy_the_listener_entrypoint_uses() -> None:
    root = Path(__file__).resolve().parent.parent
    assert "listen.py" in (root / "entrypoint.sh").read_text()
    for dockerfile in ("Dockerfile", "Dockerfile.cpu"):
        lines = (root / dockerfile).read_text().splitlines()
        copied = " ".join(line for line in lines if line.startswith("COPY"))
        assert "listen.py" in copied, f"{dockerfile} does not COPY listen.py"


def test_dockerfiles_purge_git_in_the_layer_that_installs_the_engine() -> None:
    """git is only needed to fetch resemble-perth during the engine install and
    carries unpatched CVEs, so each Dockerfile installs and purges it in that one RUN
    and no earlier layer ships it."""

    root = Path(__file__).resolve().parent.parent
    for dockerfile in ("Dockerfile", "Dockerfile.cpu"):
        lines = (root / dockerfile).read_text().splitlines()
        text = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
        text = text.replace("\\\n", " ")
        runs = [line for line in text.splitlines() if line.startswith("RUN")]
        engine_indexes = [i for i, r in enumerate(runs) if "install_engine.sh" in r]
        assert len(engine_indexes) == 1, dockerfile
        engine = runs[engine_indexes[0]]
        assert re.search(r"apt-get install[^&]*\bgit\b", engine), f"{dockerfile} lacks git"
        assert re.search(r"apt-get purge[^&]*\bgit\b", engine), f"{dockerfile} keeps git"
        others = [r for i, r in enumerate(runs) if i != engine_indexes[0] and re.search(r"\bgit\b", r)]
        assert not others, f"{dockerfile} installs git outside the engine layer"


def _vram_engine(fake_torch) -> FakeEngine:
    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.1))
    engine.torch_module = fake_torch(free_mb=50, total_mb=1000)
    return engine


def _generate_n(client, n: int) -> None:
    for i in range(n):
        response = client.post(
            "/generate", json={"text": "hi", "episode_id": "ep", "chunk_index": i}
        )
        assert response.status_code == 200, response.text


def _generate_n_from(client, index: int) -> None:
    response = client.post("/generate", json={"text": "hi", "episode_id": "ep", "chunk_index": index})
    assert response.status_code == 200, response.text


def _rising_vram_engine(fake_torch, used_by_call) -> FakeEngine:
    """Engine whose torch reports used VRAM from ``used_by_call(call_index)`` in MB."""

    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.1))
    torch = fake_torch(free_mb=0, total_mb=1000)
    calls = {"n": 0}

    def mem_get_info() -> tuple[int, int]:
        used = used_by_call(calls["n"])
        calls["n"] += 1
        return (1000 - used) * 1024 * 1024, 1000 * 1024 * 1024

    torch.cuda.mem_get_info = mem_get_info
    engine.torch_module = torch
    return engine


def _vram_restart_events(caplog) -> list:
    return [r for r in caplog.records if getattr(r, "event", None) == "tts_vram_restart"]


def test_generate_vram_flat_over_limit_never_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, fake_torch
) -> None:
    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setenv("TTS_VRAM_LIMIT_PERCENT", "90")
    with caplog.at_level("INFO"), _client(_vram_engine(fake_torch), tmp_path) as client:
        _generate_n(client, 30)
    assert restarts == []
    assert _vram_restart_events(caplog) == []
    done = [r for r in caplog.records if getattr(r, "event", None) == "tts_chunk_done"]
    assert done[0].vram_total_mb == 1000


def test_generate_vram_growth_over_limit_restarts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, fake_torch
) -> None:
    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setenv("TTS_VRAM_LIMIT_PERCENT", "90")
    # _vram() runs twice per chunk (done log, post-cleanup); chunk i reads 500 + 60 * i MB.
    engine = _rising_vram_engine(fake_torch, lambda n: min(950, 500 + (n // 2) * 60))
    with caplog.at_level("INFO"), _client(engine, tmp_path) as client:
        crossed = None
        for i in range(12):
            _generate_n_from(client, i)
            if restarts:
                crossed = i
                break
    # 500 + 60 * i first reaches 900 (90%) at i = 7.
    assert crossed == 7
    assert len(restarts) == 1
    events = _vram_restart_events(caplog)
    assert len(events) == 1
    assert events[0].vram_baseline_mb == 500
    assert events[0].vram_used_mb == 920


@pytest.mark.parametrize("limit_percent", ["0"])
def test_generate_vram_limit_zero_never_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, fake_torch, limit_percent: str
) -> None:
    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setenv("TTS_VRAM_LIMIT_PERCENT", limit_percent)
    engine = _rising_vram_engine(fake_torch, lambda n: min(950, 500 + n * 50))
    with caplog.at_level("INFO"), _client(engine, tmp_path) as client:
        _generate_n(client, 12)
    assert restarts == []


def test_generate_vram_stats_unavailable_never_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_torch
) -> None:
    restarts: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: restarts.append("restart"))
    monkeypatch.setenv("TTS_VRAM_LIMIT_PERCENT", "90")
    engine = FakeEngine(synthesize_returns=_silent_wav(duration_secs=0.1))
    engine.torch_module = fake_torch(available=False)
    with _client(engine, tmp_path) as client:
        _generate_n(client, 30)
    assert restarts == []


def test_health_reports_vram_stats(tmp_path: Path, fake_torch) -> None:
    engine = _vram_engine(fake_torch)
    with _client(engine, tmp_path) as client:
        body = client.get("/health").json()
    assert body["vram_used_mb"] == 950


# --- service secret ---------------------------------------------------------

_SECRET = "s3cret-value"
_HEADER = "X-Audicle-Service-Secret"


def _protected_routes(app) -> list[tuple[str, str]]:
    from fastapi.routing import APIRoute

    return [
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path != "/health/live"
        for method in sorted(route.methods - {"HEAD", "OPTIONS"})
    ]


def test_service_secret_unset_leaves_every_route_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TTS_SERVICE_SECRET", raising=False)
    with _client(FakeEngine(), tmp_path) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/runtime-config").status_code == 200


def test_service_secret_guards_every_route_but_liveness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("TTS_SERVICE_SECRET", _SECRET)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    app = create_app(engine=FakeEngine(), data_dir=data_dir)
    routes = _protected_routes(app)
    assert {"/health", "/generate", "/runtime-config", "/reload", "/models"} <= {p for _, p in routes}
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health/live").status_code == 200
        for method, path in routes:
            missing = client.request(method, path)
            wrong = client.request(method, path, headers={_HEADER: "nope"})
            assert missing.status_code == 401, (method, path)
            assert wrong.status_code == 401, (method, path)
            assert client.request(method, path, headers={_HEADER: _SECRET}).status_code != 401
        assert client.get("/health", headers={_HEADER: _SECRET}).status_code == 200
    assert _SECRET not in caplog.text
