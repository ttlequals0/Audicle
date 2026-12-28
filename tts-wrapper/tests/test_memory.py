"""Memory measurement and the cleanup ladder that replaced the OOM kills."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import memory
import memory_devices

_MB = 1024 * 1024


def test_rss_mb_reports_a_plausible_size() -> None:
    """The reading has to be real: the ladder's thresholds are meaningless if
    this returns a constant."""

    value = memory.rss_mb()
    if sys.platform != "darwin" and not Path("/proc/self/statm").exists():
        assert value == 0
        return
    assert value > 0
    # A Python process with pytest loaded is comfortably inside this range;
    # the point is to catch a unit error (bytes or pages read as MB).
    assert value < 100_000


def test_cleanup_reports_before_and_after(monkeypatch: pytest.MonkeyPatch) -> None:
    readings = iter((123, 120))
    monkeypatch.setattr(memory, "rss_mb", lambda: next(readings))
    stats = memory.cleanup()
    assert stats["rss_before_mb"] > 0
    assert stats["rss_after_mb"] > 0
    assert stats["reclaimed_mb"] == stats["rss_before_mb"] - stats["rss_after_mb"]
    # malloc_trim is the point of the exercise on glibc. It is allowed to be
    # absent (musl), but the flag must say which happened rather than pretend.
    assert stats["malloc_trim"] in (0, 1)


def test_maybe_cleanup_is_a_no_op_below_the_soft_limit() -> None:
    """Only cross the threshold, never on every chunk: trimming has a cost and
    the common case is a wrapper sitting well under the limit."""

    assert memory.maybe_cleanup(soft_limit_mb=10_000_000) is None


def test_maybe_cleanup_runs_once_over_the_soft_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "rss_mb", lambda: 10)
    stats = memory.maybe_cleanup(soft_limit_mb=1)
    assert stats is not None
    assert stats["rss_before_mb"] > 0


def test_zero_soft_limit_disables_cleanup() -> None:
    assert memory.maybe_cleanup(soft_limit_mb=0) is None


def test_hard_limit_checks_and_zero_disables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "rss_mb", lambda: 10)
    assert memory.over_hard_limit(1) is True
    assert memory.over_hard_limit(10_000_000) is False
    # Disabled, so never trips regardless of actual usage.
    assert memory.over_hard_limit(0) is False


def test_cleanup_tolerates_a_torch_module_that_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """A torch build whose cuda probe throws must not take down a chunk that
    already synthesized successfully."""

    class Exploding:
        class cuda:
            @staticmethod
            def is_available():
                raise RuntimeError("driver gone")

    monkeypatch.setattr(memory, "rss_mb", lambda: 10)
    stats = memory.cleanup(Exploding())
    assert stats["rss_before_mb"] > 0


def test_cleanup_calls_empty_cache_when_cuda_is_available() -> None:
    calls: list[str] = []

    class FakeTorch:
        class cuda:
            @staticmethod
            def is_available():
                return True

            @staticmethod
            def empty_cache():
                calls.append("empty_cache")

    memory.cleanup(FakeTorch())
    assert calls == ["empty_cache"]


def test_cleanup_skips_empty_cache_without_cuda() -> None:
    calls: list[str] = []

    class FakeTorch:
        class cuda:
            @staticmethod
            def is_available():
                return False

            @staticmethod
            def empty_cache():
                calls.append("empty_cache")

    memory.cleanup(FakeTorch())
    assert calls == []


def test_vram_stats_reports_device_wide_use(fake_torch) -> None:
    assert memory.vram_stats(fake_torch(free_mb=100, total_mb=1000)) == {
        "vram_allocated_mb": 300,
        "vram_reserved_mb": 500,
        "vram_used_mb": 900,
        "vram_total_mb": 1000,
    }


def test_vram_stats_empty_without_torch_cuda_or_on_error(fake_torch) -> None:
    assert memory.vram_stats(None) == {}
    assert memory.vram_stats(fake_torch(available=False)) == {}
    assert memory.vram_stats(fake_torch(raises=True)) == {}


def test_over_vram_limit_requires_growth_past_baseline() -> None:
    stats = {"vram_used_mb": 900, "vram_total_mb": 1000}
    assert memory.over_vram_limit(stats, 90, 500)
    assert not memory.over_vram_limit(stats, 91, 500)
    # Full from the start: no growth, never restarts.
    assert not memory.over_vram_limit(stats, 90, 900)
    assert not memory.over_vram_limit(stats, 90, 860)
    assert memory.over_vram_limit(stats, 90, 850)
    assert not memory.over_vram_limit(stats, 90, None)
    assert not memory.over_vram_limit(stats, 0, 500)
    assert not memory.over_vram_limit({}, 90, 500)


class _FakeLibproc:
    """Stands in for libproc: ``proc_pidinfo`` fills the struct like the real call."""

    def __init__(self, resident_bytes: int, returns: int | None = None) -> None:
        self.calls: list[tuple] = []
        self._resident = resident_bytes
        self._returns = returns

        def proc_pidinfo(pid, flavor, arg, buffer, size):
            self.calls.append((pid, flavor, arg, size))
            info = ctypes.cast(buffer, ctypes.POINTER(memory._ProcTaskInfo)).contents
            info.pti_resident_size = self._resident
            return size if self._returns is None else self._returns

        self.proc_pidinfo = proc_pidinfo


def test_proc_taskinfo_layout_matches_the_c_struct() -> None:
    # 6 x uint64 + 12 x int32 in <sys/proc_info.h>.
    assert ctypes.sizeof(memory._ProcTaskInfo) == 96
    assert memory._ProcTaskInfo.pti_resident_size.offset == 8


def test_darwin_rss_reads_resident_bytes_from_libproc() -> None:
    lib = _FakeLibproc(700 * _MB)
    assert memory._darwin_rss_bytes(lib) == 700 * _MB
    pid, flavor, arg, size = lib.calls[0]
    assert (pid, flavor, arg, size) == (os.getpid(), 4, 0, 96)


def test_darwin_rss_is_zero_when_libproc_fails() -> None:
    assert memory._darwin_rss_bytes(_FakeLibproc(700 * _MB, returns=0)) == 0


def test_rss_mb_uses_libproc_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "open", _raise_oserror, raising=False)
    monkeypatch.setattr(memory.sys, "platform", "darwin")
    monkeypatch.setattr(memory.ctypes, "CDLL", lambda _path: _FakeLibproc(512 * _MB))
    memory._libproc.cache_clear()
    try:
        assert memory.rss_mb() == 512
    finally:
        memory._libproc.cache_clear()


def test_rss_mb_is_zero_without_proc_off_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "open", _raise_oserror, raising=False)
    monkeypatch.setattr(memory.sys, "platform", "freebsd")
    assert memory.rss_mb() == 0


def _raise_oserror(*_a, **_k):
    raise OSError("no /proc")


def _mps_torch(**mps_fns):
    return SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
        mps=SimpleNamespace(**mps_fns),
    )


def test_cleanup_empties_the_mps_cache() -> None:
    calls: list[str] = []
    memory.cleanup(_mps_torch(empty_cache=lambda: calls.append("mps")))
    assert calls == ["mps"]


def test_cleanup_skips_mps_cache_when_backend_unavailable() -> None:
    calls: list[str] = []
    torch = _mps_torch(empty_cache=lambda: calls.append("mps"))
    torch.backends.mps.is_available = lambda: False
    memory.cleanup(torch)
    assert calls == []


def test_vram_stats_on_mps_uses_unified_memory_counters() -> None:
    torch = _mps_torch(
        current_allocated_memory=lambda: 300 * _MB,
        driver_allocated_memory=lambda: 900 * _MB,
        recommended_max_memory=lambda: 1000 * _MB,
    )
    assert memory.vram_stats(torch) == {
        "vram_allocated_mb": 300,
        "vram_used_mb": 900,
        "vram_total_mb": 1000,
    }
    assert memory.over_vram_limit(memory.vram_stats(torch), 90, 500)


def test_vram_stats_on_mps_skips_missing_counters() -> None:
    torch = _mps_torch(current_allocated_memory=lambda: 300 * _MB)
    assert memory.vram_stats(torch) == {"vram_allocated_mb": 300}
    assert not memory.over_vram_limit(memory.vram_stats(torch), 90, 0)


def test_device_selection_picks_one_backend_per_family() -> None:
    mlx = SimpleNamespace(device_memory_stats=lambda: {})
    torch = SimpleNamespace()
    assert memory_devices.backends_for(mlx) == (memory_devices._MLX,)
    assert memory_devices.backends_for(torch) == (memory_devices._CUDA, memory_devices._MPS)
    assert memory_devices.stats_backend_for(torch, "cpu") is memory_devices._NONE
    assert memory_devices.stats_backend_for(mlx, "mlx") is memory_devices._MLX
    assert memory_devices.stats_backend_for(torch, "mps") is memory_devices._MPS
    assert memory_devices.stats_backend_for(torch, "cuda:1") is memory_devices._CUDA
    assert memory_devices.stats_backend_for(torch, None) is memory_devices._CUDA
