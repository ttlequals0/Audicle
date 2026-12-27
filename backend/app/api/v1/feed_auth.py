"""``GET/POST /api/v1/feed-auth`` -- manage the optional authenticated-feeds key.

These act on the default feed, whose auth state the runtime-settings bridge
exposes as ``FEED_AUTH_ENABLED``/``FEED_AUTH_KEY``, but a server-generated secret with lazy generation, rotation,
and 409-while-disabled semantics does not fit the generic settings form, so it
gets these purpose-built endpoints. The key is returned in the clear -- the
operator must read it to build the keyed subscribe URL. Admin session + CSRF come
from the router-level ``require_admin`` gate in ``router.py``.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_conn
from app.api.v1.auth import _LOGIN_LIMITER
from app.api.v1.feed_ref import feed_settings
from app.config import Settings, get_settings
from app.services import feed, feed_auth, feed_revision, feeds

router = APIRouter(tags=["feed-auth"])


class FeedAuthStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    # Returned in the clear (not masked): the operator needs it to subscribe apps.
    # None until a key has been generated (first enable).
    key: str | None
    # The ready-to-copy keyed feed URL, or None when auth is off / no key yet.
    keyed_feed_url: str | None


class FeedAuthToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def _status(settings: Settings) -> FeedAuthStatus:
    key = settings.FEED_AUTH_KEY or None
    keyed_url = feed.self_feed_url(settings, key) if (settings.FEED_AUTH_ENABLED and key) else None
    return FeedAuthStatus(enabled=settings.FEED_AUTH_ENABLED, key=key, keyed_feed_url=keyed_url)


def auth_status(conn: sqlite3.Connection, settings: Settings, target: feeds.Feed) -> FeedAuthStatus:
    return _status(feed_settings(conn, settings, target))


def set_enabled(
    conn: sqlite3.Connection, settings: Settings, feed_id: str, enabled: bool
) -> FeedAuthStatus:
    """Enable or disable authenticated feeds for one feed.

    Enabling a feed with no key mints one (retained across a later disable, so
    re-enabling reuses the same key rather than breaking every already-updated
    app again). The default feed's toggle is inherited by every feed that has no
    setting of its own, so those revalidate too.
    """

    conn.execute("BEGIN IMMEDIATE")
    try:
        target = feeds.get(conn, feed_id)
        if target is None:
            raise feeds.UnknownFeedError(feed_id)
        resolved = feeds.effective(target, feeds.get_default(conn))
        feeds.update(conn, target.id, {"auth_enabled": enabled})
        if enabled and not resolved.auth_key:
            feeds.set_auth_key(conn, target.id, feed_auth.generate_key())
        target = feeds.get(conn, feed_id) or target
        current = feed_settings(conn, settings, target)
        feed_revision.bump(conn, target.id, current)
        if target.is_default:
            feed_revision.bump_all(conn, skip=target.id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return _status(current)


def regenerate_key(
    conn: sqlite3.Connection, settings: Settings, feed_id: str
) -> FeedAuthStatus:
    """Rotate one feed's key. 409 while its auth is disabled -- rotating a dormant
    key is invisible and surprising on re-enable. The old key stops working the
    moment the new one is stored, so every subscribed app must re-subscribe."""

    target = feeds.get(conn, feed_id)
    if target is None:
        raise feeds.UnknownFeedError(feed_id)
    enabled, _key = feeds.effective_auth(target, feeds.get_default(conn))
    if not enabled:
        raise HTTPException(
            status_code=409, detail="enable authenticated feeds before rotating the key"
        )
    conn.execute("BEGIN IMMEDIATE")
    try:
        feeds.regenerate_key(conn, target.id)
        current = feed_settings(conn, settings, feeds.get(conn, target.id) or target)
        feed_revision.bump(conn, target.id, current)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return _status(current)


@router.get("/feed-auth", response_model=FeedAuthStatus)
async def get_feed_auth(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    return auth_status(conn, settings, feeds.get_default(conn))


@router.post("/feed-auth", response_model=FeedAuthStatus)
async def set_feed_auth_enabled(
    body: FeedAuthToggle,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    """Enable or disable authenticated feeds on the default feed. ``body.enabled``
    is a real bool via Pydantic, so a stringly-typed ``"false"`` can't slip through."""

    return set_enabled(conn, settings, feeds.get_default(conn).id, body.enabled)


@router.post("/feed-auth/regenerate", response_model=FeedAuthStatus)
@_LOGIN_LIMITER.limit("3/hour")
async def regenerate_feed_auth_key(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    return regenerate_key(conn, settings, feeds.get_default(conn).id)
