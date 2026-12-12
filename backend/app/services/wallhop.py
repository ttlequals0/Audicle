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
from urllib.parse import urlsplit

from app.config import Settings
from app.services import direct_fetch, flaresolverr, jsonld
from app.services.extraction_types import ExtractionBlockedError, ExtractionResult
from app.services.html_markdown import html_to_markdown
from app.services.proxy_template import build_proxy_url

logger = logging.getLogger("app.services.wallhop")

_PRE_TAIL = "</pre></body></html>"
_WRAPPED_PREFIXES = ("/raw/http://", "/raw/https://", "/http://", "/https://")


def unwrap_proxy_url(url: str) -> str:
    """Return the inner article URL of a pasted ``wallhop.io`` link, else ``url`` unchanged."""

    parts = urlsplit(url)
    if parts.hostname not in ("wallhop.io", "www.wallhop.io"):
        return url
    if not parts.path.startswith(_WRAPPED_PREFIXES):
        return url
    # Slice the raw string after the host so the query and fragment survive unencoded.
    rest = url[url.index(parts.path, url.index("//") + 2) :]
    return rest.removeprefix("/raw").removeprefix("/")


def _unwrap_pre(text: str) -> str:
    """A browser shows a text/plain body as a document whose body is one escaped <pre>;
    return the unescaped text of that shape, else ``text`` unchanged."""

    page = text.strip()
    lowered = page.lower()
    start = lowered.find("<pre")
    body = lowered.rfind("<body", 0, start) if start != -1 else -1
    if body == -1 or not lowered.startswith("<html") or not lowered.endswith(_PRE_TAIL):
        return text
    if page[page.find(">", body) + 1 : start].strip():
        return text
    inner = page[page.find(">", start) + 1 : -len(_PRE_TAIL)]
    # Escaped text carries no raw tag; a real page whose body is a <pre> does.
    return text if "<" in inner else html.unescape(inner)


async def _solve(proxy_url: str, settings: Settings) -> ExtractionResult | None:
    solved = await flaresolverr.solve_html(proxy_url, settings)
    if solved is None:
        return None
    page = _unwrap_pre(solved)
    markdown, metadata = html_to_markdown(page)
    return ExtractionResult(
        markdown=markdown,
        metadata=metadata,
        article_chars=jsonld.article_body_chars(page),
        raw_html=page,
    )


async def fetch(article_url: str, settings: Settings) -> ExtractionResult:
    """Fetch ``article_url`` through wallhop and return the parsed result. Transient
    failures are retried; 4xx/SSRF blocks are permanent. The caller validates length."""

    proxy_url = build_proxy_url(
        settings.WALLHOP_PROXY_TEMPLATE, article_url, "WALLHOP_PROXY_TEMPLATE"
    )
    via_flaresolverr = False
    try:
        result = await direct_fetch.fetch(proxy_url, settings, detect_teaser=True)
    except ExtractionBlockedError:
        if not settings.FLARESOLVERR_URL.strip():
            raise
        logger.info(
            "Wallhop blocked the direct fetch; retrying through FlareSolverr",
            extra={"event": "wallhop_flaresolverr_route"},
        )
        solved = await _solve(proxy_url, settings)
        if solved is None:
            raise
        result, via_flaresolverr = solved, True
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
