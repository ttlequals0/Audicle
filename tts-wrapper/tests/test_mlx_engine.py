"""MlxEngine tests. No mlx or mlx-audio is installed here: a fake adapter stands in
for every MLX call, so these prove the wrapper-side logic, not the MLX runtime."""

from __future__ import annotations

import inspect
import io
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import main
import memory
import mlx_engine
from chatterbox_engine import ChatterboxEngine
from config import Config
from engine import GenerationParams, GPUOutOfMemoryError, InferenceBusyError
from mlx_engine import MlxAdapter, MlxEngine, MlxMultilingualEngine, MlxUnavailableError

_MB = 1024 * 1024
_SR = 24000
_real_load_watermarker = mlx_engine.load_watermarker


@pytest.fixture(autouse=True)
def watermark_loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fake the per-process watermarker for every test; records each load."""
    loads: list[str] = []

    def fake():
        loads.append("load_watermarker")
        return lambda audio, sr: audio * 0.5

    monkeypatch.setattr(mlx_engine, "load_watermarker", fake)
    _real_load_watermarker.cache_clear()
    return loads



# Signatures copied from mlx-audio 0.6.13 (mlx_audio/tts/models/chatterbox_turbo/
# chatterbox_turbo.py and chatterbox/chatterbox.py), without the trailing **kwargs
# the real methods carry, so an unknown or misspelled keyword fails here instead
# of being silently swallowed on a Mac.
def _turbo_generate(
    text, repetition_penalty=1.2, min_p=0.0, top_p=0.95, ref_audio=None, sample_rate=None,
    exaggeration=0.0, cfg_weight=0.0, temperature=0.8, top_k=1000, norm_loudness=True,
    stream=False, streaming_interval=2.0, split_pattern=r"(?<=[.!?])\s+", max_tokens=800,
): ...


def _multilingual_generate(
    text, audio_prompt=None, audio_prompt_sr=None, conds=None, exaggeration=0.1,
    cfg_weight=0.5, temperature=0.8, repetition_penalty=1.2, min_p=0.05, top_p=1.0,
    max_new_tokens=1000, ref_audio=None, voice=None, speed=1.0, lang_code="en",
    max_tokens=None, verbose=True, stream=False, streaming_interval=2.0,
): ...


def _turbo_prepare(ref_audio, sample_rate=None, exaggeration=0.5, norm_loudness=True): ...


def _multilingual_prepare(ref_wav, ref_sr, exaggeration=0.5): ...


class FakeAdapter:
    """Records every MLX-facing call; returns fixed-length audio."""

    def __init__(self, *, piece_secs: float = 0.2, sample_rate: int | None = _SR) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.generate_kwargs: list[dict[str, Any]] = []
        self.raise_on_generate: Exception | None = None
        self.raise_on_prepare: Exception | None = None
        self._len = int(_SR * piece_secs)
        self._rate = sample_rate

    def load_model(self, repo: str) -> object:
        self.calls.append(("load_model", repo))
        return SimpleNamespace(repo=repo, multilingual="multilingual" in repo)

    def model_sample_rate(self, model: Any) -> int | None:
        return self._rate

    def prepare_turbo(self, model: Any, ref_path: str, exaggeration: float) -> None:
        self._prepare("prepare_turbo", ref_path, exaggeration)

    def prepare_multilingual(self, model: Any, ref_path: str, exaggeration: float) -> None:
        self._prepare("prepare_multilingual", ref_path, exaggeration)

    def _prepare(self, kind: str, ref_path: str, exaggeration: float) -> None:
        if kind == "prepare_turbo":
            inspect.signature(_turbo_prepare).bind(ref_path, exaggeration=exaggeration)
        else:
            inspect.signature(_multilingual_prepare).bind(ref_path, None, exaggeration=exaggeration)
        if self.raise_on_prepare is not None:
            raise self.raise_on_prepare
        self.calls.append((kind, ref_path, exaggeration))

    def generate(self, model: Any, text: str, **kwargs: Any) -> tuple[np.ndarray, int]:
        if self.raise_on_generate is not None:
            raise self.raise_on_generate
        real = _multilingual_generate if model.multilingual else _turbo_generate
        inspect.signature(real).bind(text=text, **kwargs)
        self.calls.append(("generate", text))
        self.generate_kwargs.append(kwargs)
        return np.full(self._len, 0.25, dtype=np.float32), _SR

    def seed(self, seed: int) -> None:
        self.calls.append(("seed", seed))

    def empty_device_cache(self) -> None:
        self.calls.append(("empty_device_cache",))

    def device_memory_stats(self) -> dict[str, int]:
        return {
            "vram_allocated_mb": 700,
            "vram_reserved_mb": 100,
            "vram_peak_mb": 900,
            "vram_used_mb": 700,
            "vram_total_mb": 10000,
        }

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def ref_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "reference"
    (root / "voices").mkdir(parents=True)
    monkeypatch.setenv("TTS_REFERENCE_PATH", str(root / "voice.wav"))
    monkeypatch.setenv("TTS_DEVICE", "mlx")
    return root


def _slot(ref_dir: Path, n: int) -> Path:
    path = ref_dir / "voices" / f"slot{n}.wav"
    path.write_bytes(b"RIFF")
    return path


def _engine(cls=MlxEngine, adapter: FakeAdapter | None = None) -> tuple[MlxEngine, FakeAdapter]:
    fake = adapter or FakeAdapter()
    return cls(Config.from_env(), adapter_factory=lambda: fake), fake


def _params(**overrides: Any) -> GenerationParams:
    return GenerationParams(**{"seed": 7, **overrides})


def _wav_samples(data: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(data)) as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)


# --- selection and startup ---------------------------------------------------


def test_config_accepts_mlx_and_whisper_follows_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_DEVICE", "mlx")
    cfg = Config.from_env()
    assert (cfg.device, cfg.whisper_device, cfg.whisper_compute_type) == ("mlx", "cpu", "int8")
    assert cfg.mlx_turbo_repo == "mlx-community/chatterbox-turbo-8bit"
    assert cfg.mlx_multilingual_repo == "mlx-community/chatterbox-multilingual-v3"
    assert cfg.mlx_watermark is True


def test_repo_ids_and_watermark_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_MLX_TURBO_REPO", "org/turbo-pin")
    monkeypatch.setenv("TTS_MLX_MULTILINGUAL_REPO", "org/mtl-pin")
    monkeypatch.setenv("TTS_MLX_WATERMARK", "false")
    cfg = Config.from_env()
    assert (cfg.mlx_turbo_repo, cfg.mlx_multilingual_repo, cfg.mlx_watermark) == (
        "org/turbo-pin",
        "org/mtl-pin",
        False,
    )


def test_factories_pick_mlx_engines_with_the_same_model_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TTS_DEVICE", "mlx")
    turbo, multilingual = main._turbo_factory(), main._multilingual_factory()
    assert isinstance(turbo, MlxEngine) and turbo.name == "chatterbox"
    assert isinstance(multilingual, MlxMultilingualEngine)
    assert multilingual.name == "chatterbox-multilingual"
    assert turbo.device == "mlx"


def test_factories_keep_the_torch_engines_on_other_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    for device in ("cuda", "cpu", "mps"):
        monkeypatch.setenv("TTS_DEVICE", device)
        assert type(main._turbo_factory()) is ChatterboxEngine


def test_default_device_never_imports_mlx() -> None:
    code = (
        "import sys, main;"
        "main.create_app(engine=None);"
        "import mlx_engine;"
        "bad = [m for m in sys.modules if m == 'mlx' or m.startswith(('mlx.', 'mlx_audio'))];"
        "assert not bad, bad"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env={"PATH": "/usr/bin:/bin", "TTS_DEVICE": "cuda", "DATA_DIR": "/tmp"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_adapter_off_macos_fails_with_one_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mlx_engine.sys, "platform", "linux")
    with pytest.raises(MlxUnavailableError, match="needs macOS"):
        MlxAdapter()


def test_adapter_without_mlx_installed_names_the_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mlx_engine.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "mlx", None)
    monkeypatch.setitem(sys.modules, "mlx.core", None)
    with pytest.raises(MlxUnavailableError, match="mlx and mlx-audio"):
        MlxAdapter()


def test_engine_load_surfaces_the_adapter_error(
    ref_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mlx_engine.sys, "platform", "linux")
    engine = MlxEngine(Config.from_env())
    with pytest.raises(MlxUnavailableError, match="TTS_DEVICE=mlx"):
        engine.load()
    assert engine.model_loaded is False


# --- load, conditionals, voice slots -----------------------------------------


def test_turbo_load_uses_repo_and_prepares_lowest_slot(ref_dir: Path) -> None:
    slot2 = _slot(ref_dir, 2)
    _slot(ref_dir, 4)
    engine, fake = _engine()
    engine.load()
    assert fake.calls[0] == ("load_model", "mlx-community/chatterbox-turbo-8bit")
    assert ("prepare_turbo", str(slot2), 0.0) in fake.calls
    assert engine.model_loaded and engine.reference_loaded
    assert engine.sample_rate == _SR


def test_load_without_slots_leaves_reference_unloaded(ref_dir: Path) -> None:
    engine, fake = _engine()
    engine.load()
    assert engine.model_loaded is True
    assert engine.reference_loaded is False
    assert "prepare_turbo" not in fake.names()


def test_multilingual_load_uses_its_repo_and_signature(ref_dir: Path) -> None:
    slot1 = _slot(ref_dir, 1)
    engine, fake = _engine(MlxMultilingualEngine)
    engine.load()
    assert fake.calls[0] == ("load_model", "mlx-community/chatterbox-multilingual-v3")
    assert ("prepare_multilingual", str(slot1), 0.0) in fake.calls
    assert "en" in engine.languages and "fr" in engine.languages


@pytest.mark.asyncio
async def test_select_voice_caches_and_invalidates(ref_dir: Path) -> None:
    slot1, slot2 = _slot(ref_dir, 1), _slot(ref_dir, 2)
    engine, fake = _engine()
    engine.load()
    await engine.select_voice(slot1)  # already active: no re-encode
    assert fake.names().count("prepare_turbo") == 1
    await engine.select_voice(slot2)
    assert fake.names().count("prepare_turbo") == 2
    await engine.reload_reference()  # /reload re-encodes the lowest slot
    assert fake.calls[-1] == ("prepare_turbo", str(slot1), 0.0)


@pytest.mark.asyncio
async def test_failed_reference_encode_keeps_the_prior_voice(ref_dir: Path) -> None:
    slot1, slot2 = _slot(ref_dir, 1), _slot(ref_dir, 2)
    engine, fake = _engine()
    engine.load()
    fake.raise_on_prepare = RuntimeError("bad clip")
    with pytest.raises(RuntimeError, match="bad clip"):
        await engine.select_voice(slot2)
    assert engine.reference_loaded is True
    fake.raise_on_prepare = None
    await engine.select_voice(slot1)
    assert fake.names().count("prepare_turbo") == 1


# --- generation --------------------------------------------------------------


@pytest.mark.asyncio
async def test_turbo_generate_parameters_and_seed(ref_dir: Path, monkeypatch) -> None:
    monkeypatch.setenv("TTS_MLX_WATERMARK", "false")
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    params = _params(temperature=0.6, repetition_penalty=1.3, top_p=0.9, top_k=50, seed=99)
    await engine.synthesize("Hello there.", params)
    assert ("seed", 99) in fake.calls
    kwargs = fake.generate_kwargs[0]
    assert kwargs["temperature"] == 0.6
    assert kwargs["repetition_penalty"] == 1.3
    assert kwargs["top_p"] == 0.9
    assert kwargs["top_k"] == 50
    assert kwargs["max_tokens"] == 125  # gate-derived budget, 5 s floor for a short piece
    assert kwargs["split_pattern"] is None  # one generation per wrapper piece
    assert "lang_code" not in kwargs and "ref_audio" not in kwargs


@pytest.mark.asyncio
async def test_seed_zero_skips_seeding(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    await engine.synthesize("Hello there.", _params(seed=0))
    assert "seed" not in fake.names()


@pytest.mark.asyncio
async def test_multilingual_generate_passes_language_and_skips_turbo_only_knobs(
    ref_dir: Path,
) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine(MlxMultilingualEngine)
    engine.load()
    await engine.synthesize("Bonjour.", _params(language="fr"))
    kwargs = fake.generate_kwargs[0]
    assert kwargs["lang_code"] == "fr"
    # Torch passes none of these, so the upstream generate defaults apply there.
    assert (kwargs["exaggeration"], kwargs["cfg_weight"], kwargs["min_p"]) == (0.5, 0.5, 0.05)
    assert "top_k" not in kwargs and "max_tokens" not in kwargs and "max_new_tokens" not in kwargs


@pytest.mark.asyncio
async def test_long_text_is_split_per_piece_and_joined(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    text = "First sentence here. Second sentence here."
    await engine.synthesize(text, _params(max_chars=100))
    assert [c[1] for c in fake.calls if c[0] == "generate"] == [
        "First sentence here.",
        "Second sentence here.",
    ]


@pytest.mark.asyncio
async def test_audio_is_float32_mono_encoded_as_pcm16_at_model_rate(
    ref_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TTS_MLX_WATERMARK", "false")
    _slot(ref_dir, 1)
    engine, _ = _engine()
    engine.load()
    data = await engine.synthesize("Hello there.", _params())
    with wave.open(io.BytesIO(data)) as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (1, 2, _SR)
    samples = _wav_samples(data)
    # 0.2 s of 0.25 amplitude, edge trim keeps the whole non-silent piece.
    assert len(samples) == int(_SR * 0.2)
    assert samples[0] == int(0.25 * 32767)


@pytest.mark.asyncio
async def test_empty_text_returns_short_silence_without_generating(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    data = await engine.synthesize("   ", _params())
    assert "generate" not in fake.names()
    assert not _wav_samples(data).any()


@pytest.mark.asyncio
async def test_watermark_applied_when_enabled(ref_dir: Path, watermark_loads: list[str]) -> None:
    _slot(ref_dir, 1)
    engine, _fake = _engine()
    engine.load()
    data = await engine.synthesize("Hello there.", _params())
    assert watermark_loads == ["load_watermarker"]
    assert _wav_samples(data)[0] == int(0.125 * 32767)  # fake watermarker halves the signal


@pytest.mark.asyncio
async def test_watermark_skipped_when_disabled(ref_dir: Path, monkeypatch, watermark_loads: list[str]) -> None:
    monkeypatch.setenv("TTS_MLX_WATERMARK", "false")
    _slot(ref_dir, 1)
    engine, _fake = _engine()
    engine.load()
    data = await engine.synthesize("Hello there.", _params())
    assert watermark_loads == []
    assert _wav_samples(data)[0] == int(0.25 * 32767)


@pytest.mark.asyncio
async def test_sample_rate_follows_the_generated_audio(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, _ = _engine(adapter=FakeAdapter(sample_rate=None))
    engine.load()
    assert engine.sample_rate == Config.from_env().sample_rate
    await engine.synthesize("Hello there.", _params())
    assert engine.sample_rate == _SR


# --- errors ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        "[metal::malloc] Attempting to allocate 9999 bytes which is greater than the maximum",
        "[metal::malloc] Resource limit (499000) exceeded.",
        "[malloc] Unable to allocate 4096 bytes.",
        "[METAL] Command buffer execution failed: Insufficient Memory "
        "(00000008:kIOGPUCommandBufferCallbackErrorOutOfMemory).",
    ],
)
async def test_mlx_oom_maps_to_gpu_oom_and_clears_cache(ref_dir: Path, message: str) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    fake.raise_on_generate = RuntimeError(message)
    with pytest.raises(GPUOutOfMemoryError):
        await engine.synthesize("Hello there.", _params())
    assert "empty_device_cache" in fake.names()


@pytest.mark.asyncio
async def test_other_runtime_errors_propagate(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    fake.raise_on_generate = RuntimeError("shape mismatch")
    with pytest.raises(RuntimeError, match="shape mismatch") as info:
        await engine.synthesize("Hello there.", _params())
    assert not isinstance(info.value, GPUOutOfMemoryError)


@pytest.mark.asyncio
async def test_busy_engine_still_raises_inference_busy(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, _ = _engine()
    engine.load()
    assert engine._gpu_lock.acquire(blocking=False)
    try:
        with pytest.raises(InferenceBusyError):
            await engine.synthesize("Hello there.", _params())
    finally:
        engine._gpu_lock.release()


def test_unload_frees_model_and_clears_mlx_cache(ref_dir: Path) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    engine.load()
    engine.unload()
    assert (engine.model_loaded, engine.reference_loaded) == (False, False)
    assert fake.calls[-1] == ("empty_device_cache",)


# --- memory ------------------------------------------------------------------


def test_cleanup_clears_the_mlx_cache(ref_dir: Path) -> None:
    engine, fake = _engine()
    engine.load()
    memory.cleanup(engine.torch_module)
    assert "empty_device_cache" in fake.names()


def test_vram_stats_come_from_the_adapter(ref_dir: Path) -> None:
    engine, _ = _engine()
    engine.load()
    stats = memory.vram_stats(engine.torch_module)
    assert stats["vram_allocated_mb"] == 700
    assert stats["vram_used_mb"] == 700
    assert stats["vram_total_mb"] == 10000
    assert memory.vram_stats(engine.torch_module) == engine.torch_module.device_memory_stats()


def test_vram_limit_applies_to_mlx_numbers() -> None:
    stats = {"vram_used_mb": 9500, "vram_total_mb": 10000}
    assert memory.over_vram_limit(stats, 90, baseline_mb=1000) is True
    assert memory.over_vram_limit(stats, 90, baseline_mb=9400) is False


def test_torch_module_is_none_before_load(ref_dir: Path) -> None:
    engine, _ = _engine()
    assert engine.torch_module is None
    assert memory.vram_stats(engine.torch_module) == {}


class _FakeMx:
    def __init__(self) -> None:
        self.cleared = 0
        self.random = SimpleNamespace(seed=lambda s: setattr(self, "seeded", s))

    def get_active_memory(self) -> int:
        return 700 * _MB

    def get_cache_memory(self) -> int:
        return 100 * _MB

    def get_peak_memory(self) -> int:
        return 900 * _MB

    def clear_cache(self) -> None:
        self.cleared += 1

    def device_info(self) -> dict[str, int]:
        return {"max_recommended_working_set_size": 10000 * _MB}


def _real_adapter_with(mx: Any) -> MlxAdapter:
    adapter = object.__new__(MlxAdapter)
    adapter._mx = mx
    return adapter


def test_adapter_memory_mapping_and_cache_clear() -> None:
    mx = _FakeMx()
    adapter = _real_adapter_with(mx)
    assert adapter.device_memory_stats() == {
        "vram_allocated_mb": 700,
        "vram_reserved_mb": 100,
        "vram_peak_mb": 900,
        "vram_used_mb": 700,
        "vram_total_mb": 10000,
    }
    adapter.empty_device_cache()
    adapter.seed(5)
    assert (mx.cleared, mx.seeded) == (1, 5)


def test_adapter_omits_missing_counters() -> None:
    adapter = _real_adapter_with(SimpleNamespace())
    assert adapter.device_memory_stats() == {}
    adapter.empty_device_cache()  # no clear_cache anywhere: no error


def test_adapter_generate_concatenates_results_to_float32() -> None:
    class Model:
        def generate(self, text: str, **kwargs: Any):
            assert kwargs == {"temperature": 0.5}
            for audio in ([0.1, 0.2], [0.3]):
                yield SimpleNamespace(audio=np.array(audio, dtype=np.float64), sample_rate=24000)

    audio, rate = _real_adapter_with(None).generate(Model(), "hi", temperature=0.5)
    assert rate == 24000
    assert audio.dtype == np.float32
    assert audio.tolist() == pytest.approx([0.1, 0.2, 0.3])


def test_adapter_prepare_signatures() -> None:
    calls: list[tuple[Any, ...]] = []

    class Model:
        def prepare_conditionals(self, *args: Any, **kwargs: Any) -> str:
            calls.append((args, kwargs))
            return "conds"

    adapter = _real_adapter_with(None)
    turbo = Model()
    adapter.prepare_turbo(turbo, "/ref.wav", exaggeration=0.0)
    mtl = Model()
    adapter.prepare_multilingual(mtl, "/ref.wav", exaggeration=0.0)
    assert calls == [(("/ref.wav",), {"exaggeration": 0.0}), (("/ref.wav", None), {"exaggeration": 0.0})]
    assert mtl._conds == "conds"


def test_adapter_drives_models_with_the_real_mlx_audio_signatures() -> None:
    """The real adapter against strict stand-ins for both mlx-audio models."""

    class Turbo:
        _conds = None

        def prepare_conditionals(self, ref_audio, sample_rate=None, exaggeration=0.5, norm_loudness=True):
            self._conds = ("turbo", ref_audio, exaggeration)

        def generate(self, text, **kwargs):
            inspect.signature(_turbo_generate).bind(text=text, **kwargs)
            assert self._conds is not None  # generate falls back to the stored conditionals
            yield SimpleNamespace(audio=np.zeros((4,), np.float32), sample_rate=24000)

    class Multilingual:
        _conds = None

        def prepare_conditionals(self, ref_wav, ref_sr, exaggeration=0.5):
            return ("mtl", ref_wav, exaggeration)

        def generate(self, text, **kwargs):
            inspect.signature(_multilingual_generate).bind(text=text, **kwargs)
            assert self._conds is not None
            yield SimpleNamespace(audio=np.zeros((4,), np.float32), sample_rate=24000)

    adapter = _real_adapter_with(None)
    turbo, mtl = Turbo(), Multilingual()
    adapter.prepare_turbo(turbo, "/ref.wav", exaggeration=0.0)
    adapter.prepare_multilingual(mtl, "/ref.wav", exaggeration=0.0)
    assert turbo._conds == ("turbo", "/ref.wav", 0.0)
    assert mtl._conds == ("mtl", "/ref.wav", 0.0)
    turbo_kwargs = MlxEngine(Config.from_env())._generate_kwargs("Hello there.", _params())
    mtl_kwargs = MlxMultilingualEngine(Config.from_env())._generate_kwargs("Hello there.", _params(language="fr"))
    assert adapter.generate(turbo, "Hello there.", **turbo_kwargs)[1] == 24000
    assert adapter.generate(mtl, "Bonjour.", **mtl_kwargs)[1] == 24000


def test_watermarker_call_matches_perth(monkeypatch: pytest.MonkeyPatch) -> None:
    """perth 1.0.1: apply_watermark(signal, sample_rate, **_) takes and returns a 1-D numpy array."""

    seen: list[tuple[Any, ...]] = []

    class Perth:
        def apply_watermark(self, signal, sample_rate, **_):
            seen.append((type(signal), signal.ndim, sample_rate))
            return signal * 0.5

    monkeypatch.setitem(sys.modules, "perth", SimpleNamespace(PerthImplicitWatermarker=Perth))
    apply = _real_load_watermarker()
    out = apply(np.ones(4, np.float32), 24000)
    assert seen == [(np.ndarray, 1, 24000)]
    assert out.tolist() == [0.5] * 4


def test_watermarker_is_built_once_per_process(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[int] = []

    class Perth:
        def __init__(self) -> None:
            built.append(1)

    monkeypatch.setitem(sys.modules, "perth", SimpleNamespace(PerthImplicitWatermarker=Perth))
    assert _real_load_watermarker() is _real_load_watermarker()
    assert built == [1]


def test_missing_perth_implementation_names_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "perth", SimpleNamespace(PerthImplicitWatermarker=None))
    with pytest.raises(MlxUnavailableError, match="TTS_MLX_WATERMARK"):
        _real_load_watermarker()


# --- HTTP contract -----------------------------------------------------------


def test_health_and_models_shape_unchanged(ref_dir: Path, tmp_path: Path) -> None:
    _slot(ref_dir, 1)
    engine, _ = _engine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with TestClient(main.create_app(engine=engine, data_dir=data_dir)) as client:
        health = client.get("/health").json()
        models = client.get("/models").json()
    for key in ("ok", "model_loaded", "reference_loaded", "version", "torch", "device", "sample_rate", "engine"):
        assert key in health
    assert health["device"] == "mlx" and health["engine"] == "chatterbox"
    assert health["vram_used_mb"] == 700
    assert models["active"] == "chatterbox"
    assert [m["name"] for m in models["models"]] == ["chatterbox", "chatterbox-multilingual"]


def test_generate_oom_returns_restarting_503(
    ref_dir: Path, tmp_path: Path, restart_calls: list[str]
) -> None:
    _slot(ref_dir, 1)
    engine, fake = _engine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with TestClient(main.create_app(engine=engine, data_dir=data_dir)) as client:
        fake.raise_on_generate = RuntimeError("[metal::malloc] Attempting to allocate")
        response = client.post(
            "/generate", json={"text": "hello", "episode_id": "ep-1", "chunk_index": 0}
        )
    assert response.status_code == 503
    assert response.json()["detail"]["restarting"] is True


def test_generate_writes_wav_through_the_app(ref_dir: Path, tmp_path: Path) -> None:
    _slot(ref_dir, 1)
    engine, _ = _engine()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with TestClient(main.create_app(engine=engine, data_dir=data_dir)) as client:
        response = client.post(
            "/generate", json={"text": "hello", "episode_id": "ep-1", "chunk_index": 0}
        )
    assert response.status_code == 200
    assert response.json()["sample_rate"] == _SR
