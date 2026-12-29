# Environment variables

Only `BUILD_VERSION` is required in the stock Compose `.env` file. Set it to an existing release tag. Configure the app through Settings or the authenticated API after startup.

Saved settings override legacy environment values, which override code defaults. Existing deployments can keep their environment files. Sending `null` to `PUT /api/v1/settings` removes an override; an empty string is an explicit empty value for text settings. Secrets (the LLM, Firecrawl, reader, TTS, and Whisper API keys, and the cookie jars of host rules) are masked in API responses and stored encrypted; see [Secret encryption](secret-encryption.md).

Before removing legacy `BASE_URL` or `UI_BASE_URL` values from an environment file, save and verify the desired values in Settings. After the environment values are removed, resetting either setting returns to its code default.

Storage paths, worker count, the session signing key, hardware assignment, and container networking are deployment settings. Changing them requires recreating the relevant container. `.env.example` lists these optional overrides. Every variable below is runtime-editable unless marked env-only; job settings apply to the next job.

The defaults below come from the backend configuration model (`backend/app/config.py`). A deployed server's `GET /api/v1/settings` response reports its environment defaults and saved overrides.

## Identity and feed

The public base URL determines feed and media links. Changing it updates generated links without rotating podcast identity; subscribers may need the new subscription URL if the host changes.

`FEED_TITLE`, `FEED_DESCRIPTION`, `FEED_AUTHOR`, `FEED_EMAIL`, `FEED_LANGUAGE`, `FEED_CATEGORY`, `FEED_EXPLICIT`, `FEED_ARTWORK_URL`, and `RETENTION_DAYS` seed the default feed. On upgrade, or the first start of a new install, the default feed takes the effective value of each one. That is a saved setting if there was one, and otherwise the environment value. After that, the feed's saved value takes precedence, and a change to the environment variable has no effect. Existing `.env` files continue to work. Change these values in Settings > Publishing > Feeds, or with `PUT /api/v1/settings`, which writes them to the default feed. Sending `null` for one resets the default feed's field to the environment value. Other feeds start with these fields unset and follow the default feed; see [Multiple feeds](feeds-and-podcasting.md#multiple-feeds).

`FEED_AUTH_ENABLED` and `FEED_AUTH_KEY` work differently. They are not copied into the default feed and remain live for it until you save a value of your own. If no saved on/off setting exists, `FEED_AUTH_ENABLED` determines whether the default feed requires a key. If no saved key exists, `FEED_AUTH_KEY` is its key. Saving a setting takes over that single field (for example, turning authenticated feeds on or off in Settings, or regenerating the key). From then on, the environment value is ignored. Resetting the field with `null` causes the environment value to apply. Other feeds never read these two variables; each has its own key and follows the default feed's on/off setting unless it has one of its own.

| Variable | Default | Runtime |
|---|---|---|
| `BASE_URL` | `http://localhost:8000` | yes |
| `UI_BASE_URL` | `` | yes |
| `FEED_TITLE` | `Audicle` | yes |
| `FEED_DESCRIPTION` | `Articles read aloud by Audicle.` | yes |
| `FEED_AUTHOR` | `` | yes |
| `FEED_EMAIL` | `` | yes |
| `FEED_LANGUAGE` | `en-us` | yes |
| `FEED_CATEGORY` | `News` | yes |
| `FEED_EXPLICIT` | `False` | yes |
| `FEED_ARTWORK_URL` | `` | yes |
| `DEFAULT_ARTWORK_URL` | `https://raw.githubusercontent.com/ttlequals0/Audicle/main/branding/podcast-artwork-3000.jpg` | yes |
| `FEED_AUTH_ENABLED` | `False` | yes |
| `FEED_AUTH_KEY` | `` | yes |
| `RSS_CACHE_MAX_AGE_SECONDS` | `300` | yes |
| `RETENTION_DAYS` | `90` | yes |
| `RETENTION_SWEEP_HOUR_UTC` | `7` | yes |
| `CULVERT_ENABLED` | `False` | yes |
| `CULVERT_SERVER_URL` | `https://culvert.minuspod.app` | yes |

`CULVERT_ENABLED` enables the outbound link to a Culvert relay. `CULVERT_SERVER_URL` is the relay address and must be an HTTPS URL with a host and without a path. Both are saved from Settings > Services > Culvert, not the generic form. See [Culvert](culvert.md).

## LLM provider

See [LLM providers](llm-providers.md). Keys are masked in API responses and stored encrypted when a key is set up, as described in [Secret encryption](secret-encryption.md). Protect the database and its backups either way.

| Variable | Default | Runtime |
|---|---|---|
| `LLM_PROVIDER` | `openai-compatible` | yes |
| `LLM_MODEL` | `` | yes |
| `OPENAI_BASE_URL` | `` | yes |
| `OPENAI_API_KEY` | `` | yes |
| `ANTHROPIC_API_KEY` | `` | yes |
| `OPENROUTER_API_KEY` | `` | yes |
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434/v1` | yes |
| `LLM_TEMPERATURE` | `0.7` | yes |
| `LLM_REASONING_EFFORT` | `none` | yes |
| `LLM_MAX_TOKENS` | `16000` | yes |
| `LLM_CLEANUP_WINDOW_CHARS` | `12000` | yes |
| `LLM_TIMEOUT_SECONDS` | `300` | yes |
| `LLM_RETRY_COUNT` | `3` | yes |
| `LLM_PRONUNCIATION_CONCURRENCY` | `4` | yes |
| `PRONUNCIATION_SCOPE` | `chunk` | yes |

## Extraction and paywalls

The cascade and its budgets. See [Paywalled articles](paywalls.md).

| Variable | Default | Runtime |
|---|---|---|
| `EXTRACTION_ENGINE` | `direct` | yes |
| `EXTRACTION_DIRECT_TIMEOUT_SECONDS` | `30` | yes |
| `EXTRACTION_DIRECT_USER_AGENT` | `` | yes |
| `EXTRACTION_ARC_ENABLED` | `True` | yes |
| `EXTRACTION_FALLBACKS_ENABLED` | `True` | yes |
| `MIN_EXTRACTION_CHARS` | `150` | yes |
| `REGISTRATION_EMAIL` | `` | yes |
| `FIRECRAWL_URL` | `http://firecrawl:3002` | yes |
| `FIRECRAWL_API_KEY` | `` | yes |
| `FIRECRAWL_TIMEOUT_SECONDS` | `30` | yes |
| `FIRECRAWL_RETRY_COUNT` | `3` | yes |
| `FIRECRAWL_BACKOFF_BASE_SECONDS` | `1` | yes |
| `FIRECRAWL_ONLY_MAIN_CONTENT` | `True` | yes |
| `FIRECRAWL_REMOVE_BASE64_IMAGES` | `True` | yes |
| `FIRECRAWL_EXCLUDE_TAGS` | `nav,footer,header,aside` | yes |
| `FLARESOLVERR_URL` | `http://flaresolverr:8191/v1` | yes |
| `FLARESOLVERR_MAX_TIMEOUT_MS` | `60000` | yes |
| `READER_PROXY_TEMPLATE` | `https://r.jina.ai/{url}` | yes |
| `READER_API_KEY` | `` | yes |
| `READER_AUTO_ENABLED` | `True` | yes |
| `WALLHOP_PROXY_TEMPLATE` | `https://wallhop.io/raw/{url}` | yes |
| `WALLHOP_AUTO_ENABLED` | `True` | yes |
| `RENDER_URL` | `` | yes |
| `RENDER_TIMEOUT_SECONDS` | `150.0` | yes |
| `ARCHIVE_FALLBACK_ENABLED` | `True` | yes |
| `WAYBACK_TIMEOUT_SECONDS` | `30` | yes |

## Cleanup and uploads

| Variable | Default | Runtime |
|---|---|---|
| `MIN_CLEANUP_CHARS` | `200` | yes |
| `CLEANUP_MIN_RETENTION_RATIO` | `0.5` | yes |
| `MAX_PROMPT_LENGTH_BYTES` | `10240` | yes |
| `MAX_CORRECTIONS_ENTRIES` | `500` | yes |
| `LEXICON_AGGRESSIVE` | `True` | yes |
| `UPLOAD_MAX_MB` | `50` | yes |
| `OCR_ENABLED` | `True` | yes |
| `OCR_MAX_PAGES` | `40` | yes |
| `OCR_DPI` | `200` | yes |
| `OCR_MIN_CONFIDENCE` | `0.5` | yes |
| `OCR_LANGUAGE` | `en` | yes |

## TTS

The wrapper connection, model, chunking, generation, and the delivery budgets that tolerate a wrapper restart.

| Variable | Default | Runtime |
|---|---|---|
| `TTS_URL` | `http://tts-wrapper:8000` | yes |
| `TTS_BACKEND` | `wrapper` | yes |
| `TTS_API_BASE_URL` | `` | yes |
| `TTS_API_KEY` | `` | yes |
| `TTS_API_MODEL` | `tts-1` | yes |
| `TTS_API_VOICE` | `alloy` | yes |
| `TTS_API_EXTRA_BODY` | `` | yes |
| `TTS_API_ALLOW_PRIVATE` | `False` | env-only |
| `TTS_MODEL` | `` | yes |
| `TTS_LANGUAGE` | `en` | yes |
| `TTS_HTTP_TIMEOUT_SECONDS` | `120` | yes |
| `TTS_RETRY_COUNT` | `7` | yes |
| `TTS_CONNECT_RETRY_MAX_SECONDS` | `180` | yes |
| `TTS_REACHABILITY_GRACE_SECONDS` | `60` | yes |
| `TTS_REACHABILITY_PROBE_TIMEOUT` | `10` | yes |
| `TTS_CHUNK_TARGET_WORDS` | `120` | yes |
| `TTS_CHUNK_MAX_WORDS` | `220` | yes |
| `TTS_CHUNK_MAX_CHARS` | `1100` | yes |
| `TTS_CHUNK_SILENCE_MS` | `250` | yes |
| `CHATTERBOX_TEMPERATURE` | `0.5` | yes |
| `CHATTERBOX_REPETITION_PENALTY` | `1.2` | yes |
| `CHATTERBOX_TOP_P` | `0.95` | yes |
| `CHATTERBOX_TOP_K` | `1000` | yes |
| `CHATTERBOX_SEED` | `1234` | yes |
| `CHATTERBOX_MAX_CHARS` | `300` | yes |
| `TTS_CHUNK_CACHE_ENABLED` | `True` | yes |
| `TTS_CACHE_RETENTION_DAYS` | `7` | yes |
| `TTS_ADAPTIVE_MAX_CHARS_ENABLED` | `True` | yes |
| `TTS_IDLE_RESTART_ENABLED` | `True` | yes |
| `CHIME_ENABLED` | `False` | yes |
| `M4B_BITRATE_KBPS` | `64` | yes |
| `INTRO_READ_ENABLED` | `True` | yes |

## Verification and audio analysis

The quality gates. WHISPER_BACKEND selects where ASR runs.

| Variable | Default | Runtime |
|---|---|---|
| `WHISPER_VERIFY_ENABLED` | `False` | yes |
| `WHISPER_BACKEND` | `wrapper` | yes |
| `WHISPER_API_BASE_URL` | `` | yes |
| `WHISPER_API_KEY` | `` | yes |
| `WHISPER_API_MODEL` | `whisper-1` | yes |
| `WHISPER_API_TIMEOUT_SECONDS` | `120` | yes |
| `WHISPER_API_STRICT` | `False` | yes |
| `WHISPER_DIVERGENCE_THRESHOLD` | `0.35` | yes |
| `WHISPER_MAX_DIVERGENT_RUN` | `8` | yes |
| `WHISPER_VERIFY_MIN_WORDS` | `8` | yes |
| `WHISPER_SHORT_CHUNK_DIVERGENCE` | `0.8` | yes |
| `AUDIO_ANALYSIS_ENABLED` | `True` | yes |
| `AUDIO_ANALYSIS_MAX_REGEN` | `2` | yes |
| `TTS_ABORT_MIN_CHUNKS` | `30` | yes |
| `TTS_ABORT_UNRESOLVED_RATIO` | `0.3` | yes |
| `AUDIO_ANALYSIS_FRAME_MS` | `25` | yes |
| `AUDIO_ANALYSIS_HOP_MS` | `10` | yes |
| `AUDIO_ANALYSIS_WINDOW_SECS` | `3.0` | yes |
| `AUDIO_ANALYSIS_MAX_F0_SEMITONES` | `2.0` | yes |
| `AUDIO_ANALYSIS_F0_WARMUP_CHUNKS` | `3` | yes |
| `AUDIO_ANALYSIS_MIN_RMS_CV` | `0.35` | yes |
| `AUDIO_ANALYSIS_MIN_CREST` | `3.0` | yes |
| `AUDIO_ANALYSIS_MAX_ZCR` | `0.35` | yes |
| `AUDIO_ANALYSIS_MAX_SILENT_FRACTION` | `0.85` | yes |
| `AUDIO_ANALYSIS_WORDS_PER_SEC` | `2.7` | yes |
| `AUDIO_ANALYSIS_DURATION_OVERHEAD_SECS` | `1.0` | yes |
| `AUDIO_ANALYSIS_MAX_DURATION_RATIO` | `2.0` | yes |
| `AUDIO_ANALYSIS_MIN_DURATION_RATIO` | `0.25` | yes |
| `AUDIO_ANALYSIS_REGEN_CHARS_FACTOR` | `0.6` | yes |
| `AUDIO_ANALYSIS_REGEN_MIN_CHARS` | `150` | yes |
| `AUDIO_ANALYSIS_REGEN_PENALTY_STEP` | `0.15` | yes |

## Audio output, artwork, chapters

| Variable | Default | Runtime |
|---|---|---|
| `AUDIO_SILENCE_THRESHOLD` | `0.003` | yes |
| `AUDIO_SILENCE_BUFFER_MS` | `5` | yes |
| `AUDIO_MAX_INTERNAL_SILENCE_MS` | `1000` | yes |
| `AUDIO_INTERNAL_SILENCE_KEEP_MS` | `500` | yes |
| `LOUDNORM_TARGET_LUFS` | `-14` | yes |
| `LOUDNORM_TRUE_PEAK_DB` | `-3` | yes |
| `LOUDNORM_LRA` | `7` | yes |
| `MP3_BITRATE` | `128k` | yes |
| `MP3_SAMPLE_RATE` | `24000` | yes |
| `MP3_CHANNELS` | `2` | yes |
| `ARTWORK_SIZE_PX` | `3000` | yes |
| `EMBED_ARTWORK_SIZE_PX` | `1400` | yes |
| `ARTWORK_JPG_QUALITY` | `85` | yes |
| `ARTWORK_FETCH_TIMEOUT_SECONDS` | `15` | yes |
| `ARTWORK_MIN_SOURCE_PX` | `600` | yes |
| `ARTWORK_MAX_DOWNLOAD_BYTES` | `26214400` | yes |
| `CHAPTERS_ENABLED` | `True` | yes |
| `CHAPTERS_MIN_DURATION_SECS` | `180` | yes |
| `CHAPTERS_TARGET_SECONDS` | `120` | yes |
| `CHAPTERS_WINDOW_SECONDS` | `2700` | yes |
| `CHAPTERS_MAX_BOUNDARIES` | `40` | yes |
| `CHAPTERS_MIN_CHAPTER_SECONDS` | `60` | yes |

## Jobs, webhooks, operations

| Variable | Default | Runtime |
|---|---|---|
| `JOB_STALL_SECONDS` | `1800` | yes |
| `JOB_TIMEOUT_SECONDS` | `3600` | yes |
| `JOB_TIMEOUT_PER_CHUNK_SECONDS` | `30.0` | yes |
| `JOB_TIMEOUT_CEILING_MULTIPLIER` | `3.0` | yes |
| `QUEUE_POLL_INTERVAL_SECONDS` | `2.0` | yes |
| `WEB_WORKERS` | `2` | env-only |
| `APP_BIND_HOST` | `` | env-only |
| `APP_PORT` | `8000` | env-only |
| `WEBHOOK_URL` | `` | yes |
| `WEBHOOK_TIMEOUT_SECONDS` | `10.0` | yes |
| `LOG_LEVEL` | `INFO` | yes |
| `LOG_FORMAT` | `json` | yes |
| `DATA_DIR` | `/data` | env-only |
| `MIGRATION_BACKUP_RETENTION_DAYS` | `30` | yes |
| `REFERENCE_DIR` | `` | env-only |
| `PROMPTS_DIR` | `` | env-only |
| `CORRECTIONS_DIR` | `` | env-only |

`REFERENCE_DIR`, `PROMPTS_DIR`, and `CORRECTIONS_DIR` move the voice clips (`voices/slot1.wav` to `slot5.wav`), the cleanup prompts, and the pronunciation file. Empty retains the folders within the app, which is what Docker uses. Set them when the app folder is read-only.

`APP_BIND_HOST` causes the app to listen on a single IPv4 or IPv6 address (for example, `127.0.0.1`) rather than every interface. Empty retains the current dual-stack bind. A value that is not an IP address stops startup with an error.

`APP_PORT` sets the TCP port that the app listens on. It must be an integer from 1 to 65535, and surrounding spaces are ignored. Empty or unset retains 8000, which is what Docker uses. Any other value stops startup with an error that names the variable. The container health check reads the same variable.

## Security

Login protection and cookie policy are runtime settings. Only the signing key and the encryption passphrase remain outside the API. When the signing key is omitted, Audicle generates and persists it. Keep proxy trust disabled unless a trusted reverse proxy supplies the client address.

| Variable | Default | Runtime |
|---|---|---|
| `SESSION_SECRET_KEY` | `` | env-only |
| `AUDICLE_MASTER_PASSPHRASE` | `` | env-only |
| `SESSION_COOKIE_SECURE` | `True` | yes |
| `SESSION_COOKIE_MAX_AGE_SECONDS` | `1209600` | yes |
| `LOGIN_RATE_LIMIT` | `10/minute` | yes |
| `LOCKOUT_MAX_FAILED_ATTEMPTS` | `5` | yes |
| `LOCKOUT_WINDOW_SECONDS` | `900` | yes |
| `TRUST_PROXY_HEADERS` | `False` | yes |
| `TRUSTED_PROXY_HOPS` | `1` | yes |
| `AUDICLE_SETUP_TOKEN` | `` | env-only |
| `AUDICLE_SETUP_TOKEN_REQUIRED` | `False` | env-only |
| `AUDICLE_APP_LAUNCHER_SECRET` | `` | env-only |
| `AUDICLE_MAC_APP` | `False` | env-only |
| `TTS_SERVICE_SECRET` | `` | env-only. Restricted to the origin of `TTS_URL` |
| `RENDER_SERVICE_SECRET` | `` | env-only. Restricted to the origin of `RENDER_URL` |

Set `TTS_SERVICE_SECRET` and `RENDER_SERVICE_SECRET` in `.env` if other programs can reach the sidecars. Use a different secret for each service. Compose gives each secret to the app and its matching sidecar. If you run them separately, set the same value on both ends. Leave a secret empty to disable that check.

A protected sidecar returns 401 without a valid `X-Audicle-Service-Secret` header. Only `GET /health/live` skips this check. Audicle sends the secret when the scheme, host, and port match the URL in the environment. Changing only the path still sends it. If Audicle withholds a secret, `GET /health/ingestion` and Settings display the hosts and ports. The API never returns the secret.

`AUDICLE_SETUP_TOKEN` sets the token for the first admin password. API clients send it in `X-Audicle-Setup-Token`. Leave it empty to generate a token and log it once per process at startup. A token shorter than 16 characters stops startup. `AUDICLE_SETUP_TOKEN_REQUIRED=true` requires the token even on loopback. The Mac app can send its per-launch `AUDICLE_APP_LAUNCHER_SECRET` in `X-Audicle-Launcher-Secret` over loopback instead. `AUDICLE_MAC_APP=true` sets `is_mac_app` in the setup state. It also limits open mode: when no admin password is set, only the app's window and its native client have admin access. A request is rejected with `403` (`details.code` `mac_open_mode_remote`) unless its address is loopback and its `Host` header names `localhost` or a loopback address. The request must include no proxy header, such as `X-Forwarded-For` or `Via`, and any `Sec-Fetch-Site` value must be `same-origin` or `none`. If a request includes an `Origin` header, the origin must also use `http`, a local host, and the same port as the `Host` header. No setup token changes this rule. Once an admin password is set, none of these checks apply. See [Installation](installation.md#first-start).

`AUDICLE_MASTER_PASSPHRASE` unlocks the encrypted store for API keys, cookie jars, and the Culvert address. It is optional. A fresh install with no admin password and no stored secrets generates a key file named `.encryption_key` in the data directory instead. When the variable is set, it always takes precedence over that file. Setting it on an install that ran without one encrypts the existing plain-text secrets at the next start, after a database snapshot. Without any key, saving an API key or a cookie jar returns `409`. Setting it on an install that already encrypted with the generated key file makes those secrets unreadable. To fix that, run `scripts/rotate_master_passphrase.py` with the variable unset. `GET /api/v1/settings` counts the affected secrets as `encryption.unreadable_secrets`. Losing the passphrase or the key file makes the stored secrets unrecoverable, and values given via environment variables still work. See [Secret encryption](secret-encryption.md).

## TTS wrapper settings

Use the TTS wrapper controls in Settings or `PUT /api/v1/settings/sidecars`. The app stores these values in its database and reapplies them before claiming the next queued job. For wrapper TTS, jobs with saved settings stay queued until those settings can be applied. A wrapper restart during an active job restores its environment defaults until the next job sync. Keep intentional startup values, such as `WHISPER_ENABLED`, in Compose. The following variables remain deployment settings and are not editable this way: `TTS_DEVICE`, `TTS_LANGUAGE`, `TTS_REFERENCE_PATH`, `TTS_SAMPLE_RATE`, `TTS_MLX_TURBO_REPO`, `TTS_MLX_MULTILINGUAL_REPO`, `TTS_MLX_WATERMARK`, `TTS_BIND_HOST`, `TTS_PORT`, and `MALLOC_ARENA_MAX`. Every other variable below is editable this way. `TTS_MEMORY_SOFT_LIMIT_MB` must not exceed `TTS_MEMORY_HARD_LIMIT_MB` unless one is 0.

| Variable | Default | What it does |
|---|---|---|
| `TTS_DEVICE` | `cuda` | `cuda`, `cuda:N`, `cpu`, `mps`, or `mlx`. Anything else stops startup with an error |
| `TTS_IDLE_UNLOAD_SECONDS` | `300` | Unload idle GPU models after this many seconds; `0` disables unloading |
| `TTS_LANGUAGE` | `en` | Default narration language |
| `TTS_REFERENCE_PATH` | `/app/reference/voice.wav` | Anchor for the voice slots directory |
| `TTS_SAMPLE_RATE` | `24000` | Provisional; the model's rate replaces it at load |
| `TTS_REQUEST_TIMEOUT_SECONDS` | `120` | Per-request inference budget |
| `WHISPER_ENABLED` | `false` | Enable lazy loading of faster-whisper for verification |
| `WHISPER_DEVICE` | follows `TTS_DEVICE` | Select `cuda`, `cuda:N`, or `cpu` for verification. With `TTS_DEVICE=mps` or `TTS_DEVICE=mlx`, Whisper defaults to `cpu` |
| `WHISPER_COMPUTE_TYPE` | `float16` on CUDA, `int8` on CPU | Verification model compute type |
| `WHISPER_MODEL` | `base` | faster-whisper model size |
| `TTS_MEMORY_SOFT_LIMIT_MB` | `8000` | RSS above this runs cleanup after a chunk; 0 disables |
| `TTS_MEMORY_HARD_LIMIT_MB` | `14000` | Restarts the wrapper between chunks if RSS is still above this after cleanup; 0 disables |
| `TTS_VRAM_LIMIT_PERCENT` | `90` | Restarts the wrapper between chunks if device VRAM use is at or above this percent after cleanup. VRAM use must also have grown by at least 5 percent of the card since the wrapper started. 0 disables |
| `TTS_MLX_TURBO_REPO` | `mlx-community/chatterbox-turbo-8bit` | Hugging Face repository that the `chatterbox` model loads when `TTS_DEVICE=mlx` |
| `TTS_MLX_MULTILINGUAL_REPO` | `mlx-community/chatterbox-multilingual-v3` | Repository that the `chatterbox-multilingual` model loads when `TTS_DEVICE=mlx` |
| `TTS_MLX_WATERMARK` | `true` | Applies the PerTh watermark that the MLX ports skip, when `TTS_DEVICE=mlx`. Requires `resemble-perth`; loading fails without it unless this setting is `false` |
| `TTS_BIND_HOST` | `` | Binds only this IPv4 or IPv6 address rather than every interface; empty retains the current dual-stack bind. Any value that is not an IP address stops startup |
| `TTS_PORT` | `8000` | TCP port that the wrapper listens on, an integer from 1 to 65535; empty retains 8000. Any other value stops startup. Set `TTS_URL` on the app to match |
| `MALLOC_ARENA_MAX` | `2` (compose) | Caps glibc arenas to bound allocator growth |

The memory limits are the [memory ladder](how-it-works.md#the-wrappers-memory-ladder). The VRAM limit reads device-wide use, so it counts other processes on the GPU. On a GPU out-of-memory error, the wrapper returns 503 and restarts.

### MLX on Apple Silicon

`TTS_DEVICE=mlx` runs Chatterbox Turbo and Multilingual on the Apple GPU via MLX rather than PyTorch. It requires macOS and the `mlx==0.33.0` and `mlx-audio==0.6.13` packages, which the Mac build installs separately; Linux and Docker installs never import them. On any other host, or without those packages, the wrapper stops at startup with a single error that names the cause. The model names remain `chatterbox` and `chatterbox-multilingual`, so the app needs no change.

The MLX ports do not apply the PerTh watermark, so the wrapper applies it, as upstream Chatterbox does. Generation uses the same parameters as the PyTorch engine. Multilingual has no `top_k` and retains the library's 1000-token cap, as on PyTorch. The memory limits apply to unified memory. `vram_allocated_mb` is MLX active memory, `vram_reserved_mb` is its cache, `vram_used_mb` is the same active memory, and `vram_total_mb` is the recommended working-set size. `vram_peak_mb` is reported only on MLX. The cache is released with the soft clean and when a model unloads.

## Renderer settings

`RENDER_URL` points to the optional sidecar. Clear it in Settings to disable rendering. The bundled Compose stack supplies its internal URL by default. Saved rendering controls apply to the next extraction request without changing other requests. The total budget is also bounded by the app's HTTP timeout.

| Runtime setting | Default | Unit |
|---|---|---|
| `RENDER_NAV_TIMEOUT_MS` | `45000` | milliseconds |
| `RENDER_CLICK_TIMEOUT_MS` | `5000` | milliseconds |
| `RENDER_GROW_WAIT_MS` | `1500` | milliseconds |
| `RENDER_ATTEMPTS` | `3` | attempts |
| `RENDER_SETTLE_POLL_MS` | `300` | milliseconds |
| `RENDER_SETTLE_QUIET_POLLS` | `2` | unchanged polls |
| `RENDER_SETTLE_MAX_MS` | `8000` | milliseconds |
| `RENDER_BUDGET_SECONDS` | `120` | seconds |

Both sidecars also expose runtime `LOG_LEVEL` and `LOG_FORMAT` controls. Their defaults are `INFO` and `json`, unless their container environment sets another value. Settings reports pending changes when a sidecar cannot apply them yet.

The renderer network and firewall settings remain deployment configuration:

| Variable | Default | What it does |
|---|---|---|
| `RENDER_PROXY_IP` | `172.30.0.3` | Fixed IPv4 address of the renderer egress proxy on its internal network |
| `RENDER_PROXY_PORT` | `3128` | Port the renderer's firewall allows to the proxy; the bundled proxy always listens on 3128 and Compose does not pass this variable, so leave it unset |
| `RENDER_NETWORK_SUBNET` | `172.30.0.0/24` | Dedicated internal renderer-control subnet |
| `RENDER_CLIENT_IP` | `172.30.0.2` | Fixed renderer IPv4 address allowed by the proxy |
| `RENDER_BIND_HOST` | `` | Binds only this IPv4 or IPv6 address rather than every interface; empty retains the current dual-stack bind. Any value that is not an IP address stops startup |
| `RENDER_PORT` | `8000` | TCP port that the sidecar listens on, an integer from 1 to 65535; empty retains 8000. Any other value stops startup. Set `RENDER_URL` on the app to match |
| `RENDER_HEADLESS` | `false` | Runs the browser headless, for a host without xvfb, such as the Mac app. Any value other than `true`, `false`, `1`, `0`, `yes`, `no`, `on`, or `off` stops startup |
| `RENDER_EGRESS_FILTER` | `false` | Starts a proxy within the sidecar on loopback and sends the browser through it, for a host without the egress proxy container. The proxy tunnels `CONNECT` on port 443 only if every address of the host is public, redirects plain HTTP on port 80 to HTTPS, and rejects everything else. Setting it together with `RENDER_PROXY_URL` stops startup |

Choose an unused private subnet if the default overlaps another Docker network. Keep all four values consistent; startup fails closed when an address or port is invalid.

[< Docs index](README.md)
