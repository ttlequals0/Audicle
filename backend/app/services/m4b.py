"""M4B audiobook export: one file per book, built on demand from the published chapter mp3s.

State lives in the ``book_m4b`` table (one row per book). The worker claims ``queued``
rows and runs ``build`` as a background task. Staleness is computed on read, never stored.
A failed rebuild keeps the last good file and its metadata.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.config import Settings
from app.core import database
from app.core.paths import book_dir, default_artwork_path, feed_artwork_path
from app.services import artwork, books, feeds
from app.services.audio import AudioError, FfmpegError, probe_duration, run_ffmpeg

logger = logging.getLogger("app.services.m4b")

_MIN_TIMEOUT_SECS = 300
# Encoding runs far faster than realtime; this leaves a wide margin on a slow host.
_TIMEOUT_PER_AUDIO_SEC = 0.25
_COVER_TIMEOUT_SECS = 10


@dataclass(frozen=True)
class _Source:
    idx: int
    title: str
    episode_id: str
    audio_path: str | None
    token: str | None


def m4b_path(settings: Settings, book_id: str) -> Path:
    return book_dir(settings, book_id) / f"{book_id}.m4b"


def _sources_many(conn: sqlite3.Connection, book_ids: list[str]) -> dict[str, list[_Source]]:
    out: dict[str, list[_Source]] = {b: [] for b in book_ids}
    marks = ",".join("?" * len(book_ids))
    for r in conn.execute(
        "SELECT c.book_id, c.idx, c.title, c.episode_id, e.audio_path, e.audio_generation_token "
        "FROM book_chapters c LEFT JOIN episodes e ON e.id = c.episode_id "
        f"WHERE c.book_id IN ({marks}) ORDER BY c.book_id, c.idx ASC",
        book_ids,
    ):
        out[r["book_id"]].append(
            _Source(r["idx"], r["title"], r["episode_id"], r["audio_path"] or None, r["audio_generation_token"])
        )
    return out


def _sources(conn: sqlite3.Connection, book_id: str) -> list[_Source]:
    return _sources_many(conn, [book_id])[book_id]


M4bState = Literal["none", "queued", "building", "ready", "failed"]


class M4bSkipped(BaseModel):
    index: int
    title: str
    reason: str


class M4bStatus(BaseModel):
    state: M4bState = "none"
    stale: bool = Field(default=False, description="Chapters or the bitrate setting changed since the file was built.")
    chapters_included: int = 0
    chapters_total: int = 0
    skipped: list[M4bSkipped] = []
    size_bytes: int | None = None
    duration_secs: float | None = None
    bitrate_kbps: int | None = None
    built_at: str | None = None
    error: str | None = None
    download_available: bool = Field(
        default=False,
        description="A good file exists, even when a later build is queued, running or failed.",
    )


@lru_cache(maxsize=4096)
def _duration(path: str, mtime_ns: int, size: int) -> float:
    return probe_duration(Path(path))


def _probe(src: _Source) -> tuple[float, str | None]:
    """Duration in seconds and the reason the chapter cannot go in the file, if any.
    The build and the staleness check both use this, so they agree on what is included."""

    if not src.audio_path:
        return 0.0, "no published audio"
    try:
        st = os.stat(src.audio_path)
    except OSError:
        return 0.0, "audio file missing"
    try:
        return _duration(src.audio_path, st.st_mtime_ns, st.st_size), None
    except AudioError:
        return 0.0, "audio file unreadable"


def _signature(entries: list[dict[str, Any]]) -> list[tuple[int, str | None]]:
    return [(e["index"], e["audio_generation_token"]) for e in entries]


def request_build(conn: sqlite3.Connection, book_id: str) -> None:
    """Queue a build unless one is already queued or running."""

    conn.execute(
        "INSERT INTO book_m4b (book_id, state, requested_at) "
        "VALUES (?, 'queued', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')) "
        "ON CONFLICT(book_id) DO UPDATE SET state = 'queued', error = NULL, "
        "requested_at = excluded.requested_at WHERE book_m4b.state NOT IN ('queued', 'building')",
        (book_id,),
    )


def claim_next(conn: sqlite3.Connection) -> str | None:
    # Read first so an idle worker loop never takes the write lock.
    if conn.execute("SELECT 1 FROM book_m4b WHERE state = 'queued' LIMIT 1").fetchone() is None:
        return None
    row = conn.execute(
        "UPDATE book_m4b SET state = 'building' WHERE book_id = ("
        "SELECT book_id FROM book_m4b WHERE state = 'queued' ORDER BY requested_at, book_id LIMIT 1) "
        "AND state = 'queued' RETURNING book_id"
    ).fetchone()
    return row["book_id"] if row else None


def requeue_building(conn: sqlite3.Connection) -> int:
    return conn.execute("UPDATE book_m4b SET state = 'queued' WHERE state = 'building'").rowcount


def status_many(
    conn: sqlite3.Connection, settings: Settings, book_ids: list[str]
) -> dict[str, M4bStatus]:
    """Status objects for ``book_ids`` in a fixed number of queries. ``settings`` must be the effective ones."""

    if not book_ids:
        return {}
    marks = ",".join("?" * len(book_ids))
    sources = _sources_many(conn, book_ids)
    rows = {
        r["book_id"]: r
        for r in conn.execute(f"SELECT * FROM book_m4b WHERE book_id IN ({marks})", book_ids)
    }
    out: dict[str, M4bStatus] = {}
    for book_id in book_ids:
        row = rows.get(book_id)
        status = M4bStatus(chapters_total=len(sources[book_id]))
        out[book_id] = status
        if row is None:
            continue
        included = json.loads(row["chapters_json"] or "[]")
        status.state = row["state"]
        status.chapters_included = len(included)
        status.skipped = [M4bSkipped(**e) for e in json.loads(row["skipped_json"] or "[]")]
        status.size_bytes = row["size_bytes"]
        status.duration_secs = row["duration_secs"]
        status.bitrate_kbps = row["bitrate_kbps"]
        status.built_at = row["built_at"]
        status.error = row["error"]
        if row["built_at"]:
            status.download_available = m4b_path(settings, book_id).is_file()
            current = [(s.idx, s.token) for s in sources[book_id] if _probe(s)[1] is None]
            status.stale = (
                current != _signature(included) or row["bitrate_kbps"] != settings.M4B_BITRATE_KBPS
            )
    return out


def status(conn: sqlite3.Connection, settings: Settings, book_id: str) -> M4bStatus:
    """The status object for ``GET /books/{id}/m4b``."""

    return status_many(conn, settings, [book_id])[book_id]


def built_file(conn: sqlite3.Connection, settings: Settings, book_id: str) -> Path | None:
    """The last good file: kept while a later build is queued, running or failed."""

    row = conn.execute("SELECT built_at FROM book_m4b WHERE book_id = ?", (book_id,)).fetchone()
    if row is None or not row["built_at"]:
        return None
    path = m4b_path(settings, book_id)
    return path if path.is_file() else None


def _meta_escape(value: str) -> str:
    return re.sub(r"([=;#\\\n])", lambda m: "\\" + m.group(1), value)


def _list_line(path: str) -> str:
    return "file '" + path.replace("'", "'\\''") + "'\n"


def _ffmetadata(book: books.Book, chapters: list[dict[str, Any]]) -> str:
    lines = [";FFMETADATA1", f"title={_meta_escape(book.title)}", f"album={_meta_escape(book.title)}"]
    if book.author:
        lines.append(f"artist={_meta_escape(book.author)}")
    lines.append("genre=Audiobook")
    for ch in chapters:
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={ch['start_ms']}",
            f"END={ch['end_ms']}",
            f"title={_meta_escape(ch['title'])}",
        ]
    return "\n".join(lines) + "\n"


async def _cover_for(conn: sqlite3.Connection, settings: Settings, book: books.Book) -> bytes | Path | None:
    own = books.cover_file(settings, book.id)
    if book.has_cover and own.is_file():
        return own
    feed = feeds.get(conn, book.feed_id) if book.feed_id else None
    if feed is None:
        return None
    art = feeds.resolve_artwork(feed, feeds.get_default(conn))
    if art.owner is not None:
        uploaded = feed_artwork_path(settings, art.owner.id, art.owner.artwork_version or "")
        return uploaded if uploaded.is_file() else None
    if art.url:
        with suppress(TimeoutError):
            return await asyncio.wait_for(artwork.fetch_cover_jpeg(art.url, settings), _COVER_TIMEOUT_SECS)
        return None
    local = default_artwork_path(settings)
    return local if local.is_file() else None


async def _encode(
    settings: Settings,
    book: books.Book,
    files: list[Path],
    chapters: list[dict[str, Any]],
    cover: bytes | Path | None,
    total_secs: float,
    out: Path,
) -> None:
    with tempfile.TemporaryDirectory(prefix=".m4b-", dir=out.parent) as tmp:
        listing = Path(tmp) / "list.txt"
        listing.write_text("".join(_list_line(str(f)) for f in files), encoding="utf-8")
        meta = Path(tmp) / "meta.txt"
        meta.write_text(_ffmetadata(book, chapters), encoding="utf-8")
        if isinstance(cover, bytes):
            cover_file = Path(tmp) / "cover.jpg"
            cover_file.write_bytes(cover)
            cover = cover_file
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(listing),
            "-i", str(meta),
        ]  # fmt: skip
        if cover is not None:
            cmd += ["-i", str(cover)]
        cmd += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
        if cover is not None:
            cmd += ["-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        cmd += [
            "-c:a", "aac", "-ac", "1", "-b:a", f"{settings.M4B_BITRATE_KBPS}k",
            "-movflags", "+faststart", "-f", "ipod", str(out),
        ]  # fmt: skip
        timeout = max(_MIN_TIMEOUT_SECS, total_secs * _TIMEOUT_PER_AUDIO_SEC)
        try:
            code, stderr = await run_ffmpeg(cmd, timeout)
        except TimeoutError as exc:
            raise FfmpegError(-1, f"ffmpeg timed out after {timeout:.0f}s") from exc
        if code != 0:
            raise FfmpegError(code, stderr)


def _finish(conn: sqlite3.Connection, book_id: str, **cols: Any) -> None:
    sets = ", ".join(f"{k} = ?" for k in cols)
    conn.execute(f"UPDATE book_m4b SET {sets} WHERE book_id = ?", (*cols.values(), book_id))


async def build(settings: Settings, book_id: str) -> None:
    """Build the book's M4B and record ``ready`` or ``failed``.

    Failures are recorded, not raised. Cancelling stops ffmpeg and leaves the row
    ``building``, which the worker queues again at its next start."""

    out = m4b_path(settings, book_id)
    tmp_out = out.with_name(f".{out.name}.tmp")
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        try:
            await _build(conn, settings, book_id, out, tmp_out)
        except asyncio.CancelledError:
            with suppress(OSError):
                tmp_out.unlink()
            raise
        except Exception as exc:
            logger.warning(
                "M4B build failed",
                extra={"event": "m4b_build_failed", "book_id": book_id, "error": str(exc)},
                exc_info=not isinstance(exc, (FfmpegError, _BuildError)),
            )
            with suppress(OSError):
                tmp_out.unlink()
            _finish(conn, book_id, state="failed", error=str(exc)[-500:])
    finally:
        conn.close()


class _BuildError(Exception):
    pass


async def _build(
    conn: sqlite3.Connection, settings: Settings, book_id: str, out: Path, tmp_out: Path
) -> None:
    book = books.get_book(conn, book_id)
    if book is None:
        raise _BuildError("book not found")
    files: list[Path] = []
    included: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    cursor_ms = 0
    total_secs = 0.0
    for src in _sources(conn, book_id):
        secs, reason = await asyncio.to_thread(_probe, src)
        if reason:
            skipped.append({"index": src.idx, "title": src.title, "reason": reason})
            continue
        end_ms = cursor_ms + round(secs * 1000)
        included.append(
            {
                "index": src.idx,
                "title": src.title,
                "start_ms": cursor_ms,
                "end_ms": end_ms,
                "episode_id": src.episode_id,
                "audio_generation_token": src.token,
            }
        )
        files.append(Path(src.audio_path).resolve())
        cursor_ms = end_ms
        total_secs += secs
    if not included:
        raise _BuildError("no chapter of this book has published audio")
    out.parent.mkdir(parents=True, exist_ok=True)
    cover = await _cover_for(conn, settings, book)
    await _encode(settings, book, files, included, cover, total_secs, tmp_out)
    size = tmp_out.stat().st_size
    os.replace(tmp_out, out)
    _finish(
        conn,
        book_id,
        state="ready",
        error=None,
        built_at=conn.execute("SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now')").fetchone()[0],
        bitrate_kbps=settings.M4B_BITRATE_KBPS,
        size_bytes=size,
        duration_secs=round(cursor_ms / 1000, 3),
        chapters_json=json.dumps(included),
        skipped_json=json.dumps(skipped),
    )
    logger.info(
        "M4B build complete",
        extra={"event": "m4b_build_done", "book_id": book_id, "chapters": len(included)},
    )
