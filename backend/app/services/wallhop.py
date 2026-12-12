"""Wallhop extraction engine (https://wallhop.io, keyless).

Wallhop returns the article's full upstream HTML as text/plain, or the archive.today
copy when the site blocks it, so the body goes through the same in-process parser as a
direct fetch and the caller's length and teaser floors judge it (a block page passed
through with a 200 fails them). Selected per host via the ``wallhop`` strategy and as an
automatic cascade rung.
"""

from __future__ import annotations

import html
import logging
import re

from app.config import Settings
from app.services import direct_fetch, flaresolverr
from app.services.extraction_types import (
    ExtractionBlockedError,
    ExtractionError,
    ExtractionResult,
    ExtractionTransientError,
)
from app.services.proxy_template import build_proxy_url

logger = logging.getLogger("app.services.wallhop")

_PRE_TAIL = "</pre></body></html>"
_WRAPPED = re.compile(r"https?://(?:www\.)?wallhop\.io(?:/raw)?/(https?://.*)", re.IGNORECASE | re.DOTALL)


def unwrap_proxy_url(url: str) -> str:
    """Return the inner article URL of a pasted ``wallhop.io`` link, else ``url`` unchanged."""

    match = _WRAPPED.match(url)
    return match.group(1) if match else url


def _unwrap_pre(text: str) -> str:
    """A browser shows a text/plain body as a document whose body is one escaped <pre>;
    return the unescaped text of that shape, else ``text`` unchanged."""

    # Judge the shape on a bounded head and tail so an ordinary page costs no full copy.
    head = text[:2048].lower()
    start = head.find("<pre")
    body = head.rfind("<body", 0, start) if start != -1 else -1
    end = text.rstrip()
    if (
        body == -1
        or not head.lstrip().startswith(("<html", "<!doctype"))
        or end[-len(_PRE_TAIL) :].lower() != _PRE_TAIL
        or head[head.find(">", body) + 1 : start].strip()
    ):
        return text
    inner = end[text.find(">", start) + 1 : -len(_PRE_TAIL)]
    # Escaped text carries no raw tag; a real page whose body is a <pre> does.
    return text if "<" in inner else html.unescape(inner)


async def _solve(proxy_url: str, settings: Settings) -> ExtractionResult | None:
    solved = await flaresolverr.solve_html(proxy_url, settings)
    if solved is None:
        return None
    return direct_fetch.result_from_html(_unwrap_pre(solved), detect_teaser=True)


async def fetch(article_url: str, settings: Settings) -> ExtractionResult:
    """Fetch ``article_url`` through wallhop and return the parsed result. Transient
    failures are retried; 4xx/SSRF blocks are permanent. The caller validates length."""

    proxy_url = build_proxy_url(
        settings.WALLHOP_PROXY_TEMPLATE, article_url, "WALLHOP_PROXY_TEMPLATE"
    )
    result: ExtractionResult | None = None
    blocked: ExtractionError | None = None
    try:
        result = await direct_fetch.fetch(proxy_url, settings, detect_teaser=True)
    except (ExtractionBlockedError, ExtractionTransientError) as exc:
        blocked = exc
    # A Cloudflare challenge arrives as a 403, a 503, or a short 200 interstitial.
    challenged = result is None or (
        len(result.markdown) < settings.MIN_EXTRACTION_CHARS
        and flaresolverr.looks_like_challenge(result)
    )
    via_flaresolverr = False
    if challenged and settings.FLARESOLVERR_URL.strip():
        logger.info(
            "Wallhop challenged the direct fetch; retrying through FlareSolverr",
            extra={"event": "wallhop_flaresolverr_route"},
        )
        solved = await _solve(proxy_url, settings)
        if solved is not None:
            result, via_flaresolverr = solved, True
    if result is None:
        raise blocked
    logger.info(
        "Wallhop responded",
        extra={
            "event": "wallhop_response",
            "body_chars": len(result.raw_html or ""),
            "markdown_chars": len(result.markdown),
            "article_chars": result.article_chars,
            "via_flaresolverr": via_flaresolverr,
        },
    )
    return result
