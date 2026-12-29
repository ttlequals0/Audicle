"""GPU memory backends for the wrapper: CUDA, MPS (torch on Apple GPUs) and MLX.

Each backend knows how to release cached allocator blocks and report VRAM
numbers. ``backends_for`` and ``stats_backend_for`` pick them from the torch
stand-in the engine exposes, so ``memory`` has no per-device branches.
"""

from __future__ import annotations

import functools
import logging

logger = logging.getLogger("tts.memory")

_BYTES_PER_MB = 1024 * 1024


def _empty_on_error(fn):
    """Torch stats probes fail soft; the MLX adapter's errors propagate as before."""

    @functools.wraps(fn)
    def wrapper(self, torch_module, device):
        try:
            return fn(self, torch_module, device)
        except Exception:
            logger.debug("vram_stats failed", exc_info=True)
            return {}

    return wrapper


def mps_available(torch_module: object) -> bool:
    """True when this torch build has a usable Apple MPS backend."""

    mps = getattr(getattr(torch_module, "backends", None), "mps", None)
    return bool(mps is not None and mps.is_available())


class _NoDevice:
    """CPU: nothing to release and nothing to report."""

    def empty_cache(self, torch_module: object) -> None:
        return None

    def stats(self, torch_module: object, device: str | None) -> dict[str, int]:
        return {}


class _Cuda:
    def empty_cache(self, torch_module: object) -> None:
        if torch_module.cuda.is_available():  # type: ignore[attr-defined]
            torch_module.cuda.empty_cache()  # type: ignore[attr-defined]

    @_empty_on_error
    def stats(self, torch_module: object, device: str | None) -> dict[str, int]:
        cuda = torch_module.cuda  # type: ignore[attr-defined]
        if not cuda.is_available():
            return _MPS.stats(torch_module, device)
        args = (device,) if device and device.startswith("cuda:") else ()
        free, total = cuda.mem_get_info(*args)
        return {
            "vram_allocated_mb": cuda.memory_allocated(*args) // _BYTES_PER_MB,
            "vram_reserved_mb": cuda.memory_reserved(*args) // _BYTES_PER_MB,
            "vram_used_mb": (total - free) // _BYTES_PER_MB,
            "vram_total_mb": total // _BYTES_PER_MB,
        }


class _Mps:
    def empty_cache(self, torch_module: object) -> None:
        if mps_available(torch_module):
            torch_module.mps.empty_cache()  # type: ignore[attr-defined]

    @_empty_on_error
    def stats(self, torch_module: object, device: str | None) -> dict[str, int]:
        """Unified-memory numbers: this process's tensors, the driver's total, the budget."""

        if not mps_available(torch_module):
            return {}
        mps = torch_module.mps  # type: ignore[attr-defined]
        stats: dict[str, int] = {}
        for key, name in (
            ("vram_allocated_mb", "current_allocated_memory"),
            ("vram_used_mb", "driver_allocated_memory"),
            ("vram_total_mb", "recommended_max_memory"),
        ):
            if hasattr(mps, name):
                stats[key] = getattr(mps, name)() // _BYTES_PER_MB
        return stats


class _Mlx:
    """The MLX adapter stands in for a torch module and does its own bookkeeping."""

    def empty_cache(self, torch_module: object) -> None:
        torch_module.empty_device_cache()  # type: ignore[attr-defined]

    def stats(self, torch_module: object, device: str | None) -> dict[str, int]:
        return torch_module.device_memory_stats()  # type: ignore[attr-defined]


_NONE = _NoDevice()
_CUDA = _Cuda()
_MPS = _Mps()
_MLX = _Mlx()


def _is_mlx(torch_module: object) -> bool:
    return hasattr(torch_module, "device_memory_stats")


def backends_for(torch_module: object) -> tuple:
    """Backends whose caches to release. Torch builds may have CUDA and MPS both."""

    return (_MLX,) if _is_mlx(torch_module) else (_CUDA, _MPS)


def stats_backend_for(torch_module: object, device: str | None) -> object:
    """Backend that reports VRAM for ``device`` (None means auto-detect, CUDA first)."""

    if device == "cpu":
        return _NONE
    if _is_mlx(torch_module):
        return _MLX
    return _MPS if device == "mps" else _CUDA
