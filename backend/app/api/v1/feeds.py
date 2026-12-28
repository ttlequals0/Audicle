"""``/api/v1/feeds`` -- manage feeds, their keys, and the host rules that assign them.

A feed stores NULL for an inheritable field it does not override and the default
feed's value shows through; a field sent as JSON ``null`` in PATCH returns to
inherit. Admin session + CSRF come from the router-level ``require_admin`` gate.
The feed key never appears here except through the per-feed auth routes.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_conn
from app.api.v1.auth import _LOGIN_LIMITER
from app.api.v1.feed import FeedRecreateResponse, recreate_feed, require_confirm
from app.api.v1.feed_auth import (
    FeedAuthStatus,
    FeedAuthToggle,
    auth_status,
    regenerate_key,
    set_enabled,
)
from app.api.v1.feed_ref import FeedRef, feed_settings, require_feed, to_ref
from app.api.v1.uploads import read_upload_capped
from app.config import Settings, get_settings
from app.culvert.state import culvert_state_from, settings_db
from app.culvert.urls import RemoteAddress, remote_feed_url
from app.services import artwork, auth, episodes, feed, feed_revision, feeds, runtime_settings

router = APIRouter(tags=["feeds"])

# Feeds whose resolved image is the default feed's, so only they change with it.
_FOLLOWS_DEFAULT_ARTWORK = "artwork_version IS NULL AND artwork_url IS NULL"


class FeedOut(BaseModel):
    id: str
    slug: str
    is_default: bool
    title: str
    description: str
    author: str
    email: str
    language: str
    category: str
    artwork_url: str = Field(description="The effective artwork URL setting (inherited when unset).")
    artwork_uploaded: bool = Field(description="This feed has its own uploaded image.")
    artwork_source: Literal["upload", "url", "default_feed_upload", "default_feed_url", "builtin"] = (
        Field(description="Which of the feed's images the feed uses.")
    )
    artwork_image_url: str = Field(
        description=(
            "The image in use, for the admin preview. It carries the feed's key when the feed "
            "requires one and no admin password is set; with a password it is keyless "
            "(a logged-in session loads it without a key)."
        )
    )
    explicit: bool
    auth_enabled: bool
    retention_days: int
    inherited: list[str] = Field(description="Fields currently following the default feed.")
    episode_count: int
    feed_url: str = Field(description="Subscribe URL; carries the key when auth is on.")
    remote_feed_url: str | None = Field(
        default=None,
        description="Address through Culvert; set only while Culvert is on with an address.",
    )
    created_at: str


class FeedCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    author: str | None = None
    email: str | None = None
    language: str | None = None
    category: str | None = None
    artwork_url: str | None = None
    explicit: bool | None = None
    auth_enabled: bool | None = None
    retention_days: int | None = None


class FeedPatch(BaseModel):
    """A field sent as ``null`` returns to inherit; an absent field is unchanged."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    author: str | None = None
    email: str | None = None
    language: str | None = None
    category: str | None = None
    artwork_url: str | None = None
    explicit: bool | None = None
    auth_enabled: bool | None = None
    retention_days: int | None = None


class FeedRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=253)
    feed: str = Field(min_length=1, max_length=64, description="Feed id or slug.")


class FeedRuleOut(BaseModel):
    host: str
    feed: FeedRef


class FeedRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[FeedRuleIn]


class FeedRulesOut(BaseModel):
    rules: list[FeedRuleOut]


def _remote_address(base: Settings, settings: Settings) -> RemoteAddress | None:
    return culvert_state_from(base, settings_db(settings)).address


def _feed_out(
    base: Settings,
    default: feeds.Feed,
    row: feeds.Feed,
    episode_count: int,
    address: RemoteAddress | None,
    media_key: str | None,
) -> FeedOut:
    """``base`` is the settings overlay and ``default`` the default feed, both read once per request.
    ``media_key`` goes into the artwork link only (see ``feeds.ui_keys_by_id``)."""

    resolved = feeds.effective(row, default)
    current = feeds.as_settings(base, row, default)
    key = current.FEED_AUTH_KEY if current.FEED_AUTH_ENABLED else None
    image = feeds.resolve_artwork(row, default)
    return FeedOut(
        id=row.id,
        slug=row.slug,
        is_default=row.is_default,
        title=row.title,
        description=str(resolved.description),
        author=str(resolved.author),
        email=str(resolved.email),
        language=str(resolved.language),
        category=str(resolved.category),
        artwork_url=str(resolved.artwork_url),
        artwork_uploaded=bool(row.artwork_version),
        artwork_source=image.source,  # type: ignore[arg-type]
        artwork_image_url=(
            feeds.artwork_path(row.id, image, media_key)
            if image.owner is not None
            else image.url or feed.default_cover_url("", row.id, media_key)
        ),
        explicit=bool(resolved.explicit),
        auth_enabled=bool(resolved.auth_enabled),
        retention_days=int(resolved.retention_days or 0),
        inherited=[]
        if row.is_default
        else [f for f in feeds.INHERITABLE if getattr(row, f) is None],
        episode_count=episode_count,
        feed_url=feed.self_feed_url(current, key or None),
        remote_feed_url=None
        if address is None
        else remote_feed_url(address, row.slug, key or None),
        created_at=row.created_at,
    )


def _overlay_and_default(
    conn: sqlite3.Connection, settings: Settings, default: feeds.Feed | None = None
) -> tuple[Settings, feeds.Feed]:
    default = default or feeds.get_default(conn)
    return runtime_settings.validated_overlay(settings, runtime_settings.get_all(conn, default)), default


def _one_feed_out(
    conn: sqlite3.Connection, settings: Settings, row: feeds.Feed, episode_count: int
) -> FeedOut:
    base, default = _overlay_and_default(conn, settings)
    media_key = feeds.ui_key(row, default, password_set=auth.is_password_set(conn))
    return _feed_out(base, default, row, episode_count, _remote_address(base, settings), media_key)


def _guard_feed_errors(exc: feeds.SlugConflictError | feeds.InvalidFeedValueError) -> HTTPException:
    status = 409 if isinstance(exc, feeds.SlugConflictError) else 400
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/feeds", response_model=list[FeedOut], summary="List feeds, default first")
async def list_feeds(
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[FeedOut]:
    counts = episodes.published_counts_by_feed(conn)
    rows = feeds.list_feeds(conn)
    base, default = _overlay_and_default(conn, settings, next(row for row in rows if row.is_default))
    address = _remote_address(base, settings)
    password_set = auth.is_password_set(conn)
    return [
        _feed_out(
            base,
            default,
            row,
            counts.get(row.id, 0),
            address,
            feeds.ui_key(row, default, password_set=password_set),
        )
        for row in rows
    ]


@router.post("/feeds", status_code=201, response_model=FeedOut, summary="Create a feed")
async def create_feed(
    body: FeedCreate,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedOut:
    fields = body.model_dump(exclude={"title"}, exclude_none=True)
    try:
        created = feeds.create(conn, settings, title=body.title, **fields)
    except (feeds.SlugConflictError, feeds.InvalidFeedValueError) as exc:
        raise _guard_feed_errors(exc) from exc
    return _one_feed_out(conn, settings, created, 0)


@router.get("/feeds/{feed_id}", response_model=FeedOut, summary="Read one feed")
async def get_feed(
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedOut:
    row = require_feed(conn, feed_id)
    return _one_feed_out(conn, settings, row, episodes.published_count_for_feed(conn, row.id))


@router.patch("/feeds/{feed_id}", response_model=FeedOut, summary="Update a feed")
async def patch_feed(
    feed_id: str,
    body: FeedPatch,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedOut:
    row = require_feed(conn, feed_id)
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if "title" in changes and changes["title"] is None:
        raise HTTPException(status_code=400, detail="title cannot be reset; send a new title")
    conn.execute("BEGIN IMMEDIATE")
    try:
        updated = feeds.update(conn, row.id, changes)
        if updated.slug != row.slug:
            # The feed URL changed, so subscribers see a new feed: rotate the channel guid.
            feeds.rotate_guids(conn, updated, settings.BASE_URL)
        if changes:
            feed_revision.bump_with_inheritors(
                conn,
                updated.id,
                feed_settings(conn, settings, updated),
                inheritors=updated.is_default,
            )
        conn.commit()
    except (feeds.SlugConflictError, feeds.InvalidFeedValueError) as exc:
        conn.rollback()
        raise _guard_feed_errors(exc) from exc
    except Exception:
        conn.rollback()
        raise
    return _one_feed_out(
        conn, settings, updated, episodes.published_count_for_feed(conn, updated.id)
    )


def _artwork_changed(
    conn: sqlite3.Connection, settings: Settings, row: feeds.Feed, change: Callable[[], feeds.Feed]
) -> FeedOut:
    """Run ``change`` and bump the revision of the feed and of the feeds whose image follows it.

    The row and its files change together: a new file is written before the commit and the
    replaced one deleted only after it, so a failure at any point leaves the feed's current
    row pointing at a file that exists.
    """

    updated = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        previous = feeds.get(conn, row.id)
        updated = change()
        feed_revision.bump_with_inheritors(
            conn, updated.id, feed_settings(conn, settings, updated), inheritors=False
        )
        if updated.is_default:
            feed_revision.bump_all(conn, skip=updated.id, where=_FOLLOWS_DEFAULT_ARTWORK)
        conn.commit()
    except Exception:
        conn.rollback()
        if (
            updated is not None
            and updated.artwork_version is not None
            and updated.artwork_version != (previous and previous.artwork_version)
        ):
            feeds.remove_artwork_file(settings, updated.id, updated.artwork_version)
        raise
    if previous is not None and previous.artwork_version not in (None, updated.artwork_version):
        feeds.remove_artwork_file(settings, updated.id, previous.artwork_version)
    return _one_feed_out(conn, settings, updated, episodes.published_count_for_feed(conn, updated.id))


@router.post(
    "/feeds/{feed_id}/artwork",
    response_model=FeedOut,
    summary="Upload a feed's artwork image",
)
async def upload_feed_artwork(
    feed_id: str,
    file: Annotated[UploadFile, File(description="A JPEG or PNG image, at least 600 px per side.")],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedOut:
    row = require_feed(conn, feed_id)
    base, _ = _overlay_and_default(conn, settings)
    data = await read_upload_capped(file, base.ARTWORK_MAX_DOWNLOAD_BYTES)
    try:
        jpeg = await asyncio.to_thread(artwork.render_uploaded_cover, data, base)
    except artwork.InvalidArtworkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _artwork_changed(
        conn, settings, row, lambda: feeds.store_artwork(conn, settings, row.id, jpeg)
    )


@router.delete(
    "/feeds/{feed_id}/artwork",
    response_model=FeedOut,
    summary="Remove a feed's uploaded artwork image",
)
async def delete_feed_artwork(
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedOut:
    row = require_feed(conn, feed_id)
    if row.artwork_version is None:
        return _one_feed_out(conn, settings, row, episodes.published_count_for_feed(conn, row.id))
    return _artwork_changed(
        conn, settings, row, lambda: feeds.clear_artwork(conn, row.id)
    )


@router.delete("/feeds/{feed_id}", status_code=204, summary="Delete a feed and its episodes")
async def delete_feed(
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    confirm: Annotated[
        bool, Query(description="Must be true to acknowledge the destructive action.")
    ] = False,
) -> None:
    require_confirm(confirm, "destructive")
    row = require_feed(conn, feed_id)
    try:
        feeds.delete(conn, settings, row.id)
    except feeds.DefaultFeedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except feeds.FeedBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/feeds/{feed_id}/recreate",
    response_model=FeedRecreateResponse,
    summary="Rotate one feed's podcast:guid and episode GUIDs",
)
async def recreate_one_feed(
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
    confirm: Annotated[
        bool, Query(description="Must be true to acknowledge the disruptive action.")
    ] = False,
) -> FeedRecreateResponse:
    require_confirm(confirm)
    return recreate_feed(conn, settings, require_feed(conn, feed_id).id)


@router.get("/feeds/{feed_id}/auth", response_model=FeedAuthStatus)
async def get_auth(
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    return auth_status(conn, settings, require_feed(conn, feed_id))


@router.put("/feeds/{feed_id}/auth", response_model=FeedAuthStatus)
async def put_auth(
    feed_id: str,
    body: FeedAuthToggle,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    return set_enabled(conn, settings, require_feed(conn, feed_id).id, body.enabled)


@router.post("/feeds/{feed_id}/auth/regenerate", response_model=FeedAuthStatus)
@_LOGIN_LIMITER.limit("3/hour")
async def regenerate_auth(
    request: Request,
    feed_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedAuthStatus:
    return regenerate_key(conn, settings, require_feed(conn, feed_id).id)


def _rules_out(conn: sqlite3.Connection) -> FeedRulesOut:
    by_id = {row.id: row for row in feeds.list_feeds(conn)}
    return FeedRulesOut(
        rules=[
            FeedRuleOut(host=host, feed=to_ref(by_id[feed_id]))
            for host, feed_id in feeds.host_rules(conn)
        ]
    )


@router.get("/feed-rules", response_model=FeedRulesOut, summary="Host-to-feed assignment rules")
async def get_feed_rules(conn: Annotated[sqlite3.Connection, Depends(get_conn)]) -> FeedRulesOut:
    return _rules_out(conn)


@router.put("/feed-rules", response_model=FeedRulesOut, summary="Replace the host rules")
async def put_feed_rules(
    body: FeedRules, conn: Annotated[sqlite3.Connection, Depends(get_conn)]
) -> FeedRulesOut:
    try:
        feeds.replace_host_rules(conn, [(rule.host, rule.feed) for rule in body.rules])
    except feeds.UnknownFeedError as exc:
        raise HTTPException(status_code=400, detail=f"unknown feed {exc.ref!r}") from exc
    except feeds.InvalidFeedValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _rules_out(conn)
