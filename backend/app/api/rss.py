"""``GET /rss/{slug}.xml`` -- the Podcasting 2.0 RSS feed.

The path slug is derived from a feed's title (e.g. "Articles of Interest" ->
``/rss/articles_of_interest.xml``) and stored on its ``feeds`` row; a request for
any other slug 404s, so the feed URL tracks the feed name and a rename
effectively retires the old URL.

Channel metadata comes from the feed's effective ``Settings``; episodes come from
the ``episodes`` table; ``podcast:guid`` lives on the feed row.

HTTP validators come from a persistent feed representation revision. HEAD and
unchanged conditional requests resolve that small state before loading episode
rows, and rendered bytes are cached by the same complete identity.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
from collections import OrderedDict
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import FeedScope, enforce_feed_key, get_conn
from app.config import Settings, get_settings
from app.services import (
    books,
    episodes,
    feed,
    feed_auth,
    feed_revision,
    feeds,
    runtime_settings,
)

logger = logging.getLogger("app.api.rss")

# No router-level key guard: the handler enforces the key against its own snapshot.
router = APIRouter(prefix="/rss", tags=["rss"])
_rendered_feeds: OrderedDict[tuple[str, str, int, str, str, str], bytes] = OrderedDict()
_RENDERED_FEED_CACHE_SIZE = 8
_RENDERED_FEED_CACHE_BYTES = 16 * 1024 * 1024


# GET + HEAD: Apple Podcasts and other platforms issue a HEAD before GET and
# treat a 405 as a hard failure, so the feed must answer HEAD with the same
# headers and an empty body.
@router.get("/{slug}.xml", operation_id="get_rss_feed")
@router.head("/{slug}.xml", operation_id="head_rss_feed")
async def get_rss(
    slug: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    if_modified_since: Annotated[str | None, Header()] = None,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    # One snapshot for feed, settings, identity and the key check, so a concurrent
    # save cannot pair new metadata with an old validator. A feed lives at exactly
    # one slug; any other slug 404s ("rename = new feed").
    snapshot_started = time.perf_counter()
    try:
        feed_row, default, settings, identity = _feed_snapshot(conn, settings, slug)
    except HTTPException:
        # An unknown slug takes any feed's key, so it cannot be told from a protected one.
        enforce_feed_key(request, conn, settings, FeedScope(None, feeds.get_default(conn)))
        raise
    snapshot_ms = (time.perf_counter() - snapshot_started) * 1000
    enforce_feed_key(request, conn, settings, FeedScope(feed_row, default))
    guid = feed_row.podcast_guid
    guid_epoch = feed_row.guid_epoch

    last_build = identity.modified_at
    key = feed_auth.active_key(settings)
    etag = _feed_etag(identity)
    media_type = "application/rss+xml; charset=utf-8"
    headers = {
        "Last-Modified": format_datetime(last_build, usegmt=True),
        "Cache-Control": feeds.cache_control(
            feed_row, default, settings.RSS_CACHE_MAX_AGE_SECONDS
        ),
        "ETag": etag,
    }
    # RFC 7232: when the request carries If-None-Match, ignore If-Modified-Since
    # and validate on the ETag alone.
    if if_none_match is not None:
        not_modified = _etag_matches(if_none_match, etag)
    else:
        not_modified = not identity.ims_ambiguous and _is_not_modified(
            if_modified_since, last_build
        )
    if not_modified:
        return Response(status_code=304, headers=headers)
    # HEAD: headers only, and skip the (gzip-able) render entirely.
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers, media_type=media_type)

    # A relayed request (Culvert) renders on the relay's address with the slug hash.
    relay = request.scope.get("state", {})
    culvert_base = relay.get("culvert_base")
    self_slug = relay.get("culvert_slug") if culvert_base else None
    database_path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache_key = (
        database_path,
        feed_row.id,
        identity.revision,
        identity.modified_at.isoformat(),
        identity.settings_fingerprint,
        culvert_base or "",
    )
    body = _rendered_feeds.get(cache_key)
    if body is None:
        list_started = time.perf_counter()
        rows = episodes.list_for_feed(conn, feed_row.id)
        season_names = {b.season_number: b.title for b in books.list_books(conn)}
        render_started = time.perf_counter()
        render_settings = _relay_settings(settings, culvert_base) if culvert_base else settings
        # Off the event loop: the render is CPU work that would stall other relayed streams.
        body = await run_in_threadpool(
            feed.render,
            rows,
            settings=render_settings,
            podcast_guid=guid,
            last_build=last_build,
            feed_guid_epoch=guid_epoch,
            feed_auth_key=key,
            season_names=season_names,
            self_slug=self_slug,
            feed_id=feed_row.id,
        )
        rendered_at = time.perf_counter()
        logger.info(
            "Feed rendered",
            extra={
                "event": "feed_rendered",
                "snapshot_ms": round(snapshot_ms, 1),
                "list_ms": round((render_started - list_started) * 1000, 1),
                "render_ms": round((rendered_at - render_started) * 1000, 1),
                "episodes": len(rows),
                "bytes": len(body),
            },
        )
        if len(body) <= _RENDERED_FEED_CACHE_BYTES:
            _rendered_feeds[cache_key] = body
            _rendered_feeds.move_to_end(cache_key)
            while (
                len(_rendered_feeds) > _RENDERED_FEED_CACHE_SIZE
                or sum(map(len, _rendered_feeds.values())) > _RENDERED_FEED_CACHE_BYTES
            ):
                _rendered_feeds.popitem(last=False)
    return Response(content=body, media_type=media_type, headers=headers)


def _feed_etag(identity: feed_revision.FeedIdentity) -> str:
    value = (
        f"{identity.revision}:{identity.modified_at.isoformat()}:"
        f"{identity.settings_fingerprint}"
    )
    return f'"{hashlib.sha256(value.encode()).hexdigest()[:32]}"'


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    candidates = {token.strip() for token in if_none_match.split(",")}
    opaque = etag.removeprefix("W/")
    return "*" in candidates or any(token.removeprefix("W/") == opaque for token in candidates)


def _feed_snapshot(
    conn: sqlite3.Connection, base_settings: Settings, feed_slug: str
) -> tuple[feeds.Feed, feeds.Feed, Settings, feed_revision.FeedIdentity]:
    while True:
        conn.execute("BEGIN")
        resolved = _resolve_feed(conn, base_settings, feed_slug)
        if resolved is None:
            conn.rollback()
            raise HTTPException(status_code=404, detail="not found")
        feed_row, default, settings = resolved
        identity = feed_revision.current(conn, feed_row.id)
        if identity.settings_fingerprint == feed_revision.fingerprint(settings):
            return feed_row, default, settings, identity
        conn.rollback()
        conn.execute("BEGIN IMMEDIATE")
        try:
            resolved = _resolve_feed(conn, base_settings, feed_slug)
            if resolved is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="not found")
            feed_row, default, settings = resolved
            feed_revision.identity(conn, feed_row.id, settings)
            conn.commit()
        except HTTPException:
            raise
        except Exception:
            conn.rollback()
            raise


def _relay_settings(settings: Settings, relay_base: str) -> Settings:
    """``settings`` with the relay base in place of the local one, including in the
    uploaded-cover URL ``feeds.as_settings`` already built against the local base."""

    update = {"BASE_URL": relay_base}
    local_base = settings.BASE_URL.rstrip("/")
    if settings.FEED_ARTWORK_URL.startswith(local_base + "/media/feed-art/"):
        update["FEED_ARTWORK_URL"] = relay_base.rstrip("/") + settings.FEED_ARTWORK_URL[len(local_base) :]
    return settings.model_copy(update=update)


def _resolve_feed(
    conn: sqlite3.Connection, base_settings: Settings, feed_slug: str
) -> tuple[feeds.Feed, feeds.Feed, Settings] | None:
    feed_row = feeds.get_by_slug(conn, feed_slug)
    if feed_row is None:
        return None
    default = feeds.get_default(conn)
    base = runtime_settings.validated_overlay(base_settings, runtime_settings.get_all(conn, default))
    return feed_row, default, feeds.as_settings(base, feed_row, default)


def _is_not_modified(if_modified_since: str | None, last_build: datetime) -> bool:
    if not if_modified_since:
        return False
    try:
        client_time = parsedate_to_datetime(if_modified_since)
    except (TypeError, ValueError):
        return False
    if client_time.tzinfo is None:
        client_time = client_time.replace(tzinfo=UTC)
    # HTTP-date precision is one second; >= comparison so a client with the
    # exact build time gets 304 rather than a redundant full body.
    return client_time >= last_build.replace(microsecond=0)
