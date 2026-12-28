"""Resident-memory measurement and cleanup for the long-lived wrapper process.

The wrapper serves hundreds of chunks from one process. Before 0.55.0 it did no
per-chunk cleanup at all, resident memory climbed to roughly 20 GB over a long
job, and the host OOM killer took it out mid-inference. The kills were strikingly
consistent (20.12, 20.19, 20.26 GB), which points at allocator retention rather
than an unbounded object leak: glibc's ``free()`` returns memory to per-arena
free lists and does not hand pages back to the kernel, so a process making large
repeated numpy/torch allocations shows monotonically rising RSS with nothing
actually leaked.

``malloc_trim`` is the call that releases those arenas. It is the reason this
module exists; ``gc.collect()`` and ``torch.cuda.empty_cache()`` are cheap
companions rather than the main event, and ``empty_cache`` in particular frees
VRAM, which is not what was exhausted.

Every cleanup logs the reclaimed delta. That is deliberate: if trimming reclaims
nothing, the arena theory is wrong and the per-chunk RSS series shows where the
growth really is.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import gc
import logging
import os
import sys
import threading

logger = logging.getLogger("tts.memory")

_PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
_BYTES_PER_MB = 1024 * 1024
_VRAM_GROWTH_MIN_FRACTION = 0.05

# Resolved once. None when unavailable (non-glibc, e.g. musl), in which case the
# trim step is skipped and the other two still run.
_libc: ctypes.CDLL | None = None
_libc_resolved = False
_libc_lock = threading.Lock()


def _malloc_trim() -> bool:
    """Return freed glibc arena pages to the kernel. True when the call ran."""

    global _libc, _libc_resolved
    with _libc_lock:
        if not _libc_resolved:
            _libc_resolved = True
            try:
                name = ctypes.util.find_library("c")
                candidate = ctypes.CDLL(name) if name else None
                # musl provides libc but no malloc_trim; probe before trusting it.
                if candidate is not None and hasattr(candidate, "malloc_trim"):
                    candidate.malloc_trim.argtypes = [ctypes.c_size_t]
                    candidate.malloc_trim.restype = ctypes.c_int
                    _libc = candidate
            except OSError:
                _libc = None
    if _libc is None:
        return False
    try:
        _libc.malloc_trim(0)
        return True
    except OSError:
        return False


def mps_available(torch_module: object) -> bool:
    """True when this torch build has a usable Apple MPS backend."""

    mps = getattr(getattr(torch_module, "backends", None), "mps", None)
    return bool(mps is not None and mps.is_available())


def empty_device_cache(torch_module: object) -> None:
    """Release cached allocator blocks on whichever GPU backend is in use."""

    if hasattr(torch_module, "device_memory_stats"):  # MLX adapter, not a torch module
        torch_module.empty_device_cache()  # type: ignore[attr-defined]
        return
    if torch_module.cuda.is_available():  # type: ignore[attr-defined]
        torch_module.cuda.empty_cache()  # type: ignore[attr-defined]
    if mps_available(torch_module):
        torch_module.mps.empty_cache()  # type: ignore[attr-defined]


_PROC_PIDTASKINFO = 4


class _ProcTaskInfo(ctypes.Structure):
    """macOS ``struct proc_taskinfo`` from <sys/proc_info.h>."""

    _fields_ = (
        ("pti_virtual_size", ctypes.c_uint64),
        ("pti_resident_size", ctypes.c_uint64),
        ("pti_total_user", ctypes.c_uint64),
        ("pti_total_system", ctypes.c_uint64),
        ("pti_threads_user", ctypes.c_uint64),
        ("pti_threads_system", ctypes.c_uint64),
        ("pti_policy", ctypes.c_int32),
        ("pti_faults", ctypes.c_int32),
        ("pti_pageins", ctypes.c_int32),
        ("pti_cow_faults", ctypes.c_int32),
        ("pti_messages_sent", ctypes.c_int32),
        ("pti_messages_received", ctypes.c_int32),
        ("pti_syscalls_mach", ctypes.c_int32),
        ("pti_syscalls_unix", ctypes.c_int32),
        ("pti_csw", ctypes.c_int32),
        ("pti_threadnum", ctypes.c_int32),
        ("pti_numrunning", ctypes.c_int32),
        ("pti_priority", ctypes.c_int32),
    )


@functools.cache
def _libproc() -> ctypes.CDLL | None:
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
        lib.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        lib.proc_pidinfo.restype = ctypes.c_int
    except (OSError, AttributeError):
        return None
    return lib


def _darwin_rss_bytes(libproc: ctypes.CDLL) -> int:
    """Current resident bytes of this process via libproc ``proc_pidinfo``; 0 on failure."""

    info = _ProcTaskInfo()
    size = ctypes.sizeof(info)
    got = libproc.proc_pidinfo(os.getpid(), _PROC_PIDTASKINFO, 0, ctypes.byref(info), size)
    return info.pti_resident_size if got == size else 0


def rss_mb() -> int:
    """Resident set size in MB, or 0 where it cannot be read.

    Linux reads field 2 of /proc/self/statm (resident pages). Cheap enough to call
    after every chunk, and it is the same number the kernel's OOM report prints
    as ``anon-rss``, so logs here line up with a kill in the kernel log. macOS asks
    libproc for the current resident size; ``ru_maxrss`` is the peak, not the
    current value, so it cannot drive the cleanup ladder.
    """

    if sys.platform == "darwin":
        lib = _libproc()
        return _darwin_rss_bytes(lib) // _BYTES_PER_MB if lib else 0
    try:
        with open("/proc/self/statm", encoding="ascii") as handle:
            resident_pages = int(handle.read().split()[1])
    except (OSError, IndexError, ValueError):
        return 0
    return resident_pages * _PAGE_SIZE // _BYTES_PER_MB


def cleanup(torch_module: object | None = None) -> dict[str, int]:
    """Run the cleanup ladder and report what it reclaimed.

    Returns the before/after RSS and the delta so a caller can log one record
    and an operator can see whether trimming is doing anything.
    """

    before = rss_mb()
    collected = gc.collect()
    if torch_module is not None:
        try:
            empty_device_cache(torch_module)
        except Exception:  # pragma: no cover - torch internals vary by build
            logger.debug("empty_cache failed", exc_info=True)
    trimmed = _malloc_trim()
    after = rss_mb()
    return {
        "rss_before_mb": before,
        "rss_after_mb": after,
        "reclaimed_mb": before - after,
        "gc_objects": collected,
        "malloc_trim": int(trimmed),
    }


def maybe_cleanup(
    soft_limit_mb: int,
    torch_module: object | None = None,
) -> dict[str, int] | None:
    """Clean up when RSS is above ``soft_limit_mb``. None when below, or when the
    limit is zero (disabled), so the caller can skip logging entirely."""

    if soft_limit_mb <= 0:
        return None
    current = rss_mb()
    if current < soft_limit_mb:
        return None
    stats = cleanup(torch_module)
    logger.info(
        "Memory cleanup",
        extra={
            "event": "tts_memory_cleanup",
            "soft_limit_mb": soft_limit_mb,
            **stats,
        },
    )
    return stats


def over_soft_limit(soft_limit_mb: int, current_mb: int) -> bool:
    """True when ``current_mb`` RSS is above the soft ceiling. Zero disables
    the check, the same convention as ``maybe_cleanup``/``over_hard_limit``."""

    return soft_limit_mb > 0 and current_mb > soft_limit_mb


def over_hard_limit(hard_limit_mb: int) -> bool:
    """True when RSS is still above the hard ceiling after a cleanup, meaning a
    restart is the remaining option. Zero disables the check."""

    return hard_limit_mb > 0 and rss_mb() >= hard_limit_mb


def _mps_vram_stats(torch_module: object) -> dict[str, int]:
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


def vram_stats(torch_module: object | None, device: str | None = None) -> dict[str, int]:
    """Device-wide VRAM use plus this process's allocator numbers, in MB.

    ``used``/``total`` come from ``mem_get_info`` (total minus free), so they
    include other processes on the GPU. On Apple MPS, ``used`` is the driver allocation and
    ``total`` the recommended working-set budget. Empty when no GPU backend is available."""

    if torch_module is None or device == "cpu":
        return {}
    if hasattr(torch_module, "device_memory_stats"):  # MLX adapter, not a torch module
        return torch_module.device_memory_stats()  # type: ignore[attr-defined]
    try:
        if device == "mps":
            return _mps_vram_stats(torch_module)
        cuda = torch_module.cuda  # type: ignore[attr-defined]
        if not cuda.is_available():
            return _mps_vram_stats(torch_module)
        args = (device,) if device and device.startswith("cuda:") else ()
        free, total = cuda.mem_get_info(*args)
        return {
            "vram_allocated_mb": cuda.memory_allocated(*args) // _BYTES_PER_MB,
            "vram_reserved_mb": cuda.memory_reserved(*args) // _BYTES_PER_MB,
            "vram_used_mb": (total - free) // _BYTES_PER_MB,
            "vram_total_mb": total // _BYTES_PER_MB,
        }
    except Exception:
        logger.debug("vram_stats failed", exc_info=True)
        return {}


def over_vram_limit(stats: dict[str, int], limit_percent: int, baseline_mb: int | None) -> bool:
    """True when VRAM use is at the limit and has grown 5% of the card past ``baseline_mb``.

    Restart only when this process's run has grown VRAM use, so a GPU that is full from the start never loops."""

    total = stats.get("vram_total_mb", 0)
    if limit_percent <= 0 or total <= 0 or baseline_mb is None or "vram_used_mb" not in stats:
        return False
    used = stats["vram_used_mb"]
    return used * 100 >= total * limit_percent and used - baseline_mb >= total * _VRAM_GROWTH_MIN_FRACTION
