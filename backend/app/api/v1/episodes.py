"""``/api/v1/episodes`` -- admin UI list, delete, and chapter regeneration.

The list endpoint paginates via ``page`` + ``per_page`` query params, filters on
``q`` (title, source URL, or uploaded filename), and returns ``X-Total-Count``
for the filtered set so the UI can render a pager. Delete removes
the DB row + on-disk media via the existing retention helpers.
``POST /episodes/{id}/chapters`` rebuilds chapters from the stored transcript.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_conn, get_effective_settings
from app.api.v1.feed_ref import FeedRef, refs_by_id, require_feed, to_ref
from app.config import Settings, get_settings
from app.core import database
from app.core.paths import file_size_or_zero, media_dir
from app.services import books, feed, feed_revision, feeds, pipeline, runtime_settings, transcript
from app.services import episodes as episodes_service
from app.services.retention import _remove_path

logger = logging.getLogger("app.api.episodes")

# Episode ids are hex; the id lands in a filesystem path below.
def _clock(secs: float) -> str:
    """m:ss, or h:mm:ss from one hour."""

    total = int(secs + 0.5)
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


_EPISODE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

router = APIRouter(tags=["episodes"])


class EpisodeListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str | None
    author: str | None
    original_url: str
    audio_path: str | None
    audio_size_bytes: int | None
    artwork_path: str | None
    duration_secs: int | None
    pub_date: str
    updated_at: str
    # True once the cleaned article text exists (0.6.0+); the UI gates the
    # /media/{id}.txt download link on it so older episodes show no dead link.
    has_cleaned_text: bool
    # True once chapters exist (0.51.0+), so the UI only offers the link when
    # there is a document to open.
    has_chapters: bool
    # Source provenance (0.30.0): 'url' or 'upload'. The UI renders an upload's
    # filename instead of a hyperlink and routes its reprocess to /upload/{id}/reprocess.
    source_type: str
    source_filename: str | None
    # Which reference voice narrated the episode (0.31.x): a slot label, "Slot N",
    # or "Default". NULL only for old rows finalized before the column existed.
    voice_label: str | None
    # Book-chapter episodes only; NULL for everything else.
    season_number: int | None = None
    episode_number: int | None = None
    book_id: str | None = None
    feed: FeedRef | None = None
    # Links the UI loads as returned. In open mode they include the episode's feed key
    # when that feed has keys on, because no login exempts the page there.
    audio_url: str
    artwork_url: str
    transcript_url: str
    chapters_url: str | None
    text_url: str | None


def _media_links(
    ep: episodes_service.Episode,
    media: feeds.UiMedia | None,
    has_text: bool,
    default_artwork_url: str,
) -> dict[str, str | None]:
    key = media.key if media else None
    cover = (
        media.cover_url
        if media
        else feed.fallback_cover_url(default_artwork_url, "", ep.feed_id, key)
    )

    def link(ext: str) -> str:
        return feed.media_url("", ep.id, ext, key=key)

    return {
        "audio_url": link("mp3"),
        "artwork_url": link("jpg") if ep.artwork_path else cover,
        "transcript_url": link("vtt"),
        "chapters_url": link("chapters.json") if ep.chapters_json else None,
        "text_url": link("txt") if has_text else None,
    }


@router.get(
    "/episodes",
    response_model=list[EpisodeListItem],
)
async def list_episodes(
    response: Response,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    effective: Annotated[Settings, Depends(get_effective_settings)],
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=500)] = 25,
    q: Annotated[str | None, Query(max_length=200)] = None,
    feed: Annotated[
        str | None, Query(max_length=64, description="Only this feed (id or slug).")
    ] = None,
) -> list[EpisodeListItem]:
    feed_id = require_feed(conn, feed).id if feed else None
    default_artwork_url = effective.DEFAULT_ARTWORK_URL
    total = episodes_service.count_published(conn, q=q, feed_id=feed_id)
    page_rows = episodes_service.list_published_page(
        conn, limit=per_page, offset=(page - 1) * per_page, q=q, feed_id=feed_id
    )
    feed_refs = refs_by_id(conn)
    feed_media = feeds.ui_media_by_id(conn, default_artwork_url)
    page_ids = [ep.id for ep in page_rows]
    with_text = episodes_service.ids_with_cleaned_text(conn, page_ids)
    book_ids = episodes_service.book_ids_for(conn, page_ids)
    response.headers["X-Total-Count"] = str(total)
    return [
        EpisodeListItem(
            id=ep.id,
            title=ep.title,
            author=ep.author,
            original_url=ep.original_url,
            audio_path=ep.audio_path,
            audio_size_bytes=episodes_service.audio_size(ep),
            artwork_path=ep.artwork_path,
            duration_secs=ep.duration_secs,
            pub_date=ep.pub_date,
            updated_at=ep.updated_at,
            has_cleaned_text=ep.id in with_text,
            has_chapters=bool(ep.chapters_json),
            source_type=ep.source_type,
            source_filename=ep.source_filename,
            voice_label=ep.voice_label,
            season_number=ep.season_number,
            episode_number=ep.episode_number,
            book_id=book_ids.get(ep.id),
            feed=feed_refs.get(ep.feed_id or ""),
            **_media_links(ep, feed_media.get(ep.feed_id or ""), ep.id in with_text, default_artwork_url),
        )
        for ep in page_rows
    ]


class MoveEpisodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed: str = Field(min_length=1, max_length=64, description="Target feed id or slug.")


class MoveEpisodeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    feed: FeedRef
    moved_episode_ids: list[str] = Field(description="Every episode that moved (a book moves whole).")


@router.patch("/episodes/{episode_id}", response_model=MoveEpisodeResponse)
async def move_episode(
    episode_id: str,
    body: MoveEpisodeRequest,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MoveEpisodeResponse:
    """Move an episode to another feed; a book chapter moves its whole book.
    GUIDs are unchanged, both feeds' revisions bump."""

    if not _EPISODE_ID_RE.fullmatch(episode_id):
        raise HTTPException(status_code=404, detail="episode not found")
    target = require_feed(conn, body.feed)
    if episodes_service.get_by_id(conn, episode_id) is None:
        raise HTTPException(status_code=404, detail="episode not found")
    # A chapter move mutates the whole book, and book operations lock on the book id.
    chapter = books.chapter_for_episode(conn, episode_id)
    lock_key = episode_id if chapter is None else chapter[0].id
    with database.upload_staging_lock(settings.DATA_DIR, lock_key):
        if episodes_service.get_by_id(conn, episode_id) is None:
            raise HTTPException(status_code=404, detail="episode not found")
        moved = feeds.move_episode(conn, episode_id, target.id)
    return MoveEpisodeResponse(
        id=episode_id,
        feed=to_ref(target),
        moved_episode_ids=moved,
    )


class DeleteEpisodeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    files_removed: int = Field(ge=0)


class ChaptersRegenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode_id: str
    chapter_count: int


@router.post(
    "/episodes/{episode_id}/chapters",
    response_model=ChaptersRegenResponse,
)
async def regenerate_chapters(
    episode_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> ChaptersRegenResponse:
    """Rebuild chapters for a finished episode from its stored transcript.

    Each cue marks one TTS chunk. Audicle uses those timestamps to rebuild
    chapters without generating or encoding audio again. The episode keeps
    its GUID. If the rebuild fails, the existing chapters stay in place."""

    if not _EPISODE_ID_RE.fullmatch(episode_id):
        raise HTTPException(status_code=404, detail="episode not found")
    episode = episodes_service.get_by_id(conn, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="episode not found")
    if not episode.transcript_vtt:
        raise HTTPException(
            status_code=409,
            detail="episode has no transcript to derive chapter timings from",
        )
    # Effective settings, not env-only: the LLM connection and the chapter
    # tunables normally live in runtime_settings, the same overlay the worker
    # applies per job.
    settings = runtime_settings.overlay(settings)
    cues = transcript.cues_from_vtt(episode.transcript_vtt)
    if not cues:
        raise HTTPException(status_code=409, detail="transcript has no cues")
    duration = float(episode.duration_secs or 0) or (cues[-1][0] + 1)
    # Same gate generate_chapters_document applies; checked first so no audio is copied and no LLM
    # call is made for an episode that can never get chapters.
    if not settings.CHAPTERS_ENABLED:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "Chapters are disabled (CHAPTERS_ENABLED).",
                "details": {"code": "chapters_disabled"},
            },
        )
    if duration < settings.CHAPTERS_MIN_DURATION_SECS:
        minimum = settings.CHAPTERS_MIN_DURATION_SECS
        raise HTTPException(
            status_code=422,
            detail={
                "error": (
                    f"This episode is {_clock(duration)} long. Chapters are generated for "
                    f"episodes of at least {_clock(minimum)} (CHAPTERS_MIN_DURATION_SECS)."
                ),
                "details": {
                    "code": "episode_too_short",
                    "duration_secs": duration,
                    "min_duration_secs": minimum,
                },
            },
        )
    # Resolve the MP3 the same way the media route serves it, rather than
    # trusting the stored path. None when retention already pruned the audio;
    # the feed JSON still updates.
    current = episodes_service.generation(conn, episode_id, episode.generation_token)
    current_mp3 = Path(current["audio_path"]) if current and current["audio_path"] else None
    token = uuid.uuid4().hex
    staged_mp3 = media_dir(settings) / f"{episode_id}.{token}.mp3"
    committed = False
    try:
        if current_mp3 is not None and current_mp3.is_file():
            staged_mp3.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.copy2, current_mp3, staged_mp3)
            mp3_path: Path | None = staged_mp3
        else:
            mp3_path = None
        document = await pipeline.generate_chapters_document(cues, duration, mp3_path, settings)
        if document is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": (
                        "Chapter generation produced fewer than 2 chapters. "
                        "The existing chapters were kept."
                    ),
                    "details": {"code": "no_chapters"},
                },
            )
        values: dict[str, object] = {"chapters_json": document}
        if mp3_path is not None:
            values["audio_path"] = str(mp3_path)
            values["audio_size_bytes"] = file_size_or_zero(str(mp3_path))
        episodes_service.publish_generation(
            conn,
            episode_id,
            episode.generation_token,
            values,
            token=token,
        )
        committed = True
    except RuntimeError as exc:
        raise HTTPException(
            status_code=409, detail="episode changed during chapter regeneration"
        ) from exc
    finally:
        if not committed:
            staged_mp3.unlink(missing_ok=True)
    count = len(json.loads(document)["chapters"])
    logger.info(
        "Chapters regenerated",
        extra={
            "event": "chapters_regenerated",
            "episode_id": episode_id,
            "chapter_count": count,
        },
    )
    return ChaptersRegenResponse(episode_id=episode_id, chapter_count=count)


@router.delete(
    "/episodes/{episode_id}",
    response_model=DeleteEpisodeResponse,
)
async def delete_episode(
    episode_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> DeleteEpisodeResponse:
    if not _EPISODE_ID_RE.fullmatch(episode_id):
        raise HTTPException(status_code=404, detail="episode not found")
    with database.upload_staging_lock(settings.DATA_DIR, episode_id):
        episode = episodes_service.get_by_id(conn, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode not found")
        conn.execute("BEGIN IMMEDIATE")
        try:
            active_job = conn.execute(
                "SELECT 1 FROM jobs WHERE episode_id = ? "
                "AND status IN ('staging', 'queued', 'processing') LIMIT 1",
                (episode_id,),
            ).fetchone()
            if active_job is not None:
                raise HTTPException(status_code=409, detail="episode is currently processing")
            generations = conn.execute(
                "SELECT audio_path, artwork_path FROM episode_generations WHERE episode_id = ?",
                (episode_id,),
            ).fetchall()
            deleted = conn.execute(
                "DELETE FROM episodes WHERE id = ? AND generation_token IS ?",
                (episode_id, episode.generation_token),
            )
            if deleted.rowcount != 1:
                raise HTTPException(status_code=409, detail="episode changed during deletion")
            if episode.feed_id:
                feed_revision.bump(conn, episode.feed_id)
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        out_root = media_dir(settings)

        files_removed = 0
        for path_str in (episode.audio_path, episode.artwork_path):
            if path_str and _remove_path(Path(path_str), root_guard=out_root):
                files_removed += 1
        for generation in generations:
            for path_str in (generation["audio_path"], generation["artwork_path"]):
                if path_str and _remove_path(Path(path_str), root_guard=out_root):
                    files_removed += 1
        if _remove_path(out_root / f"{episode_id}.vtt", root_guard=out_root):
            files_removed += 1
        for src in out_root.glob(f"{episode_id}.source.*"):
            if _remove_path(src, root_guard=out_root):
                files_removed += 1
    return DeleteEpisodeResponse(id=episode_id, files_removed=files_removed)
