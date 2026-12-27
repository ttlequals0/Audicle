"""``/api/v1/books`` -- chapter-split books: list, detail, queue chapters, delete."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.api.deps import get_conn, require_voice_loaded
from app.api.v1.feed_ref import FeedRef, ref_by_id, refs_by_id, require_feed
from app.api.v1.jobs import _EPISODE_ID_RE
from app.config import Settings, get_settings
from app.core import database
from app.services import books, feed_revision, feeds, jobs, m4b, runtime_settings, voices

router = APIRouter(prefix="/books", tags=["books"])
_STATUSES = ("not_queued", "queued", "processing", "done", "failed", "cancelled", "removed")


class BookChapterOut(BaseModel):
    index: int
    title: str
    word_count: int
    default_selected: bool
    selectable: bool
    short: bool = Field(description="Shorter than MIN_EXTRACTION_CHARS; selectable but not ticked by default.")
    requested: bool
    status: str
    episode_id: str


class BookResponse(BaseModel):
    book_id: str
    title: str
    author: str | None
    filename: str
    format: str
    season_number: int
    has_cover: bool
    voice_id: str | None
    created_at: str
    counts: dict[str, int]
    can_resume: bool
    feed: FeedRef | None = None
    chapters: list[BookChapterOut]
    queued: list[int] = []
    skipped: list[int] = []


class M4bSkipped(BaseModel):
    index: int
    title: str
    reason: str


class M4bStatus(BaseModel):
    state: Literal["none", "queued", "building", "ready", "failed"]
    stale: bool = Field(description="Chapters or the bitrate setting changed since the file was built.")
    chapters_included: int
    chapters_total: int
    skipped: list[M4bSkipped]
    size_bytes: int | None
    duration_secs: float | None
    bitrate_kbps: int | None
    built_at: str | None
    error: str | None
    download_available: bool = Field(
        description="A good file exists, even when a later build is queued, running or failed."
    )


class QueueChaptersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapters: str | list[StrictInt]
    voice: str | None = None
    feed: str | None = Field(
        default=None,
        max_length=64,
        description="Feed id or slug; must be the book's own feed (move the book to change it).",
    )


def _response(
    book: books.Book,
    summary: books.BookSummary,
    chapters: list[BookChapterOut],
    feed: FeedRef | None,
    queued: list[int] | None = None,
    skipped: list[int] | None = None,
) -> BookResponse:
    return BookResponse(
        book_id=book.id,
        title=book.title,
        author=book.author,
        filename=book.filename,
        format=book.format,
        season_number=book.season_number,
        has_cover=book.has_cover,
        voice_id=book.voice_id,
        created_at=book.created_at,
        counts={s: summary.counts.get(s, 0) for s in _STATUSES},
        can_resume=summary.can_resume,
        feed=feed,
        chapters=chapters,
        queued=queued or [],
        skipped=skipped or [],
    )


def book_response(
    conn: sqlite3.Connection,
    book: books.Book,
    *,
    queued: list[int] | None = None,
    skipped: list[int] | None = None,
) -> BookResponse:
    chapters = books.get_chapters(conn, book.id)
    statuses = books.chapter_statuses(conn, book.id)
    min_chars = runtime_settings.overlay_from_conn(get_settings(), conn).MIN_EXTRACTION_CHARS
    summary = books.BookSummary(
        counts=dict(Counter(statuses.values())),
        can_resume=bool(books.parse_selection("remaining", chapters, statuses)),
    )
    outs = [
        BookChapterOut(
            index=c.idx,
            title=c.title,
            word_count=c.word_count,
            default_selected=c.default_selected,
            selectable=c.selectable,
            short=c.char_count < min_chars and not c.default_selected,
            requested=c.requested,
            status=statuses[c.idx],
            episode_id=c.episode_id,
        )
        for c in chapters
    ]
    return _response(book, summary, outs, ref_by_id(conn, book.feed_id), queued, skipped)


def queue_selection(
    conn: sqlite3.Connection, book: books.Book, selection: str | list[int], voice: str | None
) -> BookResponse:
    """Parse ``selection``, resolve the book's single voice, and queue the chapters.
    Raises ValueError for a bad selection; callers map it to 400."""

    chapters = books.get_chapters(conn, book.id)
    statuses = books.chapter_statuses(conn, book.id)
    idxs = books.parse_selection(selection, chapters, statuses)
    if voice is None and book.voice_id:
        voice_id = book.voice_id
    else:
        voice_id = voices.resolve(conn, voice)
        books.set_voice(conn, book.id, voice_id)
        book = replace(book, voice_id=voice_id)
    result = books.queue_chapters(conn, book, idxs, voice_id, chapters, statuses)
    idx_by_episode = {c.episode_id: c.idx for c in chapters}
    queued = sorted(idx_by_episode[j.episode_id] for j in result.queued)
    return book_response(conn, book, queued=queued, skipped=result.skipped)


def _get_or_404(conn: sqlite3.Connection, book_id: str) -> books.Book:
    book = books.get_book(conn, book_id) if _EPISODE_ID_RE.fullmatch(book_id) else None
    if book is None:
        raise HTTPException(status_code=404, detail="book not found")
    return book


@router.get("", response_model=list[BookResponse], summary="List chapter-split books")
async def list_books(conn: Annotated[sqlite3.Connection, Depends(get_conn)]) -> list[BookResponse]:
    summaries = books.book_summaries(conn)
    empty = books.BookSummary(counts={}, can_resume=False)
    refs = refs_by_id(conn)
    return [
        _response(b, summaries.get(b.id, empty), [], refs.get(b.feed_id or ""))
        for b in books.list_books(conn)
    ]


@router.get("/{book_id}", response_model=BookResponse, summary="Book detail with every chapter")
async def get_book(
    book_id: str, conn: Annotated[sqlite3.Connection, Depends(get_conn)]
) -> BookResponse:
    return book_response(conn, _get_or_404(conn, book_id))


@router.post(
    "/{book_id}/chapters",
    status_code=201,
    response_model=BookResponse,
    summary="Queue chapters of a book for narration",
    dependencies=[Depends(require_voice_loaded)],
)
async def queue_chapters(
    book_id: str,
    body: QueueChaptersRequest,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> BookResponse:
    _get_or_404(conn, book_id)
    with database.upload_staging_lock(settings.DATA_DIR, book_id):
        book = _get_or_404(conn, book_id)
        if body.feed is not None:
            target = require_feed(conn, body.feed)
            if target.id != book.feed_id:
                raise jobs.FeedConflictError.owned_by(conn, book.id, book.feed_id)
        try:
            return queue_selection(conn, book, body.chapters, body.voice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _m4b_status(conn: sqlite3.Connection, settings: Settings, book_id: str) -> M4bStatus:
    effective = runtime_settings.overlay_from_conn(settings, conn)
    return M4bStatus(**m4b.status(conn, effective, book_id))


@router.post(
    "/{book_id}/m4b",
    status_code=202,
    response_model=M4bStatus,
    summary="Queue an audiobook (M4B) build for a book",
)
async def build_m4b(
    book_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> M4bStatus:
    _get_or_404(conn, book_id)
    m4b.request_build(conn, book_id)
    return _m4b_status(conn, settings, book_id)


@router.get("/{book_id}/m4b", response_model=M4bStatus, summary="Audiobook (M4B) build status")
async def get_m4b(
    book_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> M4bStatus:
    _get_or_404(conn, book_id)
    return _m4b_status(conn, settings, book_id)


@router.get(
    "/{book_id}/m4b/download",
    summary="Download the built audiobook (M4B)",
    response_class=FileResponse,
)
async def download_m4b(
    book_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    book = _get_or_404(conn, book_id)
    path = m4b.built_file(conn, settings, book_id)
    if path is None:
        raise HTTPException(status_code=404, detail="audiobook not built")
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "", book.title).strip(" .") or "audiobook"
    return FileResponse(path, media_type="audio/mp4", filename=f"{stem}.m4b")


@router.delete("/{book_id}", status_code=204, summary="Delete a book and its stored source")
async def delete_book(
    book_id: str,
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    _get_or_404(conn, book_id)
    with database.upload_staging_lock(settings.DATA_DIR, book_id):
        book = _get_or_404(conn, book_id)
        if books.has_in_flight(conn, book_id):
            raise HTTPException(status_code=409, detail="a chapter of this book is processing")
        published = books.has_published_chapter(conn, book_id)
        books.delete_book(conn, settings, book_id)
        if published:
            feed_revision.bump(conn, book.feed_id or feeds.get_default(conn).id)
    return Response(status_code=204)
