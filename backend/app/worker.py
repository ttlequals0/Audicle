"""Queue worker process.

Polls the jobs table for ``status='queued'`` rows. Single in-flight job: the
pipeline runs sequentially and the next poll only happens after the previous
job finishes (or fails). Crash recovery runs before the loop; reachability is
advisory (logged, never blocks).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import threading
from datetime import UTC, datetime, timedelta

from app.config import RUNTIME_SETTING_BOUNDS, Settings, clamp_to_bounds, get_settings
from app.core import database
from app.culvert import lifecycle as culvert_lifecycle
from app.services import (
    feeds,
    jobs,
    m4b,
    pipeline,
    reachability,
    retention,
    runtime_settings,
    settings_store,
    sidecar_settings,
    tts,
    tts_cache,
    update_check,
    webhooks,
)
from app.startup import bootstrap
from app.utils.logging import apply_format, apply_level

logger = logging.getLogger("app.worker")

_RETENTION_SWEEP_DAY_KEY = "retention_sweep_day"
_STOP_REQUESTED_KEY = "worker_stop_requested"
# The daily gate lives in settings; this only spaces out attempts so a failed check is not retried every poll.
_UPDATE_CHECK_RETRY_SECONDS = 300


async def _crash_recovery(data_dir) -> None:
    conn = database.connect(database.db_path(data_dir))
    try:
        # A stop the operator asked for must not count against the job it interrupted.
        requested = settings_store.get(conn, _STOP_REQUESTED_KEY) is not None
        reset = database.reset_processing_to_queued(conn, count=not requested)
        settings_store.delete(conn, _STOP_REQUESTED_KEY)
        requeued = m4b.requeue_building(conn)
        if requeued:
            logger.info(
                "Requeued interrupted audiobook builds",
                extra={"event": "m4b_recovery", "reset": requeued},
            )
        staged = 0
        for row in conn.execute("SELECT id, episode_id FROM jobs WHERE status = 'staging'"):
            with database.upload_staging_lock(
                data_dir, row["episode_id"], blocking=False
            ) as available:
                if available:
                    conn.execute(
                        "UPDATE jobs SET status = 'cancelled', error = 'upload interrupted before queueing' WHERE id = ? AND status = 'staging'",
                        (row["id"],),
                    )
                    staged += 1
        if reset:
            logger.info(
                "Reset stuck processing jobs",
                extra={"event": "crash_recovery", "reset": reset, "stage": "startup"},
            )
        if staged:
            logger.info(
                "Cancelled interrupted staged uploads",
                extra={"event": "staging_recovery", "reset": staged},
            )
    finally:
        conn.close()


def _note_stop_requested(data_dir) -> None:
    try:
        with database.connection(data_dir) as conn:
            settings_store.set_(conn, _STOP_REQUESTED_KEY, "1")
    except Exception:
        logger.exception("could not record the stop request")


async def _pickup_once(settings: Settings) -> jobs.Job | None:
    """Claim the oldest queued job, if any."""

    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        return jobs.claim_next_queued(conn)
    finally:
        conn.close()


async def _sync_tts_config(settings: Settings) -> bool:
    try:
        with database.connection(settings.DATA_DIR) as conn:
            render_desired = sidecar_settings.get_saved(conn, "render")
            tts_desired = sidecar_settings.get_saved(conn, "tts_wrapper")
    except Exception:
        logger.exception("Sidecar runtime settings could not be loaded")
        return settings.TTS_BACKEND != "wrapper"

    try:
        await sidecar_settings.ensure_config(settings.RENDER_URL, "render", render_desired)
    except Exception:
        logger.debug(
            "Render runtime settings sync failed; continuing",
            extra={"event": "render_runtime_config_failed"},
            exc_info=True,
        )

    if settings.TTS_BACKEND != "wrapper":
        return True

    try:
        tts_result = await sidecar_settings.ensure_config(
            settings.TTS_URL, "tts_wrapper", tts_desired
        )
        if tts_result is None:
            if tts_desired:
                logger.debug(
                    "TTS wrapper runtime settings are pending until the sidecar is reachable",
                    extra={"event": "tts_runtime_config_pending", "saved_keys": sorted(tts_desired)},
                )
                return False
            return True
        return sidecar_settings.config_matches_desired(
            tts_result, "tts_wrapper", tts_desired
        )
    except Exception:
        logger.debug(
            "TTS wrapper runtime settings sync failed",
            extra={"event": "tts_runtime_config_failed", "saved_keys": sorted(tts_desired)},
            exc_info=True,
        )
        return not bool(tts_desired)


async def _refresh_log_level(settings: Settings, shutdown: asyncio.Event) -> None:
    while not shutdown.is_set():
        try:
            effective = runtime_settings.overlay(settings)
            apply_level(effective.LOG_LEVEL)
            apply_format(effective.LOG_FORMAT)
        except Exception:
            logger.exception("runtime log level refresh failed")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(shutdown.wait(), timeout=1)


def _maybe_run_retention_sweep(settings: Settings, last_sweep_day: str | None) -> str | None:
    """Run the retention sweep at most once per UTC day, at the configured
    hour. Returns the new value of ``last_sweep_day`` so the caller can
    persist the de-dup state across iterations.

    Stateless across restarts (re-runs if the worker bounces past the sweep
    hour without having run today); the operation is idempotent so a double
    sweep just emits two `retention_sweep_complete` log lines.
    """

    now = datetime.now(UTC)
    try:
        overlaid = runtime_settings.overlay(settings)
        due_day = (
            now.date()
            if now.hour >= overlaid.RETENTION_SWEEP_HOUR_UTC
            else now.date() - timedelta(days=1)
        ).isoformat()
        if last_sweep_day is not None and last_sweep_day >= due_day:
            return last_sweep_day
        # A feed's retention_days <= 0 means "keep forever": skip its automatic
        # episode purge. The wipe-all-on-zero contract (year-9999 cutoff) is reserved
        # for the explicit operator-initiated POST /api/v1/purge?older_than_days=0
        # &confirm=true, so the knob can't silently delete everything daily.
        with database.connection(overlaid.DATA_DIR) as conn:
            default_feed = feeds.get_default(conn)
            feed_windows = [
                (feed.id, feeds.effective(feed, default_feed).retention_days)
                for feed in feeds.list_feeds(conn)
            ]
        for feed_id, days in feed_windows:
            if days and days > 0:
                retention.purge_older_than(overlaid, older_than_days=days, feed_id=feed_id)
                retention.purge_expired_jobs(overlaid, older_than_days=days, feed_id=feed_id)
        retention.sweep_orphan_media(overlaid)
        database.prune_backups(
            overlaid.DATA_DIR, retention_days=overlaid.MIGRATION_BACKUP_RETENTION_DAYS
        )
        # TTS_CACHE_RETENTION_DAYS carries its bounds only in
        # RUNTIME_SETTING_BOUNDS (no Field constraint, so a stale env value
        # can't fail startup); clamp here so a misconfigured <=0 value can't
        # turn every sweep into "purge the whole tts_cache".
        retention_days = clamp_to_bounds(
            overlaid.TTS_CACHE_RETENTION_DAYS,
            RUNTIME_SETTING_BOUNDS["TTS_CACHE_RETENTION_DAYS"],
        )
        tts_cache.purge_older_than(overlaid.DATA_DIR, int(retention_days))
        with database.connection(settings.DATA_DIR) as conn:
            settings_store.set_(conn, _RETENTION_SWEEP_DAY_KEY, due_day)
    except Exception:
        logger.exception(
            "Retention sweep failed; will retry next iteration",
            extra={"event": "retention_sweep_failed"},
        )
        return last_sweep_day
    return due_day


def _maybe_run_update_check(settings: Settings) -> dict | None:
    """Run the daily update check; returns the ``update.available`` payload to send, if any."""

    try:
        with database.connection(settings.DATA_DIR) as conn:
            return update_check.run_tick(conn, settings)
    except Exception:
        logger.exception("Update check failed", extra={"event": "update_check_failed"})
        return None


async def _process_one(settings: Settings) -> bool:
    """Pick up and run one job. Returns True if a job was processed."""

    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        if jobs.count_queued(conn) == 0:
            return False
    finally:
        conn.close()
    # Apply runtime_settings DB overrides per job so Settings-UI edits
    # (LLM/feed/chunk/cleanup tunables) take effect on the next submission
    # without a worker restart -- the resolution chain the build plan promises.
    # A transient overlay read failure must not fail an otherwise-runnable job;
    # fall back to the env settings in that case.
    try:
        effective = runtime_settings.overlay(settings)
    except Exception:
        logger.exception(
            "runtime_settings overlay failed; running job on env settings",
            extra={"event": "overlay_failed"},
        )
        effective = settings
    if not await _sync_tts_config(effective):
        return False
    job = await _pickup_once(settings)
    if job is None:
        return False
    await pipeline.process_job(job, effective)
    return True


async def _start_m4b_build(settings: Settings) -> asyncio.Task[None] | None:
    """Claim the oldest queued audiobook build and run it as a task beside the job loop."""

    with database.connection(settings.DATA_DIR) as conn:
        book_id = m4b.claim_next(conn)
        if book_id is None:
            return None
        effective = runtime_settings.overlay_from_conn(settings, conn)
    return asyncio.create_task(m4b.build(effective, book_id))


def _log_m4b_result(task: asyncio.Task[None] | None) -> None:
    if task is not None and not task.cancelled() and task.exception() is not None:
        logger.error(
            "audiobook build task crashed",
            exc_info=task.exception(),
            extra={"event": "m4b_task_crashed"},
        )


async def _maybe_restart_idle_wrapper(settings: Settings) -> None:
    """Opportunistically restart a memory-heavy wrapper between jobs, instead
    of waiting for its own mid-job hard-limit restart. Runs only when the
    queue is empty so it can never delay a job that's waiting to run.

    This is best-effort maintenance, not part of a job's success path: every
    failure (wrapper unreachable, DB hiccup, lock still held so the wrapper
    503s) is swallowed and logged at debug rather than raised, so it can never
    affect the worker loop.
    """

    # Same overlay-with-fallback as _process_one: TTS_IDLE_RESTART_ENABLED,
    # TTS_BACKEND, TTS_URL, and TTS_HTTP_TIMEOUT_SECONDS are all in ALLOWED_KEYS
    # so an operator can flip them from the Settings UI mid-incident; reading
    # the frozen env `settings` here would make that a dead knob until the
    # worker restarts. A transient overlay read failure falls back to env
    # settings rather than skipping the check entirely.
    try:
        effective = runtime_settings.overlay(settings)
    except Exception:
        logger.debug(
            "runtime_settings overlay failed; checking idle restart on env settings",
            extra={"event": "tts_idle_restart_overlay_failed"},
            exc_info=True,
        )
        effective = settings

    if not effective.TTS_IDLE_RESTART_ENABLED or effective.TTS_BACKEND == "openai-api":
        return
    await _sync_tts_config(effective)
    try:
        conn = database.connect(database.db_path(effective.DATA_DIR))
        try:
            queued = jobs.count_queued(conn)
        finally:
            conn.close()
        if queued > 0:
            return
        # Uses TTS_REACHABILITY_PROBE_TIMEOUT with no retry (unlike the
        # per-chunk calls), so a wrapper that accepts the connection but never
        # answers can delay the next job's pickup by up to ~2x that probe
        # timeout (health GET + restart POST). Accepted as bounded rather than
        # adding a retry budget to an opportunistic, best-effort check.
        health = await tts.wrapper_health(effective)
        if not health.get("restart_recommended"):
            return
        await tts.request_wrapper_restart(effective)
        logger.info(
            "Idle wrapper restart requested",
            extra={"event": "tts_idle_restart_requested", "rss_mb": health.get("rss_mb")},
        )
    except Exception:
        logger.debug(
            "Idle wrapper restart check failed; skipping",
            extra={"event": "tts_idle_restart_check_failed"},
            exc_info=True,
        )


async def run() -> None:
    settings = get_settings()
    bootstrap(settings, process_label="worker")

    # Advisory only: logs dependency status and a warning if any are down, but
    # never blocks the worker from starting. Operators configure URLs/keys at
    # runtime via the UI; a job that needs a down dependency fails that stage.
    await reachability.run_all(settings)

    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_shutdown(signum: int) -> None:
        logger.info(
            "Worker shutdown signal",
            extra={"event": "worker_signal", "signum": signum},
        )
        shutdown.set()
        # Off the loop: a locked database must not delay the shutdown this starts.
        loop.run_in_executor(None, _note_stop_requested, settings.DATA_DIR)

    # Install signal handlers BEFORE crash recovery so a SIGTERM during a slow
    # migration or recovery isn't dispatched to the default handler.
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _request_shutdown, sig)

    await _crash_recovery(settings.DATA_DIR)

    # Its own daemon thread and event loop: nothing in it may exit the process or touch this loop.
    culvert_shutdown = threading.Event()
    culvert_thread = threading.Thread(
        target=culvert_lifecycle.culvert_loop,
        args=(settings, culvert_shutdown),
        name="culvert-lifecycle",
        daemon=True,
    )
    culvert_thread.start()

    poll_interval = settings.QUEUE_POLL_INTERVAL_SECONDS
    with database.connection(settings.DATA_DIR) as conn:
        last_sweep_day = settings_store.get(conn, _RETENTION_SWEEP_DAY_KEY)
    last_config_sync = 0.0
    next_update_check = 0.0
    log_refresh = asyncio.create_task(_refresh_log_level(settings, shutdown))
    m4b_task: asyncio.Task[None] | None = None
    try:
        while not shutdown.is_set():
            if m4b_task is None or m4b_task.done():
                _log_m4b_result(m4b_task)
                try:
                    m4b_task = await _start_m4b_build(settings)
                except Exception:
                    logger.exception("audiobook build could not start")
                    m4b_task = None
            # The sweep is sync (SQLite + file unlinks); run it in a worker thread
            # so a large purge doesn't block signal handling or the
            # ``shutdown.wait()`` that lets SIGTERM exit cleanly.
            last_sweep_day = await asyncio.to_thread(
                _maybe_run_retention_sweep, settings, last_sweep_day
            )
            if loop.time() >= next_update_check:
                next_update_check = loop.time() + _UPDATE_CHECK_RETRY_SECONDS
                notice = await asyncio.to_thread(_maybe_run_update_check, settings)
                if notice is not None:
                    # fire() schedules on the running loop, so it runs here, not in the thread.
                    try:
                        webhooks.fire(runtime_settings.overlay(settings), notice)
                    except Exception:
                        logger.exception("update webhook could not be sent")
            # Anything that escapes process_job (DB locked during pickup, OSError
            # on the data dir, ...) must not kill the worker. Log it and back off
            # one poll interval so we don't spin against a hard failure.
            try:
                processed = await _process_one(settings)
            except Exception:
                logger.exception(
                    "Worker iteration failed; backing off",
                    extra={"event": "worker_iteration_failed"},
                )
                processed = False
            if processed:
                await _maybe_restart_idle_wrapper(settings)
                last_config_sync = asyncio.get_running_loop().time()
                # Loop right back: a job may have arrived while we were working.
                continue
            loop_time = asyncio.get_running_loop().time()
            if loop_time - last_config_sync >= 30:
                try:
                    await _sync_tts_config(runtime_settings.overlay(settings))
                except Exception:
                    logger.exception("runtime sidecar settings refresh failed")
                last_config_sync = loop_time
            try:
                poll_interval = runtime_settings.overlay(settings).QUEUE_POLL_INTERVAL_SECONDS
            except Exception:
                logger.exception("runtime queue poll setting refresh failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(shutdown.wait(), timeout=poll_interval)
    finally:
        shutdown.set()
        culvert_shutdown.set()
        await asyncio.to_thread(culvert_lifecycle.stop_active)
        if m4b_task is not None:
            m4b_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await m4b_task
        log_refresh.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await log_refresh
        logger.info("Worker stopped", extra={"event": "worker_stopped"})


if __name__ == "__main__":
    asyncio.run(run())
