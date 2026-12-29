# Configuration

Configure the app in Settings or through the authenticated API. Saved settings override legacy environment values, which override code defaults. Most processing settings apply to the next job; connection, feed, and request policies apply to subsequent requests.

An empty text field saves an explicit empty value, so it can disable an optional service even when the environment supplies a URL. Resetting a field removes its override and restores its environment or code default. The API uses `null` for reset.

Only deployment settings remain outside the UI: storage paths, worker count, session signing key, the encryption passphrase, device assignment, and container networking. The [configuration reference](environment-variables.md) lists every variable with its default and whether it is runtime-editable, and covers moving legacy `BASE_URL` and `UI_BASE_URL` values out of an environment file.

## The Settings page

Settings are grouped by the question you are answering:

| Category | Groups |
|---|---|
| Content | Extraction, Site overrides, Cleanup, Cleanup prompt, Uploads |
| Voice | Voices, TTS, TTS backend, TTS generation, Pronunciation corrections, Verification, Audio analysis, Audio output, End chime, TTS delivery |
| Publishing | Feeds, Feed rules, Artwork, Chapters, RSS, Retention |
| Services | LLM, Connections, Timeouts, Webhooks, Sidecar settings, Culvert |
| System | Job timeouts, Operations, Logging, Security, Admin access, System info |

Choose a category from the side navigation, or the category selector on mobile. Only that category is shown. Category links, such as `/settings?category=voice`, support bookmarks and browser Back.

Search at the top covers all categories, matching readable labels, technical keys, and section descriptions. Widget controls are searchable as well: try "cookie jar", "audition sample text", or `RENDER_NAV_TIMEOUT_MS`. Matching sections open automatically. Clear search or press Escape to return to the selected category and its previous disclosure state.

Switching categories, collapsing a section, or searching preserves unsaved edits while Settings remains open. The save bar counts generic form changes across categories. Use the separate save buttons for the cleanup prompt, corrections, site overrides, sidecar settings, and admin password. Voice uploads, voice renames, chime controls, and feed authentication save immediately. Reloading or leaving Settings discards unsaved edits. Every generic card has a reset-to-defaults control; resetting changes the draft until you save it.

## Content

- **Extraction**: the engine (`direct` or `firecrawl`), fetch timeouts and user agent, the extraction floor (`MIN_EXTRACTION_CHARS`), the automatic reader, wallhop and archive fallbacks, the registration-wall email, and the Firecrawl content flags.
- **Site overrides**: per-host paywall rules; see [Paywalled articles](paywalls.md).
- **Cleanup** and **cleanup prompt**: the cleanup window (`LLM_CLEANUP_WINDOW_CHARS`), minimum article length, prompt-size cap, and editable cleanup prompt.
- **Uploads**: the per-file size cap and the `OCR_*` knobs for scanned documents.

## Voice

Everything that shapes how an episode sounds, in setup order: select a [voice](voices-and-tts.md), choose the model, tune generation, verify the result, shape the output.

- **TTS generation** is the Chatterbox sampling group: lower temperature reads steadier; raise the repetition penalty if words loop; seed 0 is random. It also includes the [chunk cache](how-it-works.md#the-chunk-cache) toggles (`TTS_CHUNK_CACHE_ENABLED`, `TTS_CACHE_RETENTION_DAYS`; seed 0 disables caching) and [adaptive chunk sizing](how-it-works.md#adaptive-chunk-sizing) (`TTS_ADAPTIVE_MAX_CHARS_ENABLED`).
- **Verification** and **Audio analysis** are the [quality gates](how-it-works.md#the-quality-gates). Audio analysis also includes the [early stop](how-it-works.md#early-stop) limits: `TTS_ABORT_MIN_CHUNKS` (5 to 1000, default 30) and `TTS_ABORT_UNRESOLVED_RATIO` (0 to 1, default 0.3, 0 disables it).
- **Audio output** covers silence handling, loudness normalization, and the MP3 encode. Audiobook bitrate (`M4B_BITRATE_KBPS`, 16 to 320, default 64) is the mono AAC bitrate for audiobook export. Changing it marks existing audiobooks out of date. A value outside the range is rejected with a 400.
- **TTS delivery** is how long to keep trying when the wrapper is slow or restarting; see [the memory ladder](how-it-works.md#the-wrappers-memory-ladder) for why the connect budget must outlast a wrapper restart. The idle restart toggle (`TTS_IDLE_RESTART_ENABLED`) is also in this group.

### Pronunciation corrections

A table for words the narrator mispronounces. Each row is a match term, the spoken form to say instead, a mode, and an "Aa" case toggle. A curated seed set is built in (`GET /api/v1/corrections/seed`); your rows override it.

- spoken drives narration: write it the way you want it read ("four oh four media", "clawed").
- mode is override (say the spoken form), word (read an acronym as a word), or spell (read it letter by letter).
- Aa makes the match case-sensitive; off (the default) folds case, so a "404 media" row also catches "404 Media".

## Publishing

Feeds are configured here, not from the environment. Each feed has its own metadata, key, and retention, and a field left unset follows the default feed; see [Multiple feeds](feeds-and-podcasting.md#multiple-feeds). The `FEED_*` variables and `RETENTION_DAYS` seed the default feed only on upgrade or first start, and `FEED_AUTH_ENABLED` and `FEED_AUTH_KEY` apply to it until you save a value. See [Environment variables](environment-variables.md#identity-and-feed) for the details. Existing `.env` files continue to work.

The podcast as subscribers receive it: [artwork](feeds-and-podcasting.md#episode-artwork), [chapters](feeds-and-podcasting.md#chapters), and the RSS cache window. Feed metadata, an uploaded [feed image](feeds-and-podcasting.md#feed-artwork), [authenticated feeds](feeds-and-podcasting.md#authenticated-feeds), and episode retention (`RETENTION_DAYS`) are set per feed under Feeds. The Retention group includes the cleanup hour (`RETENTION_SWEEP_HOUR_UTC`) and `MIGRATION_BACKUP_RETENTION_DAYS`, which sets how long database migration snapshots are kept.

## Services

- **LLM**: the [provider](llm-providers.md), model, keys, and tuning. Saved API keys are stored encrypted and masked when read back; see [Secret encryption](secret-encryption.md) for what an unreadable secret means after a key change.
- **Connections**: the URLs of everything the app communicates with: Firecrawl, the TTS wrapper, FlareSolverr, the render sidecar, the reader proxy, the wallhop proxy, plus the public base URLs (`BASE_URL`, `UI_BASE_URL`). All are tunable live, so you can point to an external service without an environment edit and restart.
- **Timeouts**: per-request budgets for Firecrawl, the render sidecar, FlareSolverr, the web archive, and the webhook. Increase one when an upstream is slow rather than losing the article.
- **Webhooks**: the notification URL and a test button; see [API and webhooks](api-and-webhooks.md#webhooks).
- **Sidecar settings**: renderer and TTS wrapper controls, including memory limits, model unloading, verification, and logging. Use Save sidecar settings to apply these drafts. Offline sidecars retain their saved overrides; pending changes apply when the service returns. See [sidecar configuration](api-and-webhooks.md#sidecar-settings).
- **Culvert** (Beta): an optional relay that gives each feed a public address without an open port. The relay operator and Cloudflare can see relayed traffic in transit, and the section links to the relay's acceptable use policy and privacy statement. The switch, relay server, address reset, secret rotation, and live status save immediately, not with the save bar. See [Culvert](culvert.md).

## System

- **Job timeouts**: when to give up on a stuck job; see [the job queue](how-it-works.md#the-job-queue).
- **Logging**: level and format, applied across web and worker processes.
- **Operations**: the interval between worker queue checks.
- **Security**: login rate and lockout limits, proxy trust, and session cookie policy.
- **Admin access**: set, change, or remove the admin password. Until one is set, admin actions are open.
- **System info**: the sign-in state and a link to the interactive API docs. The version, the uptime, and the health of the LLM provider, speech engine, and Culvert are shown in the System status section at the top of Settings; see [Deployment](DEPLOYMENT.md#system-status).
- **Update settings**: in the System status section, below System health. **Check for updates daily** (default on) enables or disables the scheduled check. **Channel** (default Stable) selects what is announced: Stable is the latest release that is not a pre-release, and Edge is the latest release of any kind. **Check for updates** runs a check now. Both settings are stored in the database and have no environment variable.

### What the update check sends

A check sends one request to `api.github.com` for this project's release list. The request includes the User-Agent `Audicle/<version>` and nothing else: no token and no instance identifier. GitHub sees the server's IP address, as with any request. The worker runs the check at most once a day, with the first check 60 seconds after it starts, and a manual check adds a request. Turning **Check for updates daily** off stops the scheduled request.

[< Docs index](README.md)
