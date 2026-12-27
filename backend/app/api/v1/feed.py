"""``POST /api/v1/feed/recreate`` -- rotate the feed + episode GUIDs.

Acts on the default feed. API-only (deliberately not surfaced in the UI). Requires an explicit
``confirm=true`` query parameter, mirroring ``/purge``: rotating the channel
``podcast:guid`` signals aggregators this is a new feed, and salting every
episode ``<guid>`` makes podcast apps re-download all episodes. Intended for
troubleshooting clients stuck on a stale, long-cached feed; disruptive to
existing subscribers, hence the confirm gate.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_conn
from app.config import Settings, get_settings
from app.services import feed_revision, feeds

router = APIRouter(tags=["maintenance"])


class FeedRecreateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    podcast_guid: str = Field(description="The new channel-level podcast:guid")
    guid_epoch: int = Field(description="Counter now appended to every episode <guid>")


def recreate_feed(
    conn: sqlite3.Connection, settings: Settings, feed_id: str
) -> FeedRecreateResponse:
    """Rotate one feed's channel guid and bump its episode-GUID epoch."""

    conn.execute("BEGIN IMMEDIATE")
    try:
        target = feeds.get(conn, feed_id)
        if target is None:
            raise feeds.UnknownFeedError(feed_id)
        guid, epoch = feeds.rotate_guids(conn, target, settings.BASE_URL)
        feed_revision.bump(conn, target.id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return FeedRecreateResponse(podcast_guid=guid, guid_epoch=epoch)


def require_confirm(confirm: bool, action: str = "disruptive") -> None:
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail=f"confirm=true is required to acknowledge the {action} action",
        )


@router.post(
    "/feed/recreate",
    response_model=FeedRecreateResponse,
)
async def post_feed_recreate(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    confirm: Annotated[
        bool,
        Query(description="Must be true to acknowledge the disruptive action."),
    ] = False,
) -> FeedRecreateResponse:
    require_confirm(confirm)
    return recreate_feed(conn, settings, feeds.get_default(conn).id)
