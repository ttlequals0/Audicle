"""The ``{id, slug, title}`` summary of a feed that responses embed, and the
``feed`` reference lookup the submit, upload, book and episode routes share."""

from __future__ import annotations

import sqlite3

from fastapi import HTTPException
from pydantic import BaseModel

from app.config import Settings
from app.services import feeds, runtime_settings


class FeedRef(BaseModel):
    id: str
    slug: str
    title: str


def to_ref(feed: feeds.Feed) -> FeedRef:
    return FeedRef(id=feed.id, slug=feed.slug, title=feed.title)


def ref_by_id(conn: sqlite3.Connection, feed_id: str | None) -> FeedRef | None:
    feed = feeds.get(conn, feed_id) if feed_id else None
    return None if feed is None else to_ref(feed)


def refs_by_id(conn: sqlite3.Connection) -> dict[str, FeedRef]:
    return {feed.id: to_ref(feed) for feed in feeds.list_feeds(conn)}


def require_feed(conn: sqlite3.Connection, ref: str) -> feeds.Feed:
    """The feed named by an id or slug; 404 when there is none."""

    feed = feeds.get_by_ref(conn, ref)
    if feed is None:
        raise HTTPException(status_code=404, detail="feed not found")
    return feed


def feed_for_submit(conn: sqlite3.Connection, explicit_ref: str | None, url: str) -> feeds.Feed:
    try:
        return feeds.resolve_for_submit(conn, explicit_ref=explicit_ref, url=url)
    except feeds.UnknownFeedError as exc:
        raise HTTPException(status_code=404, detail="feed not found") from exc


def feed_settings(conn: sqlite3.Connection, settings: Settings, feed: feeds.Feed) -> Settings:
    """``settings`` with the runtime overlay and the feed's effective values applied."""

    base = runtime_settings.overlay_from_conn(settings, conn)
    return feeds.as_settings(base, feed, feeds.get_default(conn))
