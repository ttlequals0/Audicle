"""Job table helpers.

Every mutation here bumps ``updated_at`` explicitly (no triggers). Callers
pass an open sqlite3 connection so the surrounding code controls transaction
boundaries.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import uuid
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("app.services.jobs")

JobStatus = str  # staging | queued | processing | done | failed | cancelled
JobStage = str  # extract | cleanup | normalize | chunk | tts | audio | artwork | transcript | finalize | done


@dataclass(frozen=True)
class Job:
    id: str
    url: str
    episode_id: str
    status: JobStatus
    stage: JobStage | None
    error: str | None
    created_at: str
    updated_at: str
    # Per-stage progress for long stages (tts chunks, cleanup windows); NULL when
    # the current stage doesn't report progress. Added last with defaults so
    # existing constructors keep working.
    progress_current: int | None = None
    progress_total: int | None = None
    # Set when the worker claims the job (queued -> processing); NULL while
    # queued and for jobs created before 0.11.0.
    started_at: str | None = None
    # 0.31.0: the reference-voice slot this job used (NULL = legacy voice.wav or a
    # pre-0.31.0 row), and whether this run was a reprocess (was a transient
    # create_job param before; persisted now so webhooks + Recents can show it).
    voice_id: str | None = None
    reprocess: bool = False
    feed_id: str | None = None


# Shared column list so every Job SELECT returns the progress fields _row_to_job
# reads. ``SELECT *`` is used by the list API, which maps columns explicitly.
_JOB_COLUMNS = (
    "id, url, episode_id, status, stage, error, created_at, updated_at, "
    "progress_current, progress_total, started_at, voice_id, reprocess, feed_id"
)


def compute_episode_id(url: str) -> str:
    """MD5(url) truncated to 12 hex chars. Deterministic per URL."""

    # md5 here is a content identity hash, not a security primitive (the URL
    # is operator-supplied via /submit, not attacker-influenced). Marking
    # ``usedforsecurity=False`` silences CodeQL's ``py/weak-cryptographic-
    # algorithm`` finding which otherwise flags every md5 call regardless of
    # purpose. Identity-shortening to 12 hex chars is a deliberate trade-off
    # for a stable, short, lowercase-only episode id.
    return hashlib.md5(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def _row_to_job(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        url=row["url"],
        episode_id=row["episode_id"],
        status=row["status"],
        stage=row["stage"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        progress_current=row["progress_current"],
        progress_total=row["progress_total"],
        started_at=row["started_at"],
        voice_id=row["voice_id"],
        reprocess=bool(row["reprocess"]),
        feed_id=row["feed_id"],
    )


def get_job(conn: sqlite3.Connection, job_id: str) -> Job | None:
    row = conn.execute(
        # _JOB_COLUMNS is a fixed module constant -- no user input.
        "SELECT " + _JOB_COLUMNS + " FROM jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    return _row_to_job(row) if row else None


def get_job_by_episode_id(
    conn: sqlite3.Connection, episode_id: str, *, statuses: tuple[str, ...] | None = None
) -> Job | None:
    """Return the most recent job for ``episode_id``, optionally filtered by status."""

    base = (
        # _JOB_COLUMNS is a fixed module constant -- no user input.
        "SELECT " + _JOB_COLUMNS + " FROM jobs WHERE episode_id = ?"
    )
    params: tuple = (episode_id,)
    if statuses:
        placeholders = ",".join("?" for _ in statuses)
        base += f" AND status IN ({placeholders})"
        params += statuses
    base += " ORDER BY created_at DESC LIMIT 1"
    row = conn.execute(base, params).fetchone()
    return _row_to_job(row) if row else None


def episode_exists(conn: sqlite3.Connection, episode_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM episodes WHERE id = ?", (episode_id,)).fetchone()
    return row is not None


@dataclass(frozen=True)
class CreateJobResult:
    job: Job
    """The newly created job row."""
    replaced_previous: bool
    """True if ``reprocess=True`` and a prior episode for this URL existed (it is
    updated in place by the finalize stage, not deleted)."""


class DuplicateSubmissionError(Exception):
    """Raised when a non-reprocess submission collides with an existing episode
    or with an in-flight job. The submit endpoint converts this to a 409."""

    def __init__(self, episode_id: str, reason: str) -> None:
        super().__init__(f"duplicate submission for episode_id={episode_id}: {reason}")
        self.episode_id = episode_id
        self.reason = reason


class FeedConflictError(Exception):
    """The episode (or an in-flight job for it) already lives in another feed.
    The routes convert this to a 409 naming that feed."""

    def __init__(self, episode_id: str, feed_id: str, slug: str, title: str) -> None:
        super().__init__(f"episode_id={episode_id} already belongs to feed {slug!r}")
        self.episode_id = episode_id
        self.feed_id = feed_id
        self.slug = slug
        self.title = title

    @classmethod
    def owned_by(
        cls, conn: sqlite3.Connection, episode_id: str, owner_feed_id: str | None
    ) -> FeedConflictError:
        """The conflict naming ``owner_feed_id``; the default feed when that row is
        missing (no FK ties ``feed_id`` columns to ``feeds``) or the id is NULL."""

        owner = None
        if owner_feed_id:
            owner = conn.execute(
                "SELECT id, slug, title FROM feeds WHERE id = ?", (owner_feed_id,)
            ).fetchone()
        if owner is None:
            owner = conn.execute(
                "SELECT id, slug, title FROM feeds WHERE is_default = 1"
            ).fetchone()
        return cls(episode_id, owner["id"], owner["slug"], owner["title"])


class UnknownFeedError(LookupError):
    def __init__(self, ref: str) -> None:
        super().__init__(f"unknown feed {ref!r}")
        self.ref = ref


def require_feed_id(conn: sqlite3.Connection, feed_id: str | None) -> None:
    # The feed may have been deleted since the API resolved it.
    if feed_id is not None and not conn.execute("SELECT 1 FROM feeds WHERE id = ?", (feed_id,)).fetchone():
        raise UnknownFeedError(feed_id)


def existing_feed_id(conn: sqlite3.Connection, episode_id: str) -> str | None:
    """The feed an episode, or failing that an in-flight job for it, belongs to."""

    row = conn.execute(
        "SELECT feed_id FROM episodes WHERE id = ? AND feed_id IS NOT NULL", (episode_id,)
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT feed_id FROM jobs WHERE episode_id = ? AND feed_id IS NOT NULL "
            "AND status IN ('staging', 'queued', 'processing') "
            "ORDER BY created_at DESC LIMIT 1",
            (episode_id,),
        ).fetchone()
    return None if row is None else row["feed_id"]


def create_job(
    conn: sqlite3.Connection,
    url: str,
    *,
    reprocess: bool = False,
    voice_id: str | None = None,
    staging: bool = False,
    feed_id: str | None = None,
) -> CreateJobResult:
    """Insert a new ``queued`` job for ``url``.

    Duplicate detection + the INSERT run inside a single BEGIN IMMEDIATE
    transaction so two concurrent submits for the same URL can only result in
    one INSERT.

    Duplicate handling:
    - If an episode already exists for this URL's episode_id, reject unless
      reprocess=True (in which case proceed and update the row in place).
    - If a queued/processing job already exists for this episode_id, reject
      regardless of reprocess: don't race two pipelines against the same URL.

    Reprocess intentionally does NOT delete the existing episode row. The
    finalize stage upserts it in place (same episode_id, new pub_date,
    original created_at preserved per the build plan's timestamp semantics).
    Leaving the row in place also keeps the episode published if the
    reprocess job fails partway -- the prior audio stays live rather than
    vanishing from the feed.

    ``feed_id`` places a new episode. An episode that already exists (or has an
    in-flight job) in another feed raises ``FeedConflictError``; with ``feed_id``
    None the job joins that feed, or the default feed when the URL is new.
    """

    episode_id = compute_episode_id(url)
    job_id = str(uuid.uuid4())

    conn.execute("BEGIN IMMEDIATE")
    try:
        require_feed_id(conn, feed_id)
        current_feed = existing_feed_id(conn, episode_id)
        if feed_id is None:
            feed_id = current_feed
        elif current_feed is not None and current_feed != feed_id:
            conflict = FeedConflictError.owned_by(conn, episode_id, current_feed)
            conn.execute("ROLLBACK")
            raise conflict
        in_flight = get_job_by_episode_id(
            conn, episode_id, statuses=("staging", "queued", "processing")
        )
        if in_flight is not None:
            conn.execute("ROLLBACK")
            raise DuplicateSubmissionError(
                episode_id, f"job {in_flight.id} is already {in_flight.status}"
            )

        has_episode = episode_exists(conn, episode_id)
        if has_episode and not reprocess:
            conn.execute("ROLLBACK")
            raise DuplicateSubmissionError(episode_id, "episode already exists")
        replaced = has_episode and reprocess

        conn.execute(
            "INSERT INTO jobs (id, url, episode_id, status, reprocess, voice_id, feed_id) "
            "VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, (SELECT id FROM feeds WHERE is_default = 1)))",
            (
                job_id,
                url,
                episode_id,
                "staging" if staging else "queued",
                int(reprocess),
                voice_id,
                feed_id,
            ),
        )
        conn.execute("COMMIT")
    except (DuplicateSubmissionError, FeedConflictError):
        raise
    except Exception:
        with suppress(sqlite3.OperationalError):
            conn.execute("ROLLBACK")
        raise

    job = get_job(conn, job_id)
    assert job is not None  # just inserted
    logger.info(
        "Job created",
        extra={
            "event": "job_created",
            "job_id": job_id,
            "episode_id": episode_id,
            "url": url,
            "reprocess": reprocess,
            "replaced_previous": replaced,
        },
    )
    return CreateJobResult(job=job, replaced_previous=replaced)


def queue_staged(conn: sqlite3.Connection, job_id: str) -> Job:
    conn.execute(
        "UPDATE jobs SET status = 'queued', updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
        "WHERE id = ? AND status = 'staging'",
        (job_id,),
    )
    job = get_job(conn, job_id)
    if job is None or job.status != "queued":
        raise RuntimeError(f"staged job {job_id} was not queued")
    return job


def claim_next_queued(conn: sqlite3.Connection) -> Job | None:
    """Atomically move the oldest queued job to ``processing`` and return it.

    Wraps SELECT + UPDATE in a single transaction so two workers (or the worker
    racing with a manual SQL edit) can't both claim the same job. Returns None
    if nothing is queued.
    """

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at ASC, rowid ASC LIMIT 1"
        ).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE jobs SET status = 'processing', "
            "started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (row["id"],),
        )
        conn.execute("COMMIT")
    except Exception:
        # SQLite auto-aborts on commit failure; suppress the secondary
        # "no transaction is active" so the original error propagates.
        with suppress(sqlite3.OperationalError):
            conn.execute("ROLLBACK")
        raise
    return get_job(conn, row["id"])


def count_queued(conn: sqlite3.Connection) -> int:
    """Number of jobs waiting to be claimed, using the same status literal
    ``claim_next_queued`` reads. The worker's idle-restart check uses this to
    avoid asking a wrapper to restart while a job is waiting behind it."""

    row = conn.execute("SELECT COUNT(*) FROM jobs WHERE status = 'queued'").fetchone()
    return int(row[0])


def set_stage(conn: sqlite3.Connection, job_id: str, stage: JobStage) -> None:
    # Reset progress so a counter from the prior stage (e.g. tts) doesn't leak
    # onto the next one. The stage that has progress sets it via set_progress.
    conn.execute(
        "UPDATE jobs SET stage = ?, progress_current = NULL, progress_total = NULL, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (stage, job_id),
    )


def set_progress(conn: sqlite3.Connection, job_id: str, current: int, total: int) -> None:
    """Record "current/total" progress for the active long stage (tts, cleanup)."""

    conn.execute(
        "UPDATE jobs SET progress_current = ?, progress_total = ?, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (current, total, job_id),
    )


# The terminal writers guard each other so a cancel that lands in the same instant as
# a worker finishing can't be clobbered, and vice versa: mark_done/mark_failed refuse to
# overwrite a 'cancelled' row, and mark_cancelled only fires while the job is still
# non-terminal. Whoever commits first while the job is non-terminal wins.
def mark_done(conn: sqlite3.Connection, job_id: str, *, final_stage: JobStage) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'done', stage = ?, error = NULL, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
        "WHERE id = ? AND status != 'cancelled'",
        (final_stage, job_id),
    )


def mark_failed(conn: sqlite3.Connection, job_id: str, *, stage: JobStage, error: str) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'failed', stage = ?, error = ?, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
        "WHERE id = ? AND status != 'cancelled'",
        (stage, error, job_id),
    )


def mark_cancelled(conn: sqlite3.Connection, job_id: str) -> None:
    """Flag a job as cancelled by the operator. A queued job is never claimed; a
    processing job is aborted at the next pipeline checkpoint (the worker polls this
    status). Keeps the current ``stage`` so Recents shows where it stopped. Only fires
    while the job is non-terminal so a job that just finished isn't reopened."""

    conn.execute(
        "UPDATE jobs SET status = 'cancelled', error = 'cancelled by user', "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
        "WHERE id = ? AND status IN ('staging', 'queued', 'processing')",
        (job_id,),
    )


_TERMINAL_STATUSES = ("done", "failed", "cancelled")


def delete_job(conn: sqlite3.Connection, job_id: str) -> bool:
    """Remove one terminal job row from Recents. Returns True if a row was
    deleted. A queued or processing job is never deleted (cancel it first);
    the episode a done job produced is untouched."""

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] not in _TERMINAL_STATUSES:
            conn.execute("ROLLBACK")
            return False
        conn.execute("UPDATE episodes SET job_id = NULL WHERE job_id = ?", (job_id,))
        cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        conn.execute("COMMIT")
        return cur.rowcount > 0
    except Exception:
        with suppress(sqlite3.OperationalError):
            conn.execute("ROLLBACK")
        raise


def clear_jobs(conn: sqlite3.Connection, scope: str) -> int:
    """Bulk-remove terminal job rows. ``scope='failed'`` clears failed and
    cancelled runs; ``scope='all'`` clears every finished run. Queued and
    processing rows always survive. Returns the number removed."""

    statuses = ("failed", "cancelled") if scope == "failed" else _TERMINAL_STATUSES
    marks = ", ".join("?" for _ in statuses)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE episodes SET job_id = NULL WHERE job_id IN "
            f"(SELECT id FROM jobs WHERE status IN ({marks}))",
            statuses,
        )
        cur = conn.execute(f"DELETE FROM jobs WHERE status IN ({marks})", statuses)
        conn.execute("COMMIT")
        return cur.rowcount
    except Exception:
        with suppress(sqlite3.OperationalError):
            conn.execute("ROLLBACK")
        raise


def job_as_dict(job: Job) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "episode_id": job.episode_id,
        "url": job.url,
        "status": job.status,
        "stage": job.stage,
        "error": job.error,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }
