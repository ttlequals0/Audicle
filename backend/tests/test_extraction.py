from __future__ import annotations

import json
import logging
import random
import re
import time
from pathlib import Path

import httpx
import pytest
from app.config import get_settings
from app.services import extraction, flaresolverr, render
from app.services.extraction_types import ExtractionResult
from app.services.source_fallbacks import SourceFallback


@pytest.fixture(autouse=True)
def _firecrawl_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """This module exercises the Firecrawl engine and its bypass cascade, so pin the
    engine to firecrawl (the default is now the in-process direct engine, covered by
    test_direct_fetch.py). FIRECRAWL_URL is set non-default so the firecrawl re-scrape
    fallbacks are not skipped as 'unconfigured'."""

    monkeypatch.setenv("EXTRACTION_ENGINE", "firecrawl")
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl.test:3002")
    get_settings.cache_clear()


class _FetchStub:
    """A proxy engine that never leaves the process: records the URL and returns
    ``markdown`` (empty unless a test sets it), so stubbed call sequences stay exact."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.markdown = ""

    async def fetch(self, url: str, _settings) -> extraction.ExtractionResult:
        self.calls.append(url)
        return extraction.ExtractionResult(markdown=self.markdown)


@pytest.fixture(autouse=True)
def reader_stub(monkeypatch: pytest.MonkeyPatch) -> _FetchStub:
    """The automatic reader rung stays on (its default) but is stubbed."""

    stub = _FetchStub()
    monkeypatch.setattr(extraction.reader, "fetch", stub.fetch)
    return stub


@pytest.fixture(autouse=True)
def wallhop_stub(monkeypatch: pytest.MonkeyPatch) -> _FetchStub:
    """Same for the automatic wallhop rung."""

    stub = _FetchStub()
    monkeypatch.setattr(extraction.wallhop, "fetch", stub.fetch)
    return stub


@pytest.fixture
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force FIRECRAWL_BACKOFF_BASE_SECONDS=0 so tenacity's exponential wait
    returns immediately. Tests that exercise the retry loop request this so
    they don't sleep for whole seconds while waiting for retries."""

    monkeypatch.setenv("FIRECRAWL_BACKOFF_BASE_SECONDS", "0")
    monkeypatch.setenv("FIRECRAWL_RETRY_COUNT", "3")

    from app.config import get_settings

    get_settings.cache_clear()


@pytest.fixture
def no_flaresolverr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable the automatic FlareSolverr escalation so a test can exercise the plain
    or proxy path on a near-empty scrape without the solver pre-empting it (a
    near-empty scrape auto-routes to FlareSolverr when FLARESOLVERR_URL is set)."""

    monkeypatch.setenv("FLARESOLVERR_URL", "")
    from app.config import get_settings

    get_settings.cache_clear()


@pytest.fixture
def no_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable the automatic archive rung so a test can assert its exact call sequence
    without the archive lookup adding HTTP calls (any below-floor scrape appends an
    archive attempt when ARCHIVE_FALLBACK_ENABLED)."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()


def _ok_response(markdown: str = "x" * 1000) -> httpx.Response:
    return httpx.Response(
        200,
        content=json.dumps(
            {"success": True, "data": {"markdown": markdown, "metadata": {"title": "ok"}}}
        ).encode(),
        headers={"content-type": "application/json"},
    )


def _ok_response_with_jsonld(markdown: str, article_body: str) -> httpx.Response:
    """A Firecrawl scrape whose rawHtml carries a JSON-LD articleBody -- used to test
    that a chrome-inflated teaser is judged by the publisher's declared body length."""

    raw_html = (
        '<html><head><script type="application/ld+json">'
        + json.dumps({"@type": "NewsArticle", "articleBody": article_body})
        + "</script></head><body>page</body></html>"
    )
    return httpx.Response(
        200,
        content=json.dumps(
            {
                "success": True,
                "data": {
                    "markdown": markdown,
                    "metadata": {"title": "ok"},
                    "rawHtml": raw_html,
                },
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )


def _patch_async_client(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    """Swap httpx.AsyncClient for a constructor that pins the test transport."""

    original = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", transport)
        return original(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _stub_transport(*responses) -> httpx.MockTransport:
    """Cycle through the given responses, each consumed once."""

    iterator = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            value = next(iterator)
        except StopIteration as exc:
            raise AssertionError("Extraction made more HTTP calls than expected") from exc
        if isinstance(value, Exception):
            raise value
        return value

    return httpx.MockTransport(handler)


async def test_extract_happy_path(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _stub_transport(_ok_response("body " * 200))

    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract("https://example.test/article", get_settings())
    assert result.markdown.startswith("body ")
    assert result.metadata["title"] == "ok"


def _flaresolverr_ok(html: str) -> httpx.Response:
    """A FlareSolverr /v1 success: status ok, target 200, solved HTML in solution."""

    return httpx.Response(
        200,
        json={
            "status": "ok",
            "solution": {"url": "x", "status": 200, "response": html, "userAgent": "ua"},
        },
    )


def _gated_article_html(*, article_body: str | None = None) -> str:
    # 40 paragraphs so the solved markdown is well above a 3000-char teaser floor: a
    # host-rule solver result is held to that floor, so the stub must represent the real
    # full article, not a teaser-length body.
    body = "".join(
        f"<p>Paragraph {i} of the real article body, with enough words that trafilatura "
        f"keeps it as genuine content rather than navigation chrome or a cookie banner.</p>"
        for i in range(40)
    )
    head = (
        "<title>Gated Article</title>"
        '<meta property="og:image" content="https://gated.test/cover.jpg">'
        '<meta name="author" content="Jane Doe">'
    )
    if article_body:
        head += (
            '<script type="application/ld+json">'
            + json.dumps({"@type": "NewsArticle", "articleBody": article_body})
            + "</script>"
        )
    return f"<html><head>{head}</head><body><article><h1>Gated Article</h1>{body}</article></body></html>"


def _challenge_response() -> httpx.Response:
    """A Firecrawl scrape that came back as a Cloudflare challenge page (short, with
    challenge markers) -- the only thing that triggers a FlareSolverr escalation."""

    md = "Just a moment... Enable JavaScript and cookies to continue. Cloudflare Ray ID: abc123"
    return httpx.Response(
        200,
        content=json.dumps(
            {"success": True, "data": {"markdown": md, "metadata": {"title": "Just a moment..."}}}
        ).encode(),
        headers={"content-type": "application/json"},
    )


async def test_extract_challenge_page_escalates_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The direct scrape comes back as a Cloudflare challenge page; that is detected
    # and auto-escalated to FlareSolverr (no per-host rule needed). trafilatura turns
    # the solved HTML into markdown, mapping title/author/og:image into the keys
    # finalize and artwork expect.
    transport = _stub_transport(_challenge_response(), _flaresolverr_ok(_gated_article_html()))
    _patch_async_client(monkeypatch, transport)
    result = await extraction.extract("https://gated.test/post", get_settings())
    assert "real article body" in result.markdown
    assert result.metadata.get("title") == "Gated Article"
    assert result.metadata.get("author") == "Jane Doe"
    assert result.metadata.get("ogImage") == "https://gated.test/cover.jpg"


async def test_extract_plain_teaser_does_not_escalate_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    from app.services.source_fallbacks import SourceFallback

    # A real teaser (>= MIN_EXTRACTION_CHARS, so NOT near-empty) below the rule's 3000
    # floor must NOT trigger the solver even with FLARESOLVERR_URL set -- only the
    # host's googlebot strategy runs. If FlareSolverr were wrongly called it would
    # consume a third response and _stub_transport asserts.
    transport = _stub_transport(_ok_response("word " * 200), _ok_response("word " * 150))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:gated.test", ("gated.test",), "googlebot", "", 3000),)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://gated.test/post", get_settings(), registry=registry)


async def test_extract_challenge_malformed_solution_fails_clean(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # A solver that returns status ok but a non-dict solution must not raise (the
    # contract is "never raises"); it falls through to the too-short error.
    bad = httpx.Response(200, json={"status": "ok", "solution": ["not", "a", "dict"]})
    transport = _stub_transport(_challenge_response(), bad)
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://gated.test/post", get_settings())


def test_looks_like_challenge_detects_cloudflare_and_spares_real_articles() -> None:
    challenge = extraction.ExtractionResult(
        markdown="Checking your browser before accessing. Cloudflare Ray ID: x",
        metadata={"title": "Just a moment..."},
    )
    article = extraction.ExtractionResult(
        markdown="A normal short article about kubernetes and verifying releases.",
        metadata={"title": "Release notes"},
    )
    assert flaresolverr.looks_like_challenge(challenge) is True
    assert flaresolverr.looks_like_challenge(article) is False


async def test_extract_logs_which_strategy_ran_and_when_it_falls_short(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_flaresolverr,
    no_archive,
) -> None:
    from app.services.source_fallbacks import SourceFallback

    # Direct scrape AND the googlebot re-scrape both come back short (the hard-
    # paywall case): the bypass ran but didn't help, which must be visible -- the
    # selected strategy and the below-floor result are both logged. (no_flaresolverr
    # keeps the stubbed call sequence to the two scrapes.)
    transport = _stub_transport(_ok_response("short teaser"), _ok_response("still short"))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:gated.test", ("gated.test",), "googlebot", "", 3000),)
    with (
        caplog.at_level(logging.INFO, logger="app.services.extraction"),
        pytest.raises(extraction.ExtractionTooShortError),
    ):
        await extraction.extract("https://gated.test/post", get_settings(), registry=registry)
    events = [getattr(r, "event", "") for r in caplog.records]
    assert "extraction_fallback_start" in events
    assert "extraction_fallback_short" in events
    start = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_fallback_start"
    )
    assert start.strategy == "googlebot"  # the log records which strategy was tried


async def test_extract_logs_when_no_rule_matches_the_host(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_flaresolverr,
    no_archive,
) -> None:
    # A short scrape with no matching rule logs that no bypass was even possible,
    # so "why didn't it use a proxy" is answerable from logs. (no_flaresolverr so the
    # near-empty scrape doesn't auto-route to the solver first.)
    transport = _stub_transport(_ok_response("short"))
    _patch_async_client(monkeypatch, transport)
    with (
        caplog.at_level(logging.INFO, logger="app.services.extraction"),
        pytest.raises(extraction.ExtractionTooShortError),
    ):
        await extraction.extract("https://unlisted.test/a", get_settings())
    rec = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_no_fallback_rule"
    )
    assert rec.host == "unlisted.test"


async def test_extract_challenge_unconfigured_flaresolverr_fails_clean(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # A challenge page is detected but no solver is configured: no HTTP call is made
    # and the scrape fails cleanly rather than raising on a missing service.
    monkeypatch.setenv("FLARESOLVERR_URL", "")
    get_settings.cache_clear()
    transport = _stub_transport(_challenge_response())  # only the direct scrape
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://gated.test/post", get_settings())


async def test_extract_sends_main_content_filtering(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        captured["path"] = request.url.path
        return _ok_response("body " * 200)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))

    await extraction.extract("https://example.test/article", get_settings())
    assert captured["path"] == "/v2/scrape"
    assert captured["onlyMainContent"] is True
    assert captured["removeBase64Images"] is True
    assert captured["excludeTags"] == ["nav", "footer", "header", "aside"]


async def test_extract_sends_bearer_header_when_key_set(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-secret-123")
    get_settings.cache_clear()
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return _ok_response("body " * 200)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    await extraction.extract("https://example.test/article", get_settings())
    assert captured["auth"] == "Bearer fc-secret-123"


async def test_extract_omits_auth_header_when_key_unset(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    get_settings.cache_clear()
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return _ok_response("body " * 200)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    await extraction.extract("https://example.test/article", get_settings())
    assert captured["auth"] is None


async def test_extract_retries_on_5xx_then_succeeds(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    transport = _stub_transport(
        httpx.Response(500, text="boom"),
        httpx.Response(503, text="still boom"),
        _ok_response("body " * 200),
    )
    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract("https://example.test/article", get_settings())
    assert result.markdown.startswith("body ")


async def test_extract_retries_on_server_disconnect_then_succeeds(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    # Firecrawl dying mid-request raises RemoteProtocolError (a ProtocolError,
    # not a NetworkError); it must classify transient so the retry loop fires.
    transport = _stub_transport(
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
        _ok_response("body " * 200),
    )
    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract("https://example.test/article", get_settings())
    assert result.markdown.startswith("body ")


async def test_extract_does_not_retry_unsupported_protocol(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    # A malformed FIRECRAWL_URL is permanent misconfiguration; it must escape
    # raw on the first attempt, not burn the retry budget as "unreachable".
    transport = _stub_transport(
        httpx.UnsupportedProtocol("Request URL is missing an 'http://' protocol.")
    )
    _patch_async_client(monkeypatch, transport)

    with pytest.raises(httpx.UnsupportedProtocol):
        await extraction.extract("https://example.test/article", get_settings())


async def test_extract_does_not_retry_on_4xx(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    transport = _stub_transport(httpx.Response(400, text="malformed"))
    _patch_async_client(monkeypatch, transport)

    with pytest.raises(extraction.ExtractionPermanentError, match="400"):
        await extraction.extract("https://example.test/article", get_settings())


async def test_extract_exhausts_retries_on_persistent_5xx(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    transport = _stub_transport(
        httpx.Response(500, text="boom"),
        httpx.Response(500, text="boom"),
        httpx.Response(500, text="boom"),
    )
    _patch_async_client(monkeypatch, transport)

    with pytest.raises(extraction.ExtractionTransientError):
        await extraction.extract("https://example.test/article", get_settings())


async def test_extract_rejects_short_markdown(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    transport = _stub_transport(_ok_response("tiny"))
    _patch_async_client(monkeypatch, transport)

    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://example.test/article", get_settings())


_MEDIUM_URL = "https://wesbrown18.medium.com/the-post-abc123"


async def test_extract_medium_falls_back_to_freedium(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Direct Medium scrape returns a teaser (clears the 500 global floor but below
    # the medium rule's 3000 bar); the first Freedium candidate returns the body.
    transport = _stub_transport(_ok_response("teaser " * 100), _ok_response("body " * 1000))
    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract(_MEDIUM_URL, get_settings())
    assert result.markdown.startswith("body ")


async def test_extract_medium_uses_mirror_when_first_fallback_short(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = _stub_transport(
        _ok_response("teaser " * 100),  # direct: short
        _ok_response("teaser " * 100),  # freedium.cfd: still short
        _ok_response("body " * 1000),  # freedium-mirror.cfd: full
    )
    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract(_MEDIUM_URL, get_settings())
    assert result.markdown.startswith("body ")


async def test_extract_medium_fallback_disabled_returns_direct(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With fallbacks off, the rule is ignored: a teaser above the 500 global floor
    # is returned as-is (one HTTP call, no Freedium retry).
    monkeypatch.setenv("EXTRACTION_FALLBACKS_ENABLED", "false")
    get_settings.cache_clear()
    transport = _stub_transport(_ok_response("teaser " * 100))
    _patch_async_client(monkeypatch, transport)

    result = await extraction.extract(_MEDIUM_URL, get_settings())
    assert result.markdown.startswith("teaser ")


async def test_extract_rejects_success_false(
    env: Path, monkeypatch: pytest.MonkeyPatch, fast_backoff
) -> None:
    response = httpx.Response(
        200,
        content=json.dumps({"success": False, "error": "scrape failed"}).encode(),
        headers={"content-type": "application/json"},
    )
    transport = _stub_transport(response)
    _patch_async_client(monkeypatch, transport)

    with pytest.raises(extraction.ExtractionPermanentError, match="success=false"):
        await extraction.extract("https://example.test/article", get_settings())


# --- operator registry: googlebot bypass + reject -------------------------------


async def test_extract_googlebot_rescrapes_same_url_with_headers(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr
) -> None:
    from app.services import source_fallbacks as sf

    requests: list[httpx.Request] = []
    pages = iter([_ok_response("x" * 100), _ok_response("body " * 1000)])  # teaser, then full

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return next(pages)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    registry = sf.build_registry(
        [{"host": "washingtonpost.com", "proxy": "googlebot"}],
        default_proxy="googlebot",
        min_chars=3000,
    )
    url = "https://www.washingtonpost.com/a"
    result = await extraction.extract(url, get_settings(), registry)

    assert result.markdown.startswith("body ")
    assert len(requests) == 2
    direct = json.loads(requests[0].content)
    googlebot = json.loads(requests[1].content)
    assert direct["url"] == url and "headers" not in direct
    assert googlebot["url"] == url  # re-scrape the SAME url, not a rewrite
    assert "googlebot" in googlebot["headers"]["User-Agent"].lower()
    assert googlebot["headers"]["X-Forwarded-For"] == "66.249.66.1"


async def test_extract_none_strategy_fails_clean_without_extra_calls(
    env: Path, monkeypatch: pytest.MonkeyPatch, reader_stub
) -> None:
    # "none" skips every bypass, automatic ones included: with the solver, archive,
    # reader, and render all configured, only the direct scrape runs.
    from app.services import source_fallbacks as sf

    monkeypatch.setenv("RENDER_URL", "http://render.test:8000")
    get_settings.cache_clear()

    async def boom(*_args, **_kwargs):
        raise AssertionError("no bypass may run for a host set to none")

    monkeypatch.setattr(extraction.render, "fetch", boom)
    monkeypatch.setattr(extraction.archive, "fetch", boom)
    monkeypatch.setattr(extraction.flaresolverr, "fetch", boom)
    transport = _stub_transport(_ok_response("x" * 100))  # only the direct scrape
    _patch_async_client(monkeypatch, transport)
    registry = sf.build_registry(
        [{"host": "wsj.com", "proxy": "none"}], default_proxy="googlebot", min_chars=3000
    )
    with pytest.raises(extraction.ExtractionTooShortError, match="strategy none"):
        await extraction.extract("https://www.wsj.com/a", get_settings(), registry)
    assert reader_stub.calls == []


# --- global default proxy: applies to any host, near-empty trigger --------------


def _global_default_registry(default_proxy: str = "googlebot"):
    # A registry whose only entry is the global-default catch-all (no per-host
    # rules and no built-ins), so an unlisted host exercises the catch-all path.
    from app.services import source_fallbacks as sf

    return tuple(
        r for r in sf.build_registry([], default_proxy, 3000, global_floor=500) if r.catch_all
    )


async def test_extract_global_default_proxy_fires_on_near_empty_scrape(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No per-host rule, but a global default proxy is configured (catch-all in the
    # registry): a near-empty direct scrape (below MIN_EXTRACTION_CHARS, the NYT
    # hard-block case) auto-escalates to the global googlebot re-scrape of the same url.
    requests: list[httpx.Request] = []
    pages = iter([_ok_response("x" * 100), _ok_response("body " * 1000)])

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return next(pages)

    # Isolate the catch-all path from the (separate) FlareSolverr branch.
    monkeypatch.setenv("FLARESOLVERR_URL", "")
    get_settings.cache_clear()
    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    url = "https://unlisted.test/a"
    result = await extraction.extract(url, get_settings(), _global_default_registry())
    assert result.markdown.startswith("body ")
    assert len(requests) == 2
    googlebot = json.loads(requests[1].content)
    assert googlebot["url"] == url  # re-scrape the SAME url
    assert "googlebot" in googlebot["headers"]["User-Agent"].lower()


async def test_extract_global_default_proxy_skips_legit_short_article(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A legitimately short article (>= MIN_EXTRACTION_CHARS) is returned directly
    # even with a global default catch-all -- the proxy fires only on a near-empty
    # scrape, so a single HTTP call is made (the stub asserts on a second).
    monkeypatch.setenv("FLARESOLVERR_URL", "")
    get_settings.cache_clear()
    transport = _stub_transport(_ok_response("word " * 200))  # 1000 chars >= 500 floor
    _patch_async_client(monkeypatch, transport)
    result = await extraction.extract(
        "https://unlisted.test/a", get_settings(), _global_default_registry()
    )
    assert result.markdown.startswith("word ")


async def test_extract_builtin_rule_floor_wins_over_global_catch_all(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With BOTH a per-host rule (builtin Medium, floor 3000) and the global googlebot
    # catch-all (floor 500) in the registry, a Medium teaser above 500 but below 3000
    # must trigger the Medium rule's freedium bypass -- NOT the catch-all -- because
    # match() returns the per-host rule first. Guards against the catch-all hijacking
    # a host that has a higher-floor rule and narrating a teaser as the article.
    from app.services import source_fallbacks as sf

    monkeypatch.setenv("FLARESOLVERR_URL", "")
    get_settings.cache_clear()
    requests: list[httpx.Request] = []
    pages = iter([_ok_response("teaser " * 215), _ok_response("body " * 1000)])  # ~1505 chars

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return next(pages)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    registry = sf.build_registry(
        [], "googlebot", 3000, global_floor=500
    )  # Medium builtin + catch-all
    result = await extraction.extract(_MEDIUM_URL, get_settings(), registry)
    assert result.markdown.startswith("body ")
    assert len(requests) == 2
    bypass = json.loads(requests[1].content)
    assert bypass["url"].startswith("https://freedium")  # Medium rule's freedium, not googlebot
    assert "headers" not in bypass  # googlebot would have set crawler headers


# --- per-host flaresolverr strategy: hard-block hosts route through the solver ----


async def test_extract_per_host_flaresolverr_rule_routes_through_solver(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A host that hard-blocks the scraper IP returns a short, NON-challenge body (no
    # Cloudflare markers). A per-host "flaresolverr" rule routes it through the solver
    # anyway -- triggered by the rule, not challenge detection -- and its article is used.
    # min_chars=3000 (the teaser floor) but the solved article is ~1231 chars: a
    # flaresolverr rule is judged against MIN_EXTRACTION_CHARS (500), not the teaser bar,
    # because the solver returns the full page (no teaser to filter).
    transport = _stub_transport(
        _ok_response("Access Denied"),  # direct scrape: short, not a challenge page
        _flaresolverr_ok(_gated_article_html()),  # FlareSolverr solve
    )
    _patch_async_client(monkeypatch, transport)
    from app.services.source_fallbacks import SourceFallback

    registry = (SourceFallback("operator:gated.test", ("gated.test",), "flaresolverr", "", 3000),)
    result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert "real article body" in result.markdown
    assert result.metadata.get("title") == "Gated Article"


async def test_extract_flaresolverr_rule_unconfigured_fails_clean(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # A flaresolverr rule with no solver configured makes no extra call (its
    # candidate_attempts is empty) and fails cleanly rather than narrating the stub.
    monkeypatch.setenv("FLARESOLVERR_URL", "")
    get_settings.cache_clear()
    transport = _stub_transport(_ok_response("Access Denied"))  # only the direct scrape
    _patch_async_client(monkeypatch, transport)
    from app.services.source_fallbacks import SourceFallback

    registry = (SourceFallback("operator:gated.test", ("gated.test",), "flaresolverr", "", 500),)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://gated.test/post", get_settings(), registry)


async def test_extract_no_global_default_keeps_plain_behavior(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # No catch-all (default_proxy "none") means no global fallback: a near-empty
    # scrape with no per-host rule fails cleanly without any proxy call.
    transport = _stub_transport(_ok_response("x" * 100))  # only the direct scrape
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://unlisted.test/a", get_settings(), registry=())


# --- 0.26.0: auto-escalate to FlareSolverr on a near-empty (hard-block) scrape ----


async def test_extract_near_empty_auto_routes_to_flaresolverr_without_rule(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The 0.26.0 behavior: a near-empty scrape (a hard 403/IP block) auto-routes to
    # FlareSolverr for ANY host with FLARESOLVERR_URL set -- no per-host rule needed,
    # no challenge markers needed -- logged as trigger="hard-block".
    transport = _stub_transport(
        _ok_response("Access Denied"),  # direct: near-empty, not a challenge page
        _flaresolverr_ok(_gated_article_html()),  # solver gets the full article
    )
    _patch_async_client(monkeypatch, transport)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://hardblock.test/post", get_settings())
    assert "real article body" in result.markdown
    route = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_flaresolverr_route"
    )
    assert route.trigger == "hard-block"


async def test_too_short_message_hard_block_no_solver(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # Near-empty + no solver configured: the failure tells the operator the fix.
    transport = _stub_transport(_ok_response("Access Denied"))
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(extraction.ExtractionTooShortError, match="Set FLARESOLVERR_URL"):
        await extraction.extract("https://hardblock.test/a", get_settings())


async def test_extract_403_block_routes_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A 403 from the primary engine is a block (IP/WAF), not a dead end: it must route
    # into the bypass cascade instead of failing the job with a raw "got 403". The solver,
    # from a different IP, gets the article.
    transport = _stub_transport(
        httpx.Response(403, text="Forbidden"),  # Firecrawl scrape: host blocked us
        _flaresolverr_ok(_gated_article_html()),  # solver gets the full article
    )
    _patch_async_client(monkeypatch, transport)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://blocked.test/post", get_settings())
    assert "real article body" in result.markdown
    assert any(getattr(r, "event", "") == "extraction_blocked_primary" for r in caplog.records)


async def test_extract_403_no_solver_surfaces_blocked_not_raw_403(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # 403 + no bypass configured: the job fails with the cascade's actionable message
    # (set FLARESOLVERR_URL), not a raw "Direct fetch got 403" dead end.
    transport = _stub_transport(httpx.Response(403, text="Forbidden"))
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(extraction.ExtractionTooShortError, match="Set FLARESOLVERR_URL"):
        await extraction.extract("https://blocked.test/a", get_settings())


async def test_too_short_message_hard_block_solver_failed(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # Near-empty + solver configured but it also comes back empty: distinct message.
    transport = _stub_transport(
        _ok_response("Access Denied"),  # direct: hard block
        _flaresolverr_ok(""),  # solver returns empty HTML -> nothing extracted
    )
    _patch_async_client(monkeypatch, transport)
    with pytest.raises(
        extraction.ExtractionTooShortError, match="browser bypass got only a teaser"
    ):
        await extraction.extract("https://hardblock.test/a", get_settings())


async def test_extract_hard_block_tries_googlebot_rule_before_solver(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Cheap rungs first: a near-empty scrape (no challenge markers) on a googlebot host
    # re-fetches as Googlebot before paying for a browser solve. The googlebot re-scrape
    # recovers the article, so the solver is never called (the stub would assert).
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(
        _ok_response("Access Denied"),  # direct: near-empty
        _ok_response("body " * 1000),  # googlebot re-scrape: the full article
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:gated.test", ("gated.test",), "googlebot", "", 3000),)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert result.markdown.startswith("body ")
    used = next(r for r in caplog.records if getattr(r, "event", "") == "extraction_fallback_used")
    assert used.fallback == "operator:gated.test#googlebot"


async def test_extract_challenge_routes_to_solver_before_googlebot_rule(
    env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A Cloudflare challenge still goes to the solver FIRST: the edge verifies Googlebot
    # by reverse DNS, so the header swap cannot pass it.
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(
        _challenge_response(),
        _flaresolverr_ok(_gated_article_html()),  # solver fires before googlebot
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:gated.test", ("gated.test",), "googlebot", "", 3000),)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert "real article body" in result.markdown
    route = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_flaresolverr_route"
    )
    assert route.trigger == "challenge"


async def test_too_short_message_teaser(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # A real teaser (>= MIN_EXTRACTION_CHARS, below the rule floor) is classified as a
    # paywall teaser, not a hard block -- the solver never fires (not near-empty).
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(_ok_response("word " * 200), _ok_response("word " * 200))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:teaser.test", ("teaser.test",), "googlebot", "", 3000),)
    with pytest.raises(extraction.ExtractionTooShortError, match="Short teaser"):
        await extraction.extract("https://teaser.test/a", get_settings(), registry=registry)


# --- 0.27.0: flaresolverr fires on a teaser, forwards cookies, fresh scrape ----


async def test_extract_flaresolverr_rule_fires_on_a_teaser(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A flaresolverr rule now uses the rule's teaser floor for the direct check, so a
    # teaser (>= MIN but < the 3000 floor) routes to the solver instead of being
    # returned as the stub. Without the fix the 1000-char teaser would be returned.
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(
        _ok_response("word " * 200),  # direct: ~1000-char teaser, >= 500 but < 3000
        _flaresolverr_ok(_gated_article_html()),  # solver gets the full article
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:teaser.test", ("teaser.test",), "flaresolverr", "", 3000),)
    result = await extraction.extract("https://teaser.test/post", get_settings(), registry)
    assert "real article body" in result.markdown


async def test_extract_flaresolverr_rule_forwards_cookies_to_solver(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.source_fallbacks import SourceFallback

    captured: dict = {}
    pages = iter([_ok_response("Access Denied"), _flaresolverr_ok(_gated_article_html())])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "flaresolverr":  # the solver POST, not the Firecrawl scrape
            captured.update(json.loads(request.content))
        return next(pages)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    registry = (
        SourceFallback("op", ("gated.test",), "flaresolverr", "", 500, cookies="sid=abc; t=1"),
    )
    await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert captured.get("cookies") == [
        {"name": "sid", "value": "abc", "domain": "gated.test"},
        {"name": "t", "value": "1", "domain": "gated.test"},
    ]


async def test_extract_sends_maxage_zero_for_a_fresh_scrape(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Firecrawl caches by URL; maxAge=0 forces a fresh fetch so reprocess/config changes
    # apply instead of returning a stale cached scrape.
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return _ok_response("body " * 200)

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    await extraction.extract("https://example.test/article", get_settings())
    assert captured["maxAge"] == 0


# --- 0.28.0: JSON-LD articleBody teaser detection (chrome inflation) -------------


async def test_extract_jsonld_articlebody_routes_chrome_inflated_teaser(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A ruled host returns a teaser whose related-article chrome pads the markdown past
    # the 3000 floor, but the page's JSON-LD declares only a 176-char body. A0 trusts
    # the declared body, sees a teaser, and routes to the solver instead of narrating
    # the chrome. Without the fix the 3500-char chrome scrape would be returned as-is.
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(
        _ok_response_with_jsonld("word " * 700, "x" * 176),  # ~3500 chars, JSON-LD=176
        _flaresolverr_ok(_gated_article_html()),  # solver gets the real article
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "flaresolverr", "", 3000, cookies="sid=1"),)
    result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert "real article body" in result.markdown


async def test_extract_jsonld_articlebody_left_alone_without_a_rule(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr
) -> None:
    # A host with no rule keeps the plain scraped length even if its JSON-LD body is
    # short -- free sites are untouched, so a chrome-heavy but unflagged page is
    # accepted on the direct scrape (no bypass, no extra HTTP call).
    transport = _stub_transport(_ok_response_with_jsonld("word " * 700, "x" * 176))
    _patch_async_client(monkeypatch, transport)
    result = await extraction.extract("https://free.test/post", get_settings())
    assert result.markdown.startswith("word ")


# --- 0.28.0: archive engine dispatch + expired-cookie message --------------------


def _wayback_handler(firecrawl: httpx.Response):
    """A MockTransport handler: web.archive.org serves a CDX row + a full capture;
    any other host gets the given Firecrawl response."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "web.archive.org":
            if "/cdx/" in request.url.path:
                return httpx.Response(200, json=[["timestamp"], ["20260608120000"]])
            return httpx.Response(200, text=_gated_article_html())
        return firecrawl

    return handler


async def test_extract_archive_rule_pulls_from_wayback(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr
) -> None:
    from app.services.source_fallbacks import SourceFallback

    transport = httpx.MockTransport(_wayback_handler(_ok_response("word " * 40)))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "archive", "", 3000),)
    result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert "real article body" in result.markdown


async def test_extract_auto_archive_last_resort_on_hard_block(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr
) -> None:
    # Near-empty scrape, no per-host rule: the automatic Wayback last resort recovers it.
    transport = httpx.MockTransport(_wayback_handler(_ok_response("Access Denied")))
    _patch_async_client(monkeypatch, transport)
    result = await extraction.extract("https://hardblock.test/a", get_settings())
    assert "real article body" in result.markdown


async def test_too_short_message_solver_with_cookies_suggests_expired(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # The solver ran with saved cookies but still got nothing -> the message points at
    # expired/invalid cookies rather than a generic "needs a login".
    from app.services.source_fallbacks import SourceFallback

    transport = _stub_transport(_ok_response("Access Denied"), _flaresolverr_ok(""))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "flaresolverr", "", 3000, cookies="sid=abc"),)
    with pytest.raises(extraction.ExtractionTooShortError, match="probably expired"):
        await extraction.extract("https://gated.test/a", get_settings(), registry=registry)


@pytest.mark.real_ssrf
async def test_extract_blocks_private_host_url() -> None:
    """SSRF chokepoint: a URL resolving to a private address is refused before any
    fetch, with a message that does not leak the resolved IP."""

    with pytest.raises(extraction.ExtractionPermanentError) as excinfo:
        await extraction.extract("http://192.168.0.1/x", get_settings())
    assert "non-public" in str(excinfo.value)
    assert "192.168" not in str(excinfo.value)


# --- direct engine (default): orchestrator wiring ---------------------------


def _use_direct_engine(monkeypatch: pytest.MonkeyPatch, *, firecrawl_url: str) -> None:
    """Override the module's firecrawl-engine default for a direct-engine test and pin
    SSRF resolution to a fixed public IP."""

    monkeypatch.setenv("EXTRACTION_ENGINE", "direct")
    monkeypatch.setenv("FIRECRAWL_URL", firecrawl_url)
    get_settings.cache_clear()

    async def _resolve(_host: str) -> str:
        return "203.0.113.7"

    monkeypatch.setattr(extraction.ssrf, "resolve_public_host", _resolve)


async def test_extract_direct_engine_primary_is_a_get(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The direct engine fetches the article with a plain GET, not a Firecrawl POST."""

    _use_direct_engine(monkeypatch, firecrawl_url="http://firecrawl:3002")
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, text=_gated_article_html())

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    result = await extraction.extract("https://blog.test/post", get_settings())
    assert "real article body" in result.markdown
    assert seen["method"] == "GET"
    assert "/v2/scrape" not in seen["path"]


async def test_extract_direct_below_floor_escalates_to_flaresolverr(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    """A near-empty direct fetch auto-escalates to FlareSolverr, same as the Firecrawl
    engine -- the cascade is engine-agnostic."""

    _use_direct_engine(monkeypatch, firecrawl_url="http://firecrawl:3002")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":  # FlareSolverr /v1 solve
            return _flaresolverr_ok(_gated_article_html())
        return httpx.Response(200, text="<html><body></body></html>")  # near-empty direct GET

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    result = await extraction.extract("https://gated.test/post", get_settings())
    assert "real article body" in result.markdown


async def test_extract_direct_skips_firecrawl_rescrape_when_unconfigured(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    """With the direct engine and no real Firecrawl configured, a host rule's Firecrawl
    re-scrape (Medium -> Freedium) is skipped, not POSTed to the placeholder URL."""

    _use_direct_engine(monkeypatch, firecrawl_url="http://firecrawl:3002")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            raise AssertionError("Firecrawl re-scrape must be skipped when unconfigured")
        return httpx.Response(
            200, text="<html><body><article><p>teaser</p></article></body></html>"
        )

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://medium.com/@a/post", get_settings())


async def test_extract_direct_googlebot_runs_in_process_when_firecrawl_unconfigured(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    """With no real Firecrawl, the googlebot rung re-fetches the same URL in-process
    with the crawler headers instead of being skipped."""

    _use_direct_engine(monkeypatch, firecrawl_url="http://firecrawl:3002")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            raise AssertionError("the googlebot rung must not POST to Firecrawl")
        requests.append(request)
        if "googlebot" in request.headers["user-agent"].lower():
            return httpx.Response(200, text=_gated_article_html())
        return httpx.Response(
            200, text="<html><body><article><p>teaser</p></article></body></html>"
        )

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    result = await extraction.extract(
        "https://blog.test/post", get_settings(), _global_default_registry()
    )
    assert "real article body" in result.markdown
    assert len(requests) == 2
    assert requests[1].headers["x-forwarded-for"] == "66.249.66.1"


# --- automatic reader rung --------------------------------------------------------


async def test_extract_auto_reader_rung_recovers_hard_block(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, reader_stub
) -> None:
    # On by default: no setting touched, the reader rung recovers a hard block.
    reader_stub.markdown = "body " * 1000
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    result = await extraction.extract("https://hardblock.test/a", get_settings())
    assert result.markdown.startswith("body ")
    assert reader_stub.calls == ["https://hardblock.test/a"]


async def test_extract_auto_reader_rung_disabled_never_calls_reader(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, reader_stub
) -> None:
    # The opt-out: with READER_AUTO_ENABLED off the article URL never reaches the proxy.
    monkeypatch.setenv("READER_AUTO_ENABLED", "false")
    get_settings.cache_clear()
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://hardblock.test/a", get_settings())
    assert reader_stub.calls == []


async def test_extract_auto_reader_rung_skipped_for_jsonld_teaser(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, reader_stub
) -> None:
    # The page's JSON-LD exposed a chrome-padded teaser. The reader returns markdown
    # only and would re-fetch the same padded page, passing the floor on raw length,
    # so the automatic rung must not run.
    from app.services.source_fallbacks import SourceFallback

    reader_stub.markdown = "body " * 1000
    transport = _stub_transport(
        _ok_response_with_jsonld("word " * 700, "x" * 176),  # primary: padded teaser
        _ok_response_with_jsonld("word " * 700, "x" * 176),  # googlebot: same teaser
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "googlebot", "", 3000),)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert reader_stub.calls == []


# --- automatic wallhop rung -------------------------------------------------------


async def test_extract_auto_wallhop_rung_recovers_hard_block(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, wallhop_stub
) -> None:
    wallhop_stub.markdown = "body " * 1000
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    result = await extraction.extract("https://hardblock.test/a", get_settings())
    assert result.markdown.startswith("body ")
    assert wallhop_stub.calls == ["https://hardblock.test/a"]


async def test_extract_auto_wallhop_rung_disabled_never_calls_wallhop(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, wallhop_stub
) -> None:
    monkeypatch.setenv("WALLHOP_AUTO_ENABLED", "false")
    get_settings.cache_clear()
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://hardblock.test/a", get_settings())
    assert wallhop_stub.calls == []


async def test_extract_auto_wallhop_rung_fires_for_jsonld_teaser(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_flaresolverr,
    no_archive,
    reader_stub,
    wallhop_stub,
) -> None:
    # The case where the reader rung is skipped: wallhop returns HTML judged by its own
    # declared body, so it still runs.
    wallhop_stub.markdown = "body " * 1000
    transport = _stub_transport(
        _ok_response_with_jsonld("word " * 700, "x" * 176),
        _ok_response_with_jsonld("word " * 700, "x" * 176),
    )
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "googlebot", "", 3000),)
    result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert result.markdown.startswith("body ")
    assert reader_stub.calls == []
    assert wallhop_stub.calls == ["https://gated.test/post"]


async def test_extract_auto_wallhop_runs_after_reader_and_before_archive(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr
) -> None:
    order: list[str] = []

    def _recorder(name: str):
        async def _fetch(url: str, _settings) -> extraction.ExtractionResult:
            order.append(name)
            return extraction.ExtractionResult(markdown="")

        return _fetch

    monkeypatch.setattr(extraction.reader, "fetch", _recorder("reader"))
    monkeypatch.setattr(extraction.wallhop, "fetch", _recorder("wallhop"))
    monkeypatch.setattr(extraction.archive, "fetch", _recorder("archive"))
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://hardblock.test/a", get_settings())
    assert order == ["reader", "wallhop", "archive"]


# --- automatic archive on a teaser -------------------------------------------------


@pytest.mark.parametrize(("archived_words", "accepted"), [(400, False), (1000, True)])
async def test_extract_auto_archive_fires_on_teaser_held_to_rule_floor(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, archived_words: int, accepted: bool
) -> None:
    # A teaser (>= MIN, below the 3000 rule floor) now reaches the archive rung, and the
    # capture must clear the rule floor: an archived teaser is still a teaser.
    from app.services.source_fallbacks import SourceFallback

    async def fake_archive(_url: str, _settings) -> extraction.ExtractionResult:
        return extraction.ExtractionResult(markdown="body " * archived_words)

    monkeypatch.setattr(extraction.archive, "fetch", fake_archive)
    transport = _stub_transport(_ok_response("word " * 200), _ok_response("word " * 200))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("operator:teaser.test", ("teaser.test",), "googlebot", "", 3000),)
    if accepted:
        result = await extraction.extract("https://teaser.test/a", get_settings(), registry)
        assert result.markdown.startswith("body ")
    else:
        with pytest.raises(extraction.ExtractionTooShortError):
            await extraction.extract("https://teaser.test/a", get_settings(), registry)


async def test_flaresolverr_result_carries_jsonld_article_chars(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A solved page is judged by its declared body like the primary scrape, so rails
    # cannot pad a solved stub past the floor.
    html = _gated_article_html(article_body="x" * 176)
    _patch_async_client(monkeypatch, _stub_transport(_flaresolverr_ok(html)))
    result = await flaresolverr.fetch("https://gated.test/post", get_settings())
    assert result is not None and result.article_chars == 176


# --- Render enrichment (post-cascade full-article render) -----------------------


def _render_settings(monkeypatch: pytest.MonkeyPatch, url: str = "http://render.test:8000"):
    monkeypatch.setenv("RENDER_URL", url)
    get_settings.cache_clear()
    return get_settings()


def _render_rule(host: str = "inc.com"):
    return extraction.SourceFallback(
        name=f"render:{host}",
        host_suffixes=(host,),
        proxy="render",
        custom_template="",
        min_chars=0,
    )


def test_looks_truncated_detects_marker() -> None:
    teaser = extraction.ExtractionResult(markdown="The intro... continue reading", metadata={})
    article = extraction.ExtractionResult(
        markdown="A whole article body with no gate copy.", metadata={"title": "X"}
    )
    assert extraction.looks_truncated(teaser)
    assert not extraction.looks_truncated(article)


def test_is_render_rule() -> None:
    assert extraction._is_render_rule(_render_rule())
    assert not extraction._is_render_rule(None)
    other = extraction.SourceFallback(
        name="x", host_suffixes=("x.com",), proxy="flaresolverr", custom_template="", min_chars=0
    )
    assert not extraction._is_render_rule(other)


async def test_render_enrichment_replaces_with_longer_body(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="short " * 10, metadata={})
    full = extraction.ExtractionResult(markdown="full " * 200, metadata={"title": "T"})

    async def fake_fetch(
        url: str, _settings, email: str | None = None, cookies: str = ""
    ) -> extraction.ExtractionResult:
        return full

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    out = await extraction._maybe_render_full(
        partial, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is full


async def test_render_enrichment_keeps_partial_when_render_is_shorter(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="long " * 200, metadata={})

    async def fake_fetch(
        url: str, _settings, email: str | None = None, cookies: str = ""
    ) -> extraction.ExtractionResult:
        return extraction.ExtractionResult(markdown="short", metadata={})

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    out = await extraction._maybe_render_full(
        partial, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is partial


async def test_render_enrichment_keeps_partial_on_none(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="x " * 100, metadata={})

    async def fake_fetch(url: str, _settings, email: str | None = None, cookies: str = "") -> None:
        return None

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    out = await extraction._maybe_render_full(
        partial, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is partial


async def test_render_enrichment_noop_when_url_empty(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch, url="")
    partial = extraction.ExtractionResult(markdown="x " * 100, metadata={})

    async def boom(url: str, _settings, email: str | None = None, cookies: str = ""):
        raise AssertionError("render.fetch must not run when RENDER_URL is empty")

    monkeypatch.setattr(extraction.render, "fetch", boom)
    out = await extraction._maybe_render_full(
        partial, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is partial


async def test_render_enrichment_noop_for_non_render_untruncated_host(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="A complete article body.", metadata={})

    async def boom(url: str, _settings, email: str | None = None, cookies: str = ""):
        raise AssertionError("render.fetch must not run without a render rule or truncation")

    monkeypatch.setattr(extraction.render, "fetch", boom)
    out = await extraction._maybe_render_full(partial, "https://other.com/a", settings, None)
    assert out is partial


async def test_render_enrichment_triggers_on_truncation_without_rule(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="Intro paragraph... read more", metadata={})
    full = extraction.ExtractionResult(markdown="full " * 200, metadata={})
    calls: list[str] = []

    async def fake_fetch(
        url: str, _settings, email: str | None = None, cookies: str = ""
    ) -> extraction.ExtractionResult:
        calls.append(url)
        return full

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    out = await extraction._maybe_render_full(partial, "https://other.com/a", settings, None)
    assert calls == ["https://other.com/a"]
    assert out is full


async def test_render_enrichment_rejudges_the_pull_before_replacing(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A gated render is held to the doubled floor again after the pull, not just to
    # being longer than what the cascade already had. Here the render wins on length
    # (~280 visible chars vs ~140) but its body sits under the gated floor of 300,
    # so the original body stands.
    settings = _render_settings(monkeypatch)
    partial = extraction.ExtractionResult(markdown="Intro. " * 20, metadata={})
    teaser = extraction.ExtractionResult(
        markdown="word " * 56 + "\n\nContinue reading this story for FREE!", metadata={}
    )

    monkeypatch.setattr(extraction.render, "fetch", _render_fake(teaser))
    out = await extraction._maybe_render_full(
        partial, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is partial


def _render_fake(result: extraction.ExtractionResult | None, calls: list | None = None):
    async def fake_fetch(url: str, _settings, email: str | None = None, cookies: str = ""):
        if calls is not None:
            calls.append({"url": url, "email": email, "cookies": cookies})
        return result

    return fake_fetch


_RENDERED_ARTICLE = extraction.ExtractionResult(
    markdown="A sentence of the rendered article, read in full. " * 30, metadata={"title": "R"}
)


async def test_render_rule_renders_first(
    env: Path, monkeypatch: pytest.MonkeyPatch, reader_stub
) -> None:
    # A render rule's own attempt leads the plan: nothing but the primary runs first.
    settings = _render_settings(monkeypatch)
    calls: list = []
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE, calls))
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    result = await extraction.extract("https://www.inc.com/a", settings, (_render_rule(),))
    assert result is _RENDERED_ARTICLE
    assert len(calls) == 1 and reader_stub.calls == []


async def test_render_rescue_runs_last_for_any_hard_blocked_host(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_flaresolverr,
    no_archive,
) -> None:
    settings = _render_settings(monkeypatch)
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE))
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://other.test/a", settings)
    assert result is _RENDERED_ARTICLE
    used = next(r for r in caplog.records if getattr(r, "event", "") == "extraction_fallback_used")
    assert used.fallback == "auto#render"


@pytest.mark.parametrize("reason", ["opted_out", "fallbacks_disabled", "teaser"])
async def test_render_rescue_not_added(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive, reason: str
) -> None:
    # No render for a host set to none, with fallbacks disabled, or for a plain teaser
    # (no block signal): the sidecar is never called.
    settings = _render_settings(monkeypatch)
    registry: tuple = ()
    primary = _ok_response("Access Denied")
    if reason == "opted_out":
        registry = (extraction.SourceFallback("op", ("other.test",), "none", "", 3000),)
    elif reason == "fallbacks_disabled":
        monkeypatch.setenv("EXTRACTION_FALLBACKS_ENABLED", "false")
        get_settings.cache_clear()
        settings = get_settings()
    else:
        primary = _ok_response("A real teaser sentence that stops before the paywall. " * 12)
        registry = (extraction.SourceFallback("op", ("other.test",), "googlebot", "", 3000),)
    calls: list = []
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE, calls))
    transport = [primary] + ([_ok_response("Access Denied")] if reason == "teaser" else [])
    _patch_async_client(monkeypatch, _stub_transport(*transport))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://other.test/a", settings, registry)
    assert calls == []


async def test_render_rescue_held_to_the_hosts_floor(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # A 3000-char rule host that is hard-blocked: a rendered ~1000-char teaser (say,
    # expired cookies) must not pass at the global 500 floor.
    settings = _render_settings(monkeypatch)
    teaser = extraction.ExtractionResult(
        markdown="Two paragraphs of the story before the wall. " * 22
    )
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(teaser))
    transport = _stub_transport(_ok_response("Access Denied"), _ok_response("Access Denied"))
    _patch_async_client(monkeypatch, transport)
    rule = extraction.SourceFallback("op", ("other.test",), "googlebot", "", 3000)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://other.test/a", settings, (rule,))


async def test_render_below_floor_or_gated_teaser_is_rejected(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # A gated page owes twice the floor (2 x MIN_EXTRACTION_CHARS = 300), so a
    # ~250-char teaser that stops at the signup prompt cannot pass as a render.
    settings = _render_settings(monkeypatch)
    teaser = extraction.ExtractionResult(
        markdown="word " * 50 + "\n\nContinue reading this story for FREE!", metadata={}
    )
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(teaser))
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://www.inc.com/a", settings, (_render_rule(),))


async def test_extract_render_rescue_end_to_end(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive, caplog: pytest.LogCaptureFixture
) -> None:
    # inc.com is a builtin render rule: its render attempt runs first and wins, so the
    # auto solver never runs (the stub would assert on a third call).
    settings = _render_settings(monkeypatch)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("Access Denied")))
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE))
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://www.inc.com/a", settings)
    assert result is _RENDERED_ARTICLE
    used = next(r for r in caplog.records if getattr(r, "event", "") == "extraction_fallback_used")
    assert used.fallback.endswith("#render")


async def test_extract_render_host_raises_when_everything_fails(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # Regression for the render-rule floor bug: a render host (inc.com builtin) uses the
    # global floor, so a below-floor primary + below-floor FlareSolverr + a failed render
    # must RAISE too-short -- never return the empty/blocked primary as success.
    settings = _render_settings(monkeypatch)
    transport = _stub_transport(
        _ok_response("Access Denied"),
        _flaresolverr_ok("<html><body><p>blocked</p></body></html>"),
    )
    _patch_async_client(monkeypatch, transport)

    async def fail_fetch(url: str, _settings, email: str | None = None, cookies: str = "") -> None:
        return None

    monkeypatch.setattr(extraction.render, "fetch", fail_fetch)
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://www.inc.com/a", settings)


# --- registration walls (0.52.5) -------------------------------------------
#
# w42st.com serves two paragraphs then "Continue Reading This Story for FREE!"
# followed by a signup form and the author's bio. The stub cleared the plain
# floor on chrome alone and shipped as a 40-second episode.

_GATED_BODY = (
    "Amazon-branded delivery workers push blue carts along 9th Avenue.\n\n"
    "Despite the uniforms, those workers work for independent delivery "
    "contractors.\n\n"
    "Continue Reading This Story for FREE!\n\n"
    "Sign me up for the newsletter\n\nTerms and Privacy\n\n"
    "Success! Your account was created and you're signed in. Please visit My Account "
    "to manage your account. Want more Hell's Kitchen stories like this in your Google "
    "results? Add us as a Preferred Source on Google. Tagged: delivery. Phil O'Brien is "
    "an entrepreneur and journalist who founded W42ST in 2014 and has lived in New York "
    "since 2012, after building an international sports photography agency.\n"
)


def test_trim_at_gate_cuts_the_signup_boilerplate() -> None:

    result = ExtractionResult(markdown=_GATED_BODY, metadata={"title": "Amazon workers"})
    trimmed = extraction.trim_at_gate(result)
    assert "Continue Reading This Story" not in trimmed.markdown
    assert "Sign me up for the newsletter" not in trimmed.markdown
    assert "Phil O'Brien" not in trimmed.markdown
    assert "independent delivery contractors" in trimmed.markdown


def test_trim_at_gate_leaves_an_ungated_article_alone() -> None:

    body = "A real article. " * 200
    result = ExtractionResult(markdown=body, metadata={"title": "fine"})
    assert extraction.trim_at_gate(result).markdown == body


def test_trim_at_gate_ignores_a_bare_read_more_link() -> None:
    """ "read more" is ordinary related-link chrome; only explicit gate wording counts,
    because this decision now fails jobs."""

    body = "A real article. " * 200 + "\n\nRead more\n\nRelated stories"
    result = ExtractionResult(markdown=body, metadata={"title": "fine"})
    assert extraction.trim_at_gate(result).markdown == body


def test_trim_at_gate_keeps_ordinary_account_prose() -> None:

    body = (
        "Customers who already have an account can sign in from the home page.\n"
        'The phrase "continue reading this story" appeared in the notes.\n'
        "She remembered to continue reading the old story the next day.\n"
        "The editor discussed subscribe to continue wording during the meeting."
    )
    assert extraction.trim_at_gate(ExtractionResult(markdown=body, metadata={})).markdown == body


@pytest.mark.parametrize("marker", extraction._GATE_MARKERS)
def test_trim_at_gate_keeps_marker_quoted_in_a_sentence(marker: str) -> None:

    body = f'The article quoted "{marker}" as an example of subscriber wording.'
    assert extraction.trim_at_gate(ExtractionResult(markdown=body, metadata={})).markdown == body


def test_gate_offset_ignores_leading_quotes_and_markdown_blockquotes() -> None:
    body = (
        "> Continue reading this story for FREE!\n\n"
        '"Create your free account" appeared in the archived article.\n\n'
        "'Subscribe to continue' was the wording in the quotation."
    )
    assert extraction.gate_offset(body) is None


def test_gate_offset_matches_multiline_standalone_prompt() -> None:
    body = "Continue reading this\nstory for FREE!\n\nCreate your free account"
    assert extraction.gate_offset(body) == 0


async def test_gated_article_fails_instead_of_shipping_a_stub(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None
) -> None:
    """The real w42st shape: 1202 chars of which only 487 are article."""

    # No archive hop: this test is about the gate decision, not the cascade.
    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    get_settings.cache_clear()
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    with pytest.raises(extraction.ExtractionTooShortError) as exc:
        await extraction.extract("https://w42st.com/post/amazon", get_settings())
    assert "sign-up" in str(exc.value).lower() or "registration" in str(exc.value).lower()


async def test_gated_article_over_the_bar_is_kept_without_the_boilerplate(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None
) -> None:
    """A gated page that still yielded a real article keeps it, minus the signup
    furniture -- narrating "Success! Your account was created" is the bug."""

    long_body = (
        "Real reporting continues at length. " * 120
        + "\n\nContinue Reading This Story for FREE!\n\nSign me up for the newsletter\n"
    )
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(long_body)))

    result = await extraction.extract("https://w42st.com/post/amazon", get_settings())
    assert "Real reporting continues" in result.markdown
    assert "Continue Reading This Story" not in result.markdown
    assert "Sign me up" not in result.markdown


async def test_gated_page_returned_by_a_fallback_is_also_rejected(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: 0.52.5 trimmed only the primary. A bypass that fetched the very
    same walled page handed back the untrimmed body, whose signup furniture carried
    it over the floor, and a 37-second episode shipped."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("FLARESOLVERR_URL", "http://solver.test:8191")
    get_settings.cache_clear()

    async def _same_walled_page(*_args, **_kwargs):

        return ExtractionResult(markdown=_GATED_BODY, metadata={"title": "Amazon workers"})

    monkeypatch.setattr(flaresolverr, "fetch", _same_walled_page)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    with pytest.raises(extraction.ExtractionTooShortError) as exc:
        await extraction.extract("https://w42st.com/post/amazon", get_settings())
    assert "sign-up" in str(exc.value).lower()


async def test_registration_email_unlocks_a_gated_article(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None
) -> None:
    """With an address configured, the sidecar is asked to complete the signup and
    the unlocked body is used."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("RENDER_URL", "http://render.test:8000")
    monkeypatch.setenv("REGISTRATION_EMAIL", "reader@example.test")
    get_settings.cache_clear()

    seen: dict = {}

    async def _fake_render(url, settings, email=None, cookies=""):
        seen["email"] = email
        return extraction.ExtractionResult(
            markdown="The full article continues at length. " * 80, metadata={"title": "ok"}
        )

    monkeypatch.setattr(render, "fetch", _fake_render)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    result = await extraction.extract("https://w42st.com/post/amazon", get_settings())
    assert seen["email"] == "reader@example.test"
    assert "The full article continues" in result.markdown


async def test_registration_needs_a_render_sidecar(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None
) -> None:
    """An address with no sidecar configured is a no-op, not a crash."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("RENDER_URL", "")
    monkeypatch.setenv("REGISTRATION_EMAIL", "reader@example.test")
    get_settings.cache_clear()

    async def _boom(url, settings, email=None, cookies=""):
        raise AssertionError("render.fetch must not run without RENDER_URL")

    monkeypatch.setattr(render, "fetch", _boom)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://w42st.com/post/amazon", get_settings())


async def test_registration_that_does_not_open_still_fails_the_job(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None, caplog
) -> None:
    """A wall that takes the address and stays shut must not publish the teaser."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("RENDER_URL", "http://render.test:8000")
    monkeypatch.setenv("REGISTRATION_EMAIL", "reader@example.test")
    get_settings.cache_clear()

    async def _still_gated(url, settings, email=None, cookies=""):
        return extraction.ExtractionResult(
            markdown="Two paragraphs only. " * 10 + "\n\nContinue reading this story for FREE!",
            metadata={"title": "ok"},
        )

    monkeypatch.setattr(render, "fetch", _still_gated)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    with (
        caplog.at_level(logging.INFO),
        pytest.raises(extraction.ExtractionTooShortError, match="sign-up wall"),
    ):
        await extraction.extract("https://w42st.com/post/amazon", get_settings())
    events = [r.__dict__.get("event") for r in caplog.records]
    assert "registration_attempt" in events
    short = [r for r in caplog.records if r.__dict__.get("event") == "extraction_fallback_short"]
    assert short[-1].fallback == "auto#render"


async def test_no_registration_email_never_sends_one(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr: None
) -> None:
    """Unset means the address is never typed into anyone's form."""

    monkeypatch.setenv("ARCHIVE_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("RENDER_URL", "http://render.test:8000")
    monkeypatch.setenv("REGISTRATION_EMAIL", "")
    get_settings.cache_clear()

    calls: list[str | None] = []

    async def _fake_render(url, settings, email=None, cookies=""):
        calls.append(email)
        return None

    monkeypatch.setattr(render, "fetch", _fake_render)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))

    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://w42st.com/post/amazon", get_settings())
    assert calls == [None]  # the rescue render runs, but no address is ever sent


# --- garbage gate: a candidate with no article prose never wins --------------------


async def test_extract_garbage_candidate_rejected_and_next_method_tried(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_flaresolverr,
    no_archive,
    reader_stub,
    archive_capture_junk: str,
) -> None:
    # The googlebot re-scrape clears the floor on length but is archive toolbar chrome;
    # it is judged by its prose, rejected, and the cascade moves on to the reader.
    from app.services.source_fallbacks import SourceFallback

    reader_stub.markdown = "The article body, finally, in full sentences for once. " * 20
    transport = _stub_transport(_ok_response("Access Denied"), _ok_response(archive_capture_junk))
    _patch_async_client(monkeypatch, transport)
    registry = (SourceFallback("op", ("gated.test",), "googlebot", "", 500),)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://gated.test/post", get_settings(), registry)
    assert result.markdown.startswith("The article body")
    short = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_fallback_short"
    )
    assert short.fallback == "op#googlebot"
    assert short.markdown_chars == len(archive_capture_junk)
    assert short.judged_chars < 500


async def test_extract_garbage_primary_escalates_like_a_hard_block(
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    archive_capture_junk: str,
) -> None:
    # A primary made of page chrome counts as near-empty, so the solver runs.
    transport = _stub_transport(
        _ok_response(archive_capture_junk), _flaresolverr_ok(_gated_article_html())
    )
    _patch_async_client(monkeypatch, transport)
    with caplog.at_level(logging.INFO, logger="app.services.extraction"):
        result = await extraction.extract("https://junk.test/post", get_settings())
    assert "real article body" in result.markdown
    route = next(
        r for r in caplog.records if getattr(r, "event", "") == "extraction_flaresolverr_route"
    )
    assert route.trigger == "hard-block"


async def test_extract_garbage_archive_capture_fails_clean(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, archive_capture_junk: str
) -> None:
    # The prod case: the only candidate is an archive snapshot of a bot wall.
    async def fake_archive(_url: str, _settings) -> extraction.ExtractionResult:
        return extraction.ExtractionResult(markdown=archive_capture_junk)

    monkeypatch.setattr(extraction.archive, "fetch", fake_archive)
    _patch_async_client(monkeypatch, _stub_transport(_ok_response("")))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://blocked.test/post", get_settings())


async def test_render_enrichment_keeps_article_over_longer_garbage(
    env: Path, monkeypatch: pytest.MonkeyPatch, archive_capture_junk: str
) -> None:
    settings = _render_settings(monkeypatch)
    article = extraction.ExtractionResult(markdown="A real sentence of the article. " * 15)

    async def fake_fetch(
        url: str, _settings, email: str | None = None, cookies: str = ""
    ) -> extraction.ExtractionResult:
        return extraction.ExtractionResult(markdown=archive_capture_junk * 3)

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    out = await extraction._maybe_render_full(
        article, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is article


async def test_render_enrichment_keeps_article_over_longer_chrome_padded_render(
    env: Path, monkeypatch: pytest.MonkeyPatch, archive_capture_junk: str
) -> None:
    # Longer and above the prose minimum, but with less prose than the article it would replace.
    settings = _render_settings(monkeypatch)
    sentence = "A real sentence of the article that the narrator should read aloud. "
    article = extraction.ExtractionResult(markdown=sentence * 40)
    padded = extraction.ExtractionResult(markdown=sentence * 10 + archive_capture_junk * 6)

    async def fake_fetch(
        url: str, _settings, email: str | None = None, cookies: str = ""
    ) -> extraction.ExtractionResult:
        return padded

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    assert len(padded.markdown) > len(article.markdown)
    out = await extraction._maybe_render_full(
        article, "https://www.inc.com/a", settings, _render_rule()
    )
    assert out is article


# --- subscriber session on a render rule --------------------------------------------


async def test_render_rule_with_cookies_renders_first_with_the_session(
    env: Path, monkeypatch: pytest.MonkeyPatch, reader_stub
) -> None:
    # The session only works in the render browser: it runs before any other rung
    # (the stubbed transport allows only the primary fetch) and carries the jar.
    settings = _render_settings(monkeypatch)
    seen: list[str] = []

    async def fake_fetch(url: str, _settings, email: str | None = None, cookies: str = ""):
        seen.append(cookies)
        return extraction.ExtractionResult(
            markdown="The subscriber article, sentence by sentence. " * 80
        )

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    _patch_async_client(monkeypatch, _stub_transport(httpx.Response(401, text="blocked")))
    rule = extraction.SourceFallback("op", ("wsj.com",), "render", "", 3000, cookies="sid=abc")
    result = await extraction.extract("https://www.wsj.com/a", settings, (rule,))
    assert result.markdown.startswith("The subscriber article")
    assert seen == ["sid=abc"]
    assert reader_stub.calls == []


async def test_render_rule_with_cookies_renders_once_when_it_fails(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    settings = _render_settings(monkeypatch)
    calls: list[str] = []

    async def fake_fetch(url: str, _settings, email: str | None = None, cookies: str = ""):
        calls.append(cookies)
        return None

    monkeypatch.setattr(extraction.render, "fetch", fake_fetch)
    _patch_async_client(monkeypatch, _stub_transport(httpx.Response(401, text="blocked")))
    rule = extraction.SourceFallback("op", ("wsj.com",), "render", "", 3000, cookies="sid=abc")
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://www.wsj.com/a", settings, (rule,))
    assert calls == ["sid=abc"]


async def test_render_answers_a_wall_revealed_by_a_fallback(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_archive
) -> None:
    # The primary is blocked (not gated); FlareSolverr then shows the signup wall. The
    # render must still carry the address, decided on the page as it stands.
    monkeypatch.setenv("REGISTRATION_EMAIL", "reader@example.test")
    settings = _render_settings(monkeypatch)
    calls: list = []
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE, calls))
    transport = _stub_transport(
        httpx.Response(403, text="Forbidden"),
        _flaresolverr_ok(
            "<html><body><article><p>"
            + _GATED_BODY.replace("\n\n", "</p><p>")
            + "</p></article></body></html>"
        ),
    )
    _patch_async_client(monkeypatch, transport)
    result = await extraction.extract("https://w42st.com/post/amazon", settings)
    assert result is _RENDERED_ARTICLE
    assert calls[0]["email"] == "reader@example.test"


async def test_render_rule_with_cookies_is_held_to_its_floor(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    # An expired session renders the logged-out teaser: over 500 chars, under the rule's
    # 3000. It must fail, with the expired-cookies message.
    settings = _render_settings(monkeypatch)
    teaser = extraction.ExtractionResult(
        markdown="Two paragraphs of the story before the wall. " * 25
    )
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(teaser))
    _patch_async_client(monkeypatch, _stub_transport(httpx.Response(401, text="blocked")))
    rule = extraction.SourceFallback("op", ("wsj.com",), "render", "", 3000, cookies="sid=old")
    with pytest.raises(extraction.ExtractionTooShortError, match="probably expired"):
        await extraction.extract("https://www.wsj.com/a", settings, (rule,))


async def test_registration_render_is_disabled_with_fallbacks(
    env: Path, monkeypatch: pytest.MonkeyPatch, no_flaresolverr, no_archive
) -> None:
    monkeypatch.setenv("EXTRACTION_FALLBACKS_ENABLED", "false")
    monkeypatch.setenv("REGISTRATION_EMAIL", "reader@example.test")
    settings = _render_settings(monkeypatch)
    calls: list = []
    monkeypatch.setattr(extraction.render, "fetch", _render_fake(_RENDERED_ARTICLE, calls))
    _patch_async_client(monkeypatch, _stub_transport(_ok_response(_GATED_BODY)))
    with pytest.raises(extraction.ExtractionTooShortError):
        await extraction.extract("https://w42st.com/post/amazon", settings)
    assert calls == []


async def test_render_enrichment_skipped_for_opted_out_host(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A truncated-looking but accepted page on a host set to none is not rendered.
    settings = _render_settings(monkeypatch)

    async def boom(*_args, **_kwargs):
        raise AssertionError("render must not run for a host set to none")

    monkeypatch.setattr(extraction.render, "fetch", boom)
    partial = extraction.ExtractionResult(
        markdown="Body text. EXPAND TO CONTINUE READING", metadata={}
    )
    rule = extraction.SourceFallback("op", ("other.com",), "none", "", 0)
    assert (
        await extraction._maybe_render_full(partial, "https://other.com/a", settings, rule)
        is partial
    )


@pytest.mark.parametrize(
    "body",
    [
        "The site invites readers to continue reading this story for free after registration.",
        "Subscribe to continue is an example of wording used by publishers.",
        "Create your free account was the first instruction on the page.",
        '## "Subscribe to continue" was the headline being discussed.',
    ],
)
def test_gate_offset_does_not_truncate_prose_containing_prompts(body):
    assert extraction.gate_offset(body) is None


def _reference_gate_offset(markdown: str) -> int | None:
    """Index of a standalone registration prompt, or None when ungated."""

    starts = [0]
    starts.extend(match.end() for match in re.finditer(r"\n\s*\n", markdown))
    found: list[int] = []
    for start in starts:
        end_match = re.search(r"\n\s*\n", markdown[start:])
        end = start + end_match.start() if end_match else len(markdown)
        block = markdown[start:end].strip()
        if not block or block.startswith((">", "'", '"', "\u2018", "\u201c")):
            continue
        visible = re.sub(r"^[\s#*_`]+|[\s*_`]+$", "", block).strip()
        if len(visible) > 160:
            continue
        normalized = re.sub(r"\s+", " ", visible).lower()
        for marker in extraction._GATE_MARKERS:
            if not normalized.startswith(marker):
                continue
            tail = normalized[len(marker) :].strip(" .!?:,")
            if not re.fullmatch(extraction._GATE_SUFFIXES[marker], tail):
                continue
            found.append(start)

    return min(found) if found else None


_M = "continue reading this story"
_RANDOM_PIECES = ["\n", " ", "\t", "*", "_", "#", "`", ">", "a", "b", ".", _M, "subscribe to continue", "\n\n"]
_GATE_CASES = [
    "",
    "no separators here at all",
    _M,
    f"intro text\n\n{_M}\n\nafter",
    f"intro text\n\nmore text\n\n{_M}",
    "intro\n \t\n create your free account to continue reading\n\nend",
    "a\n\n\n\n\nsubscribe to continue reading\n\n\nb",
    "\n\n\n" + _M + "\n\n\n",
    f"> {_M}\n\ntext",
    f"'{_M}'\n\ntext",
    f'"{_M}"\n\ntext',
    f"**{_M}**",
    f"_{_M}_",
    f"`{_M}`",
    f"## {_M}",
    f"# {_M} #\n\nbody",
    f"{_M}\n\nbody ending in #",
    "body\n\nended by #",
    "***\n\n___\n\n```",
    "x" * 200 + f"\n\n{_M}",
    _M + " " + "y" * 200,
]
_GATE_CASES += [
    "".join(random.Random(1234 + n).choice(_RANDOM_PIECES) for _ in range(40)) for n in range(200)
]


@pytest.mark.parametrize("body", _GATE_CASES)
def test_gate_offset_matches_reference_implementation(body):
    assert extraction.gate_offset(body) == _reference_gate_offset(body)


def test_gate_offset_is_linear_in_paragraph_count():
    body = "\n\n".join(["p" * 70] * 85_000)
    started = time.perf_counter()
    assert extraction.gate_offset(body) is None
    assert time.perf_counter() - started < 5.0


def test_gate_offset_handles_long_marker_run_quickly():
    body = "a" + "*" * 200_000 + "a"
    started = time.perf_counter()
    assert extraction.gate_offset(body) is None
    assert time.perf_counter() - started < 2.0
