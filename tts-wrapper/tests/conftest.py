"""Shared fixtures for the wrapper tests."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import pytest

_MB = 1024 * 1024


@pytest.fixture
def fake_torch() -> Callable[..., SimpleNamespace]:
    """Factory for a torch stand-in exposing the cuda calls memory.vram_stats uses."""

    def make(
        *, free_mb: int = 100, total_mb: int = 1000, available: bool = True, raises: bool = False
    ) -> SimpleNamespace:
        def mem_get_info() -> tuple[int, int]:
            if raises:
                raise RuntimeError("cuda error")
            return free_mb * _MB, total_mb * _MB

        return SimpleNamespace(
            cuda=SimpleNamespace(
                is_available=lambda: available,
                mem_get_info=mem_get_info,
                memory_allocated=lambda: 300 * _MB,
                memory_reserved=lambda: 500 * _MB,
            )
        )

    return make


@pytest.fixture(autouse=True)
def restart_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record restart requests so no test can SIGTERM the test process."""

    import main

    calls: list[str] = []
    monkeypatch.setattr(main, "_request_restart", lambda: calls.append("restart"))
    return calls
