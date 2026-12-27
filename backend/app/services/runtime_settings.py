"""Operator-tunable settings that override env defaults at request time.

Only an allowlisted subset of ``Settings`` fields is exposed -- the rest are
infrastructure-level (DB path, secret keys) and would be footguns to flip
without a restart. The resolver coerces stored strings back to the field's
declared type via ``Settings.__class__.model_fields`` introspection.

``overlay(settings)`` returns a copy of ``Settings`` with the
``runtime_settings`` row values applied on top of the env defaults. This is
the resolution chain:

    code default -> env var (Pydantic) -> runtime_settings DB row
"""

from __future__ import annotations

import json
import sqlite3
import types
from typing import Any, Union, get_args, get_origin

from app.config import Settings
from app.core import database
from app.services import feeds, secrets_crypto

# Operator-tunable subset. Any field not in this set returns 400 on PUT and
# is invisible on GET; cosmetic/runtime tuning lives here, secrets and
# infrastructure paths do not.
ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "FEED_TITLE",
        "FEED_DESCRIPTION",
        "FEED_AUTHOR",
        "FEED_EMAIL",
        "FEED_LANGUAGE",
        "FEED_CATEGORY",
        "FEED_EXPLICIT",
        "FEED_ARTWORK_URL",
        # Authenticated feeds. Stored here so the renderer/guard read them via the
        # overlay; managed through /api/v1/feed-auth, not the generic PUT form.
        # FEED_AUTH_KEY is deliberately NOT in MASKED_KEYS -- the operator must
        # read it to build the subscribe URL.
        "FEED_AUTH_ENABLED",
        "FEED_AUTH_KEY",
        # Culvert relay switch and server address; the identity is not a setting.
        "CULVERT_ENABLED",
        "CULVERT_SERVER_URL",
        "RETENTION_DAYS",
        # Per-file upload size ceiling in MB; tunable live for image-heavy PDFs.
        "UPLOAD_MAX_MB",
        # OCR for scanned/image uploads (0.51.0).
        "OCR_ENABLED",
        "OCR_MAX_PAGES",
        "OCR_DPI",
        "OCR_MIN_CONFIDENCE",
        "OCR_LANGUAGE",
        # Watchdog policy: the base + per-chunk budget size the absolute ceiling,
        # the stall window is what actually kills a job. Tunable live so long-form
        # documents and slower hardware get proportional synthesis time.
        "JOB_TIMEOUT_SECONDS",
        "JOB_TIMEOUT_PER_CHUNK_SECONDS",
        "JOB_STALL_SECONDS",
        "JOB_TIMEOUT_CEILING_MULTIPLIER",
        # Fire-and-forget webhook on terminal job transitions; empty disables.
        "WEBHOOK_URL",
        # Arc XP static body extractor toggle.
        "EXTRACTION_ARC_ENABLED",
        # Address used to answer free registration walls; empty disables it.
        "REGISTRATION_EMAIL",
        # Primary extraction engine (direct | firecrawl) + the direct fetch timeout,
        # tunable live so an operator can switch engines without an env edit + restart.
        "EXTRACTION_ENGINE",
        "EXTRACTION_DIRECT_TIMEOUT_SECONDS",
        # Connections: the bundled service URLs are operator-tunable so they can
        # be pointed at an external Firecrawl/TTS without an env edit + restart.
        "FIRECRAWL_URL",
        "FIRECRAWL_API_KEY",
        "TTS_URL",
        # TTS model + narration language (0.51.0): model applied per job start,
        # language rides every /generate call.
        "TTS_MODEL",
        "TTS_LANGUAGE",
        # FlareSolverr endpoint for the flaresolverr paywall strategy; operator-
        # tunable so they can point at their own solver without an env edit.
        "FLARESOLVERR_URL",
        # Reader-proxy ("reader" strategy) endpoint + optional API key. Live-tunable so an
        # operator can paste a Jina key (to clear the keyless rate limit) or point at a
        # self-hosted reader without an env edit. The key is masked on read (MASKED_KEYS).
        "READER_PROXY_TEMPLATE",
        "READER_API_KEY",
        "READER_AUTO_ENABLED",
        "WALLHOP_PROXY_TEMPLATE",
        "WALLHOP_AUTO_ENABLED",
        # Render sidecar endpoint (empty disables); tunable live so an operator can point
        # at their own sidecar without an env edit. Which hosts use render is a per-host
        # Site-override rule now, not a setting. (RENDER_TIMEOUT_SECONDS was env-only
        # until 0.55.0; it now sits with the other per-request budgets below.)
        "RENDER_URL",
        # Try a Wayback/archive.today capture as a last resort; tunable live.
        "ARCHIVE_FALLBACK_ENABLED",
        "TTS_CHUNK_TARGET_WORDS",
        "TTS_CHUNK_MAX_WORDS",
        "TTS_CHUNK_MAX_CHARS",
        "TTS_CHUNK_SILENCE_MS",
        # Chatterbox generation knobs, forwarded to the wrapper per /generate
        # call. The worker snapshots the overlay once per job, so a Settings
        # change applies to the next job (auditions pick it up immediately);
        # no restart either way.
        "CHATTERBOX_TEMPERATURE",
        "CHATTERBOX_REPETITION_PENALTY",
        "CHATTERBOX_TOP_P",
        "CHATTERBOX_TOP_K",
        "CHATTERBOX_SEED",
        "CHATTERBOX_MAX_CHARS",
        # Resumable TTS chunk cache: tunable live so an operator can disable it
        # mid-incident or adjust how long entries survive without a restart.
        "TTS_CHUNK_CACHE_ENABLED",
        "TTS_CACHE_RETENTION_DAYS",
        "CHIME_ENABLED",
        "M4B_BITRATE_KBPS",
        # Audio-QA thresholds: tunable live since they need empirical tuning
        # against real failures. (The frame/hop/window sizes joined them in
        # 0.55.0; they are read per job like the rest, so the old split did not
        # hold up.)
        "AUDIO_ANALYSIS_ENABLED",
        "AUDIO_ANALYSIS_MAX_REGEN",
        "AUDIO_ANALYSIS_MIN_RMS_CV",
        "AUDIO_ANALYSIS_MIN_CREST",
        "AUDIO_ANALYSIS_MAX_ZCR",
        "AUDIO_ANALYSIS_MAX_F0_SEMITONES",
        "AUDIO_ANALYSIS_MAX_SILENT_FRACTION",
        "AUDIO_ANALYSIS_WORDS_PER_SEC",
        "AUDIO_ANALYSIS_DURATION_OVERHEAD_SECS",
        "AUDIO_ANALYSIS_MAX_DURATION_RATIO",
        "AUDIO_ANALYSIS_MIN_DURATION_RATIO",
        # How a regeneration differs from the take that failed. Shared by the
        # audio-QA and whisper paths, same as the MAX_REGEN budget above.
        "AUDIO_ANALYSIS_REGEN_CHARS_FACTOR",
        "AUDIO_ANALYSIS_REGEN_MIN_CHARS",
        "AUDIO_ANALYSIS_REGEN_PENALTY_STEP",
        # Adaptive max_chars: same reasoning, tunable live so an operator can
        # disable it mid-incident without a restart.
        "TTS_ADAPTIVE_MAX_CHARS_ENABLED",
        # Post-TTS ASR verification policy. Tunable live so an operator can turn
        # the gate on/off and adjust strictness without a restart. The wrapper's
        # WHISPER_ENABLED (which loads the model) stays env-only -- it is a
        # separate-container startup capability, not a per-job policy.
        "WHISPER_VERIFY_ENABLED",
        "WHISPER_DIVERGENCE_THRESHOLD",
        "WHISPER_MAX_DIVERGENT_RUN",
        "WHISPER_VERIFY_MIN_WORDS",
        "WHISPER_SHORT_CHUNK_DIVERGENCE",
        "RSS_CACHE_MAX_AGE_SECONDS",
        "MIN_CLEANUP_CHARS",
        "CLEANUP_MIN_RETENTION_RATIO",
        "MAX_PROMPT_LENGTH_BYTES",
        # LLM provider group (build-plan Settings UI). API keys are stored but
        # masked on read -- see MASKED_KEYS and api/v1/settings.py.
        "LLM_PROVIDER",
        "LLM_MODEL",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "OLLAMA_BASE_URL",
        "LLM_TEMPERATURE",
        "LLM_REASONING_EFFORT",
        "LLM_MAX_TOKENS",
        "LLM_CLEANUP_WINDOW_CHARS",
        "LLM_TIMEOUT_SECONDS",
        "LLM_RETRY_COUNT",
        "LLM_PRONUNCIATION_CONCURRENCY",
        # Pronunciation pass scope (chunk | sentence); Literal choice, so
        # api/v1/settings.py's generic Literal-field check enforces the members.
        "PRONUNCIATION_SCOPE",
        # Wrapper resilience (0.55.0). These are the knobs an operator reaches for
        # during an incident, so they must not need a redeploy: when the wrapper
        # is OOM-killed mid-job its cold start runs 60-99 s, and the retry budget
        # has to outlast that or the job dies having burned an hour of GPU.
        "TTS_RETRY_COUNT",
        "TTS_HTTP_TIMEOUT_SECONDS",
        "TTS_CONNECT_RETRY_MAX_SECONDS",
        "TTS_REACHABILITY_GRACE_SECONDS",
        "TTS_REACHABILITY_PROBE_TIMEOUT",
        "TTS_IDLE_RESTART_ENABLED",
        # Extraction and delivery budgets (0.55.0). Same reasoning as the TTS
        # group: every one is read per request, and a slow upstream is exactly
        # when an operator needs to widen a timeout without a restart. This
        # reverses an earlier call that kept RENDER_TIMEOUT_SECONDS and
        # FLARESOLVERR_MAX_TIMEOUT_MS env-only as "structural" -- they are read
        # per request like the rest, so the distinction did not hold.
        "FIRECRAWL_RETRY_COUNT",
        "FIRECRAWL_BACKOFF_BASE_SECONDS",
        "FIRECRAWL_TIMEOUT_SECONDS",
        "RENDER_TIMEOUT_SECONDS",
        "WAYBACK_TIMEOUT_SECONDS",
        "FLARESOLVERR_MAX_TIMEOUT_MS",
        "WEBHOOK_TIMEOUT_SECONDS",
        "MIN_EXTRACTION_CHARS",
        "EXTRACTION_FALLBACKS_ENABLED",
        "EXTRACTION_DIRECT_USER_AGENT",
        "FIRECRAWL_ONLY_MAIN_CONTENT",
        "FIRECRAWL_REMOVE_BASE64_IMAGES",
        "FIRECRAWL_EXCLUDE_TAGS",
        # Audio output tuning (0.55.0), read per job in the audio stage.
        "AUDIO_SILENCE_THRESHOLD",
        "AUDIO_SILENCE_BUFFER_MS",
        "AUDIO_MAX_INTERNAL_SILENCE_MS",
        "AUDIO_INTERNAL_SILENCE_KEEP_MS",
        "LOUDNORM_TARGET_LUFS",
        "LOUDNORM_TRUE_PEAK_DB",
        "LOUDNORM_LRA",
        "MP3_BITRATE",
        "MP3_SAMPLE_RATE",
        "MP3_CHANNELS",
        "CHAPTERS_ENABLED",
        "CHAPTERS_MIN_DURATION_SECS",
        "CHAPTERS_TARGET_SECONDS",
        "CHAPTERS_WINDOW_SECONDS",
        "CHAPTERS_MAX_BOUNDARIES",
        "CHAPTERS_MIN_CHAPTER_SECONDS",
        "INTRO_READ_ENABLED",
        # The remaining four AUDIO_ANALYSIS_* keys. The group was split with 14
        # tunable and these 4 env-only as "structural"; they are read per job
        # alongside the others, so the split was arbitrary and is now closed.
        "AUDIO_ANALYSIS_FRAME_MS",
        "AUDIO_ANALYSIS_HOP_MS",
        "AUDIO_ANALYSIS_WINDOW_SECS",
        "AUDIO_ANALYSIS_F0_WARMUP_CHUNKS",
        # Artwork pipeline (0.55.0), read per job in the artwork stage.
        "ARTWORK_SIZE_PX",
        "EMBED_ARTWORK_SIZE_PX",
        "ARTWORK_JPG_QUALITY",
        "ARTWORK_FETCH_TIMEOUT_SECONDS",
        "ARTWORK_MIN_SOURCE_PX",
        "ARTWORK_MAX_DOWNLOAD_BYTES",
        "MAX_CORRECTIONS_ENTRIES",
        "LEXICON_AGGRESSIVE",
        # Remote TTS / ASR backends (issue #117). Live-tunable so an operator can
        # point at another host without an env edit; the API keys are masked on
        # read like every other credential.
        "TTS_BACKEND",
        "TTS_API_BASE_URL",
        "TTS_API_KEY",
        "TTS_API_MODEL",
        "TTS_API_VOICE",
        "TTS_API_EXTRA_BODY",
        "WHISPER_BACKEND",
        "WHISPER_API_BASE_URL",
        "WHISPER_API_KEY",
        "WHISPER_API_MODEL",
        "WHISPER_API_TIMEOUT_SECONDS",
        "WHISPER_API_STRICT",
        # Log verbosity is mutable at runtime in Python, so raising a live
        # deployment to DEBUG to watch one job should not need a redeploy.
        "LOG_LEVEL",
        # Deployment presentation and feed identity can be corrected from the UI.
        "BASE_URL",
        "UI_BASE_URL",
        "DEFAULT_ARTWORK_URL",
        # Process settings whose consumers can re-read the persisted overlay.
        "QUEUE_POLL_INTERVAL_SECONDS",
        "LOG_FORMAT",
        "RETENTION_SWEEP_HOUR_UTC",
        "MIGRATION_BACKUP_RETENTION_DAYS",
        # Auth controls remain administrator-only (the whole settings API is
        # behind require_admin); changing them applies to subsequent requests.
        "LOGIN_RATE_LIMIT",
        "LOCKOUT_MAX_FAILED_ATTEMPTS",
        "LOCKOUT_WINDOW_SECONDS",
        "TRUST_PROXY_HEADERS",
        "TRUSTED_PROXY_HOPS",
        "SESSION_COOKIE_SECURE",
        "SESSION_COOKIE_MAX_AGE_SECONDS",
    }
)

# Settings deliberately excluded from ALLOWED_KEYS, with the reason, so a future
# audit does not have to re-derive it. Only bootstrap/container identity remains.
#
#   SESSION_SECRET_KEY            signing key; never readable or writable via API
#   DATA_DIR                      filesystem path resolved at boot
#   WEB_WORKERS                   process shape

# Secret-bearing keys: their stored value is never returned by GET (masked to a
# sentinel) so the Settings UI can show "set" without leaking the credential. They
# are also the keys stored encrypted at rest (services/secrets_crypto.py).
MASKED_KEYS: frozenset[str] = secrets_crypto.RUNTIME_SECRET_KEYS

CRYPTO_MESSAGE = (
    "Secret encryption must be set up before API keys can be saved. "
    "Set AUDICLE_MASTER_PASSPHRASE and restart."
)

# Sentinel returned by GET for a masked key that has a stored override, and
# recognized by PUT as "leave unchanged" so re-saving the form doesn't clobber
# the secret with the mask.
MASK_SENTINEL = "********"

# Keys that live on the default feed's row, not in runtime_settings. get_all reads
# them from there and every writer below routes them there, so code that overlays
# Settings keeps seeing "the feed" through these names.
FEED_BACKED_KEYS: frozenset[str] = frozenset({*feeds.SETTING_FIELDS, feeds.AUTH_KEY_SETTING})


def get_all(conn: sqlite3.Connection, default_feed: feeds.Feed | None = None) -> dict[str, str]:
    """Stored overrides plus the default feed's values; pass ``default_feed`` when the
    caller already read it."""

    rows = conn.execute("SELECT key, value FROM runtime_settings").fetchall()
    stored = {row["key"]: row["value"] for row in rows if row["key"] in ALLOWED_KEYS}
    for key in MASKED_KEYS & stored.keys():
        if stored[key]:
            # An unreadable secret counts as not set, so the environment value applies.
            decoded = secrets_crypto.decode_secret(conn, stored[key], key)
            if decoded is None:
                del stored[key]
            else:
                stored[key] = decoded
    default = feeds.with_env_auth(default_feed or feeds.get_default(conn))
    for key, column in feeds.SETTING_FIELDS.items():
        value = getattr(default, column)
        if value is not None:
            stored[key] = serialize(value)
    stored[feeds.AUTH_KEY_SETTING] = default.auth_key
    return stored


def is_env_default(key: str, value: str, env_settings: Settings) -> bool:
    """Whether a feed-backed ``value`` equals the environment default, i.e. the field is
    untouched rather than an operator override (the default feed's row always stores one)."""

    return key in FEED_BACKED_KEYS and value == serialize(getattr(env_settings, key))


def _field_value(key: str, value: Any) -> Any:
    """Coerce a raw settings value to the type the feed column takes."""

    field = Settings.model_fields[key]
    return _coerce_for_field(serialize(value), field.annotation)


def _write_feed_values(conn: sqlite3.Connection, updates: dict[str, Any | None]) -> None:
    """Apply feed-backed settings to the default feed; ``None`` resets to the
    environment default. Does not commit."""

    default = feeds.get_default(conn)
    changes: dict[str, Any] = {}
    for key, value in updates.items():
        if key == feeds.AUTH_KEY_SETTING:
            feeds.set_auth_key(conn, default.id, "" if value is None else str(value))
        else:
            column = feeds.SETTING_FIELDS[key]
            changes[column] = None if value is None else _field_value(key, value)
    if changes:
        feeds.update(conn, default.id, changes)


def _stored_form(conn: sqlite3.Connection, key: str, value: Any) -> str:
    """An envelope for a non-empty secret, else its serialization; raises SecretWriteRejected so plain text never reaches disk."""

    serialized = serialize(value)
    if key not in MASKED_KEYS or not serialized.strip():
        return serialized
    if not secrets_crypto.is_available():
        raise secrets_crypto.SecretWriteRejected(CRYPTO_MESSAGE)
    try:
        return secrets_crypto.encrypt(conn, serialized)
    except secrets_crypto.CryptoUnavailableError as exc:
        raise secrets_crypto.SecretWriteRejected(CRYPTO_MESSAGE) from exc


def set_value(conn: sqlite3.Connection, key: str, value: Any) -> None:
    if key not in ALLOWED_KEYS:
        raise KeyError(f"{key} is not an operator-tunable setting")
    if key in FEED_BACKED_KEYS:
        _write_feed_values(conn, {key: value})
        conn.commit()
        return
    conn.execute(
        """
        INSERT INTO runtime_settings (key, value, updated_at)
        VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
        """,
        (key, _stored_form(conn, key, value)),
    )
    conn.commit()


def apply(
    conn: sqlite3.Connection, updates: dict[str, Any | None], *, manage_transaction: bool = True
) -> None:
    """Atomically apply runtime overrides, where ``None`` clears an override."""

    for key in updates:
        if key not in ALLOWED_KEYS:
            raise KeyError(f"{key} is not an operator-tunable setting")
    if manage_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        feed_updates = {key: value for key, value in updates.items() if key in FEED_BACKED_KEYS}
        if feed_updates:
            _write_feed_values(conn, feed_updates)
        for key, value in updates.items():
            if key in FEED_BACKED_KEYS:
                continue
            if value is None:
                conn.execute("DELETE FROM runtime_settings WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, _stored_form(conn, key, value)),
                )
        if manage_transaction:
            conn.execute("COMMIT")
    except Exception:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise


def set_if_absent(conn: sqlite3.Connection, key: str, value: Any) -> str:
    """Store ``value`` only if ``key`` has no row yet (atomic ``INSERT OR
    IGNORE``), then return the stored serialized value. The first writer wins a
    race, so a generated secret stays stable once minted even under concurrent
    enables -- unlike ``set_value``'s last-writer-wins UPSERT."""

    if key not in ALLOWED_KEYS:
        raise KeyError(f"{key} is not an operator-tunable setting")
    if key in FEED_BACKED_KEYS:
        # Only the feed key can be absent (empty); every other feed field always has a value.
        if key == feeds.AUTH_KEY_SETTING:
            conn.execute(
                "UPDATE feeds SET auth_key = ? WHERE is_default = 1 AND auth_key = ''",
                (serialize(value),),
            )
            conn.commit()
        return get_all(conn)[key]
    conn.execute(
        """
        INSERT OR IGNORE INTO runtime_settings (key, value, updated_at)
        VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        """,
        (key, _stored_form(conn, key, value)),
    )
    conn.commit()
    row = conn.execute("SELECT value FROM runtime_settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return serialize(value)
    if key in MASKED_KEYS:
        return secrets_crypto.decode_secret(conn, row["value"], key) or ""
    return row["value"]


def delete(conn: sqlite3.Connection, key: str) -> None:
    if key in FEED_BACKED_KEYS:
        _write_feed_values(conn, {key: None})
    else:
        conn.execute("DELETE FROM runtime_settings WHERE key = ?", (key,))
    conn.commit()


def overlay(settings: Settings) -> Settings:
    """Return ``settings`` with the ``runtime_settings`` row values applied
    on top of the env defaults.

    Reads the DB once per call. Request middleware stores a request-scoped
    snapshot and connection so auth and route dependencies reuse both.
    ``validated_overlay`` creates a new Pydantic model, leaving the cached
    ``get_settings()`` singleton unchanged.
    """

    with database.connection(settings.DATA_DIR) as conn:
        return overlay_from_conn(settings, conn)


def overlay_from_conn(settings: Settings, conn: sqlite3.Connection) -> Settings:
    """Resolve overrides using an existing request or worker connection."""

    stored = get_all(conn)
    if not stored:
        return settings
    return validated_overlay(settings, stored)


def validated_overlay(settings: Settings, stored: dict[str, str]) -> Settings:
    """Validate a complete effective Settings object from stored overrides."""

    coerced = {
        key: _coerce_for_field(raw_value, field.annotation)
        for key, raw_value in stored.items()
        if (field := settings.__class__.model_fields.get(key)) is not None
    }
    return Settings.model_validate({**settings.model_dump(), **coerced})


def _coerce_for_field(value: str, annotation: Any) -> Any:
    """Best-effort coercion for a stored value and Settings field type."""

    if get_origin(annotation) in (types.UnionType, Union):
        annotation = next((arg for arg in get_args(annotation) if arg is not type(None)), annotation)

    if annotation is bool:
        try:
            return bool(json.loads(value))
        except (TypeError, ValueError):
            return value.lower() in {"true", "1", "yes"}
    if annotation is int:
        try:
            return int(json.loads(value))
        except (TypeError, ValueError):
            try:
                return int(value)
            except ValueError:
                return value
    if annotation is float:
        try:
            return float(json.loads(value))
        except (TypeError, ValueError):
            try:
                return float(value)
            except ValueError:
                return value
    return value


def serialize(value: Any) -> str:
    if isinstance(value, bool | int | float):
        return json.dumps(value)
    if isinstance(value, str):
        return value
    return json.dumps(value)
