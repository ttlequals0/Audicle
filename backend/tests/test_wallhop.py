from __future__ import annotations

import html
from pathlib import Path

import pytest
from app.config import get_settings
from app.services import direct_fetch, flaresolverr, wallhop
from app.services.extraction_types import (
    ExtractionBlockedError,
    ExtractionResult,
    ExtractionTransientError,
)

_ARTICLE = "https://www.404media.co/some-slug/"


async def test_fetch_wraps_article_and_uses_direct_fetch_with_teaser_detection(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    async def _fake_fetch(url, settings, *, detect_teaser=False, headers=None):
        captured.update(url=url, detect_teaser=detect_teaser)
        return ExtractionResult(markdown="# Title\n\nbody", article_chars=1234)

    monkeypatch.setattr(direct_fetch, "fetch", _fake_fetch)
    result = await wallhop.fetch(_ARTICLE, get_settings())

    assert captured["url"] == f"https://wallhop.io/raw/{_ARTICLE}"
    assert captured["detect_teaser"] is True
    assert result.article_chars == 1234


_INNER = (
    "<html><head><title>T</title></head><body><article><h1>Headline</h1>"
    + "".join(f"<p>Paragraph {i} of the real article body text.</p>" for i in range(30))
    + "</article></body></html>"
)


def _pre_wrap(page: str) -> str:
    return (
        '<html><head><meta name="color-scheme" content="light dark"></head><body>'
        '<pre style="word-wrap: break-word; white-space: pre-wrap;">'
        f"{html.escape(page, quote=False)}</pre></body></html>"
    )


def _block_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _blocked(url, settings, *, detect_teaser=False, headers=None):
        raise ExtractionBlockedError("Upstream host returned 403")

    monkeypatch.setattr(direct_fetch, "fetch", _blocked)


def _solver(monkeypatch: pytest.MonkeyPatch, returns: str | None) -> list[str]:
    seen: list[str] = []

    async def _solve(url, settings, cookies=""):
        seen.append(url)
        return returns

    monkeypatch.setattr(flaresolverr, "solve_html", _solve)
    return seen


@pytest.mark.parametrize("solved", [_pre_wrap(_INNER), "<!DOCTYPE html>" + _pre_wrap(_INNER), _INNER])
async def test_blocked_falls_back_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch, solved: str
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver:8191")
    _block_direct(monkeypatch)
    seen = _solver(monkeypatch, solved)
    result = await wallhop.fetch(_ARTICLE, get_settings())
    assert seen == [f"https://wallhop.io/raw/{_ARTICLE}"]
    assert "Paragraph 3 of the real article body" in result.markdown
    assert result.raw_html == _INNER


@pytest.mark.parametrize("failure", ["transient", "interstitial"])
async def test_other_challenge_shapes_fall_back_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver:8191")

    async def _challenged(url, settings, *, detect_teaser=False, headers=None):
        if failure == "transient":
            raise ExtractionTransientError("Upstream host returned 503")
        return ExtractionResult(markdown="Just a moment...")

    monkeypatch.setattr(direct_fetch, "fetch", _challenged)
    _solver(monkeypatch, _pre_wrap(_INNER))
    result = await wallhop.fetch(_ARTICLE, get_settings())
    assert result.raw_html == _INNER


@pytest.mark.parametrize(
    ("solver_url", "solved", "calls"),
    [("", _INNER, 0), ("http://solver:8191", None, 1)],
)
async def test_blocked_raises_without_a_solved_page(
    env: Path, monkeypatch: pytest.MonkeyPatch, solver_url: str, solved: str | None, calls: int
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", solver_url)
    _block_direct(monkeypatch)
    seen = _solver(monkeypatch, solved)
    with pytest.raises(ExtractionBlockedError):
        await wallhop.fetch(_ARTICLE, get_settings())
    assert len(seen) == calls


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://wallhop.io/https://www.bloomberg.com/news/a", "https://www.bloomberg.com/news/a"),
        ("https://wallhop.io/raw/https://www.bloomberg.com/news/a", "https://www.bloomberg.com/news/a"),
        ("https://www.wallhop.io/raw/http://x.test/a", "http://x.test/a"),
        ("https://wallhop.io/https://x.test/a?b=1&c=%20d#frag", "https://x.test/a?b=1&c=%20d#frag"),
        ("https://notwallhop.io/https://x.test/a", "https://notwallhop.io/https://x.test/a"),
        ("https://wallhop.io/about", "https://wallhop.io/about"),
        ("https://wallhop.io/raw/ftp://x.test/a", "https://wallhop.io/raw/ftp://x.test/a"),
    ],
)
def test_unwrap_proxy_url(url: str, expected: str) -> None:
    assert wallhop.unwrap_proxy_url(url) == expected
