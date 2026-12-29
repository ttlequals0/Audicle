"""SQLite connection helpers and idempotent migration runner.

Pattern lifted from MinusPod's database/schema/__init__.py with these Audicle
fixes:
- Migrations run inside explicit BEGIN IMMEDIATE / COMMIT so the migration body
  and the schema_migrations INSERT are atomic even though the connection is in
  autocommit mode for everything else (sqlite3's ``with conn:`` is a no-op
  under ``isolation_level=None``).
- WAL is checkpointed (TRUNCATE) before the backup copy so the .db file is
  self-contained; the -wal / -shm sidecars never need to ride along.
- Application-managed updated_at: every UPDATE statement sets it explicitly
  (no triggers). MinusPod's schema leaves updated_at frozen on writes; Audicle
  does not.
- A pending-aware retry loop: only un-applied migrations are re-run on a lock
  retry, so a transient lock can't trigger a duplicate INSERT.
"""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import sqlite3
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core import paths
from app.services import lexicon

logger = logging.getLogger("app.core.database")

DB_FILENAME = "podcast.db"
LOCK_FILENAME = ".migration.lock"
REFERENCE_LOCK_FILENAME = ".reference.lock"
LEXICON_SYNC_LOCK_FILENAME = ".lexicon-sync.lock"
BACKUP_PREFIX = "podcast.db.backup-"


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def db_path(data_dir: Path) -> Path:
    return Path(data_dir) / DB_FILENAME


def connect(
    path: Path, *, timeout: float = 30.0, check_same_thread: bool = True
) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode and a sane synchronous setting.

    Falls back to DELETE journal if the WAL pragma fails (typically a filesystem
    that doesn't support shared-memory mapping), then retries WAL once the journal
    has been reset. Mirrors MinusPod's WAL-fallback logic.

    ``check_same_thread=False`` is for request-scoped connections (see
    ``deps.get_conn``): FastAPI may create the connection on one thread and use it
    on another within a single request. It is never shared concurrently, so the
    same-thread assertion is safe to relax there. Background/worker callers keep
    the default ``True``.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path), timeout=timeout, isolation_level=None, check_same_thread=check_same_thread
    )
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        logger.warning("WAL pragma failed; falling back to DELETE journal and retrying")
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA wal_autocheckpoint=1000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def connection(
    data_dir: Path, *, timeout: float = 30.0, check_same_thread: bool = True
) -> Iterator[sqlite3.Connection]:
    """``with connection(settings.DATA_DIR) as conn:`` — replaces every
    open + try/finally close pair across services and routes.

    Identical semantics to ``connect(db_path(data_dir))`` plus guaranteed
    close on exception; written as a context manager so the 20-odd call
    sites collapse to one line.
    """

    conn = connect(db_path(data_dir), timeout=timeout, check_same_thread=check_same_thread)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def flock_exclusive(data_dir: Path, filename: str) -> Iterator[None]:
    """Hold an exclusive fcntl.flock on ``data_dir/filename`` for the block.

    The lock lives on the kernel file descriptor, so it serializes across
    processes (the ``uvicorn --workers N`` case) -- unlike an in-process
    asyncio.Lock, which each worker holds its own copy of.
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = data_dir / filename
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextmanager
def migration_lock(data_dir: Path) -> Iterator[None]:
    """Serialize concurrent startups via fcntl.flock on .migration.lock."""

    with flock_exclusive(data_dir, LOCK_FILENAME):
        yield


@contextmanager
def lexicon_sync_lock(data_dir: Path) -> Iterator[None]:
    """Serialize the base-lexicon import across the web and worker processes.

    Deliberately a separate lock from ``migration_lock``: the import can take
    tens of minutes on slow disks, and holding the migration lock for that long
    blocked the other process's startup migration check, so the app never bound
    its port (#126). Sync contends only with itself; startup never waits on it.
    """

    with flock_exclusive(data_dir, LEXICON_SYNC_LOCK_FILENAME):
        yield


@contextmanager
def upload_staging_lock(
    data_dir: Path, episode_id: str, *, blocking: bool = True
) -> Iterator[bool]:
    data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(data_dir / f".upload-{episode_id}.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@asynccontextmanager
async def reference_lock_async(data_dir: Path) -> AsyncIterator[None]:
    """Cross-process exclusive lock for the reference-voice critical section,
    safe to hold across awaits.

    A slot audition (``/api/v1/reference/slots/{n}/audition``) selects a slot on the
    wrapper, generates, then reloads the resting voice; an in-process asyncio.Lock can't
    serialize those across ``uvicorn --workers N``, so two auditions race and one can
    leave the wrapper switched to the wrong slot. This flock closes that gap.

    Uses a non-blocking flock with async retry rather than a blocking acquire on
    a worker thread: every suspension point is an ``asyncio.sleep`` holding only
    the fd (which the ``finally`` always closes), so a cancelled request -- e.g.
    the client disconnecting during a contended wait -- can never orphan the
    lock. A blocking ``flock`` run via ``asyncio.to_thread`` could be cancelled
    after the thread acquired the lock, leaving it held until process exit.
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(data_dir / REFERENCE_LOCK_FILENAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _backup_db(conn: sqlite3.Connection, path: Path, tag: str = "") -> Path | None:
    """Write a verified, consistent SQLite snapshot, always mode 0600 (it can hold secrets); ``tag`` names the reason."""

    if not path.exists():
        return None
    stamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = path.with_name(f"{BACKUP_PREFIX}{tag}{stamp}")
    suffix = 1
    while dest.exists():
        dest = path.with_name(f"{BACKUP_PREFIX}{tag}{stamp}-{suffix}")
        suffix += 1
    temporary = path.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        backup_conn = sqlite3.connect(temporary)
        try:
            conn.backup(backup_conn)
            backup_conn.execute("PRAGMA journal_mode=DELETE")
            result = backup_conn.execute("PRAGMA integrity_check").fetchone()
        finally:
            backup_conn.close()
        if result is None or result[0] != "ok":
            raise sqlite3.DatabaseError("backup integrity check failed")
        os.chmod(temporary, 0o600)
        os.replace(temporary, dest)
    except Exception:
        for artifact in (temporary, Path(f"{temporary}-wal"), Path(f"{temporary}-shm")):
            with suppress(OSError):
                artifact.unlink()
        logger.exception("DB backup failed before migrations", extra={"event": "db_backup_failed"})
        raise
    logger.info(
        "DB backup written before migrations",
        extra={"event": "db_backup", "path": str(dest)},
    )
    return dest


def snapshot(conn: sqlite3.Connection, tag: str) -> Path:
    """Snapshot the database ``conn`` is open on, beside it and pruned like the migration backups."""

    file = conn.execute("PRAGMA database_list").fetchone()["file"]
    dest = _backup_db(conn, Path(file), tag)
    if dest is None:
        raise OSError("database file not found for snapshot")
    return dest


# Migrations are idempotent: each one checks current schema state before applying.
# Order matters; new migrations append to the list and never mutate prior ones.

Migration = Callable[[sqlite3.Connection], None]


def _m001_initial_schema(conn: sqlite3.Connection) -> None:
    """Schema: jobs and episodes."""

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id           TEXT PRIMARY KEY,
            url          TEXT NOT NULL,
            episode_id   TEXT NOT NULL,
            status       TEXT NOT NULL,
            stage        TEXT,
            error        TEXT,
            created_at   TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at   TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS episodes (
            id              TEXT PRIMARY KEY,
            job_id          TEXT REFERENCES jobs(id),
            title           TEXT,
            author          TEXT,
            original_url    TEXT NOT NULL UNIQUE,
            audio_path      TEXT,
            artwork_path    TEXT,
            transcript_vtt  TEXT,
            duration_secs   INTEGER,
            pub_date        TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            created_at      TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at      TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_episodes_pub_date ON episodes(pub_date DESC)")


def _m002_settings_kv(conn: sqlite3.Connection) -> None:
    """Settings key/value store (podcast:guid, future runtime knobs)."""

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key         TEXT PRIMARY KEY,
            value       TEXT NOT NULL,
            updated_at  TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        )
        """
    )


def _m003_auth_lockout(conn: sqlite3.Connection) -> None:
    """Track failed login attempts + lockout window per identifier.

    ``identifier`` is the lower-cased username (single-user admin today but
    the schema doesn't bake that in). ``lockout_until`` is the ISO timestamp
    after which the next login attempt is allowed; NULL means no current
    lockout.
    """

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_lockout (
            identifier        TEXT PRIMARY KEY,
            failed_attempts   INTEGER NOT NULL DEFAULT 0,
            last_attempt_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            lockout_until     TEXT
        )
        """
    )


def _m004_runtime_settings(conn: sqlite3.Connection) -> None:
    """Operator-tunable settings that override env defaults at
    request time. Keys are constrained to the Phase-10 allowlist; values
    are stored as strings and coerced by the resolver."""

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runtime_settings (
            key         TEXT PRIMARY KEY,
            value       TEXT NOT NULL,
            updated_at  TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        )
        """
    )


def _m005_episode_summary(conn: sqlite3.Connection) -> None:
    """Add the episode show-notes summary column.

    Additive ALTER (NULL for existing rows); the feed falls back to the
    title/author/source description when ``summary`` is NULL, so old episodes
    keep rendering unchanged.
    """

    conn.execute("ALTER TABLE episodes ADD COLUMN summary TEXT")


def _m006_job_progress(conn: sqlite3.Connection) -> None:
    """Add per-stage progress counters so the UI can show "chunk X of Y".

    Additive (NULL for existing/older jobs and for stages that don't report
    progress). Populated by the tts/cleanup stages; reset on each stage change.
    """

    conn.execute("ALTER TABLE jobs ADD COLUMN progress_current INTEGER")
    conn.execute("ALTER TABLE jobs ADD COLUMN progress_total INTEGER")


def _m007_episode_cleaned_text_size(conn: sqlite3.Connection) -> None:
    """Store the cleaned article text (the TTS input) and the audio file size.

    ``cleaned_text`` lets the API serve the cleaned article per episode (it was
    previously discarded after chunking). ``audio_size_bytes`` is recorded at
    finalize so the episodes list and RSS enclosure no longer stat() the file per
    request. Both are additive/NULL for episodes processed before 0.6.0; readers
    fall back (stat the file, or 404 the text) when NULL.
    """

    conn.execute("ALTER TABLE episodes ADD COLUMN cleaned_text TEXT")
    conn.execute("ALTER TABLE episodes ADD COLUMN audio_size_bytes INTEGER")


def _m008_backfill_cleaned_text_from_vtt(conn: sqlite3.Connection) -> None:
    """Backfill ``cleaned_text`` from the existing VTT for pre-0.6.0 episodes.

    Migration 007 added ``cleaned_text`` as NULL for existing rows, so
    ``/media/{id}.txt`` 404s for episodes processed before 0.6.0 even though
    their transcript still holds the narrated words. Reconstruct the text from
    the VTT. Additive UPDATE only -- rows without a usable VTT stay NULL -- and
    idempotent, since it only touches rows still NULL.
    """

    # Local import: keep core->services dependency at call time, not module load.
    from app.services import transcript

    rows = conn.execute(
        "SELECT id, transcript_vtt FROM episodes "
        "WHERE cleaned_text IS NULL AND transcript_vtt IS NOT NULL AND transcript_vtt != ''"
    ).fetchall()
    for row in rows:
        text = transcript.text_from_vtt(row["transcript_vtt"])
        if text:
            conn.execute(
                "UPDATE episodes SET cleaned_text = ? WHERE id = ?",
                (text, row["id"]),
            )


def _m009_job_started_at(conn: sqlite3.Connection) -> None:
    """Add the timestamp set when the worker claims a job (queued -> processing).

    Lets the UI show true synthesis time (started_at..updated_at) instead of
    queue-wait-inclusive elapsed. Additive/NULL for jobs created before 0.11.0
    and for any job still queued; readers skip the duration when NULL.
    """

    conn.execute("ALTER TABLE jobs ADD COLUMN started_at TEXT")


def _m010_episode_revision(conn: sqlite3.Connection) -> None:
    """Add a per-episode reprocess counter. Starts at 1 for every existing/new
    episode; the finalize upsert increments it on each in-place reprocess.

    Historically the feed GUID carried ``-r{revision}``, but that reset to 1 on a
    delete-then-resubmit and collided the GUID; the feed now versions the GUID by
    ``updated_at`` instead. The column is retained as an audit/debug counter.
    """

    conn.execute("ALTER TABLE episodes ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")


def _legacy_corrections_path() -> Path:
    """Where the pre-0.12.0 bind-mounted pronunciation dictionary lives, read once
    by the import migration. A function (not a constant) so tests can patch it."""

    return paths.corrections_dir() / "pronunciation.json"


def _m011_import_corrections_to_db(conn: sqlite3.Connection) -> None:
    """Import a legacy on-disk pronunciation dictionary into the settings table.

    Corrections moved from a bind-mounted ``pronunciation.json`` to a DB row in
    0.12.0. An operator who customized the dictionary has it on disk; import it
    once (only if no DB row exists yet and the file is non-empty) so the move
    preserves their entries. The empty default makes "non-empty == customized"
    unambiguous. Writes via raw ``conn.execute`` (no commit) so it stays inside
    the migration's atomic transaction.
    """

    import json

    # Local import: keep the core->services dependency at call time, not load.
    from app.services import corrections, settings_store

    existing = conn.execute(
        "SELECT 1 FROM settings WHERE key = ?", (settings_store.PRONUNCIATION_KEY,)
    ).fetchone()
    if existing is not None:
        return
    try:
        dictionary = corrections.load(_legacy_corrections_path())
    except (ValueError, OSError) as exc:
        logger.warning(
            "Legacy corrections file unreadable; skipping DB import",
            extra={"event": "corrections_import_skipped", "error": str(exc)},
        )
        return
    if not dictionary:
        return
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)",
        (settings_store.PRONUNCIATION_KEY, json.dumps(dictionary, ensure_ascii=False)),
    )


def _m012_lexicon_table(conn: sqlite3.Connection) -> None:
    """Create the ``lexicon`` table and load seed rows + migrate the user dict.

    All pronunciation data moves into one table: the curated seed CSV as read-only
    ``origin='seed'`` rows, and the legacy flat ``settings.pronunciation_dict`` as
    editable ``origin='user'`` rows. The legacy settings row is preserved (never lose
    data). Runs via raw ``conn.execute`` (no commit) inside the migration's atomic
    transaction.
    """

    import json

    from app.services import lexicon, seed_corrections, settings_store

    lexicon.create_schema(conn)

    try:
        seed_entries = seed_corrections.load_seed(seed_corrections.seed_path())
    except Exception:
        logger.warning("Seed CSV unreadable during lexicon import", exc_info=True)
        seed_entries = []
    lexicon.import_readonly(conn, "seed", seed_corrections.build_lexicon_rows(seed_entries))

    existing = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (settings_store.PRONUNCIATION_KEY,)
    ).fetchone()
    if existing and existing["value"]:
        try:
            flat = json.loads(existing["value"])
        except (ValueError, TypeError):
            flat = {}
        user_rows = {
            k: seed_corrections.lexicon_row(k, v, None, "user-migrated")
            for k, v in (flat.items() if isinstance(flat, dict) else [])
            if isinstance(k, str) and isinstance(v, str) and k and v
        }
        if user_rows:
            lexicon.insert_entries(conn, "user", user_rows, read_only=False)


def _m013_episode_source_type(conn: sqlite3.Connection) -> None:
    """Add source provenance columns for the direct file-upload feature (0.30.0).

    ``source_type`` distinguishes a URL-sourced episode ('url', the default for
    every existing row) from an uploaded document ('upload'); the RSS feed and
    Feed UI branch on it so an upload's synthetic ``upload://`` original_url is
    never rendered as a broken hyperlink. ``source_filename`` is the original
    uploaded filename, shown in place of a source domain. Both additive: existing
    rows default to 'url' / NULL and keep rendering unchanged.
    """

    conn.execute("ALTER TABLE episodes ADD COLUMN source_type TEXT NOT NULL DEFAULT 'url'")
    conn.execute("ALTER TABLE episodes ADD COLUMN source_filename TEXT")


def _m014_job_columns(conn: sqlite3.Connection) -> None:
    """Add the reference-voice slot and reprocess flag to jobs (0.31.0).

    ``voice_id`` records which reference slot a job used (NULL = legacy voice.wav
    or a pre-0.31.0 row). ``reprocess`` persists what was a transient create_job
    param so webhooks and the Recents UI can tell a first run from a reprocess.
    Both additive; existing rows get NULL / 0.
    """

    conn.execute("ALTER TABLE jobs ADD COLUMN voice_id TEXT")
    conn.execute("ALTER TABLE jobs ADD COLUMN reprocess INTEGER NOT NULL DEFAULT 0")


def _m015_upload_max_mb(conn: sqlite3.Connection) -> None:
    """Convert a stored UPLOAD_MAX_BYTES override to UPLOAD_MAX_MB (0.31.0).

    The upload cap moved from bytes to megabytes. An operator who set the bytes
    value via the Settings UI has a ``runtime_settings`` row; convert it in place so
    the cap is preserved across the rename (the env-var fallback is handled in
    config). Idempotent: only writes the new key when the old exists and the new
    doesn't, then drops the old key. Runs via raw execute inside the migration txn.
    """

    import json

    old = conn.execute(
        "SELECT value FROM runtime_settings WHERE key = 'UPLOAD_MAX_BYTES'"
    ).fetchone()
    if old is None:
        return
    has_new = conn.execute("SELECT 1 FROM runtime_settings WHERE key = 'UPLOAD_MAX_MB'").fetchone()
    if has_new is None:
        try:
            mb = max(1, int(json.loads(old["value"])) // (1024 * 1024))
        except (ValueError, TypeError):
            mb = None
        if mb is not None:
            conn.execute(
                "INSERT INTO runtime_settings (key, value) VALUES ('UPLOAD_MAX_MB', ?)",
                (json.dumps(mb),),
            )
    conn.execute("DELETE FROM runtime_settings WHERE key = 'UPLOAD_MAX_BYTES'")


def _m016_episode_voice_label(conn: sqlite3.Connection) -> None:
    """Add a human-readable ``voice_label`` to episodes and backfill it (0.31.x).

    New episodes get the label at finalize. For existing rows, derive it from the
    job's ``voice_id``: a NULL/blank id (or a job since purged) means the legacy
    ``voice.wav`` -- which is all any pre-slots episode could have used -- so it
    backfills to 'Default'; a recorded slot backfills to 'Slot N' (the slot's
    display label, if any, is restored on the next reprocess).
    """

    conn.execute("ALTER TABLE episodes ADD COLUMN voice_label TEXT")
    conn.execute(
        """
        UPDATE episodes SET voice_label = COALESCE((
            SELECT CASE
                WHEN j.voice_id IS NULL OR j.voice_id = '' THEN 'Default'
                ELSE 'Slot ' || j.voice_id
            END
            FROM jobs j WHERE j.id = episodes.job_id
        ), 'Default')
        WHERE voice_label IS NULL
        """
    )


def _reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """Re-import the seed corrections from the shipped CSV, replacing only the read-only
    ``origin='seed'`` rows -- user corrections and base rows are untouched. The seed-resync
    migrations call this so an existing DB picks up a later trim of the seed list; a fresh
    DB that already loaded the current CSV in ``_m012`` gets an identical no-op re-import."""

    from app.services import lexicon, seed_corrections

    try:
        seed_entries = seed_corrections.load_seed(seed_corrections.seed_path())
    except Exception:
        logger.warning("Seed CSV unreadable during re-import", exc_info=True)
        return
    lexicon.import_readonly(conn, "seed", seed_corrections.build_lexicon_rows(seed_entries))


def _m017_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.34.0: re-sync the seed after the pseudo-phonetic respellings were removed."""

    _reimport_seed_lexicon(conn)


def _m019_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.36.0: re-sync the seed after the letter-spelled acronyms were removed -- Chatterbox
    pronounces common acronyms natively, so the spaced 'C E O' form was an XTTS-2-era crutch."""

    _reimport_seed_lexicon(conn)


def _m020_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.40.0: re-sync the seed after every spaced-letter abbreviation was rewritten as
    run-together phonetic letter-words ('B S D' -> 'bee ess dee') and EBITDA/EBIT were
    added -- the spaced form was reading awkwardly in Chatterbox."""

    _reimport_seed_lexicon(conn)


def _m021_drop_lexicon_ipa_column(conn: sqlite3.Connection) -> None:
    """0.43.0: drop the unused ``lexicon.ipa`` column. Chatterbox is text-only, so IPA
    never reached narration -- it only fed the (now-removed) PLS export. Rebuild rather
    than ``ALTER TABLE ... DROP COLUMN`` so the migration is portable to any SQLite build.

    Every user/seed/base row is copied verbatim; only the always-derived ``ipa`` column
    is dropped (no data loss). Idempotent: a no-op on a fresh DB whose ``lexicon`` was
    created by the current ipa-less schema. Runs inside the migration's atomic transaction.
    """

    from app.services import lexicon

    cols = {row["name"] for row in conn.execute("PRAGMA table_info(lexicon)")}
    if "ipa" not in cols:
        return
    conn.execute("ALTER TABLE lexicon RENAME TO lexicon_old")
    lexicon.create_schema(conn)
    conn.execute(
        "INSERT INTO lexicon (origin, input_text, input_fold, mode, spoken, "
        "case_sensitive, confidence, source, notes, read_only) "
        "SELECT origin, input_text, input_fold, mode, spoken, case_sensitive, "
        "confidence, source, notes, read_only FROM lexicon_old"
    )
    conn.execute("DROP TABLE lexicon_old")


def _m022_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.44.0: re-sync the seed after the letter-word 'ay' respellings were rewritten as
    bare capital A ('open ay eye' -> 'open A eye' -- Chatterbox voiced 'ay' as 'aye'),
    Claude changed to 'clawed', and a bare 'AI' entry was added."""

    _reimport_seed_lexicon(conn)


def _m023_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.46.0: re-sync the seed after the live (verb)/live (adjective) homograph rows
    were added -- Chatterbox guesses the wrong reading of bare 'live' in both
    directions, and the seed's homograph family had every common pair except it."""

    _reimport_seed_lexicon(conn)


def _m026_lexicon_input_text_index(conn: sqlite3.Connection) -> None:
    """0.56.3: index lexicon.input_text for the exact-case half of lookup().
    The PK (origin, input_text) cannot serve a bare input_text probe, so the
    aggressive base-lexicon pass full-scanned the table once per token,
    costing about four minutes of normalize per episode."""

    conn.execute("CREATE INDEX IF NOT EXISTS idx_lexicon_input_text ON lexicon(input_text)")


def _m027_episode_generations(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE episodes ADD COLUMN generation_token TEXT")
    conn.execute(
        """CREATE TABLE episode_generations (
        episode_id TEXT NOT NULL, token TEXT NOT NULL, audio_path TEXT, artwork_path TEXT,
        transcript_vtt TEXT, chapters_json TEXT, cleaned_text TEXT, audio_size_bytes INTEGER,
        duration_secs INTEGER, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
        PRIMARY KEY (episode_id, token), FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE)"""
    )
    rows = conn.execute(
        "SELECT id, audio_path, artwork_path, transcript_vtt, chapters_json, "
        "cleaned_text, audio_size_bytes, duration_secs, updated_at FROM episodes"
    )
    for row in rows:
        token = str(
            int(datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00")).timestamp())
        )
        conn.execute(
            "INSERT INTO episode_generations (episode_id, token, audio_path, artwork_path, transcript_vtt, chapters_json, cleaned_text, audio_size_bytes, duration_secs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                token,
                row["audio_path"],
                row["artwork_path"],
                row["transcript_vtt"],
                row["chapters_json"],
                row["cleaned_text"],
                row["audio_size_bytes"],
                row["duration_secs"],
            ),
        )
        conn.execute("UPDATE episodes SET generation_token = ? WHERE id = ?", (token, row["id"]))


def _m028_lexicon_generations(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(lexicon)")}
    if "generation" in columns:
        return
    conn.execute("ALTER TABLE lexicon RENAME TO lexicon_old")
    conn.execute("DROP INDEX IF EXISTS idx_lexicon_fold")
    conn.execute("DROP INDEX IF EXISTS idx_lexicon_input_text")
    lexicon.create_schema(conn)
    conn.execute(
        "INSERT INTO lexicon (origin, generation, input_text, input_fold, mode, spoken, "
        "case_sensitive, confidence, source, notes, read_only) "
        "SELECT origin, 0, input_text, input_fold, mode, spoken, case_sensitive, "
        "confidence, source, notes, read_only FROM lexicon_old"
    )
    conn.execute("DROP TABLE lexicon_old")


def _m029_feed_revision(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE feed_state (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, "
        "modified_at TEXT NOT NULL, settings_fingerprint TEXT NOT NULL DEFAULT '', "
        "ims_ambiguous INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "INSERT INTO feed_state(id,revision,modified_at) "
        "VALUES(1,0,strftime('%Y-%m-%dT%H:%M:%fZ','now'))"
    )


def _m030_episode_audio_generation(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE episodes ADD COLUMN audio_generation_token TEXT")
    conn.execute("ALTER TABLE episodes ADD COLUMN guid_generation_token TEXT")
    conn.execute(
        "UPDATE episodes SET audio_generation_token = generation_token, "
        "guid_generation_token = generation_token "
        "WHERE audio_path IS NOT NULL"
    )


def _m025_episode_chapters_json(conn: sqlite3.Connection) -> None:
    """0.51.0: Podcasting 2.0 chapters document per episode, stored like
    transcript_vtt. NULL for every pre-existing row (chapters are generated
    only for new or reprocessed episodes)."""

    conn.execute("ALTER TABLE episodes ADD COLUMN chapters_json TEXT")


def _m024_reimport_seed_lexicon(conn: sqlite3.Connection) -> None:
    """0.50.1: re-sync the seed after the AI respellings were hyphenated. 'A eye' and
    'open A eye' let the leading bare A reduce to the article 'a' and vanish (heard as
    just 'eye'), so both are now 'A-eye'. LLM needed no seed row: acronyms without one
    reach Chatterbox verbatim by design (019), and the pronunciation prompt now forbids
    the letter-spacing the LLM pass had been improvising."""

    _reimport_seed_lexicon(conn)


def _m018_voice_wav_to_slot1(conn: sqlite3.Connection) -> None:
    """Migrate the legacy committed ``voice.wav`` into voice slot 1 (0.35.0).

    The slots-only model dropped the separate ``voice.wav`` as the default voice.
    On an existing install the operator's committed clip lives at
    ``reference/voice.wav``; copy it into the lowest empty slot it can take (slot 1)
    so that voice survives the cut-over. Copy, not move, so a rollback to pre-0.35.0
    still finds ``voice.wav``. A no-op when there is no committed clip (a fresh
    install -- the operator uploads slots directly) or slot 1 is already filled. This
    touches the bind-mounted reference dir, not ``conn``; the unused parameter keeps the
    migration signature uniform. Best-effort: a copy failure (e.g. a read-only mount) is
    logged and swallowed so it never blocks app boot. The write is atomic (temp +
    os.replace), so a crash mid-copy can't leave a truncated slot the ``slot1.is_file()``
    guard would then treat as filled.
    """

    from app.services import voices
    from app.services.atomic_write import write_bytes_atomic

    legacy = voices.voices_dir().parent / "voice.wav"
    slot1 = voices.slot_path(1)
    if not legacy.is_file() or slot1.is_file():
        return
    try:
        write_bytes_atomic(slot1, legacy.read_bytes(), prefix=".slot-migrate-")
    except OSError:
        logger.warning(
            "Could not migrate voice.wav into slot 1; upload a voice slot via the UI",
            extra={"event": "voice_wav_migrate_failed"},
            exc_info=True,
        )
        return
    logger.info(
        "Migrated legacy voice.wav into slot 1",
        extra={"event": "voice_wav_migrated_to_slot1"},
    )


def _m031_books(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS books ("
        "id TEXT PRIMARY KEY, "
        "source_uri TEXT NOT NULL UNIQUE, "
        "filename TEXT NOT NULL, "
        "format TEXT NOT NULL, "
        "title TEXT, "
        "author TEXT, "
        "season_number INTEGER NOT NULL UNIQUE, "
        "has_cover INTEGER NOT NULL DEFAULT 0, "
        "voice_id TEXT, "
        "created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS book_chapters ("
        "book_id TEXT NOT NULL, "
        "idx INTEGER NOT NULL, "
        "title TEXT NOT NULL, "
        "locator TEXT NOT NULL, "
        "word_count INTEGER NOT NULL, "
        "char_count INTEGER NOT NULL, "
        "selectable INTEGER NOT NULL, "
        "default_selected INTEGER NOT NULL, "
        "requested INTEGER NOT NULL DEFAULT 0, "
        "episode_id TEXT NOT NULL UNIQUE, "
        "completed_at TEXT, "
        "PRIMARY KEY (book_id, idx))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_episode_id ON jobs(episode_id)")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(episodes)")}
    for column in ("season_number", "episode_number"):
        if column not in columns:
            conn.execute(f"ALTER TABLE episodes ADD COLUMN {column} INTEGER")


MAX_CRASH_RECOVERIES = 3


def _m032_job_recovery_count(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE jobs ADD COLUMN recovery_count INTEGER NOT NULL DEFAULT 0")


def _m033_short_chapters_selectable(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE book_chapters SET selectable = 1 WHERE selectable = 0 AND char_count > 0")


def _m034_feeds(conn: sqlite3.Connection) -> None:
    """Multiple feeds: move the single feed's settings, guid, epoch and revision
    state into a ``feeds`` default row, and tag every episode, job and book with it."""

    from app.config import Settings, get_settings
    from app.services import feeds, runtime_settings, settings_store, slug

    conn.execute(
        "CREATE TABLE feeds ("
        "id TEXT PRIMARY KEY, "
        "is_default INTEGER NOT NULL DEFAULT 0, "
        "title TEXT NOT NULL, "
        "slug TEXT NOT NULL UNIQUE, "
        "description TEXT, author TEXT, email TEXT, language TEXT, "
        "category TEXT, artwork_url TEXT, artwork_version TEXT, "
        "explicit INTEGER, auth_enabled INTEGER, "
        "auth_key TEXT NOT NULL, "
        "retention_days INTEGER, "
        "podcast_guid TEXT NOT NULL, "
        "guid_epoch INTEGER NOT NULL DEFAULT 0, "
        "revision INTEGER NOT NULL DEFAULT 0, "
        "modified_at TEXT NOT NULL, "
        "settings_fingerprint TEXT NOT NULL DEFAULT '', "
        "ims_ambiguous INTEGER NOT NULL DEFAULT 0, "
        "created_at TEXT NOT NULL)"
    )
    conn.execute("CREATE UNIQUE INDEX feeds_one_default ON feeds(is_default) WHERE is_default = 1")
    conn.execute(
        "CREATE TABLE feed_host_rules ("
        "host TEXT PRIMARY KEY, "
        "feed_id TEXT NOT NULL REFERENCES feeds(id) ON DELETE CASCADE)"
    )

    # Frozen key list: a later edit to the live constants must not change this migration.
    feed_keys = (
        "FEED_TITLE",
        "FEED_DESCRIPTION",
        "FEED_AUTHOR",
        "FEED_EMAIL",
        "FEED_LANGUAGE",
        "FEED_CATEGORY",
        "FEED_EXPLICIT",
        "FEED_ARTWORK_URL",
        "FEED_AUTH_ENABLED",
        "FEED_AUTH_KEY",
        "RETENTION_DAYS",
    )
    # Auth fields with no stored override stay unset so the environment keeps applying.
    auth_keys = ("FEED_AUTH_ENABLED", "FEED_AUTH_KEY")
    base = get_settings()
    stored = {
        row["key"]: row["value"]
        for row in conn.execute("SELECT key, value FROM runtime_settings")
        if row["key"] in (*feed_keys, "BASE_URL")
    }

    def _stored_value(key: str) -> Any:
        # One bad stored value falls back to the env value for that key only.
        if key not in stored:
            return None if key in auth_keys else getattr(base, key)
        try:
            coerced = runtime_settings._coerce_for_field(stored[key], Settings.model_fields[key].annotation)
            return getattr(Settings.model_validate({**base.model_dump(), key: coerced}), key)
        except ValueError:
            logger.warning(
                "Stored feed setting is invalid; using the environment value",
                extra={"event": "feed_migration_setting_fallback", "key": key},
            )
            return None if key in auth_keys else getattr(base, key)

    effective = SimpleNamespace(**{key: _stored_value(key) for key in (*feed_keys, "BASE_URL")})

    def _setting(key: str) -> str | None:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return None if row is None else row["value"]

    guid = _setting("podcast_guid") or settings_store.derive_podcast_guid(effective.BASE_URL)
    try:
        epoch = int(_setting("feed_guid_epoch") or 0)
    except ValueError:
        epoch = 0
    state = conn.execute(
        "SELECT revision, modified_at, settings_fingerprint, ims_ambiguous "
        "FROM feed_state WHERE id = 1"
    ).fetchone()
    now = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    revision, modified_at, fingerprint, ambiguous = (
        (0, now, "", 0)
        if state is None
        else (
            state["revision"],
            state["modified_at"],
            state["settings_fingerprint"],
            state["ims_ambiguous"],
        )
    )
    feed_id = feeds.new_feed_id()
    conn.execute(
        "INSERT INTO feeds (id, is_default, title, slug, description, author, email, language, "
        "category, artwork_url, explicit, auth_enabled, auth_key, retention_days, podcast_guid, "
        "guid_epoch, revision, modified_at, settings_fingerprint, ims_ambiguous, created_at) "
        "VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            feed_id,
            effective.FEED_TITLE,
            slug.feed_slug(effective.FEED_TITLE),
            effective.FEED_DESCRIPTION,
            effective.FEED_AUTHOR,
            effective.FEED_EMAIL,
            effective.FEED_LANGUAGE,
            effective.FEED_CATEGORY,
            effective.FEED_ARTWORK_URL,
            int(effective.FEED_EXPLICIT),
            None if effective.FEED_AUTH_ENABLED is None else int(effective.FEED_AUTH_ENABLED),
            effective.FEED_AUTH_KEY or "",
            effective.RETENTION_DAYS,
            guid,
            epoch,
            revision,
            modified_at,
            fingerprint,
            ambiguous,
            now,
        ),
    )

    for table in ("episodes", "jobs", "books"):
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "feed_id" not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN feed_id TEXT")
        conn.execute(f"UPDATE {table} SET feed_id = ?", (feed_id,))
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_episodes_feed_pub ON episodes(feed_id, pub_date DESC)"
    )

    conn.execute(
        f"DELETE FROM runtime_settings WHERE key IN ({','.join('?' for _ in feed_keys)})",
        feed_keys,
    )
    conn.execute("DELETE FROM settings WHERE key IN ('podcast_guid', 'feed_guid_epoch')")
    conn.execute("DROP TABLE feed_state")


def _m035_book_m4b(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS book_m4b ("
        "book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, "
        "state TEXT NOT NULL, "
        "requested_at TEXT, "
        "built_at TEXT, "
        "error TEXT, "
        "bitrate_kbps INTEGER, "
        "size_bytes INTEGER, "
        "duration_secs REAL, "
        "chapters_json TEXT, "
        "skipped_json TEXT)"
    )


def _m036_service_events(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS service_events ("
        "kind TEXT PRIMARY KEY, "
        "at TEXT NOT NULL, "
        "outcome TEXT NOT NULL, "
        "provider TEXT, "
        "model TEXT, "
        "error_class TEXT)"
    )


MIGRATIONS: list[tuple[str, Migration]] = [
    ("001_initial_schema", _m001_initial_schema),
    ("002_settings_kv", _m002_settings_kv),
    ("003_auth_lockout", _m003_auth_lockout),
    ("004_runtime_settings", _m004_runtime_settings),
    ("005_episode_summary", _m005_episode_summary),
    ("006_job_progress", _m006_job_progress),
    ("007_episode_cleaned_text_size", _m007_episode_cleaned_text_size),
    ("008_backfill_cleaned_text_from_vtt", _m008_backfill_cleaned_text_from_vtt),
    ("009_job_started_at", _m009_job_started_at),
    ("010_episode_revision", _m010_episode_revision),
    ("011_import_corrections_to_db", _m011_import_corrections_to_db),
    ("012_lexicon_table", _m012_lexicon_table),
    ("013_episode_source_type", _m013_episode_source_type),
    ("014_job_columns", _m014_job_columns),
    ("015_upload_max_mb", _m015_upload_max_mb),
    ("016_episode_voice_label", _m016_episode_voice_label),
    ("017_reimport_seed_lexicon", _m017_reimport_seed_lexicon),
    ("018_voice_wav_to_slot1", _m018_voice_wav_to_slot1),
    ("019_reimport_seed_lexicon", _m019_reimport_seed_lexicon),
    ("020_reimport_seed_lexicon", _m020_reimport_seed_lexicon),
    ("021_drop_lexicon_ipa_column", _m021_drop_lexicon_ipa_column),
    ("022_reimport_seed_lexicon", _m022_reimport_seed_lexicon),
    ("023_reimport_seed_lexicon", _m023_reimport_seed_lexicon),
    ("024_reimport_seed_lexicon", _m024_reimport_seed_lexicon),
    ("025_episode_chapters_json", _m025_episode_chapters_json),
    ("026_lexicon_input_text_index", _m026_lexicon_input_text_index),
    ("027_episode_generations", _m027_episode_generations),
    ("028_lexicon_generations", _m028_lexicon_generations),
    ("029_feed_revision", _m029_feed_revision),
    ("030_episode_audio_generation", _m030_episode_audio_generation),
    ("031_books", _m031_books),
    ("032_job_recovery_count", _m032_job_recovery_count),
    ("033_short_chapters_selectable", _m033_short_chapters_selectable),
    ("034_feeds", _m034_feeds),
    ("035_book_m4b", _m035_book_m4b),
    ("036_service_events", _m036_service_events),
]


def run_migrations(data_dir: Path) -> list[str]:
    """Apply pending migrations under an exclusive lock. Returns names of migrations run.

    The schema_migrations table records which migrations have been applied so a
    no-op startup neither writes a backup nor calls any migration body.
    """

    path = db_path(data_dir)
    applied: list[str] = []

    with migration_lock(data_dir):
        conn = connect(path)
        try:
            _ensure_meta_table(conn)
            if not _pending_names(conn):
                return applied

            if _db_has_user_tables(conn):
                _backup_db(conn, path)

            for attempt in range(5):
                pending = [(name, fn) for name, fn in MIGRATIONS if name in _pending_names(conn)]
                if not pending:
                    break
                try:
                    _apply_pending(conn, pending, applied)
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).lower() or attempt == 4:
                        raise
                    sleep_for = 0.5 * (2**attempt)
                    logger.warning(
                        "Migration retry after lock contention",
                        extra={
                            "event": "migration_retry",
                            "attempt": attempt,
                            "sleep": sleep_for,
                        },
                    )
                    time.sleep(sleep_for)
        finally:
            conn.close()

    return applied


def _ensure_meta_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name        TEXT PRIMARY KEY,
            applied_at  TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        )
        """
    )


def _pending_names(conn: sqlite3.Connection) -> set[str]:
    done = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
    return {name for name, _ in MIGRATIONS} - done


def _db_has_user_tables(conn: sqlite3.Connection) -> bool:
    """True if any application table exists (schema_migrations + sqlite-internal
    bookkeeping like sqlite_sequence don't count)."""

    return any(
        row[0] != "schema_migrations" and not row[0].startswith("sqlite_")
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )


def _apply_pending(
    conn: sqlite3.Connection,
    pending: list[tuple[str, Migration]],
    applied: list[str],
) -> None:
    """Apply each migration body and its schema_migrations INSERT atomically.

    Uses explicit BEGIN IMMEDIATE / COMMIT because ``with conn:`` is a no-op
    when ``isolation_level=None`` (autocommit). Rollback on any exception so a
    partially-applied migration cannot leave the schema diverged from the
    schema_migrations record.
    """

    for name, migration in pending:
        # BEGIN is outside the rollback block: a failure here means no txn was
        # opened, so an explicit ROLLBACK would itself raise "no transaction is
        # active" and mask the real (often retryable) error.
        conn.execute("BEGIN IMMEDIATE")
        try:
            migration(conn)
            conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (name,))
            conn.execute("COMMIT")
        except Exception:
            # COMMIT failures auto-abort the txn in SQLite; in every other case
            # we want to undo the partial work. Either way, suppress the
            # secondary error so the original exception propagates.
            with suppress(sqlite3.OperationalError):
                conn.execute("ROLLBACK")
            raise
        applied.append(name)
        logger.info(
            "Migration applied",
            extra={"event": "migration_applied", "migration": name},
        )


def reset_processing_to_queued(conn: sqlite3.Connection, *, count: bool = True) -> int:
    """Crash recovery: jobs that died mid-pipeline get picked up again.

    A job already recovered ``MAX_CRASH_RECOVERIES`` times is failed instead, so an
    input that kills the worker cannot loop forever. ``count=False`` requeues without
    counting, for a stop the operator asked for. Returns the number requeued.

    Preserves any prior `error` text by only stamping "reset on restart" when
    the column is NULL. A job that hit a real failure right before the worker
    crashed (e.g. "llm_timeout after 300s") keeps that diagnostic so ops can
    distinguish a clean restart from a recurring upstream problem.
    """

    if count:
        abandoned = conn.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                error = ? || COALESCE(' (last error: ' || error || ')', ''),
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE status = 'processing' AND recovery_count >= ?
            """,
            (
                f"worker stopped {MAX_CRASH_RECOVERIES} times while processing this job; not retried",
                MAX_CRASH_RECOVERIES,
            ),
        ).rowcount
        if abandoned:
            logger.warning(
                "Failed jobs that repeatedly stopped the worker",
                extra={"event": "crash_recovery_abandoned", "failed": abandoned},
            )
    cursor = conn.execute(
        """
        UPDATE jobs
        SET status = 'queued',
            error = COALESCE(error, 'reset on restart'),
            recovery_count = recovery_count + ?,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE status = 'processing'
        """,
        (int(count),),
    )
    return cursor.rowcount


def prune_backups(data_dir: Path, retention_days: int) -> list[Path]:
    """Delete DB backups older than retention_days. Called by the daily retention sweep."""

    cutoff = time.time() - retention_days * 86400
    removed: list[Path] = []
    for entry in data_dir.glob(f"{BACKUP_PREFIX}*"):
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed.append(entry)
        except OSError as exc:
            logger.warning(
                "Failed to prune backup",
                extra={"event": "backup_prune_failed", "path": str(entry), "error": str(exc)},
            )
    return removed
