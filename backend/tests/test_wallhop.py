from __future__ import annotations

from pathlib import Path

import pytest
from app.config import get_settings
from app.services import direct_fetch, flaresolverr, wallhop
from app.services.extraction_types import ExtractionBlockedError, ExtractionResult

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
    import html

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


async def test_blocked_falls_back_to_flaresolverr_pre_wrapped(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver:8191")
    _block_direct(monkeypatch)
    seen = _solver(monkeypatch, _pre_wrap(_INNER))
    result = await wallhop.fetch(_ARTICLE, get_settings())
    assert seen == [f"https://wallhop.io/raw/{_ARTICLE}"]
    assert "Paragraph 3 of the real article body" in result.markdown
    assert result.raw_html == _INNER


async def test_blocked_falls_back_to_flaresolverr_plain_html(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver:8191")
    _block_direct(monkeypatch)
    _solver(monkeypatch, _INNER)
    result = await wallhop.fetch(_ARTICLE, get_settings())
    assert "Paragraph 3 of the real article body" in result.markdown


async def test_blocked_without_flaresolverr_raises(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "")
    _block_direct(monkeypatch)
    seen = _solver(monkeypatch, _INNER)
    with pytest.raises(ExtractionBlockedError):
        await wallhop.fetch(_ARTICLE, get_settings())
    assert seen == []


async def test_blocked_and_solver_fails_raises(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver:8191")
    _block_direct(monkeypatch)
    _solver(monkeypatch, None)
    with pytest.raises(ExtractionBlockedError):
        await wallhop.fetch(_ARTICLE, get_settings())


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://wallhop.io/https://www.bloomberg.com/news/a", "https://www.bloomberg.com/news/a"),
        ("https://wallhop.io/raw/https://www.bloomberg.com/news/a", "https://www.bloomberg.com/news/a"),
        ("https://www.wallhop.io/raw/http://x.test/a", "http://x.test/a"),
        ("https://wallhop.io/http://x.test/a", "http://x.test/a"),
        ("https://wallhop.io/https://x.test/a?b=1&c=%20d#frag", "https://x.test/a?b=1&c=%20d#frag"),
        ("https://example.test/https://x.test/a", "https://example.test/https://x.test/a"),
        ("https://notwallhop.io/https://x.test/a", "https://notwallhop.io/https://x.test/a"),
        ("https://wallhop.io/", "https://wallhop.io/"),
        ("https://wallhop.io/about", "https://wallhop.io/about"),
        ("https://wallhop.io/raw/ftp://x.test/a", "https://wallhop.io/raw/ftp://x.test/a"),
        ("https://wallhop.io/ftp://x.test/a", "https://wallhop.io/ftp://x.test/a"),
    ],
)
def test_unwrap_proxy_url(url: str, expected: str) -> None:
    assert wallhop.unwrap_proxy_url(url) == expected
