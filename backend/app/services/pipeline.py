"""Job processing pipeline orchestrator.

The full chain: extract -> cleanup -> summary -> chunk -> normalize ->
tts -> audio -> artwork -> chapters -> transcript -> finalize. Finalize upserts the
``episodes`` row that the RSS feed and ``/media/{id}.{mp3,jpg,vtt}``
handlers serve.

Conventions enforced here:
- Every stage writes its name to ``jobs.stage`` BEFORE doing any work, so the
  job-timeout path can report exactly which stage was running.
- Stage start/end/failure emit structured log records with ``job_id`` +
  ``episode_id`` stamped via contextvars.
- The whole job runs under a :class:`_Watchdog` that kills it when it STALLS,
  not when it has simply run a long time. Every heartbeat (a stage change, a
  finished chunk, a finished TTS attempt) pushes the deadline out by
  ``JOB_STALL_SECONDS``; an absolute ceiling of
  ``max(JOB_TIMEOUT_SECONDS, chunks * JOB_TIMEOUT_PER_CHUNK_SECONDS) *
  JOB_TIMEOUT_CEILING_MULTIPLIER`` is the backstop so a job that inches forward
  forever still cannot hold the single worker. The timeout handler reads the
  last persisted stage, works out which deadline fired, and writes a clear error.
"""

from __future__ import annotations

import asyncio
import glob
import logging
import math
import re
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.config import RUNTIME_SETTING_BOUNDS, Settings, clamp_to_bounds
from app.core import database
from app.core.paths import file_size_or_zero, media_dir
from app.core.timestamps import parse_iso
from app.services import (
    article_prep,
    artwork,
    asr_verify,
    audio,
    audio_analysis,
    books,
    chunker,
    cleanup_output,
    corrections,
    episodes,
    extraction,
    feeds,
    file_extraction,
    jobs,
    lexicon,
    llm,
    pronounce_convert,
    service_events,
    source_fallbacks_store,
    transcript,
    tts,
    tts_cache,
    tts_remote,
    voices,
    webhooks,
)
from app.services import (
    chapters as chapters_service,
)
from app.services import prompt as prompt_service
from app.services.atomic_write import write_bytes_atomic
from app.services.number_words import ONES as _ONES
from app.services.number_words import SCALES as _SCALES
from app.services.number_words import TENS as _TENS
from app.utils.logging import episode_id_ctx, job_id_ctx, stage_ctx

logger = logging.getLogger("app.services.pipeline")

# Upper bound on the cleaned-article text fed to the show-notes summary call.
# A topic-level blurb doesn't need the whole body; this bounds the input tokens
# while leaving typical articles (under the cap) summarized in full.
_SUMMARY_MAX_INPUT_CHARS = 16000
_ASR_LOG_WORDS = 25  # cap on divergent-run words per side in chunk QA logs


@contextmanager
def _job_context(job: jobs.Job):
    tokens = (
        job_id_ctx.set(job.id),
        episode_id_ctx.set(job.episode_id),
    )
    try:
        yield
    finally:
        episode_id_ctx.reset(tokens[1])
        job_id_ctx.reset(tokens[0])


@contextmanager
def _stage_context(stage_name: str):
    token = stage_ctx.set(stage_name)
    try:
        yield
    finally:
        stage_ctx.reset(token)


def effective_job_timeout(settings: Settings, chunk_count: int) -> float:
    """How long the job is *expected* to take: the base budget, or the
    chunk-scaled one when the document is large enough to need it. The watchdog
    multiplies this into an absolute ceiling; it is not a kill deadline."""

    return max(
        settings.JOB_TIMEOUT_SECONDS,
        chunk_count * settings.JOB_TIMEOUT_PER_CHUNK_SECONDS,
    )


def job_ceiling(settings: Settings, chunk_count: int) -> float:
    """Absolute seconds a job may run even while it keeps making progress."""

    return effective_job_timeout(settings, chunk_count) * settings.JOB_TIMEOUT_CEILING_MULTIPLIER


class _Watchdog:
    """Liveness deadline for one running job.

    Wall-clock budgets kill healthy work: a long document that is synthesizing
    steadily is indistinguishable from a hung one under a fixed timeout. This
    kills on *silence* instead. Every ``beat()`` -- a stage change, a finished
    chunk, a finished TTS attempt -- pushes the deadline out by ``stall_seconds``,
    bounded by ``ceiling_at`` so a job that inches forward forever still cannot
    hold the single worker indefinitely.

    ``beat()`` alone is callable from any thread, because the OCR fallback beats
    per page from inside ``asyncio.to_thread``. Everything else here is loop-only.
    """

    def __init__(
        self,
        cm: asyncio.Timeout,
        loop: asyncio.AbstractEventLoop,
        stall_seconds: float,
        started_at: float,
        ceiling_seconds: float,
    ) -> None:
        self._cm = cm
        self._loop = loop
        self._started_at = started_at
        self._armed = True
        self.stall_seconds = stall_seconds
        # Kept as seconds as well as an absolute deadline so the failure message
        # can quote the policy that was in force without recomputing it.
        self.ceiling_seconds = ceiling_seconds
        self.chunk_count = 0
        self.ceiling_at = started_at + ceiling_seconds
        self.last_beat = loop.time()
        self.beat()

    def beat(self) -> None:
        """Record progress and push the deadline out. A no-op once disarmed, so
        a late beat from a teardown path can't ``reschedule`` an exited CM."""

        if not self._armed:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not self._loop:
            # Re-entering on the loop re-checks _armed, which matters: a beat
            # handed over from a worker thread lands after the CM may have exited.
            self._loop.call_soon_threadsafe(self.beat)
            return
        self.last_beat = self._loop.time()
        self._cm.reschedule(min(self.last_beat + self.stall_seconds, self.ceiling_at))

    def set_ceiling(self, ceiling_seconds: float, chunk_count: int) -> None:
        """Move the backstop once the chunk count makes the estimate real."""

        self.ceiling_seconds = ceiling_seconds
        self.chunk_count = chunk_count
        self.ceiling_at = self._started_at + ceiling_seconds
        self.beat()

    def disarm(self) -> None:
        self._armed = False

    def stalled(self) -> bool:
        """Whether the stall window fired rather than the ceiling. Derived from
        which deadline was binding at the last beat rather than from a clock
        read, so the answer can't drift with how slow the failure path is."""

        return self.last_beat + self.stall_seconds <= self.ceiling_at


# Set for the duration of one ``process_job``. A contextvar rather than a
# parameter because the beat sites (``_set_stage``, ``_set_progress``, the TTS
# regen loop) sit several frames deep behind call signatures that have no
# business carrying it.
_watchdog_ctx: ContextVar[_Watchdog | None] = ContextVar("pipeline_watchdog", default=None)


@dataclass
class _SynthesisLog:
    """What the synthesis calls of one TTS stage run did, for the status outcome."""

    synthesized: int = 0
    error: Exception | None = None


_synthesis_log_ctx: ContextVar[_SynthesisLog | None] = ContextVar(
    "pipeline_synthesis_log", default=None
)


async def _synthesize(**kwargs: Any) -> tts.GenerateResult:
    """``tts.generate_chunk_with_retry`` that notes its outcome in the stage's log."""

    log = _synthesis_log_ctx.get()
    try:
        result = await tts.generate_chunk_with_retry(**kwargs)
    except Exception as exc:
        if log is not None:
            log.error = exc
        raise
    if log is not None:
        log.synthesized += 1
    return result


async def _record_synthesis(settings: Settings, log: _SynthesisLog) -> None:
    """One outcome per stage run; nothing when no chunk reached the TTS backend."""

    if log.error is not None:
        await service_events.record_off_loop(
            settings.DATA_DIR, service_events.KIND_TTS, success=False, error=log.error
        )
    elif log.synthesized:
        await service_events.record_off_loop(
            settings.DATA_DIR, service_events.KIND_TTS, success=True
        )


async def _stage_tts_observed(
    job: jobs.Job, narrations: list[str], settings: Settings, chunks: list[str]
) -> list[tts.GenerateResult]:
    log = _SynthesisLog()
    token = _synthesis_log_ctx.set(log)
    try:
        results = await _stage_tts(job, narrations, settings, source_chunks=chunks)
    except Exception:
        await _record_synthesis(settings, log)
        raise
    finally:
        _synthesis_log_ctx.reset(token)
    await _record_synthesis(settings, log)
    return results


def _beat() -> None:
    """Tell the running job's watchdog that progress happened. Safe to call from
    a worker thread, so stages can hand it to blocking code they run off-loop."""

    watchdog = _watchdog_ctx.get()
    if watchdog is not None:
        watchdog.beat()


class JobCancelledError(Exception):
    """Raised mid-run when the operator flips a job's status to 'cancelled'. The worker
    catches it and leaves the row cancelled instead of finalizing a failure."""


class TTSUnresolvedAbortError(Exception):
    """Its message is shown to the user as the job error."""


def _load_job(job_id: str, settings: Settings) -> jobs.Job | None:
    """Read one job row on its own short-lived connection."""

    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        return jobs.get_job(conn, job_id)
    finally:
        conn.close()


def _raise_if_cancelled(job_id: str, settings: Settings) -> None:
    """Raise JobCancelledError if the operator cancelled this job. Best-effort: any read
    error is swallowed so a transient DB hiccup never aborts a running job."""

    try:
        job = _load_job(job_id, settings)
    except Exception:
        return
    if job is not None and job.status == "cancelled":
        raise JobCancelledError


async def process_job(job: jobs.Job, settings: Settings) -> None:
    """Run the configured pipeline stages against ``job``.

    On any failure write ``stage`` + ``error`` and set status=failed. On a
    watchdog kill report the last persisted stage plus which deadline fired.

    The job runs under a :class:`_Watchdog`: it dies after ``JOB_STALL_SECONDS``
    with no heartbeat, or on hitting the absolute ceiling, whichever comes first.
    """

    stall = settings.JOB_STALL_SECONDS
    # None only if the stall window elapses inside ``asyncio.timeout.__aenter__``,
    # before the body can build one -- reachable with a very small stall setting.
    watchdog: _Watchdog | None = None

    with _job_context(job):
        start_log_extra: dict[str, Any] = {"event": "pipeline_start"}
        # A malformed created_at drops the field rather than break the pipeline.
        queued_at = parse_iso(job.created_at)
        if queued_at is not None:
            start_log_extra["queue_wait_seconds"] = (datetime.now(UTC) - queued_at).total_seconds()
        logger.info("Pipeline starting", extra=start_log_extra)
        terminal_event = "episode.processed"
        try:
            loop = asyncio.get_running_loop()

            def _rescale(chunk_count: int) -> None:
                seconds = job_ceiling(settings, chunk_count)
                watchdog.set_ceiling(seconds, chunk_count)
                logger.info(
                    "Job watchdog armed for chunk count",
                    extra={
                        "event": "job_watchdog_armed",
                        "chunk_count": chunk_count,
                        "stall_seconds": stall,
                        "ceiling_seconds": seconds,
                    },
                )

            async with asyncio.timeout(stall) as cm:
                watchdog = _Watchdog(cm, loop, stall, loop.time(), job_ceiling(settings, 0))
                token = _watchdog_ctx.set(watchdog)
                try:
                    await _run_stages(job, settings, on_chunk_count=_rescale)
                finally:
                    # Disarm before the CM exits so nothing can reschedule a dead
                    # deadline on the way out.
                    watchdog.disarm()
                    _watchdog_ctx.reset(token)
        except JobCancelledError:
            # Operator cancelled mid-run; jobs.mark_cancelled already set the status.
            # Don't finalize a failure and don't fire a terminal webhook -- just stop.
            logger.info("Pipeline cancelled", extra={"event": "pipeline_cancelled"})
            return
        except TimeoutError:
            terminal_event = "episode.failed"
            ceiling = watchdog.ceiling_seconds if watchdog else job_ceiling(settings, 0)
            chunks = watchdog.chunk_count if watchdog else 0
            # A watchdog that never got built means the timeout fired before the
            # first beat, which is the stall window by definition.
            stalled = watchdog is None or watchdog.stalled()
            if stalled:
                error_template = (
                    f"job made no progress for {stall:.0f}s "
                    f"(JOB_STALL_SECONDS={stall}) during stage {{stage}}"
                )
            else:
                error_template = (
                    f"job exceeded its ceiling of {ceiling:.0f}s "
                    f"({chunks} chunks) while still progressing, during stage {{stage}}"
                )
            _finalize_failure(
                job.id,
                settings,
                error_template=error_template,
                log_message="Pipeline stalled" if stalled else "Pipeline hit its ceiling",
                log_event="pipeline_timeout",
                log_level=logging.WARNING,
                extra_log_fields={
                    "kill_reason": "stall" if stalled else "ceiling",
                    "stall_seconds": stall,
                    "ceiling_seconds": ceiling,
                    "chunk_count": chunks,
                },
            )
        except Exception as exc:
            terminal_event = "episode.failed"
            _finalize_failure(
                job.id,
                settings,
                error_template=str(exc),
                log_message="Pipeline failed",
                log_event="pipeline_failed",
                log_level=logging.ERROR,
                with_exc_info=True,
            )
        else:
            logger.info("Pipeline finished", extra={"event": "pipeline_done"})
        # Fire-and-forget terminal webhook (no-op when WEBHOOK_URL is unset).
        _fire_webhook(terminal_event, job.id, settings)


def _finalize_failure(
    job_id: str,
    settings: Settings,
    *,
    error_template: str,
    log_message: str,
    log_event: str,
    log_level: int,
    with_exc_info: bool = False,
    extra_log_fields: dict[str, Any] | None = None,
) -> None:
    """Shared exit path for both the timeout and generic-exception branches.

    Reads the last persisted stage (or "unknown"), writes the failure row, and
    emits the structured log line. Wraps the DB write in try/except so a
    secondary failure (locked DB, disk full) can't mask the original.
    """

    try:
        last_stage = _last_stage(job_id, settings) or "unknown"
    except Exception:
        last_stage = "unknown"
        logger.exception(
            "Failed to read last stage during error finalization",
            extra={"event": "finalize_read_failed"},
        )

    # Use ``str.replace`` instead of ``str.format`` so user-controlled
    # exception text (ffmpeg stderr, JSON bodies, sentence previews) that
    # contains literal ``{`` or ``}`` doesn't trigger a secondary KeyError
    # inside the failure handler and leave the job stuck in 'processing'.
    error_message = error_template.replace("{stage}", last_stage)
    try:
        _persist_failure(job_id, stage=last_stage, error=error_message, settings=settings)
    except Exception:
        logger.exception(
            "Failed to persist job failure",
            extra={"event": "finalize_persist_failed", "stage": last_stage},
        )

    fields = {"event": log_event, "stage": last_stage}
    if extra_log_fields:
        fields.update(extra_log_fields)
    logger.log(log_level, log_message, extra=fields, exc_info=with_exc_info)


def _fire_webhook(event: str, job_id: str, settings: Settings) -> None:
    """Build + schedule the terminal episode webhook. Best-effort: a webhook problem
    never propagates into job processing. No-op when ``WEBHOOK_URL`` is unset."""

    if not settings.WEBHOOK_URL.strip():
        return
    try:
        conn = database.connect(database.db_path(settings.DATA_DIR))
        try:
            job = jobs.get_job(conn, job_id)
            episode = episodes.get_by_id(conn, job.episode_id) if job else None
            feed_id = ((episode.feed_id if episode else None) or job.feed_id) if job else None
            feed = feeds.get(conn, feed_id) if feed_id else None
            voice_label = None
            if job is not None:
                # Prefer the episode's voice snapshot; on failure (no episode)
                # resolve the voice the job would have used from its slot.
                voice_label = (
                    episode.voice_label if episode and episode.voice_label else None
                ) or voices.label_for(conn, job.voice_id)
        finally:
            conn.close()
        if job is not None:
            webhooks.fire(
                settings,
                webhooks.build_payload(event, job, episode, voice_label=voice_label, feed=feed),
            )
    except Exception:
        logger.warning(
            "Failed to build episode webhook",
            extra={"event": "webhook_build_failed"},
            exc_info=True,
        )


async def _run_stages(
    job: jobs.Job,
    settings: Settings,
    *,
    on_chunk_count: Callable[[int], None] | None = None,
) -> None:
    """Run the stages in order: extract -> cleanup -> summary -> chunk ->
    normalize -> tts -> audio -> artwork -> transcript -> finalize (finalize
    inserts/updates the episodes row).

    Chunking splits the *cleaned* text and normalization then runs per chunk
    (2e), so the transcript can show the original text while TTS speaks the
    respelled narration, 1:1 by construction.

    ``on_chunk_count`` is invoked with the chunk count right after chunking so
    the caller can rescale the job timeout before the LLM-per-chunk normalize
    and (longest) TTS stages run."""

    publication_token = uuid.uuid4().hex
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        previous = episodes.get_by_id(conn, job.episode_id)
    finally:
        conn.close()
    expected_token = previous.generation_token if previous else None
    create_episode = previous is None
    chapter = None
    is_chapter_job = file_extraction.SourceRef.parse(job.url, job.episode_id).chapter is not None
    if is_chapter_job:
        conn = database.connect(database.db_path(settings.DATA_DIR))
        try:
            chapter = books.chapter_for_episode(conn, job.episode_id)
        finally:
            conn.close()
    staged_paths = [
        media_dir(settings) / f"{job.episode_id}.{publication_token}.mp3",
        media_dir(settings) / f"{job.episode_id}.{publication_token}.jpg",
    ]
    published = False
    try:
        extraction_result = await _run_stage(
            "extract", lambda: _stage_extract(job, settings), job.id, settings
        )
        short_chapter = is_chapter_job and len(extraction_result.markdown) < settings.MIN_CLEANUP_CHARS
        if short_chapter:
            # Models answer conversationally when handed a few words; use the
            # deterministic strip the cleanup fallback uses instead.
            cleaned = (
                article_prep.strip_boilerplate(extraction_result.markdown)
                or extraction_result.markdown
            )
            logger.info(
                "Short chapter, skipping LLM cleanup",
                extra={
                    "event": "cleanup_skipped_short_chapter",
                    "input_chars": len(extraction_result.markdown),
                },
            )
        else:
            cleaned = await _run_stage(
                "cleanup",
                lambda: _stage_cleanup(job.id, extraction_result.markdown, settings),
                job.id,
                settings,
            )
        intro = _intro_read_line(extraction_result.metadata, settings)
        if intro:
            cleaned = _strip_title_echo(
                cleaned, _coerce_str(extraction_result.metadata.get("title"))
            )
            cleaned = f"{intro}\n\n{cleaned}"
        summary = None
        if not short_chapter:
            summary = await _run_stage(
                "summary",
                lambda: _stage_summary(cleaned, settings),
                job.id,
                settings,
            )
        chunks = await _run_stage(
            "chunk",
            lambda: _stage_chunk(cleaned, settings),
            job.id,
            settings,
        )
        # Rescale the job timeout now that the workload (chunk count) is known, before
        # the per-chunk normalize and TTS stages -- the longest stages -- begin.
        if on_chunk_count is not None:
            on_chunk_count(len(chunks))
        narrations = await _run_stage(
            "normalize",
            lambda: _stage_normalize(job, chunks, settings),
            job.id,
            settings,
        )

        chunk_results = await _run_stage(
            "tts",
            lambda: _stage_tts_observed(job, narrations, settings, chunks),
            job.id,
            settings,
        )
        audio_result, chunk_durations = await _run_stage(
            "audio",
            lambda: _stage_audio(job, chunk_results, publication_token, settings),
            job.id,
            settings,
        )
        artwork_result = await _run_stage(
            "artwork",
            lambda: _stage_artwork(
                job, extraction_result.metadata, publication_token, settings, chapter
            ),
            job.id,
            settings,
        )
        # Embed the episode cover into the MP3 so players that read only embedded art
        # (Pocket Casts) show per-episode artwork -- they ignore the feed's itunes:image.
        # Only for episodes with their OWN art; a None result means we fell back to feed art,
        # which those players already display correctly, so embedding would just bloat the file.
        if artwork_result is not None:
            _embed_episode_cover(audio_result.mp3_path, artwork_result.embed_jpg_bytes)
        chapters_json = await _run_stage(
            "chapters",
            lambda: _stage_chapters(
                chunks,
                chunk_durations,
                audio_result.duration_secs,
                audio_result.mp3_path,
                settings,
            ),
            job.id,
            settings,
        )
        vtt = await _run_stage(
            "transcript",
            lambda: _stage_transcript(chunks, chunk_durations, settings),
            job.id,
            settings,
        )
        await _run_stage(
            "finalize",
            lambda: _stage_finalize(
                job,
                metadata=extraction_result.metadata,
                audio_result=audio_result,
                artwork_result=artwork_result,
                vtt=vtt,
                summary=summary,
                cleaned_text=cleaned,
                chapters_json=chapters_json,
                publication_token=publication_token,
                expected_token=expected_token,
                create_episode=create_episode,
                chapter=chapter,
                settings=settings,
            ),
            job.id,
            settings,
        )
        published = True
    finally:
        if not published:
            conn = database.connect(database.db_path(settings.DATA_DIR))
            try:
                committed = episodes.generation(conn, job.episode_id, publication_token)
            finally:
                conn.close()
            if committed is None:
                audio.remove_quietly(*staged_paths)
            _remove_chunk_wavs(settings, job.episode_id)


def _remove_chunk_wavs(settings: Settings, episode_id: str) -> None:
    """Delete the per-chunk WAVs and pitch sidecars a TTS stage left behind.
    Safe by name only because the worker runs one job at a time."""

    pattern = re.compile(rf"{re.escape(episode_id)}_chunk_\d+\.wav(\.pitchbest)?")
    try:
        candidates = list(media_dir(settings).glob(f"{glob.escape(episode_id)}_chunk_*"))
    except OSError:
        return
    audio.remove_quietly(*(p for p in candidates if pattern.fullmatch(p.name)))


async def _run_stage(
    name: str,
    body: Callable[[], Awaitable[Any]],
    job_id: str,
    settings: Settings,
) -> Any:
    """Run ``body`` as the named stage, persisting ``stage=name`` first and
    emitting stage_start / stage_end structured logs."""

    _set_stage(job_id, name, settings)
    # Cancel checkpoint at every stage boundary: an operator cancel between stages aborts
    # here before the stage runs, without logging it as a stage failure.
    _raise_if_cancelled(job_id, settings)
    with _stage_context(name):
        started = time.perf_counter()
        logger.info("Stage start", extra={"event": "stage_start"})
        try:
            result = await body()
        except JobCancelledError:
            raise  # an operator cancel mid-stage is not a stage failure
        except BaseException:
            # BaseException covers asyncio.CancelledError (timeout) so the
            # stage_failed log fires for cancelled stages too.
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.exception(
                "Stage failed",
                extra={"event": "stage_failed", "duration_ms": duration_ms},
            )
            raise
        duration_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "Stage end",
            extra={"event": "stage_end", "duration_ms": duration_ms},
        )
        return result


# Quote/dash variants that differ between the extraction metadata title and the
# cleaned body (curly vs straight), which would otherwise defeat the comparison.
_TITLE_PUNCT = str.maketrans(
    {"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u2014": "-", "\u2013": "-"}
)


def _title_key(text: str) -> str:
    """Comparison form of a title: case, spacing, edge punctuation and markdown markers ignored."""

    flat = " ".join(text.translate(_TITLE_PUNCT).split()).casefold()
    return flat.strip(" .:;,-!?\"'#*_|>")


_TITLE_SEPARATORS = re.compile(r": | \| | [-\u2013\u2014] ")
_TITLE_ENUMERATOR = re.compile(r"^(?:chapter\s+)?\d+[.):]?\s+", re.IGNORECASE)
# Title separators plus the space after a sentence period; captured so kept text rebuilds verbatim.
_HEADING_PARTS = re.compile(rf"({_TITLE_SEPARATORS.pattern}|(?<=\.) )")


def _title_echo_keys(title: str) -> set[str]:
    """Keys a body heading may match: the title, its segments, each minus a chapter number."""

    full = _title_key(title)
    keys = {_title_key(p) for p in _TITLE_SEPARATORS.split(title)} | {full}
    keys |= {_TITLE_ENUMERATOR.sub("", k) for k in keys}
    return {k for k in keys if len(k) >= 4 or (k and k == full)}


def _is_title_key(key: str, title_keys: set[str]) -> bool:
    return any(key == tk or SequenceMatcher(None, key, tk).ratio() >= 0.9 for tk in title_keys)


def _drop_echo_parts(line: str, title_keys: set[str]) -> str:
    """The line minus its title-echo parts; "" when every part echoes."""

    pieces = _HEADING_PARTS.split(line)
    pairs = list(zip(["", *pieces[1::2]], pieces[0::2], strict=True))
    echo = [_is_title_key(_title_key(part), title_keys) for _, part in pairs]
    if not any(echo):
        return line
    kept = [pair for pair, e in zip(pairs, echo, strict=True) if not e and pair[1].strip()]
    return (kept[0][1] + "".join(sep + part for sep, part in kept[1:])).strip(" \t*_") if kept else ""


def _strip_title_echo(cleaned: str, title: str | None) -> str:
    """Drop leading heading-shaped lines that repeat the headline; a paragraph that merely
    starts with it stays."""

    if not title:
        return cleaned
    title_keys = _title_echo_keys(title)
    if not title_keys:
        return cleaned
    longest = max(len(k) for k in title_keys)
    lines = cleaned.split("\n")
    edits: dict[int, str] = {}
    seen = 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        seen += 1
        key = _title_key(line)
        if seen > 5 or len(key) > longest * 2:
            break
        if _is_title_key(key, title_keys):
            edits[i] = ""
            continue
        new = _drop_echo_parts(line, title_keys)
        if new != line:
            edits[i] = new
    if not edits:
        return cleaned
    out: list[str] = []
    after_echo = False
    for i, line in enumerate(lines):
        if i in edits:
            line = edits[i]
            if not line:
                after_echo = True
                continue
        # Drop blanks that would stack or lead once an echo line is gone.
        elif after_echo and not line.strip() and (not out or not out[-1].strip()):
            continue
        after_echo = False
        out.append(line)
    return "\n".join(out).strip() or cleaned


def _intro_read_line(metadata: dict[str, Any] | None, settings: Settings) -> str | None:
    """The "{title}. By {author}." opener (3a), or None when disabled or the
    extraction carried no title. The author clause is omitted when absent, and
    a title already ending in terminal punctuation gets no extra period."""

    if not settings.INTRO_READ_ENABLED:
        return None
    metadata = metadata or {}
    title = str(metadata.get("title") or "").strip()
    if not title:
        return None
    if title[-1] not in ".!?":
        title += "."
    author = str(metadata.get("author") or "").strip()
    return f"{title} By {author}." if author else title


async def _stage_extract(job: jobs.Job, settings: Settings) -> extraction.ExtractionResult:
    # Uploaded documents carry a synthetic ``upload://`` source: read and parse the
    # stored file instead of fetching a URL. Everything downstream is identical.
    if file_extraction.is_upload_source(job.url):
        return await file_extraction.extract_file(job, settings, beat=_beat)
    # Build the effective paywall-fallback registry (operator rules over built-ins, plus
    # a global-default catch-all) so extraction routes known paywall hosts through the
    # configured bypass. Shared with the /source-fallbacks/test endpoint.
    registry = source_fallbacks_store.load_registry(settings)
    result = await extraction.extract(job.url, settings, registry)
    logger.info(
        "Extraction succeeded",
        extra={
            "event": "extract_complete",
            "markdown_chars": len(result.markdown),
            "has_title": "title" in result.metadata,
        },
    )
    return result


class CleanupTooShortError(Exception):
    """LLM cleanup output came back below ``MIN_CLEANUP_CHARS``.

    Distinct from a generic ValueError so the pipeline's outer error handler
    can classify the failure as cleanup-specific and any future broad
    ``except ValueError`` doesn't accidentally swallow it.
    """


# Residual markdown ATX heading markers (``### ``) the LLM occasionally leaves
# despite the plain-text prompt; the TTS would otherwise read the hashes aloud.
_HEADING_MARKER_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")


def _strip_heading_markers(text: str) -> str:
    """Drop leading markdown heading hashes, keeping the heading text."""

    return _HEADING_MARKER_RE.sub("", text)


# Month abbreviations expanded only in date context (followed by a day/year
# number) so plain "Jan"/"Mar"/"Aug" used as names are left untouched. February
# resolves to its corrected pronunciation via the corrections dictionary.
_DATE_MONTHS = {
    "Jan": "January",
    "Feb": "February",
    "Mar": "March",
    "Apr": "April",
    "Jun": "June",
    "Jul": "July",
    "Aug": "August",
    "Sept": "September",
    "Sep": "September",
    "Oct": "October",
    "Nov": "November",
    "Dec": "December",
}
# Longest alternatives first so "Sept" wins over "Sep"; optional trailing period
# is consumed; lookahead requires whitespace then a digit (the date's day/year).
_DATE_MONTH_RE = re.compile(
    r"\b(" + "|".join(sorted(_DATE_MONTHS, key=len, reverse=True)) + r")\.?(?=\s+\d)"
)


def _normalize_date_months(text: str) -> str:
    """Expand a month abbreviation to its full name when it heads a date.

    "Jan 15 2026" -> "January 15 2026"; "Feb. 3" -> "February 3". A bare
    abbreviation not followed by a number (often a name) is left as-is.
    """

    return _DATE_MONTH_RE.sub(lambda m: _DATE_MONTHS[m.group(1)], text)


# Grouped thousands (1,234 / 1,234,567) and decimals (3.14, 1,234.56): two number
# shapes the engine reliably garbles. One token must carry a comma group or a
# decimal point to match -- bare integers (15, 2026), unit-attached numbers
# (500m), versions (1.2.3), and code-glued digits (x86, startup_32) are
# deliberately left to the LLM prompt because they are context-dependent (a year
# reads "twenty twenty-six", an emergency number reads "nine one one"). The
# (?<![\w.,]) lookbehind keeps this off identifiers and the middle of a dotted
# version string or IP address. The trailing (?!\.\d|[,\w]) rejects only a
# number glued to a following digit via "." or "," or to a word char (so
# "1.2.3" and "x86" stay untouched) while still matching a number that ends a
# sentence ("the cost was 1,234.56." -> spelled).
_SPELLABLE_NUMBER_RE = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)(?!\.\d|[,\w])"
)

# Money with a currency symbol and an optional magnitude suffix (k/m/b/t). The
# leading symbol is what disambiguates the suffix from a unit -- "$500m" is
# "five hundred million dollars" while a bare "500m north" stays meters (left to
# the LLM prompt). Trailing (?!\w) keeps "$500kg" out (k then g) so a mis-suffixed
# token falls through untouched rather than being read wrong.
# The magnitude may be glued as a single letter ("$3M") or written as a word
# after a space ("$3 million"). The word branch needs (?!\w) so "$3 millionaire"
# expands only the "$3" and leaves the noun alone.
_CURRENCY_RE = re.compile(
    r"(?<!\w)([$€£])\s?(\d{1,3}(?:,\d{3})*(?:\.\d+)?)"
    r"(?:([kKmMbBtT])|\s+((?i:thousand|million|billion|trillion)))?(?!\w)"
)
_CURRENCY_WORDS = {"$": "dollars", "€": "euros", "£": "pounds"}
_MAGNITUDE_WORDS = {"k": "thousand", "m": "million", "b": "billion", "t": "trillion"}


# Self-contained integer-to-words (num2words is LGPL, outside the project's
# license allow-list). Covers up to quintillions; beyond the scale table we fall
# back to digit-by-digit, which is never wrong.
def _three_to_words(n: int) -> list[str]:
    """Words for 0..999 (empty list for 0, so callers can skip empty groups)."""

    words: list[str] = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        words += [_ONES[hundreds], "hundred"]
    if rest < 20:
        if rest:
            words.append(_ONES[rest])
    else:
        tens, ones = divmod(rest, 10)
        words.append(_TENS[tens] if not ones else f"{_TENS[tens]}-{_ONES[ones]}")
    return words


def _int_to_words(n: int) -> str | None:
    """Cardinal spelling of a non-negative int, or None if past the scale table."""

    if n == 0:
        return "zero"
    groups: list[int] = []
    while n > 0:
        n, rem = divmod(n, 1000)
        groups.append(rem)
    if len(groups) > len(_SCALES):
        return None
    words: list[str] = []
    for i in range(len(groups) - 1, -1, -1):
        if groups[i]:
            words += _three_to_words(groups[i])
            if i:
                words.append(_SCALES[i])
    return " ".join(words)


def _digits_to_words(digits: str) -> str:
    return " ".join(_ONES[int(d)] for d in digits)


def _spell_number(token: str) -> str:
    """Spell one grouped/decimal number. Fractions read digit-by-digit so
    trailing zeros survive ("2.0" -> "two point zero", not "two")."""

    if "." in token:
        integer, fraction = token.replace(",", "").split(".")
        whole = _int_to_words(int(integer)) or _digits_to_words(integer)
        return f"{whole} point {_digits_to_words(fraction)}"
    integer = token.replace(",", "")
    return _int_to_words(int(integer)) or _digits_to_words(integer)


def _normalize_currency(text: str) -> str:
    """Expand currency amounts, including magnitude suffixes, into spoken words.

    "$500k" -> "five hundred thousand dollars", "$3.5M" -> "three point five
    million dollars", "$1,200" -> "one thousand two hundred dollars". Reuses
    ``_spell_number`` for the numeric part. Runs before ``_normalize_numbers`` so
    the digits are already words by the time the bare-number pass looks at them.
    """

    def repl(match: re.Match[str]) -> str:
        symbol, number = match.group(1), match.group(2)
        mag_letter, mag_word = match.group(3), match.group(4)
        words = _spell_number(number)
        if mag_letter:
            words = f"{words} {_MAGNITUDE_WORDS[mag_letter.lower()]}"
        elif mag_word:
            words = f"{words} {mag_word.lower()}"
        return f"{words} {_CURRENCY_WORDS[symbol]}"

    return _CURRENCY_RE.sub(repl, text)


def _normalize_numbers(text: str) -> str:
    """Spell grouped-thousand and decimal numbers the LLM left as digits.

    "1,234,567" -> "one million two hundred thirty-four thousand five hundred
    sixty-seven"; "3.14" -> "three point one four". Narrow on purpose: see the
    regex comment for why bare integers and code-glued digits are excluded.
    """

    return _SPELLABLE_NUMBER_RE.sub(lambda m: _spell_number(m.group(1)), text)


# snake_case / __dunder code identifiers the LLM/corrections didn't rewrite, read
# as spaced words so the engine doesn't hallucinate on the underscores. Dotted file
# tokens (node.js, head64.c) are deliberately left to the LLM cleanup rule
# ("file or command names become plain spoken language") and explicit seed rows
# -- a generic word.ext transform here mis-speaks framework names and TLDs.
_SNAKE_IDENTIFIER_RE = re.compile(r"(?<![\w-])_*([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![\w-])")


def _normalize_identifiers(text: str) -> str:
    """Expand leftover snake_case code identifiers into spaced spoken words.

    "startup_32" -> "startup 32", "__startup_64" -> "startup 64",
    "reset_early_page_tables" -> "reset early page tables". Runs after the
    corrections dictionary so explicit pronunciations (e.g. "ttyS0" -> "T T Y S
    0") win first and this only mops up identifiers no rule covered.
    """

    return _SNAKE_IDENTIFIER_RE.sub(lambda m: m.group(1).replace("_", " "), text)


# Inline-code leftovers the LLM keeps on code-dense articles despite the prompt:
# backtick fences, empty call-parens after a name ("smp init()"), and hex
# literals. A hex address read digit-by-digit is unintelligible noise, so it is
# replaced with a short spoken phrase rather than spelled out.
_HEX_LITERAL_RE = re.compile(r"\b0x[0-9A-Fa-f]+\b")
_EMPTY_CALL_PARENS_RE = re.compile(r"(?<=\w)\(\)")


def _strip_code_artifacts(text: str) -> str:
    """Remove inline-code noise the engine can't voice: backticks, ``()`` call
    syntax, and hex literals (replaced with a spoken phrase)."""

    text = text.replace("`", "")
    text = _HEX_LITERAL_RE.sub("a hexadecimal value", text)
    return _EMPTY_CALL_PARENS_RE.sub("", text)


# A numeric range written with a dash reads as "to" ("2017-2021" -> "2017 to
# 2021", "pages 10-12" -> "pages 10 to 12"). Matches a run of two-or-more numbers
# joined by hyphen/en-dash/em-dash; the replacement only fires for an exact PAIR
# so ISO dates ("2024-01-15") and dashed phone chains ("1-800-555-1234") -- three
# or more numbers -- are left untouched. Word boundaries keep it off hyphenated
# words (no digits) and code identifiers. Years the LLM already spelled to words
# are handled by the cleanup prompt, not here; this is the digit-form backstop.
_RANGE_DASH = "\\s*[-\u2013\u2014]\\s*"  # hyphen, en dash (U+2013), em dash (U+2014)
_NUM = r"\d{1,4}(?:,\d{3})*(?:\.\d+)?"
_RANGE_CHAIN_RE = re.compile(rf"(?<![\w.])({_NUM}(?:{_RANGE_DASH}{_NUM})+)(?![\w.])")
_RANGE_SPLIT_RE = re.compile(_RANGE_DASH)


def _normalize_ranges(text: str) -> str:
    """Replace a numeric ``A-B`` range with ``A to B`` (digit forms only).

    Only a two-number pair is treated as a range; longer dash-number chains
    (dates, phone numbers) are left unchanged.
    """

    def repl(match: re.Match[str]) -> str:
        parts = _RANGE_SPLIT_RE.split(match.group(1))
        if len(parts) != 2:
            return match.group(0)
        return f"{parts[0]} to {parts[1]}"

    return _RANGE_CHAIN_RE.sub(repl, text)


# Dotted acronyms ("A.I.", "U.S.", "U.S.A.") -- the engine reads each period as a
# pause ("A <pause> I"), so collapse the dots to spaced letters it voices cleanly.
# Uppercase-only (so "e.g."/"i.e." and decimals are untouched); needs 2+ letter-dot
# pairs so a lone "A." (sentence) doesn't match.
_DOTTED_ACRONYM_RE = re.compile(r"(?:[A-Z]\.){2,}")


def _normalize_dotted_acronyms(text: str) -> str:
    """Turn "A.I." into "A I" so the engine doesn't pause on the periods."""

    return _DOTTED_ACRONYM_RE.sub(lambda m: " ".join(ch for ch in m.group(0) if ch.isalpha()), text)


# Two-letter US state codes -> full names, expanded only in clear state context
# so the engine says "Illinois" instead of spelling "I L".
_US_STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
# Codes whose UPPERCASE form is a common non-state word/abbreviation in prose
# (OK=okay, OR=or, ID=identification, AR=augmented reality, VA=Veterans Affairs,
# PA=public address, MA=Master of Arts, MS=Master of Science/Ms., LA=Los Angeles).
# These never take the city-comma form; they expand only inside a "City, ST ZIP"
# address, where the ZIP removes the ambiguity. (Codes that collide only in their
# rarely-uppercased forms -- "in", "oh", "de facto" -- are left in the city form,
# since real prose writes those lowercase.)
_STATE_AMBIGUOUS = {"OK", "OR", "ID", "AR", "VA", "PA", "MA", "MS", "LA"}
# City context: a Title-case city word ends in a lowercase letter, so requiring a
# lowercase letter immediately before the comma excludes all-caps tokens (SQL,
# acronyms, "JOIN, NY"). The comma+space is captured and re-emitted; trailing
# sentence punctuation is left in place (lookahead, not consumed). Ambiguous codes
# are excluded here.
_US_STATE_CITY_RE = re.compile(
    r"(?<=[a-z])(,\s+)("
    + "|".join(c for c in _US_STATES if c not in _STATE_AMBIGUOUS)
    + r")(?=[\s.,;:!?)\]]|$)"
)
# Address context: "..., ST 60601" -- a comma-anchored state code on the same line
# directly before a 5-digit ZIP (+4 optional). The comma anchor keeps a bare
# "<CODE> 12345" quantity from expanding; same-line ([ \t], not \s) avoids merging
# across a line break. Every code (including the ambiguous ones) expands here.
_US_STATE_ZIP_RE = re.compile(r"(,\s+)(" + "|".join(_US_STATES) + r")[ \t]+(?=\d{5}(?:-\d{4})?\b)")


def _normalize_us_states(text: str) -> str:
    """Expand a two-letter US state code to its full name in state context only:
    after a city + comma ("Chicago, IL" -> "Chicago, Illinois") or inside a
    "City, ST ZIP" address ("Tulsa, OK 74103" -> "Tulsa, Oklahoma 74103"). The
    lowercase-before-comma guard, case-sensitive uppercase codes, and the
    ambiguous-code set leave ordinary words/abbreviations (OK, OR, Co., Mt., a PA
    system, an MA degree) untouched outside a ZIP address. Sentence punctuation
    after the code is preserved ("Chicago, IL." -> "Chicago, Illinois.")."""

    text = _US_STATE_CITY_RE.sub(lambda m: m.group(1) + _US_STATES[m.group(2)], text)
    return _US_STATE_ZIP_RE.sub(lambda m: m.group(1) + _US_STATES[m.group(2)] + " ", text)


def _normalize_for_tts(text: str) -> str:
    """Deterministic fixups for things the cleanup prompt doesn't reliably catch.

    One ordered pass so future rules have a single home: strip residual markdown
    heading markers, strip inline-code artifacts (backticks, call-parens, hex),
    expand date-context month abbreviations, turn numeric dash-ranges into "to",
    then spell the number shapes the engine garbles. Runs at the end of cleanup, before
    the pronunciation dictionary, so e.g. "Feb 3" becomes "February 3" and the
    corrections dict can then voice it correctly. Code-artifact stripping runs
    before number spelling so a hex literal is gone before the number pass ever
    looks at it; range expansion runs before number spelling so "1,000-2,000"
    becomes "1,000 to 2,000" and both grouped numbers are then spelled.
    """

    return _normalize_numbers(
        _normalize_currency(
            _normalize_ranges(
                _normalize_date_months(
                    _normalize_us_states(_strip_code_artifacts(_strip_heading_markers(text)))
                )
            )
        )
    )


async def _stage_cleanup(job_id: str, markdown: str, settings: Settings) -> str:
    """LLM cleanup with tenacity retry on transient provider failures.

    Re-reads the prompt file every call so operator edits take effect on the
    next job without a restart. Per build plan (line 251), the cleanup stage
    wraps llm.generate with ``LLM_RETRY_COUNT`` attempts and exponential
    backoff, retrying only :class:`llm.LLMProviderError` / :class:`llm.LLMTimeoutError`.
    :class:`llm.LLMRequestError` (4xx, malformed response) is non-retryable.
    """

    with database.connection(settings.DATA_DIR) as conn:
        system_prompt = prompt_service.load_effective(conn, "cleanup")

    # Pronunciation respelling is no longer done here -- it moved to the dedicated
    # normalize stage (LLM pronunciation pass + deterministic backstop) so cleanup
    # stays focused on de-chroming the scrape.

    # Strip wiki-style chrome (TOC, [edit] markers, citation superscripts, and
    # trailing See also/References/External links link dumps) before windowing so
    # each window is article-shaped rather than dominated by page furniture.
    markdown = article_prep.strip_chrome(markdown)

    # Process the article in paragraph-bounded windows, one LLM call each, then
    # concatenate. A single giant call capped the output at LLM_MAX_TOKENS and
    # truncated long articles to the first paragraph; windowing keeps each call's
    # output well under the cap so article length is never the bottleneck.
    windows = chunker.pack_paragraphs(markdown, settings.LLM_CLEANUP_WINDOW_CHARS) or [markdown]
    cleaned_parts: list[str] = []
    fidelity_failed = False
    dropped_chars = 0
    for index, window in enumerate(windows):
        # Repeat the directive in the user turn (many models weight it higher
        # than the system prompt) and delimit the article so the model cleans it
        # rather than replying conversationally to it. The marker contract lets
        # the parser drop any preamble the model glues on top of the narration.
        user_message = (
            "Clean the article below per your instructions. Output ONLY the "
            f"cleaned narration text between a line {cleanup_output.BEGIN_MARKER} "
            f"and a line {cleanup_output.END_MARKER} -- no commentary, greetings, "
            "or questions outside the markers. If this passage has no article "
            "body, output exactly NO_ARTICLE_CONTENT and nothing else."
            f"\n\n<article>\n{window}\n</article>"
        )
        try:
            raw = await _llm_with_retry(system_prompt, user_message, settings)
        except llm.LLMTruncatedResponseError as exc:
            fallback = article_prep.strip_boilerplate(markdown)
            if len(fallback) < settings.MIN_CLEANUP_CHARS:
                raise CleanupTooShortError(
                    f"Cleanup output is unavailable and fallback is {len(fallback)} chars, below "
                    f"MIN_CLEANUP_CHARS={settings.MIN_CLEANUP_CHARS}"
                ) from exc
            logger.warning(
                "Cleanup response exhausted before emitting text; using deterministic boilerplate strip",
                extra={
                    "event": "cleanup_fallback_truncated_response",
                    "window_index": index,
                    "fallback_chars": len(fallback),
                },
            )
            return fallback
        part = cleanup_output.extract_clean_output(raw)
        if cleanup_output.needs_compliance_retry(raw, part):
            raw = await _llm_with_retry(
                system_prompt, cleanup_output.RETRY_INSTRUCTION + user_message, settings
            )
            part = cleanup_output.extract_clean_output(raw)
        # The sentinel is the contracted answer for a window without article text, not a short one.
        if cleanup_output.EMPTY_SECTION_SENTINEL not in part and _cleanup_output_is_truncated(
            window, part, settings
        ):
            logger.warning(
                "Cleanup output retained too little article text; retrying",
                extra={
                    "event": "cleanup_fidelity_retry",
                    "window_index": index,
                    "input_chars": len(window),
                    "output_chars": len(part),
                    "minimum_retention_ratio": settings.CLEANUP_MIN_RETENTION_RATIO,
                },
            )
            raw = await _llm_with_retry(
                system_prompt, cleanup_output.FIDELITY_RETRY_INSTRUCTION + user_message, settings
            )
            part = cleanup_output.extract_clean_output(raw)
            if _cleanup_output_is_truncated(window, part, settings):
                fidelity_failed = True
                logger.warning(
                    "Cleanup output remained too short after fidelity retry",
                    extra={
                        "event": "cleanup_fidelity_fallback",
                        "window_index": index,
                        "input_chars": len(window),
                        "output_chars": len(part),
                        "minimum_retention_ratio": settings.CLEANUP_MIN_RETENTION_RATIO,
                    },
                )
        # Drop boilerplate-only windows and any refusal the model still leaked, so
        # a "there is no article" line never reaches narration; the empty string
        # is filtered out of the join below.
        empty = (
            not part
            or cleanup_output.is_empty_section(part)
            or cleanup_output.is_refusal_output(part)
        )
        output_chars = len(part)  # the model's real output, before we drop it
        if empty:
            part = ""
            dropped_chars += len(window)
        cleaned_parts.append(part)
        _set_progress(job_id, index + 1, len(windows), settings)
        logger.info(
            "Cleanup window done",
            extra={
                "event": "cleanup_window_empty" if empty else "cleanup_window_done",
                "window_index": index,
                "window_count": len(windows),
                "input_chars": len(window),
                "output_chars": output_chars,
            },
        )
    # Deterministic _normalize_for_tts runs later in the normalize stage, once on
    # the full text, so cleanup just joins the surviving windows here.
    cleaned = "\n\n".join(p for p in cleaned_parts if p)
    total_chars = sum(len(w) for w in windows)
    if dropped_chars > total_chars * (1 - settings.CLEANUP_MIN_RETENTION_RATIO):
        fidelity_failed = True
        logger.warning(
            "Cleanup dropped too large a share of the article as empty",
            extra={
                "event": "cleanup_sentinel_share_fallback",
                "dropped_chars": dropped_chars,
                "input_chars": total_chars,
                "minimum_retention_ratio": settings.CLEANUP_MIN_RETENTION_RATIO,
            },
        )
    if fidelity_failed or len(cleaned) < settings.MIN_CLEANUP_CHARS:
        # The LLM produced too little -- it balked: a refusal, a chat deflection, or the
        # NO_ARTICLE_CONTENT sentinel (which some models emit to refuse real content, so
        # it is trusted only for a minority share of the article). Deterministically bin the obvious
        # boilerplate from the extraction and narrate that instead of failing. This
        # doubles as the article detector: a real article survives the strip
        # (>= floor -> ship); a genuinely cruft-only page strips to near-nothing
        # (< floor -> fail).
        fallback = article_prep.strip_boilerplate(markdown)
        if len(fallback) >= settings.MIN_CLEANUP_CHARS:
            logger.warning(
                "Cleanup output incomplete; using deterministic boilerplate strip",
                extra={
                    "event": "cleanup_fallback_deterministic",
                    "cleaned_chars": len(cleaned),
                    "fallback_chars": len(fallback),
                    "fidelity_failed": fidelity_failed,
                },
            )
            cleaned = fallback
        else:
            raise CleanupTooShortError(
                f"Cleanup output is {len(cleaned)} chars, below "
                f"MIN_CLEANUP_CHARS={settings.MIN_CLEANUP_CHARS}"
            )
    logger.info(
        "Cleanup succeeded",
        extra={
            "event": "cleanup_complete",
            "input_chars": len(markdown),
            "output_chars": len(cleaned),
            "window_count": len(windows),
        },
    )
    return cleaned


def _cleanup_output_is_truncated(window: str, output: str, settings: Settings) -> bool:
    """Whether a non-empty cleanup response discarded too much of its window."""

    return bool(output) and len(output) < len(window) * settings.CLEANUP_MIN_RETENTION_RATIO


async def _stage_chunk(corrected: str, settings: Settings) -> list[str]:
    """Hybrid chunking. Raises :class:`chunker.UnsplittableSentenceError` so
    the pipeline marks the job failed with a clear preview of the offending
    sentence rather than silently truncating content."""

    pieces = chunker.chunk(corrected, settings)
    if not pieces:
        raise ValueError("Chunker produced zero chunks from corrected text")
    word_counts = [len(p.split()) for p in pieces]
    logger.info(
        "Chunking complete",
        extra={
            "event": "chunk_complete",
            "chunk_count": len(pieces),
            "min_words": min(word_counts),
            "max_words": max(word_counts),
            "total_words": sum(word_counts),
        },
    )
    return pieces


# A fixed wrapper seed would reproduce the *same* bad audio on every regeneration,
# defeating the quality loop. So a regen attempt sends a distinct, deterministic
# seed override (per chunk + attempt); attempt 0 sends no override, so the
# configured CHATTERBOX_SEED baseline applies (tts.generation_params).
_REGEN_SEED_BASE = 0x9E3779B1

# Escalated values are clamped into the wrapper's own request bounds so no
# operator setting can produce a request it 422s -- a rejected regen would
# surface as a hard job failure instead of a degraded chunk. Read from
# RUNTIME_SETTING_BOUNDS rather than re-stated here: a drift test already pins
# that table to the wrapper's GENERATION_BOUNDS, so this clamp inherits the
# guarantee instead of becoming a third copy to keep in sync. The clamp is load
# bearing because CHATTERBOX_MAX_CHARS deliberately carries no pydantic Field
# constraint (a stale env var must not fail startup).
_MAX_CHARS_BOUNDS = RUNTIME_SETTING_BOUNDS["CHATTERBOX_MAX_CHARS"]
# Wrapper's /generate text cap (GenerateRequest.text max_length). Not
# CHATTERBOX_MAX_CHARS, which only sizes its internal inference pieces.
_WRAPPER_TEXT_CAP = 4000
_PENALTY_BOUNDS = RUNTIME_SETTING_BOUNDS["CHATTERBOX_REPETITION_PENALTY"]

# Adaptive max_chars (_stage_tts): if _ADAPTIVE_TRIGGER or more of the first
# _ADAPTIVE_WINDOW chunks needed a regen (attempts > 1), the configured
# CHATTERBOX_MAX_CHARS is probably oversized for this job's text/voice, so the
# rest of the job synthesizes at CHATTERBOX_MAX_CHARS * _ADAPTIVE_FACTOR
# instead of paying for a regen on most chunks. Lowering only -- once set it
# is never raised back up mid-job.
_ADAPTIVE_WINDOW = 20
_ADAPTIVE_TRIGGER = 2
_ADAPTIVE_FACTOR = 0.75


def _regen_seed(chunk_index: int, attempt: int) -> int:
    return (_REGEN_SEED_BASE + chunk_index * 131 + attempt) & 0xFFFFFFFF


def _regen_params(
    settings: Settings, attempt: int, base_max_chars: int | None = None
) -> tuple[int | None, float | None]:
    """``(max_chars, repetition_penalty)`` overrides for a regeneration attempt.

    A re-gen that only re-rolls the seed leaves the model in the same failure
    basin: on the episode that prompted this, three identical-parameter attempts
    took 43 bad chunks down to only 24. Each retry instead shortens the text fed
    to one inference call (the repetition-loop trigger) and stiffens the
    repetition penalty. Attempt 0 returns ``(base_max_chars, None)`` -- normally
    ``(None, None)``, so the baseline take is exactly what the operator
    configured, unless the adaptive max_chars gate (_stage_tts) has already
    lowered this job's baseline. Regen attempts scale from that same lowered
    baseline (``base_max_chars or settings.CHATTERBOX_MAX_CHARS``) rather than
    the operator's unmodified value, so escalation stays proportionate.
    """

    if attempt <= 0:
        return base_max_chars, None
    base = base_max_chars or settings.CHATTERBOX_MAX_CHARS
    factor = settings.AUDIO_ANALYSIS_REGEN_CHARS_FACTOR
    scaled = int(base * factor**attempt)
    # Operator floor first, then the wrapper's hard bounds.
    max_chars = max(settings.AUDIO_ANALYSIS_REGEN_MIN_CHARS, scaled)
    step = settings.AUDIO_ANALYSIS_REGEN_PENALTY_STEP
    penalty = settings.CHATTERBOX_REPETITION_PENALTY + step * attempt
    return (
        int(clamp_to_bounds(max_chars, _MAX_CHARS_BOUNDS)),
        clamp_to_bounds(penalty, _PENALTY_BOUNDS),
    )


def _cache_store_best_effort(
    settings: Settings,
    key: str,
    index: int,
    result: tts.GenerateResult,
    *,
    qa_passed: bool,
    median_f0_hz: float | None,
) -> None:
    """Store a produced chunk, swallowing every failure: the cache is an
    optimization and must never turn a synthesized chunk into a failed one."""

    try:
        tts_cache.store(
            settings.DATA_DIR,
            key,
            result.wav_path,
            result.duration_secs,
            result.sample_rate,
            result.transcript,
            qa_passed=qa_passed,
            median_f0_hz=median_f0_hz,
        )
    except Exception as exc:
        logger.warning(
            "TTS cache store failed",
            extra={"event": "tts_cache_error", "chunk_index": index, "error": str(exc)},
        )


def _metrics_log_fields(
    metrics: audio_analysis.ChunkMetrics, duration_secs: float, source_text: str | None
) -> dict[str, Any]:
    return {
        "rms_cv": metrics.rms_cv,
        "crest_factor": metrics.crest_factor,
        "zero_crossing_rate": metrics.zero_crossing_rate,
        "silent_fraction": metrics.silent_fraction,
        "duration_ratio": metrics.duration_ratio,
        "worst_window_rms_cv": metrics.worst_window_rms_cv,
        "worst_window_crest": metrics.worst_window_crest,
        "worst_window_zcr": metrics.worst_window_zcr,
        "median_f0_hz": metrics.median_f0_hz,
        "clipped_fraction": metrics.clipped_fraction,
        "repeat_max_similarity": metrics.repeat_max_similarity,
        "repeat_window_count": metrics.repeat_window_count,
        "expected_secs_punct": metrics.expected_secs_punct,
        "duration_ratio_punct": metrics.duration_ratio_punct,
        "secs_per_input_char": duration_secs / len(source_text) if source_text else None,
    }


def _kept_audio_is_degraded(kept: str, reasons: list[str]) -> bool:
    """True when the take kept after the last regeneration is bad audio. The closest-pitch
    take and a pitch-drift-only take are usable, so they are not."""

    return kept != "closest_pitch" and reasons != ["pitch_drift"]


async def _generate_chunk_quality_checked(
    job: jobs.Job,
    text: str,
    index: int,
    settings: Settings,
    slot: int | None = None,
    pitch_tracker: audio_analysis.PitchTracker | None = None,
    model_confirmed: bool = True,
    base_max_chars: int | None = None,
    source_text: str | None = None,
    metrics_out: dict[str, Any] | None = None,
) -> tuple[tts.GenerateResult, int]:
    """Synthesize one chunk, then (if enabled) check the audio and regenerate it
    when it came back degraded. Returns ``(result, attempts_used)`` so the
    caller can log how many tries a chunk cost.

    Two independent checks gate a chunk, either of which can trigger a regen:
    the signal-level audio analysis (drone / noise / repetition) and, when
    WHISPER_VERIFY_ENABLED, an ASR check that compares a faster-whisper
    transcript of the produced audio against the text we asked it to speak.
    The ASR check flags both global divergence (dropout, hallucination, leaked
    preamble) and localized divergent runs (a garbage stretch inside an
    otherwise-fine chunk, which a global ratio dilutes). Both share the
    AUDIO_ANALYSIS_MAX_REGEN budget.

    Chatterbox is non-deterministic, so a re-gen usually recovers -- but only if
    it is actually different. Each attempt escalates the generation parameters
    as well as the seed (``_regen_params``). The wrapper overwrites the same
    ``{episode_id}_chunk_{index}.wav`` each call, so on persistent failure we
    keep the *last* attempt (earlier ones are gone from disk) and log a WARN --
    except when the only defect was pitch, where the attempt closest to the
    reference pitch is preserved in a sidecar and restored. A degraded chunk
    never fails the whole episode. Analysis errors are swallowed: they must
    never become a new failure mode.

    ``model_confirmed`` is False when this job's ``select_model_with_retry``
    call failed (``_stage_tts``): the wrapper may then be running whatever
    model it had loaded before, not ``settings.TTS_MODEL``, so the chunk
    cache is skipped entirely rather than keying this job's audio under a
    model it was never confirmed to have used.

    ``base_max_chars`` is the adaptive-max_chars override (_stage_tts): once a
    job has tripped the early-failure gate, every later chunk's baseline take
    (attempt 0) synthesizes at this lowered value instead of the operator's
    ``CHATTERBOX_MAX_CHARS``. It rides into the cache key as the effective
    ``max_chars``, so a chunk synthesized under a lowered baseline is cached
    under a key that honestly describes it and never collides with the
    unmodified-baseline entry for the same text."""

    word_count = len(text.split())
    audio_enabled = settings.AUDIO_ANALYSIS_ENABLED
    # verification_enabled also honours WHISPER_BACKEND=off, so a deployment
    # with no transcriber configured does not wait on transcripts that will
    # never arrive.
    verify_enabled = settings.verification_enabled
    # Tiny chunks skip the tuned thresholds (transcription noise dominates) but
    # still get a gross-mismatch check -- a fully wrong 3-word chunk is audible.
    # Gate on the comparison word count, not the raw split: spaced acronyms
    # ("F O R T R A N") collapse to one word for the diff, so an acronym-heavy
    # line is tiny for ASR purposes even when its raw word count is not.
    short_chunk = asr_verify.spoken_word_count(text) < settings.WHISPER_VERIFY_MIN_WORDS
    # max(0, ...) so a misconfigured negative regen count can't make the loop
    # body skip and return None (the field is operator-tunable at runtime).
    max_extra = (
        max(0, settings.AUDIO_ANALYSIS_MAX_REGEN) if (audio_enabled or verify_enabled) else 0
    )

    # Cache hits reuse synthesized audio, then pass through the current QA
    # policy below. The key identifies synthesis inputs, not a prior QA result.
    cache_key_value: str | None = None
    cached_result: tts.GenerateResult | None = None
    if settings.TTS_CHUNK_CACHE_ENABLED and model_confirmed:
        identity = tts.cache_identity(settings, slot)
        if identity is not None:
            backend, model, fingerprint = identity
            cache_key_value = tts_cache.cache_key(
                backend=backend,
                model=model,
                voice_fingerprint=fingerprint,
                language=settings.TTS_LANGUAGE,
                text=text,
                params=tts.generation_params(settings, max_chars=base_max_chars),
            )
            try:
                cached = tts_cache.lookup(settings.DATA_DIR, cache_key_value)
                if cached is not None:
                    dest = media_dir(settings) / f"{job.episode_id}_chunk_{index}.wav"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tts_cache.link_or_copy(cached.wav_path, dest)
                    logger.info(
                        "TTS cache hit", extra={"event": "tts_cache_hit", "chunk_index": index}
                    )
                    transcript = cached.transcript
                    if verify_enabled:
                        if settings.WHISPER_BACKEND == "wrapper":
                            transcript = await tts.transcribe_wrapper_wav(str(dest), settings)
                        else:
                            audio_bytes = await asyncio.to_thread(dest.read_bytes)
                            transcript = await tts_remote.transcribe(audio_bytes, settings)
                        if (
                            transcript is None
                            and settings.WHISPER_BACKEND == "openai-api"
                            and settings.WHISPER_API_STRICT
                        ):
                            raise tts.TTSProviderError(
                                "remote ASR unavailable and WHISPER_API_STRICT is on"
                            )
                    cached_result = tts.GenerateResult(
                        wav_path=str(dest),
                        duration_secs=cached.duration_secs,
                        sample_rate=cached.sample_rate,
                        transcript=transcript,
                    )
            except tts.TTSProviderError:
                raise
            except Exception as exc:
                logger.warning(
                    "TTS cache lookup failed; falling through to synthesis",
                    extra={"event": "tts_cache_error", "chunk_index": index, "error": str(exc)},
                )

    result = None
    last_reasons: list[str] = []
    last_asr_words: dict[str, str | None] = {}
    # Closest-to-reference pitch attempt so far, kept in a sidecar because each
    # regen overwrites the canonical WAV. Restored on exhaustion.
    best_pitch: tuple[float, tts.GenerateResult] | None = None
    for attempt in range(max_extra + 1):  # 1 baseline + up to max_extra regenerations
        max_chars, penalty = _regen_params(settings, attempt, base_max_chars)
        if attempt == 0 and cached_result is not None:
            result = cached_result
        else:
            result = await _synthesize(
                text=text,
                episode_id=job.episode_id,
                chunk_index=index,
                settings=settings,
                seed=None if attempt == 0 else _regen_seed(index, attempt),
                verify=verify_enabled,
                slot=slot,
                max_chars=max_chars,
                repetition_penalty=penalty,
            )
        # Progress lands per completed chunk, but a single /generate can burn
        # TTS_RETRY_COUNT x TTS_HTTP_TIMEOUT_SECONDS against a hung wrapper.
        # Beat per attempt so the stall window is sized against one call, not
        # against a whole regen loop's worth of them.
        _beat()
        if not (audio_enabled or verify_enabled):
            # No checks configured, so cache this take as unverified. A later
            # run applies its current checks before accepting the cached audio.
            if cache_key_value is not None:
                _cache_store_best_effort(
                    settings, cache_key_value, index, result, qa_passed=False, median_f0_hz=None
                )
            return result, attempt + 1

        reasons: list[str] = []
        verdict = None
        if audio_enabled:
            try:
                verdict = audio_analysis.analyze_wav_path(
                    result.wav_path, word_count, settings, text=text
                )
            except audio.AudioError as exc:
                logger.warning(
                    "Chunk audio analysis failed; passing chunk through",
                    extra={
                        "event": "chunk_analysis_error",
                        "chunk_index": index,
                        "error": str(exc),
                    },
                )
                return result, attempt + 1
            if metrics_out is not None:
                metrics_out.update(
                    _metrics_log_fields(verdict.metrics, result.duration_secs, source_text)
                )
            if not verdict.ok:
                reasons.extend(verdict.reasons)

        # Pitch gate: this chunk's median F0 vs the running median of accepted
        # chunks. Silent until warmup is done or when the chunk has no pitch.
        pitch_dev: float | None = None
        if pitch_tracker is not None and verdict is not None:
            pitch_dev = pitch_tracker.deviation_semitones(verdict.metrics.median_f0_hz)
            if pitch_dev is not None and pitch_dev > settings.AUDIO_ANALYSIS_MAX_F0_SEMITONES:
                reasons.append("pitch_drift")

        asr_div: float | None = None
        asr_run: int | None = None
        asr_words: dict[str, str | None] = {}
        if verify_enabled:
            if result.transcript is None:
                # The check silently not running looks identical to it passing;
                # make a dead wrapper-side whisper visible in the logs.
                logger.warning(
                    "ASR verify enabled but wrapper returned no transcript; skipping check",
                    extra={"event": "asr_transcript_missing", "chunk_index": index},
                )
            else:
                asr_div, asr_run, run_expected, run_heard = asr_verify.analyze(
                    text, result.transcript
                )
                asr_words = {
                    "asr_run_expected": " ".join(run_expected[:_ASR_LOG_WORDS]),
                    "asr_run_heard": " ".join(run_heard[:_ASR_LOG_WORDS]),
                }
                threshold = (
                    settings.WHISPER_SHORT_CHUNK_DIVERGENCE
                    if short_chunk
                    else settings.WHISPER_DIVERGENCE_THRESHOLD
                )
                if asr_div > threshold:
                    reasons.append("asr_divergence")
                if not short_chunk and asr_run >= settings.WHISPER_MAX_DIVERGENT_RUN:
                    reasons.append("asr_divergent_run")

        last_reasons = reasons
        last_asr_words = asr_words
        if not reasons:
            if pitch_tracker is not None and verdict is not None:
                pitch_tracker.accept(verdict.metrics.median_f0_hz)
            if best_pitch is not None:
                Path(best_pitch[1].wav_path + ".pitchbest").unlink(missing_ok=True)
            if asr_div is not None:
                logger.debug(
                    "Chunk ASR check passed",
                    extra={
                        "event": "chunk_asr_ok",
                        "chunk_index": index,
                        "asr_divergence": asr_div,
                        "asr_run": asr_run,
                    },
                )
            if attempt > 0:
                logger.info(
                    "Chunk passed after regeneration",
                    extra={
                        "event": "chunk_regen_recovered",
                        "chunk_index": index,
                        "attempts": attempt + 1,
                        # The escalated values that recovered it, so the curve
                        # can be tuned against real recoveries.
                        "max_chars": max_chars,
                        "repetition_penalty": penalty,
                    },
                )
            if cache_key_value is not None:
                _cache_store_best_effort(
                    settings,
                    cache_key_value,
                    index,
                    result,
                    qa_passed=True,
                    median_f0_hz=verdict.metrics.median_f0_hz if verdict is not None else None,
                )
            return result, attempt + 1
        log_extra: dict[str, Any] = {
            "event": "chunk_quality_bad",
            "chunk_index": index,
            "attempt": attempt + 1,
            "reasons": reasons,
            "asr_divergence": asr_div,
            "asr_run": asr_run,
            **asr_words,
            # None on the baseline take; the escalated values on a regen, so a
            # log sweep can tell whether escalation is buying recoveries.
            "max_chars": max_chars,
            "repetition_penalty": penalty,
        }
        if verdict is not None:
            log_extra.update(
                _metrics_log_fields(verdict.metrics, result.duration_secs, source_text),
                pitch_deviation_semitones=pitch_dev,
            )
        logger.warning("Bad chunk audio detected", extra=log_extra)

        # A pitch-only failure is still a usable take; keep the closest one.
        # Best-effort: keeping the last attempt stays the fallback.
        if (
            reasons == ["pitch_drift"]
            and pitch_dev is not None
            and (best_pitch is None or pitch_dev < best_pitch[0])
        ):
            try:
                shutil.copyfile(result.wav_path, result.wav_path + ".pitchbest")
                best_pitch = (pitch_dev, result)
            except OSError:
                pass

    kept = "last"
    if best_pitch is not None:
        try:
            shutil.move(best_pitch[1].wav_path + ".pitchbest", best_pitch[1].wav_path)
            result = best_pitch[1]
            kept = "closest_pitch"
        except OSError:
            pass
    if metrics_out is not None:
        metrics_out["degraded_kept"] = _kept_audio_is_degraded(kept, last_reasons)
    logger.warning(
        "Chunk still degraded after max regenerations",
        extra={
            "event": "chunk_quality_unresolved",
            "chunk_index": index,
            "attempts": max_extra + 1,
            "reasons": last_reasons,
            "asr_run_expected": last_asr_words.get("asr_run_expected"),
            "asr_run_heard": last_asr_words.get("asr_run_heard"),
            "kept": kept,
        },
    )
    return result, attempt + 1


def _raise_if_mostly_unresolved(
    settings: Settings, attempted: int, unresolved: int, total: int
) -> None:
    """Fail the TTS stage when the share of chunks kept degraded reaches the ratio (0 = off)."""

    ratio = settings.TTS_ABORT_UNRESOLVED_RATIO
    if ratio <= 0 or attempted < settings.TTS_ABORT_MIN_CHUNKS or unresolved < ratio * attempted:
        return
    logger.error(
        "Narration stopped: too many chunks stayed degraded",
        extra={
            "event": "tts_aborted_unresolved",
            "attempted": attempted,
            "unresolved": unresolved,
            "total_chunks": total,
            "min_chunks": settings.TTS_ABORT_MIN_CHUNKS,
            "ratio_threshold": ratio,
        },
    )
    raise TTSUnresolvedAbortError(
        f"Narration stopped: {unresolved} of the first {attempted} sections could not be "
        "read clearly. This usually means the article is mostly tables, code, or lists."
    )


async def _stage_tts(
    job: jobs.Job,
    chunks: list[str],
    settings: Settings,
    *,
    source_chunks: list[str] | None = None,
) -> list[tts.GenerateResult]:
    """For each chunk, POST to the wrapper with client-side retry on
    transient failures. Returns the list of GenerateResult so the audio
    stage can read the per-chunk WAVs."""

    # Resolve this job's reference voice before the first chunk. A job with no recorded
    # slot (a pre-slots row or a reprocess/requeue carrying None), or one whose recorded
    # slot was deleted after submit, falls back to the default (lowest filled) slot so it
    # never inherits a slot left selected by an earlier job or an audition. Only when no
    # slot exists at all is selection skipped -- the wrapper then 503s and the job fails
    # loudly rather than using a stale voice.
    # ``target_slot`` is the slot selection settled on; every /generate below carries it,
    # so the wrapper re-selects inside the same GPU lock that guards inference and a
    # concurrent audition cannot slip between choosing the voice and using it.
    # A failed model select keeps the wrapper's current model, not a dead job.
    # ``model_confirmed`` tracks whether that succeeded: on failure the wrapper
    # may still be running whatever model it had loaded before, so the chunk
    # cache (keyed on settings.TTS_MODEL) must not trust that as the model
    # that actually produced this job's audio -- caching this job's chunks
    # under the intended-but-unconfirmed model would let a later job with a
    # working select serve audio synthesized by a different model.
    model_confirmed = True
    if settings.TTS_MODEL:
        try:
            await tts.select_model_with_retry(settings, settings.TTS_MODEL)
        except tts.TTSError:
            model_confirmed = False
            logger.warning(
                "Model select failed; using the wrapper's current model",
                extra={"event": "tts_select_model_failed", "model": settings.TTS_MODEL},
            )

    target_slot: int | None = None
    if job.voice_id:
        try:
            slot = int(job.voice_id)
            await tts.select_voice_with_retry(settings, slot)
            target_slot = slot
        except (ValueError, tts.TTSError):
            logger.warning(
                "Voice select failed; falling back to the default slot",
                extra={"event": "tts_select_voice_failed", "voice_id": job.voice_id},
            )
    if target_slot is None:
        default = voices.default_slot()
        if default is not None:
            try:
                await tts.select_voice_with_retry(settings, default)
                target_slot = default
            except (ValueError, tts.TTSError):
                logger.warning(
                    "Default voice select failed; using the wrapper's current voice",
                    extra={"event": "tts_default_voice_failed", "slot": default},
                )

    results: list[tts.GenerateResult] = []
    total = len(chunks)
    pitch_tracker = (
        audio_analysis.PitchTracker(settings) if settings.AUDIO_ANALYSIS_ENABLED else None
    )
    # Adaptive max_chars: count early chunks that needed a regen; once the
    # trigger is reached, base_max_chars is set for the rest of the job and
    # never reset (lowering only -- see _ADAPTIVE_* constants above).
    # A cache hit reports attempts=1, so a mostly-cached resumed job may never
    # arm this gate inside the first-20 window; accepted, since those chunks
    # cost no synthesis anyway.
    adaptive_enabled = settings.TTS_ADAPTIVE_MAX_CHARS_ENABLED
    base_max_chars: int | None = None
    early_regen_count = 0
    unresolved_count = 0
    for index, text in enumerate(chunks):
        _raise_if_cancelled(job.id, settings)
        chunk_started = time.monotonic()
        metrics_fields: dict[str, Any] = {"degraded_kept": False}
        result, attempts = await _generate_chunk_quality_checked(
            job,
            text,
            index,
            settings,
            target_slot,
            pitch_tracker,
            model_confirmed,
            base_max_chars,
            source_text=source_chunks[index] if source_chunks else None,
            metrics_out=metrics_fields,
        )
        synth_ms = int((time.monotonic() - chunk_started) * 1000)
        results.append(result)
        _set_progress(job.id, index + 1, total, settings)
        unresolved_count += metrics_fields["degraded_kept"]
        if (
            adaptive_enabled
            and base_max_chars is None
            and index < _ADAPTIVE_WINDOW
            and attempts > 1
        ):
            early_regen_count += 1
            if early_regen_count >= _ADAPTIVE_TRIGGER:
                base_max_chars = int(
                    clamp_to_bounds(
                        settings.CHATTERBOX_MAX_CHARS * _ADAPTIVE_FACTOR, _MAX_CHARS_BOUNDS
                    )
                )
                logger.info(
                    "Early QA failures triggered a lowered max_chars for the rest of the job",
                    extra={
                        "event": "tts_adaptive_max_chars",
                        "max_chars": base_max_chars,
                        "trigger_chunks": early_regen_count,
                    },
                )
        # Wall time including any regens, against the produced audio's own
        # duration -- how many seconds of synthesis each second of audio cost.
        rtf = synth_ms / 1000 / result.duration_secs if result.duration_secs > 0 else None
        logger.info(
            "Chunk synthesized",
            extra={
                "event": "tts_chunk_done",
                "chunk_index": index,
                "duration_secs": result.duration_secs,
                "wav_path": result.wav_path,
                "synth_ms": synth_ms,
                "attempts": attempts,
                "rtf": rtf,
                "inference_ms": result.inference_ms,
                "verify_ms": result.verify_ms,
                "rss_mb": result.rss_mb,
                **metrics_fields,
            },
        )
        # A cancel that landed during this chunk wins over the early stop.
        # The stop also runs after the last chunk: a mostly degraded job must not publish.
        _raise_if_cancelled(job.id, settings)
        _raise_if_mostly_unresolved(settings, index + 1, unresolved_count, total)
    logger.info(
        "TTS complete",
        extra={
            "event": "tts_stage_complete",
            "chunk_count": len(results),
            "total_audio_secs": sum(r.duration_secs for r in results),
        },
    )
    return results


async def _stage_audio(
    job: jobs.Job,
    chunk_results: list[tts.GenerateResult],
    publication_token: str,
    settings: Settings,
) -> tuple[audio.EncodeResult, list[float]]:
    """Trim / concat / normalize / encode the per-chunk WAVs into an MP3.

    Returns the encode result plus each chunk's final post-trim duration so the
    transcript stage can build cues that match the produced audio. Removes
    per-chunk WAVs and the concatenated WAV on both success and failure -- no
    persistent debug artifacts.
    """

    out_root = media_dir(settings)
    chunk_paths = [Path(r.wav_path) for r in chunk_results]
    combined_path = out_root / f"{job.episode_id}.{publication_token}_combined.wav"
    mp3_path = out_root / f"{job.episode_id}.{publication_token}.mp3"

    try:
        _, _, chunk_durations = audio.concat_with_padding(chunk_paths, combined_path, settings)
        # Optional end-of-episode chime: appended before normalization so it is
        # loudness-matched to the episode. Kept off unless enabled AND a clip exists.
        # A chime is decorative -- a bad/mismatched clip must not fail the episode, so a
        # failure here logs and ships the episode without the chime.
        chime_path = out_root / "chime.wav"
        if settings.CHIME_ENABLED and chime_path.is_file():
            try:
                audio.append_clip(combined_path, chime_path)
            except audio.AudioError:
                logger.warning(
                    "Chime append failed; shipping episode without it",
                    extra={"event": "chime_append_failed"},
                    exc_info=True,
                )
        result = await audio.normalize_and_encode(combined_path, mp3_path, settings)
        logger.info(
            "Audio pipeline complete",
            extra={
                "event": "audio_complete",
                "mp3_path": str(result.mp3_path),
                "duration_secs": result.duration_secs,
            },
        )
        return result, chunk_durations
    finally:
        # Per-chunk WAVs + concatenated WAV are not persistent artifacts.
        audio.remove_quietly(combined_path, *chunk_paths)


def _embed_episode_cover(mp3_path: Path, cover_jpg_bytes: bytes) -> None:
    """Best-effort: embed the episode cover into the MP3. A tag-write failure leaves the
    (playable) MP3 untouched and logs -- the episode still ships, just without embedded art."""

    try:
        audio.embed_cover(mp3_path, cover_jpg_bytes)
    except Exception:
        logger.warning(
            "Episode cover embed failed; MP3 ships without embedded art",
            extra={"event": "cover_embed_failed"},
            exc_info=True,
        )


async def _stage_artwork(
    job: jobs.Job,
    metadata: dict[str, Any],
    publication_token: str,
    settings: Settings,
    chapter: tuple[books.Book, books.Chapter] | None,
) -> artwork.ArtworkResult | None:
    """Download + process the article's og:image.

    Never raises -- returns None on any documented failure so the pipeline
    advances to transcript regardless. RSS renders the feed-level
    artwork for episodes with no per-episode JPG on disk.
    """

    generation_id = f"{job.episode_id}.{publication_token}"
    book = chapter[0] if chapter else None
    local_cover = books.cover_file(settings, book.id) if book and book.has_cover else None
    result = await artwork.process_artwork(
        metadata, generation_id, media_dir(settings), settings, local_cover=local_cover
    )
    if result is None:
        logger.info(
            "Artwork falling back to feed-level art",
            extra={"event": "artwork_fallback_to_feed"},
        )
    return result


# The editable prompt carries the real instructions; this is only a role line,
# because an empty system string is rejected by some providers.
_CHAPTERS_ROLE = (
    "You mark chapter boundaries in narrated articles. "
    "Follow the instructions in the message exactly and output only the requested lines."
)


def chapters_skip_reason(duration_secs: float, settings: Settings) -> str | None:
    """None when chapters should be generated, else "disabled" or "too_short"."""

    if not settings.CHAPTERS_ENABLED:
        return "disabled"
    if duration_secs < settings.CHAPTERS_MIN_DURATION_SECS:
        return "too_short"
    return None


async def generate_chapters_document(
    cues: list[tuple[float, str]],
    duration_secs: float,
    mp3_path: Path | None,
    settings: Settings,
    *,
    allow_partial: bool = False,
) -> str | None:
    """Chapters document for a finished episode, or None.

    Shared by the pipeline stage and the regenerate endpoint: both supply
    ``(start_secs, text)`` cues, which is what the transcript already stores.
    Regeneration rejects failed windows; allow_partial keeps successful windows.
    Never raises; failures and fewer than 2 surviving chapters return None.
    """

    skip = chapters_skip_reason(duration_secs, settings)
    if skip is not None:
        logger.info(
            "Chapters skipped",
            extra={
                "event": "chapters_skipped",
                "reason": skip,
                "enabled": settings.CHAPTERS_ENABLED,
                "duration_secs": duration_secs,
                "min_duration_secs": settings.CHAPTERS_MIN_DURATION_SECS,
            },
        )
        return None
    try:
        with database.connection(settings.DATA_DIR) as conn:
            instructions = prompt_service.load_effective(conn, "chapters")
        target, window, maximum, minimum = chapters_service.resolve_geometry(settings)
        timed: list[tuple[float, str]] = []
        previous_title = None
        failed_windows = 0
        for start in range(0, math.ceil(duration_secs), window):
            end = min(duration_secs, start + window)
            window_cues = [(at, text) for at, text in cues if start <= at < end]
            if end - start < target or not window_cues:
                logger.info(
                    "Chapter window skipped",
                    extra={
                        "event": "chapters_window_skipped",
                        "window_start_secs": start,
                        "reason": "below_target" if end - start < target else "empty_transcript",
                    },
                )
                continue
            budget = int((end - start) // target)
            context = chapters_service.window_context(start, end, budget, previous_title)
            body = chapters_service.timestamped_transcript(window_cues)
            raw = ""
            try:
                # User-turn instructions prevent the model from asking what to do with the transcript.
                raw = await _llm_with_retry(
                    _CHAPTERS_ROLE, f"{instructions}\n\n{context}\n\nTranscript:\n\n{body}", settings
                )
                chosen = chapters_service.window_boundaries(raw, window_cues, start, end, budget)
                timed.extend(chosen)
                if chosen:
                    previous_title = chosen[-1][1]
                logger.info(
                    "Chapter window analyzed",
                    extra={
                        "event": "chapters_window_complete",
                        "window_start_secs": start,
                        "window_end_secs": end,
                        "boundary_count": sum(at > 0 for at, _ in chosen),
                    },
                )
            except Exception as exc:
                failed_windows += 1
                logger.warning(
                    "Chapter window failed",
                    extra={
                        "event": "chapters_window_failed",
                        "window_start_secs": start,
                        "reason": str(exc),
                        "reply_preview": raw[:300],
                    },
                    exc_info=not isinstance(exc, ValueError),
                )
                if not allow_partial:
                    return None
            finally:
                _beat()
        timed = chapters_service.normalize_boundaries(timed, duration_secs, minimum, maximum)
        if len(timed) < 2:
            # A lone forced "Introduction" chapter is noise, not navigation.
            logger.info(
                "Chapters skipped: too few chapters after merging",
                extra={
                    "event": "chapters_too_few",
                    "count": len(timed),
                    "failed_windows": failed_windows,
                },
            )
            return None
        if mp3_path is not None:
            try:
                audio.embed_chapters(mp3_path, timed, duration_secs)
            except Exception:
                logger.warning(
                    "Chapter ID3 embed failed; feed JSON still served",
                    extra={"event": "chapters_embed_failed"},
                    exc_info=True,
                )
        logger.info(
            "Chapters generated",
            extra={
                "event": "chapters_complete",
                "chapter_count": len(timed),
                "failed_windows": failed_windows,
            },
        )
        return chapters_service.build_chapters_json(timed)
    except Exception:
        logger.error(
            "Chapter generation failed; episode ships without chapters",
            extra={"event": "chapters_failed"},
            exc_info=True,
        )
        return None


async def _stage_chapters(
    chunks: list[str],
    chunk_durations: list[float],
    duration_secs: float,
    mp3_path: Path,
    settings: Settings,
) -> str | None:
    """Chapters stage: build the cue timeline from the measured per-chunk
    durations, then hand off to the shared generator."""

    starts_ms = transcript.chunk_start_ms(chunk_durations, settings.TTS_CHUNK_SILENCE_MS)
    # zip, not index: a chunk/duration desync is the transcript stage's job to
    # report loudly, and chapters must never be what fails an episode.
    cues = [(start / 1000, text) for start, text in zip(starts_ms, chunks, strict=False)]
    return await generate_chapters_document(
        cues, duration_secs, mp3_path, settings, allow_partial=True
    )


async def _stage_transcript(
    chunks: list[str],
    chunk_durations: list[float],
    settings: Settings,
) -> str:
    """Render the WebVTT transcript from chunk text + per-chunk durations.

    Durations come from the audio stage, measured after edge trim and
    internal-silence compression, so cue timestamps match the produced MP3
    (wrapper-reported durations are pre-trim and accumulate drift)."""

    if len(chunks) != len(chunk_durations):
        # Explicit so the failure message in jobs.error names both sides --
        # zip(strict=True) would surface a stdlib "argument 2 is shorter"
        # which is harder to triage from an ops dashboard.
        raise ValueError(
            f"transcript stage: {len(chunks)} chunks but {len(chunk_durations)} "
            f"audio durations; pipeline state is corrupted"
        )
    transcript_chunks = [
        transcript.TranscriptChunk(text=text, duration_secs=duration)
        for text, duration in zip(chunks, chunk_durations, strict=False)
    ]
    vtt = transcript.build_vtt(transcript_chunks, settings.TTS_CHUNK_SILENCE_MS)
    logger.info(
        "Transcript rendered",
        extra={
            "event": "transcript_complete",
            "cue_count": len(transcript_chunks),
            "vtt_bytes": len(vtt.encode("utf-8")),
        },
    )
    return vtt


async def _stage_finalize(
    job: jobs.Job,
    *,
    metadata: dict[str, Any],
    audio_result: audio.EncodeResult,
    artwork_result: artwork.ArtworkResult | None,
    vtt: str,
    summary: str | None,
    cleaned_text: str | None,
    chapters_json: str | None,
    publication_token: str,
    expected_token: str | None,
    create_episode: bool,
    chapter: tuple[books.Book, books.Chapter] | None,
    settings: Settings,
) -> None:
    """Upsert the ``episodes`` row that the RSS feed and media handlers read.

    Title and author come from the extraction metadata (Firecrawl populates
    both when the article has them); ``original_url`` is the job's input
    URL; durations come from the audio stage; ``transcript_vtt`` is the
    in-memory VTT rendered in the prior stage. ``cleaned_text`` is the cleaned
    article (the exact text fed to chunking and shown in the transcript; TTS
    speaks the per-chunk respelled narration), persisted so the API can serve
    it; ``audio_size_bytes`` is stamped here to avoid stat() per request on the
    feed/episodes hot paths.
    """

    title = _coerce_str(metadata.get("title"))
    author = _coerce_str(metadata.get("author")) or settings.FEED_AUTHOR
    artwork_path = str(artwork_result.jpg_path) if artwork_result else None
    duration_secs = round(audio_result.duration_secs)
    audio_size_bytes = file_size_or_zero(str(audio_result.mp3_path))
    if audio_size_bytes <= 0:
        raise RuntimeError("encoded audio is missing or empty")
    if artwork_path is not None and not Path(artwork_path).is_file():
        raise RuntimeError("processed artwork is missing")

    # Provenance: an uploaded document's ``original_url`` is the synthetic
    # ``upload://`` identifier; record source_type/source_filename so the feed and
    # UI render the filename instead of treating it as a hyperlink.
    ref = file_extraction.SourceRef.parse(job.url, job.episode_id)
    source_type = "upload" if ref.is_upload else "url"

    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        season_number, episode_number = (
            (chapter[0].season_number, chapter[1].idx) if chapter is not None else (None, None)
        )
        # Snapshot the voice this job used (slot label, "Slot N", or "Default")
        # so the API, feed UI, and RSS description can show which voice narrated it.
        voice_label = voices.label_for(conn, job.voice_id)
        episodes.publish_episode_generation(
            conn,
            token=publication_token,
            expected_token=expected_token,
            create=create_episode,
            id=job.episode_id,
            job_id=job.id,
            original_url=job.url,
            title=title,
            author=author,
            audio_path=str(audio_result.mp3_path),
            artwork_path=artwork_path,
            transcript_vtt=vtt,
            duration_secs=duration_secs,
            summary=summary,
            cleaned_text=cleaned_text,
            audio_size_bytes=audio_size_bytes,
            source_type=source_type,
            source_filename=ref.filename,
            voice_label=voice_label,
            chapters_json=chapters_json,
            season_number=season_number,
            episode_number=episode_number,
        )
        # Idempotent; chapter status derives from the episode row.
        books.mark_completed(conn, job.episode_id)
    finally:
        conn.close()

    logger.info(
        "Episode finalized",
        extra={
            "event": "finalize_complete",
            "episode_id": job.episode_id,
            "title": title,
            "duration_secs": duration_secs,
            "has_artwork": artwork_path is not None,
            "vtt_bytes": len(vtt.encode("utf-8")),
        },
    )


def _coerce_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _apply_base_lexicon(
    text: str, conn, settings: Settings, cache: dict[str, str] | None = None
) -> str:
    """Aggressive per-token apply of the base lexicon.

    Every plain word is looked up; a ``base`` entry whose respelling differs and
    clears the confidence gate is applied. user/seed rows already ran via the
    regex pass, so only ``base`` rows are applied here. No-op when
    ``LEXICON_AGGRESSIVE`` is off or the base layer is empty. Callers batching
    many texts pass one shared ``cache`` so a common word costs one DB lookup
    per episode, not one per chunk.
    """

    if not settings.LEXICON_AGGRESSIVE:
        return text
    if cache is None:
        cache = {}

    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in cache:
            return cache[token]
        entry = lexicon.lookup(conn, token)
        out = token
        if (
            entry is not None
            and entry.origin == "base"
            and entry.confidence >= pronounce_convert.MIN_CONFIDENCE
            and entry.spoken
            and entry.spoken != token
        ):
            out = entry.spoken
        cache[token] = out
        return out

    return lexicon.WORD_TOKEN_RE.sub(repl, text)


async def _apply_corrections_batch(texts: list[str], settings: Settings) -> list[str]:
    """Deterministic normalization backstop, run after the LLM pronunciation pass.

    Per text: regex fixups (``_normalize_for_tts``), the user+seed pronunciation
    dictionary (longest-key-first regex), the aggressive per-token base-lexicon
    pass, then the snake_case sweep. All pronunciation data is sourced from the
    ``lexicon`` table, loaded once for the whole batch (one connection, one
    lexicon read for the episode instead of one per chunk). This is the
    guaranteed coverage layer: anything the LLM pass missed is corrected here.
    """

    with database.connection(settings.DATA_DIR) as conn:
        cs_pairs, ci_pairs = lexicon.apply_pairs_by_case(conn)
        results: list[str] = []
        token_cache: dict[str, str] = {}
        for text in texts:
            # Acronyms get no automatic letter-spelling: Chatterbox (BPE/char-based, no g2p)
            # pronounces common ones natively, and forcing "C E O" makes it choppy. A
            # dictionary entry (seed or user) is the escape hatch for any acronym it should
            # say differently. Exact-case keys first, then the case-insensitive group folds
            # so "404 media" hits "404 Media". Then the aggressive base-lexicon pass.
            applied = corrections.apply(_normalize_for_tts(text), cs_pairs)
            applied = corrections.apply(applied, ci_pairs, case_sensitive=False)
            applied = _apply_base_lexicon(applied, conn, settings, token_cache)
            # Strip periods from dotted acronyms LAST -- catches both article text ("U.S.")
            # and any dotted respelling a correction injected ("A.I.") -- so the engine
            # never pauses mid-acronym.
            results.append(_normalize_dotted_acronyms(_normalize_identifiers(applied)))
    logger.info(
        "Corrections applied",
        extra={
            "event": "corrections_complete",
            "entries_pairs": len(cs_pairs) + len(ci_pairs),
            "text_count": len(texts),
            "delta_chars": sum(len(r) for r in results) - sum(len(t) for t in texts),
        },
    )
    return results


async def _apply_corrections(text: str, settings: Settings) -> str:
    """Single-text convenience over the batch form."""

    return (await _apply_corrections_batch([text], settings))[0]


# A pronunciation pass only respells terms, so each window's output should be
# about as long as its input. A far-shorter return signals truncation or a
# refusal; below this ratio the window falls back to its input so the pass can
# only improve pronunciation, never drop article content.
_PRONUNCIATION_MIN_RATIO = 0.5


def _reference_matchers(
    entries: list[tuple[str, str]],
) -> list[tuple[re.Pattern[str], str]]:
    """Compile a word-boundary matcher per reference term, so a chunk's prompt
    carries only the terms the chunk actually contains. Acronym-shaped terms
    match across hyphens, mirroring the corrections boundary policy."""

    matchers: list[tuple[re.Pattern[str], str]] = []
    for term, line in entries:
        pattern = corrections.boundary_wrap(
            re.escape(term), acronym=corrections.is_acronym_key(term)
        )
        matchers.append((re.compile(pattern, re.IGNORECASE), line))
    return matchers


async def _pronounce_chunks_with_llm(
    job_id: str, chunks: list[str], settings: Settings
) -> list[str]:
    """LLM pronunciation pass, one call per chunk that contains reference terms.

    Runs after chunking (2e), so each chunk's respelled narration stays 1:1
    with the transcript text. The reference sent with a call is filtered to the
    terms present in that chunk -- a few lines instead of the full set -- and a
    chunk with no matching terms skips the LLM entirely. Degrades safely: a
    failed reference load returns every chunk unchanged, and a failed or short
    reply keeps that chunk verbatim. The deterministic backstop in
    ``_apply_corrections`` still runs after, so a skipped chunk is never left
    uncorrected.
    """

    with database.connection(settings.DATA_DIR) as conn:
        base_prompt = prompt_service.load_effective(conn, "pronunciation")
        try:
            entries = lexicon.reference_entries(conn)
        except Exception:
            logger.error(
                "Pronunciation reference failed to load; skipping LLM pass",
                extra={"event": "pronunciation_reference_load_failed"},
                exc_info=True,
            )
            return list(chunks)
    if not entries:
        return list(chunks)
    matchers = _reference_matchers(entries)

    # Chunks are independent, so run the calls concurrently under a small cap.
    semaphore = asyncio.Semaphore(max(1, settings.LLM_PRONUNCIATION_CONCURRENCY))
    done_count = 0
    # Per-job latch: once a model has shown it will not follow the numbered-line
    # protocol, every further sentence-scope call costs a wasted call plus the
    # full-window retry. Mutated from concurrent tasks without a lock -- a race
    # only means one extra attempt.
    sentence_scope_broken = {"failed": False}

    async def _pronounce_one(index: int, window: str) -> str:
        nonlocal done_count
        window_matchers = [(pattern, line) for pattern, line in matchers if pattern.search(window)]
        try:
            if not window_matchers:
                return window
            reference_block = "PRONUNCIATION REFERENCE (term -> respelling):\n" + "\n".join(
                line for _, line in window_matchers
            )
            system_prompt = f"{base_prompt}\n\n{reference_block}"
            use_sentence_scope = (
                settings.PRONUNCIATION_SCOPE == "sentence" and not sentence_scope_broken["failed"]
            )
            async with semaphore:
                if use_sentence_scope:
                    part = await _pronounce_window_sentence_scope(
                        system_prompt,
                        f"{_PRONUNCIATION_SENTENCE_SYSTEM}\n\n{reference_block}",
                        window,
                        index,
                        settings,
                        window_matchers,
                        sentence_scope_broken,
                    )
                else:
                    part = await _pronounce_window(system_prompt, window, index, settings)
            return part
        finally:
            done_count += 1
            _set_progress(job_id, done_count, len(chunks), settings)

    return list(
        await asyncio.gather(
            *(_pronounce_one(index, window) for index, window in enumerate(chunks))
        )
    )


async def _pronounce_window(system_prompt: str, window: str, index: int, settings: Settings) -> str:
    """One chunk's LLM pronunciation call, with the marker contract and the
    keep-verbatim fallbacks."""

    # Same marker contract as cleanup: wrap the output so any preamble the
    # model glues on ("...here is the text reproduced in full:") lands outside
    # the markers and is sliced off by extract_clean_output -- the min-ratio
    # guard below only catches short output, not preamble-bloated output.
    user_message = (
        "Reproduce the text below in full, copying every sentence in order and "
        "changing only the spelled form of terms that match the pronunciation "
        f"reference. Output ONLY the text between a line {cleanup_output.BEGIN_MARKER} "
        f"and a line {cleanup_output.END_MARKER} -- no commentary outside the markers."
        f"\n\n<text>\n{window}\n</text>"
    )
    llm_started = time.monotonic()
    try:
        raw = await _llm_with_retry(system_prompt, user_message, settings)
        if cleanup_output.BEGIN_MARKER not in raw:
            # Model ignored the marker contract; one stern retry to force it.
            raw = await _llm_with_retry(
                system_prompt,
                "Your previous reply was rejected. Output ONLY the reproduced "
                f"text between {cleanup_output.BEGIN_MARKER} and "
                f"{cleanup_output.END_MARKER}, with no other words.\n\n" + user_message,
                settings,
            )
        # Trust only marker-delimited output. If the model defied the contract
        # twice, keep the window verbatim rather than run extract_clean_output's
        # preamble heuristic, which is tuned for cleanup and could drop a real
        # paragraph opening like a preamble ("Here is...") or miss an unrecognized
        # one; the deterministic backstop still respells this window afterward.
        part = (
            cleanup_output.extract_clean_output(raw)
            if cleanup_output.BEGIN_MARKER in raw
            else window
        )
    except Exception:
        logger.warning(
            "Pronunciation window failed; passing it through unchanged",
            extra={"event": "pronunciation_window_failed", "window_index": index},
            exc_info=True,
        )
        return window
    llm_ms = int((time.monotonic() - llm_started) * 1000)
    if len(part) < len(window) * _PRONUNCIATION_MIN_RATIO:
        logger.warning(
            "Pronunciation window output too short; keeping original",
            extra={
                "event": "pronunciation_window_short",
                "window_index": index,
                "input_chars": len(window),
                "output_chars": len(part),
                # Snippet of what the model returned, to diagnose a short reply
                # (e.g. a refusal or "nothing to respell") vs a real respelling.
                "output_preview": part[:200],
            },
        )
        return window
    # Logged only for a window whose output is actually applied, so the event
    # count matches the windows the pass changed.
    logger.info(
        "Pronunciation window done",
        extra={
            "event": "pronunciation_window_done",
            "window_index": index,
            "llm_ms": llm_ms,
            "input_chars": len(window),
        },
    )
    return part


# The sentence-scope call gets its own system prompt: the full-window one opens
# with an "output the ENTIRE text" contract that directly contradicts returning
# a subset of the chunk as numbered lines. The reference block is appended by
# the caller in the same shape both prompts use.
_PRONUNCIATION_SENTENCE_SYSTEM = (
    "You are a text-processing engine, not a chat assistant. You receive numbered "
    "sentences taken from narration text. Change ONLY the spelled form of terms that "
    "match the pronunciation reference below; leave every other word exactly as "
    "written, character for character. Never letter-space an acronym that has no "
    "reference entry. Do not summarize, reorder, merge, split, drop, or renumber the "
    "lines, and never comment on them. Return exactly the numbered lines you were "
    "given, one per line, in the same order, keeping every number."
)

_PRONUNCIATION_SENTENCE_INSTRUCTION = (
    "Respell the numbered sentences below per the pronunciation reference, changing "
    "only matching terms. Return the same numbered lines, one per line, between a "
    f"line {cleanup_output.BEGIN_MARKER} and a line {cleanup_output.END_MARKER}. Keep "
    "every number. No other text."
)

_NUMBERED_LINE_RE = re.compile(r"^\s*(\d+)\.\s*(.*)$")


def _splice_sentences(window: str, originals: list[str], replacements: list[str]) -> str:
    """Replace each of ``originals`` with its ``replacements`` counterpart, in
    the order the sentences appear in ``window``.

    Walks the window with ``str.find`` per sentence, advancing the search
    offset past each replacement so a repeated sentence splices into its own
    occurrence rather than the first one. Raises ValueError if a sentence
    can't be located -- the caller treats that as a splice failure and falls
    back to the full-window call.
    """

    result = window
    offset = 0
    for original, respelled in zip(originals, replacements, strict=True):
        idx = result.find(original, offset)
        if idx == -1:
            raise ValueError(f"sentence not found while splicing: {original!r}")
        # Per-sentence short-output guard, same ratio as the full-window check.
        if len(respelled) < len(original) * _PRONUNCIATION_MIN_RATIO:
            respelled = original
        result = result[:idx] + respelled + result[idx + len(original) :]
        offset = idx + len(respelled)
    return result


def _parse_numbered_reply(raw: str, expected: int) -> list[str]:
    """The respelled sentences from a marker-delimited numbered-line reply, in
    order. Raises ValueError on any protocol violation (missing markers, a
    line that is not numbered, numbering that does not cover exactly
    1..expected)."""

    if cleanup_output.BEGIN_MARKER not in raw:
        raise ValueError("sentence-scope reply missing markers")
    parsed: dict[int, str] = {}
    for line in cleanup_output.extract_clean_output(raw).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _NUMBERED_LINE_RE.match(stripped)
        if not match:
            raise ValueError(f"unparseable numbered line: {stripped!r}")
        parsed[int(match.group(1))] = match.group(2).strip()
    if set(parsed.keys()) != set(range(1, expected + 1)):
        raise ValueError("sentence-scope reply numbering mismatch")
    return [parsed[i] for i in range(1, expected + 1)]


async def _pronounce_window_sentence_scope(
    system_prompt: str,
    sentence_prompt: str,
    window: str,
    index: int,
    settings: Settings,
    window_matchers: list[tuple[re.Pattern[str], str]],
    sentence_scope_broken: dict[str, bool],
) -> str:
    """Sentence-scoped pronunciation call: only reference-matched sentences are
    sent to the LLM as numbered lines, cutting tokens on chunks where most
    sentences carry no reference term. Any protocol failure (missing markers,
    unparseable or mismatched numbering) or splice failure (a respelled
    sentence not locatable in the window) falls back to the existing
    full-window call, which has its own marker retry and verbatim fallback.

    A protocol failure also latches ``sentence_scope_broken``: a model that
    ignores the numbered-line contract once will ignore it again, so the rest
    of the job goes straight to chunk scope. Splice failures and windows with
    no selectable sentence are content-specific and do not latch.
    """

    sentences = chunker.split_sentences(window)
    selected = [s for s in sentences if any(pattern.search(s) for pattern, _ in window_matchers)]

    async def _fallback(reason: str) -> str:
        logger.info(
            "Pronunciation sentence-scope pass skipped; falling back to full window",
            extra={
                "event": "pronunciation_sentence_scope_fallback",
                "window_index": index,
                "sentence_count": len(selected),
                "reason": reason,
            },
            exc_info=reason != "no_matching_sentence",
        )
        return await _pronounce_window(system_prompt, window, index, settings)

    if not selected:
        # The chunk matched a term the sentence split broke apart ("St. John"
        # splits after "St."), so no single sentence carries it. The chunk-scope
        # call still sees the whole term.
        return await _fallback("no_matching_sentence")
    numbered = "\n".join(f"{i}. {sentence}" for i, sentence in enumerate(selected, start=1))
    user_message = f"{_PRONUNCIATION_SENTENCE_INSTRUCTION}\n\n{numbered}"
    llm_started = time.monotonic()
    try:
        raw = await _llm_with_retry(sentence_prompt, user_message, settings)
    except Exception:
        return await _fallback("llm_error")
    try:
        replacements = _parse_numbered_reply(raw, len(selected))
    except ValueError:
        sentence_scope_broken["failed"] = True
        return await _fallback("protocol")
    try:
        spliced = _splice_sentences(window, selected, replacements)
    except ValueError:
        return await _fallback("splice")
    llm_ms = int((time.monotonic() - llm_started) * 1000)
    logger.info(
        "Pronunciation window done",
        extra={
            "event": "pronunciation_window_done",
            "window_index": index,
            "llm_ms": llm_ms,
            "input_chars": len(window),
            "scope": "sentence",
            "sentence_count": len(selected),
        },
    )
    return spliced


async def _stage_normalize(job: jobs.Job, chunks: list[str], settings: Settings) -> list[str]:
    """Per-chunk pronunciation + normalization phase (post-chunk, pre-TTS).

    Chunk boundaries come from the cleaned text, so each narration returned
    here stays 1:1 with the chunk the transcript will show (2e). Two layers per
    chunk: the LLM pronunciation pass (reference filtered to the chunk's own
    terms), then the deterministic ``_apply_corrections`` backstop that
    guarantees coverage for anything the LLM missed.
    """

    pronounced = await _pronounce_chunks_with_llm(job.id, chunks, settings)
    narrations = await _apply_corrections_batch(pronounced, settings)
    # Respelling expands text ("PR" -> "P R"); the chunker's cap leaves ~3.6x
    # headroom against the wrapper's request bound, but check rather than assume.
    cap = _WRAPPER_TEXT_CAP
    for index, narration in enumerate(narrations):
        if len(narration) > cap:
            raise ValueError(
                f"normalize stage: chunk {index} narration grew to "
                f"{len(narration)} chars, over the wrapper's {cap}-char request cap"
            )
    _persist_narration(job.episode_id, "\n\n".join(narrations), settings)
    logger.info(
        "Normalize stage complete",
        extra={
            "event": "normalize_complete",
            "chunk_count": len(chunks),
            "input_chars": sum(len(c) for c in chunks),
            "output_chars": sum(len(n) for n in narrations),
        },
    )
    return narrations


def _persist_narration(episode_id: str, text: str, settings: Settings) -> None:
    """Drop the narration text next to the episode's media before TTS runs.

    ``episodes.cleaned_text`` is only written at finalize, so a job that dies in
    TTS -- the longest and most failure-prone stage -- leaves nothing behind to
    diagnose. This file is that evidence. ``sweep_orphan_media`` reclaims it once
    the episode is gone, so a dead job's copy lives about a day.

    Best-effort: a full disk or a read-only volume must not fail an otherwise
    good job.
    """

    path = media_dir(settings) / f"{episode_id}.narration.txt"
    try:
        write_bytes_atomic(path, text.encode("utf-8"))
    except OSError:
        logger.warning(
            "Could not persist narration text; continuing",
            extra={"event": "narration_persist_failed", "path": str(path)},
        )


async def _stage_summary(text: str, settings: Settings) -> str | None:
    """Generate a short show-notes summary of the cleaned narration text.

    Never fails the job: show notes are non-essential, so any error returns None
    and the episode still publishes with the minimal title/author/source
    description. The exception is logged with its traceback (exc_info), so a real
    bug stays visible in the logs rather than being silently lost.
    """

    with database.connection(settings.DATA_DIR) as conn:
        system_prompt = prompt_service.load_effective(conn, "summary")
    # A 2-4 sentence show-notes blurb only needs the article opening, so cap the
    # input -- most articles fit under the cap (no change), and a very long one
    # is summarized from its first ~16K chars instead of billing the full body
    # as input tokens. (Intentionally not windowed like cleanup: the output is
    # tiny and the cap bounds the input.)
    head = text[:_SUMMARY_MAX_INPUT_CHARS]
    user_message = (
        "Summarize the article below per your instructions. Return ONLY the "
        "summary sentences -- no commentary, no greetings, no questions."
        f"\n\n<article>\n{head}\n</article>"
    )
    try:
        summary = (await _llm_with_retry(system_prompt, user_message, settings)).strip()
    except Exception:
        logger.warning(
            "Summary generation failed; episode publishes without show notes",
            extra={"event": "summary_failed"},
            exc_info=True,
        )
        return None
    # Deterministic backstop for the prompt's punctuation contract: the model
    # emits em dashes and curly quotes regardless of instructions, so the ban
    # is enforced on the way out.
    summary = cleanup_output.ascii_punctuation(summary)
    logger.info(
        "Summary generated",
        extra={"event": "summary_complete", "summary_chars": len(summary)},
    )
    return summary or None


# Ceiling on a single retry wait. A provider can ask for minutes; the job
# watchdog would kill the stage long before that, so cap and move on.
_LLM_RETRY_MAX_WAIT = 90.0


def _llm_retry_wait(retry_state) -> float:
    """Backoff for one retry: the provider's own ``retry_after`` when it sent
    one (a 429 window is not something exponential backoff can guess), else
    exponential. Capped either way."""

    from tenacity import wait_exponential

    outcome = retry_state.outcome
    exc = outcome.exception() if outcome is not None else None
    hinted = getattr(exc, "retry_after", None)
    if isinstance(hinted, int | float) and hinted > 0:
        return min(float(hinted), _LLM_RETRY_MAX_WAIT)
    return min(wait_exponential(multiplier=1, min=1)(retry_state), _LLM_RETRY_MAX_WAIT)


async def _llm_with_retry(system: str, user: str, settings: Settings) -> str:
    """Call llm.generate with tenacity retry on transient errors only."""

    from tenacity import (
        AsyncRetrying,
        RetryError,
        retry_if_exception_type,
        stop_after_attempt,
    )

    retrying = AsyncRetrying(
        stop=stop_after_attempt(settings.LLM_RETRY_COUNT),
        wait=_llm_retry_wait,
        retry=retry_if_exception_type((llm.LLMProviderError, llm.LLMTimeoutError)),
        reraise=False,
    )
    try:
        async for attempt in retrying:
            with attempt:
                return await llm.generate(system, user, settings)
    except RetryError as exc:
        inner = exc.last_attempt.exception()
        if isinstance(inner, llm.LLMError):
            raise inner from exc
        raise llm.LLMProviderError(f"LLM retries exhausted: {inner}") from exc
    raise llm.LLMProviderError("LLM retry loop exited without a response")


# --- DB helpers --------------------------------------------------------------
# All of these open and close their own connection. The worker process is the
# only writer in this pipeline, but each helper keeps its scope tight so a
# long-running stage doesn't hold a write lock.


# A job-row write is expected to take milliseconds; anything over this logs a
# slow_db_write warning with the WAL size, to pinpoint the silent multi-minute
# stalls observed between pipeline stages (suspected checkpoint-on-close work
# against a WAL left huge by a bulk lexicon import).
_SLOW_DB_WRITE_SECONDS = 1.0


def _timed_job_write(op: str, settings: Settings, write) -> None:
    started = time.monotonic()
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        write(conn)
    finally:
        conn.close()
    elapsed = time.monotonic() - started
    if elapsed > _SLOW_DB_WRITE_SECONDS:
        try:
            wal_bytes = database.db_path(settings.DATA_DIR).with_suffix(".db-wal").stat().st_size
        except OSError:
            wal_bytes = None
        logger.warning(
            "Slow job-row write",
            extra={
                "event": "slow_db_write",
                "op": op,
                "duration_ms": int(elapsed * 1000),
                "wal_bytes": wal_bytes,
            },
        )


def _set_stage(job_id: str, stage: str, settings: Settings) -> None:
    _timed_job_write("set_stage", settings, lambda conn: jobs.set_stage(conn, job_id, stage))
    # The DB row and the watchdog track the same signal; keep them in step.
    _beat()


def _set_progress(job_id: str, current: int, total: int, settings: Settings) -> None:
    _timed_job_write(
        "set_progress", settings, lambda conn: jobs.set_progress(conn, job_id, current, total)
    )
    _beat()


def _persist_failure(job_id: str, *, stage: str, error: str, settings: Settings) -> None:
    conn = database.connect(database.db_path(settings.DATA_DIR))
    try:
        jobs.mark_failed(conn, job_id, stage=stage, error=error)
    finally:
        conn.close()


def _last_stage(job_id: str, settings: Settings) -> str | None:
    job = _load_job(job_id, settings)
    return job.stage if job else None
