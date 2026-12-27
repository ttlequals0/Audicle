"""Episode retention sweep.

Daily background task that deletes episodes (and their on-disk media) older
than ``RETENTION_DAYS``. Also exposed via ``POST /api/v1/purge`` for an
operator-initiated wipe.

The retention sweep runs once per day at ``RETENTION_SWEEP_HOUR_UTC``; the
purge endpoint accepts an ``older_than_days`` override so an operator can
clear stale content without waiting for the cron-style trigger.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config import Settings
from app.core import database
from app.core.paths import media_dir
from app.services import feed_revision

logger = logging.getLogger("app.services.retention")


@dataclass(frozen=True)
class PurgeResult:
    episode_ids: tuple[str, ...]
    rows_deleted: int
    files_removed: int


# Upper bound on the day-count parameter; Python's datetime only spans years
# 1..9999, so ``datetime.now() - timedelta(days=N)`` overflows past roughly
# 2.9M days. Cap at 100k days (~273 years) which is well past any plausible
# retention window and still safely inside the datetime range. The purge
# endpoint mirrors this via ``le=MAX_OLDER_THAN_DAYS`` on the Query.
MAX_OLDER_THAN_DAYS = 100_000
_MAX_OLDER_THAN_DAYS = MAX_OLDER_THAN_DAYS  # backwards-compat alias


def purge_older_than(
    settings: Settings,
    older_than_days: int,
    feed_id: str | None = None,
) -> PurgeResult:
    """Delete episode rows + on-disk media older than ``older_than_days``.

    ``feed_id`` limits the purge to that feed's episodes; ``None`` covers every feed.

    ``older_than_days=0`` is the explicit "wipe everything" contract used by
    the purge endpoint: it removes every row unconditionally (including any
    future-dated rows from clock skew or test fixtures). Positive N filters
    rows strictly older than ``now - N days``.
    """

    if older_than_days < 0 or older_than_days > _MAX_OLDER_THAN_DAYS:
        raise ValueError(
            f"older_than_days must be in [0, {_MAX_OLDER_THAN_DAYS}], got {older_than_days}"
        )

    # Sentinel cutoff for the wipe-all path collapses to a single query: any
    # real row's pub_date is strictly less than the year-9999 sentinel.
    if older_than_days == 0:
        cutoff_iso = "9999-12-31T23:59:59Z"
    else:
        cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
        cutoff_iso = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")

    feed_clause = "" if feed_id is None else " AND feed_id = ?"
    feed_params: tuple[str, ...] = () if feed_id is None else (feed_id,)
    candidate_conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        candidates = candidate_conn.execute(
            "SELECT id FROM episodes WHERE pub_date < ? "
            "AND id NOT IN (SELECT episode_id FROM jobs "
            "WHERE status IN ('staging', 'queued', 'processing'))" + feed_clause,
            (cutoff_iso, *feed_params),
        ).fetchall()
    finally:
        candidate_conn.close()

    candidate_ids = tuple(sorted(row["id"] for row in candidates))
    out_root = media_dir(settings)
    files_removed = 0
    deleted_ids: list[str] = []
    for episode_id in candidate_ids:
        with database.upload_staging_lock(settings.DATA_DIR, episode_id):
            conn = database.connect(database.db_path(settings.DATA_DIR))
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT audio_path, artwork_path, feed_id FROM episodes "
                    "WHERE id = ? AND pub_date < ? "
                    "AND id NOT IN (SELECT episode_id FROM jobs "
                    "WHERE status IN ('staging', 'queued', 'processing'))" + feed_clause,
                    (episode_id, cutoff_iso, *feed_params),
                ).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    continue
                generations = conn.execute(
                    "SELECT audio_path, artwork_path FROM episode_generations WHERE episode_id = ?",
                    (episode_id,),
                ).fetchall()
                conn.execute("DELETE FROM episodes WHERE id = ?", (episode_id,))
                if row["feed_id"]:
                    feed_revision.bump(conn, row["feed_id"])
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

            deleted_ids.append(episode_id)
            for path_str in (row["audio_path"], row["artwork_path"]):
                if path_str and _remove_path(Path(path_str), root_guard=out_root):
                    files_removed += 1
            if _remove_path(out_root / f"{episode_id}.vtt", root_guard=out_root):
                files_removed += 1
            for src in out_root.glob(f"{episode_id}.source.*"):
                if _remove_path(src, root_guard=out_root):
                    files_removed += 1
            for generation in generations:
                for path_str in (generation["audio_path"], generation["artwork_path"]):
                    if path_str and _remove_path(Path(path_str), root_guard=out_root):
                        files_removed += 1

    logger.info(
        "Retention sweep complete",
        extra={
            "event": "retention_sweep_complete",
            "older_than_days": older_than_days,
            "feed_id": feed_id,
            "cutoff": "wipe_all" if older_than_days == 0 else cutoff_iso,
            "rows_deleted": len(deleted_ids),
            "files_removed": files_removed,
        },
    )
    return PurgeResult(
        episode_ids=tuple(deleted_ids),
        rows_deleted=len(deleted_ids),
        files_removed=files_removed,
    )


def sweep_orphan_media(settings: Settings) -> int:
    """Remove on-disk media files that have no matching ``episodes.id``.

    A crash between ``audio.normalize_and_encode`` and
    ``_stage_finalize`` can leave an mp3 + jpg on disk without an episodes
    row. This sweep walks ``media_dir`` and unlinks any ``{id}.mp3`` /
    ``{id}.jpg`` / ``{id}.vtt`` whose id doesn't match a live episode.
    Returns the count of files removed.
    """

    out_root = media_dir(settings)
    if not out_root.exists():
        return 0
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        rows = conn.execute(
            "SELECT id FROM episodes UNION SELECT episode_id AS id FROM jobs "
            "WHERE status IN ('staging', 'queued', 'processing')"
        ).fetchall()
    finally:
        conn.close()
    live_ids = {row["id"] for row in rows}
    removed = 0
    for child in out_root.iterdir():
        if not child.is_file():
            continue
        # ``{id}.{ext}``, ``{id}_combined.wav``, ``{id}.source.{ext}`` and
        # ``{id}.narration.txt`` all belong to an episode id; strip those tails
        # (Path.stem only removes the final extension, so an uploaded
        # ``{id}.source.pdf`` leaves a ``{id}.source`` stem that would otherwise
        # never match a live id and get a live episode's original wiped).
        stem = (
            child.stem.removesuffix("_combined").removesuffix(".source").removesuffix(".narration")
        )
        owner_id = re.split(r"[._]", stem, maxsplit=1)[0]
        if owner_id in live_ids:
            continue
        # Skip the operator's reference voice clip, the bundled default podcast
        # artwork (seeded at startup, served as /media/default.jpg), the optional
        # end-of-episode chime, and other non-episode artifacts.
        if child.name in ("voice.wav", "source.png", "default.jpg", "chime.wav"):
            continue
        with database.upload_staging_lock(settings.DATA_DIR, owner_id):
            conn = database.connect(database.db_path(settings.DATA_DIR))
            try:
                live = conn.execute(
                    "SELECT 1 FROM episodes WHERE id = ? UNION ALL "
                    "SELECT 1 FROM jobs WHERE episode_id = ? "
                    "AND status IN ('staging', 'queued', 'processing') LIMIT 1",
                    (owner_id, owner_id),
                ).fetchone()
            finally:
                conn.close()
            if live is None and _remove_path(child, root_guard=out_root):
                removed += 1
    if removed:
        logger.info(
            "Orphan media sweep removed files",
            extra={"event": "retention_orphan_sweep", "files_removed": removed},
        )
    return removed


def purge_expired_jobs(
    settings: Settings, older_than_days: int, feed_id: str | None = None
) -> int:
    """Delete terminal job rows older than ``older_than_days``.

    ``feed_id`` limits the sweep to that feed's jobs; ``None`` covers every feed.

    Expired job rows are swept alongside episodes.
    Only ``done``/``failed`` rows are eligible so an old-but-still-queued job is
    never dropped, and any job a live episode still references via its
    ``job_id`` FK is preserved (deleting it would violate the foreign key and
    orphan the episode's provenance). Reprocessing the same URL repeatedly is
    the main source of superseded job rows this reaps. Returns the count
    deleted.
    """

    if older_than_days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
    cutoff_iso = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
    feed_clause = "" if feed_id is None else " AND feed_id = ?"
    params = (cutoff_iso,) if feed_id is None else (cutoff_iso, feed_id)
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        cur = conn.execute(
            f"""
            DELETE FROM jobs
            WHERE status IN ('done', 'failed')
              AND created_at < ?
              AND id NOT IN (SELECT job_id FROM episodes WHERE job_id IS NOT NULL){feed_clause}
            """,
            params,
        )
        deleted = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    if deleted:
        logger.info(
            "Expired job rows purged",
            extra={
                "event": "retention_jobs_purged",
                "older_than_days": older_than_days,
                "rows_deleted": deleted,
            },
        )
    return deleted


def _remove_path(path: Path, *, root_guard: Path | None = None) -> bool:
    """Unlink ``path``. If ``root_guard`` is provided, refuse paths that
    don't resolve under it (defense-in-depth against a poisoned row pointing
    at ``/etc/passwd``). Missing-file is silently treated as success (the
    sweep is idempotent). All other ``OSError`` cases (e.g.
    ``IsADirectoryError``, ``PermissionError``) log a WARNING so operators
    can grep for stuck artifacts after a sweep.
    """

    try:
        resolved = path.resolve(strict=False)
    except OSError as exc:
        logger.warning(
            "Could not resolve path during retention sweep",
            extra={
                "event": "retention_resolve_failed",
                "path": str(path),
                "error_class": type(exc).__name__,
            },
        )
        return False
    if root_guard is not None:
        try:
            resolved.relative_to(root_guard.resolve())
        except ValueError:
            logger.warning(
                "Refusing to remove path outside DATA_DIR/media",
                extra={
                    "event": "retention_unsafe_path",
                    "path": str(path),
                },
            )
            return False
    if not resolved.exists():
        return False
    try:
        resolved.unlink()
    except OSError as exc:
        logger.warning(
            "Failed to unlink path during retention sweep",
            extra={
                "event": "retention_unlink_failed",
                "path": str(resolved),
                "error_class": type(exc).__name__,
            },
        )
        return False
    return True
