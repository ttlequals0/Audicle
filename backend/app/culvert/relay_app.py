"""The ASGI app that answers relayed Culvert requests: the RSS and media routes and nothing else."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import errors as error_handlers
from app.api.media import router as media_router
from app.api.rss import router as rss_router
from app.version import __version__


def create_relay_app() -> FastAPI:
    """No session middleware, SPA, /api, docs or rate limiter; the worker never imports app.main."""
    app = FastAPI(
        title="Audicle relay",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(rss_router)
    app.include_router(media_router)
    error_handlers.register(app)
    return app
