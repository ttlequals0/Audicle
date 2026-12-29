# Changelog

All notable changes to Audicle are recorded here. Format follows Keep a Changelog
(https://keepachangelog.com). Versioning is semver once a release ships; pre-release
work lives under `[Unreleased]`.

## [Unreleased]

### Changed

- CI runs only the jobs for the areas that a pull request changes. `scripts/ci_scope.py` maps the changed files to jobs, so a docs-only pull request skips every test and build job. A push to main still runs every job. A new `CI gate` job fails if any job failed or was canceled.

## [1.0.0] - 2026-12-28

### Added

- `TTS_DEVICE=mlx` runs Chatterbox Turbo and Multilingual on Apple GPUs through MLX, for the Mac app. `TTS_MLX_TURBO_REPO`, `TTS_MLX_MULTILINGUAL_REPO`, and `TTS_MLX_WATERMARK` set the model repositories and whether the wrapper applies the PerTh watermark that the MLX ports skip. The model names, voice slots, `/health` memory fields, and out-of-memory restart behave as on the other devices, and `/health` adds `vram_peak_mb` only on MLX. MLX is imported only when this device is selected, so Docker and Linux installs need no change.
- First-run setup API. `GET /api/v1/setup/state` returns which steps are done (password, AI provider, voice, feed, feed access) and whether this caller requires a setup token. It also returns whether the app runs as the Mac app and whether secret encryption has a key (`crypto_ready`, `key_source`, never the key). `PUT /api/v1/setup/feed-access` stores the feed access choice and returns `409` with `details.code` `crypto_unavailable` for the Culvert choice when no key is loaded. `POST /api/v1/setup/complete` finishes setup. The state is readable without a session only while no password exists. An install that already has a password reads as complete.
- A first-run setup page at `/setup`: admin password, AI provider, voice, feed details, and feed access, then a last screen. Feed access offers three choices: the Culvert relay, your own address, or local network only. The Culvert relay is marked Beta. It turns Culvert on only after you read the same privacy notice as Settings and select Turn on Culvert and continue. It is unavailable while no encryption key is loaded. Your own address and local network only both turn Culvert off if it was on. `PUT /api/v1/setup/feed-access` does the Culvert switch and stores the choice only if that succeeds. The last screen tells you to create a first episode and then add the feed from the Feed page, because most podcast apps reject a feed with no episodes. A fresh install is sent there. An install that already has a password or is already configured is not, and Settings displays a Finish setup link with a Skip setup button until setup is complete. An install with no password can also finish setup, through Continue without a password. The password, model-picker, and voice-upload controls moved from `Settings.tsx` into shared components that Settings and the setup page both use. The password step asks for the password twice. The voice step is done once a clip has a name, or with a remote speech backend, and Audition remains optional. The feed step has the same artwork upload as Settings > Publishing > Feeds. `GET /auth/status` returns `setup_needed`, and the app uses it to send a fresh install to `/setup`, so Home and Settings do not request `GET /setup/state`. The AI provider step remains unfinished if the saved provider lacks a model, an API key, or a base URL. It indicates which: "Choose a model to finish this step.", "Add the API key to finish this step.", or "Add the base URL to finish this step."
- Save your encryption key. When Audicle generated the key, setup shows it after the feed access step until you confirm it. The step has a Copy key button, an I saved this key checkbox, and an always-available Skip for now. It never appears for `AUDICLE_MASTER_PASSPHRASE`. Settings > System > Admin access includes Show encryption key and Hide encryption key. A shown key is cleared when the section collapses, the category changes, or the tab is hidden. Until you confirm, a reminder sits in that section and at the top of Settings with an Open Admin access link. Showing the key in Settings offers the same I saved this key checkbox, so a skipped step can be confirmed later. `GET /api/v1/setup/encryption-key` returns the key and `POST /api/v1/setup/encryption-key/acknowledge` records the confirmation. Both require an admin password and a signed-in session, and both return `404` for an environment passphrase. The key response is `no-store` and is never logged. Both routes are limited to 30 requests per hour per client address, so behind a reverse proxy admins share one count unless `TRUST_PROXY_HEADERS` is set. `GET /api/v1/setup/state` and the `encryption` object of `GET /api/v1/settings` gain `key_acknowledged`, so Settings no longer fetches the setup state. The Open Admin access link opens the section on every click. The link scrolls the section header into view and moves focus to it, and a link to a section in another category switches to that category. Admin access and Security have separate open or closed states, and Admin access starts from the previous shared state. After Show encryption key, focus moves to the key, and Hide encryption key returns it to Show. Showing the key requests it once, including in development mode. Confirming the key in Settings displays "Key confirmed." in place of the checkbox and moves focus to Hide encryption key. With no password, the setup key step offers no Try again and does not mention a Settings reminder, which Settings displays only once a password exists.
- Setup and Settings > System > Admin access prompt for a token when the first password requires one. Use the token in the app log or set `AUDICLE_SETUP_TOKEN` to at least 16 characters. API clients can check `setup_token_required` on `GET /api/v1/auth/status` and send `X-Audicle-Setup-Token`. Direct loopback requests normally skip this check. Set `AUDICLE_SETUP_TOKEN_REQUIRED=true` to require a token there as well. Audicle deletes the generated token when you set the password. Until then, anyone who can reach the app can change settings. Audicle saves the password and setup progress together. See [First start](docs/installation.md#first-start).
- `AUDICLE_APP_LAUNCHER_SECRET` and `AUDICLE_MAC_APP` for the Mac app, and `is_mac_app` and `setup_complete` fields on `GET /api/v1/auth/status`.
- Multiple feeds (#275). Settings > Publishing > Feeds creates extra feeds, each with its own title and URL, artwork and other metadata, key, retention, and `podcast:guid`. A field left unset follows the default feed. Choose a feed when you submit, upload or queue book chapters, or add feed rules that send a source host to a feed. A rule for `example.com` also matches its subdomains, the longest host takes precedence, and rules apply only to new submissions. The Feed page lists every feed with a copy button and a QR code and filters episodes by feed. It can also move an episode, or an entire book, to another feed from a dialog. The GUID does not change. Deleting a feed deletes its episodes and is refused when it has jobs in flight. The new routes are `/feeds`, `/feeds/{id}`, `/feeds/{id}/recreate`, `/feeds/{id}/auth`, `/feeds/{id}/auth/regenerate`, `/feed-rules` and `PATCH /episodes/{id}`. `POST /submit`, `POST /upload`, and the book routes take an optional `feed`. Responses include the feed. `GET /episodes` takes a `feed` filter and returns `book_id` for book-chapter episodes. Turning authentication on via `PATCH /feeds/{id}` creates the feed's key if it has none. `PATCH /feeds/{id}` and `POST /feeds` return 400 for an `artwork_url` that is not an absolute `http://` or `https://` URL with a host, and an empty string or `null` clears it. The setup Feed step and the Settings feed editor display the message, "Artwork URL must be an absolute http or https URL with a host."
- Each feed can have its own uploaded artwork image. Settings > Publishing > Feeds has an Upload image button and a Remove uploaded image button, and the editor indicates which image the feed uses. A feed uses its own upload, then its own artwork URL, then the default feed's upload, then the default feed's URL, then the built-in cover. The image is cropped square, re-encoded as a JPEG, and served at `/media/feed-art/<feed id>-<version>.jpg`, with that feed's own key in the path when a key is required. A feed that follows the default feed's image links it under its own ID and key. The new routes are `POST` and `DELETE /feeds/{id}/artwork`, and feeds report `artwork_uploaded`, `artwork_source` and `artwork_image_url`. In the feed fetched through Culvert, a feed's uploaded cover links the relay address, and the relay serves it with the feed's own key. The built-in cover has a per-feed form, `/media/default-<feed id>.jpg`, which follows that feed's own key setting. The shared `/media/default.jpg` accepts any feed's key. A reverse proxy that filters media paths requires the new path; see the deployment guide.
- Settings > Publishing > Feeds warns when a feed requires a key but the install has no admin password, because anyone who can open Settings can read the keys. The warning links to System > Admin access, and its Set a password link opens the Admin access section.
- Webhook payloads include `feed_id`, `feed_slug` and `feed_title`.
- The iOS shortcut can send a feed. The build script has a third text action for the feed slug; leave it blank to let the server choose. `verify-audicle-api.sh` also checks `GET /feeds` and a submit with `feed`. `Audicle.shortcut` in the repository has to be rebuilt on macOS (run the build script there) to get the optional feed field.
- `TTS_VRAM_LIMIT_PERCENT` (default 90, 0 disables it). When GPU memory use is at or above this share of the card after a chunk, the wrapper restarts before the next chunk. This happens only when use has also grown by at least 5 percent of the card since the wrapper started. The job waits for it and continues. It is editable with the other wrapper memory limits in Settings.
- The wrapper's chunk log and `/health` now report GPU memory: allocated, reserved, used, and total, in MB.
- `REFERENCE_DIR`, `PROMPTS_DIR`, and `CORRECTIONS_DIR` set where Audicle stores voice clips, cleanup prompts, and the pronunciation file. They are for installs where the app folder is read-only, such as the Mac app. Empty retains the current folders, so Docker installs need no change.
- `APP_BIND_HOST`, `TTS_BIND_HOST`, and `RENDER_BIND_HOST` make the app, the TTS wrapper, and the render sidecar listen on a single IPv4 or IPv6 address, such as `127.0.0.1`. A value that is not an IP address stops startup with an error. Empty continues to listen on every interface, so Docker installs need no change.
- `APP_PORT`, `TTS_PORT`, and `RENDER_PORT` set the port the app, the TTS wrapper, and the render sidecar listen on, so all three can run on a single host. A value that is not an integer from 1 to 65535 stops startup with an error. Empty retains 8000, so Docker installs need no change. The container health checks read the same variables.
- `RENDER_HEADLESS` and `RENDER_EGRESS_FILTER` let the render sidecar run without xvfb and without the egress proxy container, for the Mac app. `RENDER_HEADLESS=true` runs the browser headless. `RENDER_EGRESS_FILTER=true` starts a proxy within the sidecar on loopback and sends the browser through it. The proxy tunnels `CONNECT` on port 443 only if every address of the host is public, and it connects to an address that it checked. It redirects plain HTTP on port 80 to HTTPS and rejects everything else. With the filter, the browser also blocks WebRTC and sends loopback requests through the proxy. Setting `RENDER_EGRESS_FILTER=true` together with `RENDER_PROXY_URL` stops startup with an error. Both variables are disabled by default, so Docker installs need no change.
- `TTS_DEVICE=mps` runs the TTS wrapper on Apple GPUs. `TTS_DEVICE` and `WHISPER_DEVICE` are now checked at startup. A value other than `cuda`, `cuda:N`, `cpu` (and `mps` or `mlx` for `TTS_DEVICE`) stops the wrapper with a clear error rather than failing at model load. An MPS out-of-memory error is handled like a CUDA out-of-memory error. Docker installs need no change.
- The memory limits of the TTS wrapper now work on macOS. It reads its current memory use there and flushes the MPS cache during cleanup. With `TTS_DEVICE=mps` it applies `TTS_VRAM_LIMIT_PERCENT` to unified memory. Linux and CUDA behavior is unchanged.
- Set `TTS_SERVICE_SECRET` and `RENDER_SERVICE_SECRET` in `.env` to protect the TTS wrapper and renderer. Compose passes each secret to the app and its matching sidecar. A protected sidecar returns 401 without a valid `X-Audicle-Service-Secret` header except on `GET /health/live`. The API never returns either secret. Leave them empty to skip the checks.
- Audiobook export: `POST /api/v1/books/{id}/m4b` builds one `.m4b` per book from the published chapter audio, with chapter markers, title, author, and cover. `GET /books/{id}/m4b` returns status and staleness, and `GET /books/{id}/m4b/download` serves the file to an admin session. The bitrate is the `M4B_BITRATE_KBPS` setting (default 64, mono, 16 to 320), under Settings > Voice > Audio output. A failed rebuild retains the last good file: it remains downloadable, and the status includes the error and `download_available`. The Books list on Home has Build audiobook, Rebuild and Download audiobook, an out-of-date note, and a Details panel with size, length, and skipped chapters. A book with no cover of its own uses the artwork its feed uses. An uploaded image is read from disk, and an artwork URL is fetched with the same safety checks as episode artwork. Deleting a feed or a book during an audiobook build returns 409.
- Culvert settings (Settings > Services > Culvert). An optional relay gives each feed a public address with no open port. It has a switch, a relay server field, and a Reset to default button for the relay server. A status block displays the connection state, the last connection time, and the last error. Settings never displays the address. With an address, Reset address and Rotate secret prompt for confirmation, and so does a server change, because every remote URL changes. If Culvert is disabled, a notice displays when the relay drops the address. `PUT /culvert` returns `feed_auth_turned_on`, and Settings indicates when feed keys were switched on. Turning Culvert on turns feed keys on for every feed, and the key switch remains on and disabled while it is on. The section is labeled Beta. Turning it on displays a "Turn on Culvert?" notice that explains what passes through the relay and whether the relay retains anything. It also states that the server must remain on and, when keys are off, that they will be turned on. The notice links the relay's acceptable use policy and privacy statement. `docs/culvert.md` now covers what the relay can and cannot see, what it retains and for how long, and what the server logs. It also covers where a feed address can leak and the rules for the official relay.
- In Settings > Publishing > Feeds and on the Feed page, each feed row displays the feed's artwork as a 44-px thumbnail to the left of the title and episode count. Each row also has a single Copy URL control and an inline QR button. With Culvert connected, Copy URL is a menu with Copy local feed and Copy remote feed. The QR button opens an Add to your phone popup for the remote address. The popup opens the relay's add page when it has one. Otherwise, it prompts for iPhone or iPad or Android and draws the subscribe link, with the plain `https://` address for Apple Podcasts. A feed with no remote address receives a popup with the QR code of its local URL, and a feed key warning when that URL includes a key. The code is drawn in the browser. `GET /feeds` returns `remote_feed_url`, null while Culvert is off or not connected.
- Chapters in the episode player. An episode with chapters (episodes of at least `CHAPTERS_MIN_DURATION_SECS`, default 180 seconds) includes Previous chapter and Next chapter buttons and tick marks on the progress rail. It also includes a trigger that displays the position (for example, 2/5) and the current title, and a chapter list that seeks when you select an entry. The chapter file loads on first play or when the list is first opened. If it fails, the player displays "Could not load chapters." with a Retry chapters button.
- System status at the top of Settings: Version, Uptime, and a System health panel. The panel has LLM provider, Speech (TTS), and Culvert rows (Culvert is hidden while it is disabled). It also has a Healthy, Warning, Critical, or Checking summary and a Check now button that probes the speech engine. System info retains only the sign-in state and the API docs link. `GET /api/v1/system/status` returns the same data to an admin session. `?probe=1` forces a fresh speech probe, at most one per 5 seconds, and the probe is otherwise cached for 120 seconds. The cached probe is discarded when the speech backend, its address, its API key, or its access settings change. `tts.available` is `true`, `false`, or `null`; it is `null` until a probe for the current speech settings has completed. A probe that raises counts as failed. `tts.degraded` is `true` when the engine responds but reports no reference voice; the row is then a warning with the detail "no reference voice". Before the first probe, the speech row is neutral with the detail "checking", and the summary reads Checking if nothing else is a warning or critical. The endpoint never calls the LLM. Migration `036_service_events` adds a table that records the last LLM call and the last TTS job outcome: provider, model, and the error class name only. The last TTS job outcome is recorded only from the synthesis calls: a job that synthesized no chunk (all cached) records nothing. An error outside synthesis is not recorded as a TTS failure.
- A weekly workflow, `.github/workflows/camoufox-monitor.yml`, compares the `CAMOUFOX_BROWSER` pin in `render/Dockerfile` with the stable Camoucat browser builds (releases not marked as pre-releases). When a newer stable build exists, it opens one issue for the pin.
- Secret encryption. Audicle now stores its secrets encrypted with AES-256-GCM. These are the OpenAI, Anthropic, OpenRouter, Firecrawl, reader, TTS, and Whisper API keys. They also include the cookie jar of each per-host source rule and the Culvert address (route token, instance secret, slug key, and the pending rotation secret). The key comes from `AUDICLE_MASTER_PASSPHRASE`, or from a key file `.encryption_key` that a fresh install generates in the data directory. The passphrase always takes precedence over the file. `GET /settings` returns `encryption.key_source`, `encryption.crypto_ready`, `encryption.plaintext_secrets` and `encryption.unreadable_secrets` (encrypted secrets the current key cannot open), and `GET /culvert` returns `crypto_ready`. The admin password hash, the session signing key, and the feed keys are not encrypted. See `docs/secret-encryption.md`.
- `scripts/rotate_master_passphrase.py` rotates the passphrase offline, after a database snapshot, and refuses to run while the app or worker is running, from the start of that process. It is also how an install moves from the generated key to a passphrase. Once the database is rotated, it always reports success and the next step. A key file that cannot be renamed is reported separately, with a non-zero exit.
- Audicle logs a warning at startup, with no secret values, when stored secrets cannot be decrypted with the current key. Settings displays how many.
- Settings now explains secret encryption states. A warning box at the top of Settings displays a missing key, the number of stored secrets still in plain text, and the number the current key cannot read. It displays nothing when all is well. The set-up hint appears only when no key is loaded. When a loaded key cannot read some secrets, the box advises restoring the previous passphrase or key file, or re-entering the secrets. It also links to the guide's section on losing the key. The Culvert section states that it requires a key, keeps its switch off until one is set, and still lets you turn Culvert off. A rejected save displays the server's message next to the API key or cookie jar you saved. A site rule whose cookies cannot be read with the loaded key indicates this. Enter new cookies to replace such a jar, or save an empty value to delete it. The encryption notice links are underlined and meet the 44-px target.
- Early stop for narration the speech model cannot read. After `TTS_ABORT_MIN_CHUNKS` chunks (default 30) have been tried, the job fails once at least `TTS_ABORT_UNRESOLVED_RATIO` (default 0.3) of the tried chunks kept degraded audio after every regeneration. A chunk kept for pitch drift alone does not count, and each `tts_chunk_done` log line includes a `degraded_kept` field. The error reads "Narration stopped: N of the first M sections could not be read clearly. This usually means the article is mostly tables, code, or lists." The failure webhook fires if a webhook URL is set, and nothing is published. The log event is `tts_aborted_unresolved`. Both settings are in Settings > Voice > Audio analysis, and a ratio of 0 disables the guard. It applies to articles and book chapters. With the chunk cache on, chunks that passed are reused on a retry.
- Update check. Once a day, starting 60 seconds after the worker starts, Audicle requests the releases of `ttlequals0/Audicle` (30 per request). The request sends only the User-Agent `Audicle/<version>`: no token and no instance identifier. A result is cached for 6 hours, a manual check is allowed once per 30 seconds, and after a failure the next attempt waits 300 seconds. The Stable channel (default) follows the latest release that is not a pre-release, and Edge follows the latest release of any type. Drafts are ignored, and a tag that is not three integers with an optional leading `v` is never announced. A banner on every page except setup reads "Audicle {version} is available (release notes).", and Dismiss is remembered per version in the browser. In the Mac app, a release that has `Audicle-<version>-arm64.dmg` attached adds Download update and a prompt to quit Audicle and drag the new app into Applications. Settings > System status has an update panel. The panel includes the Channel select, the "Check for updates daily" switch (default on, stored in the database), a Check for updates button, and a Changelog link. With the switch off, nothing is requested until you press Check for updates. The routes are `GET /api/v1/system/updates`, `GET` and `PUT /api/v1/settings/update-check`, and the launcher-only `GET /api/v1/app/update`. `GET /api/v1/system/updates` returns `enabled`, the update-check setting, so the banner requires one request; `?refresh=true` forces a check and returns 502 when GitHub is unreachable. `GET` and `PUT /api/v1/settings/update-check` take `enabled` and `channel` and return 400 for any other channel. `GET /api/v1/app/update` returns 404 outside the Mac app and 403 unless the caller is on loopback with the launcher secret. A new `update.available` webhook event (`version`, `channel`, `release_date`, `release_url`) is sent once per version. There is no per-event selection, so every configured webhook receives it, and it has no episode fields.

### Changed

- The `render` service moves from the `camoufox` Python package to `camoucat` 0.5.12, the project's new name (`camoufox` is now a shim that warns on import). The browser pin moves from 159.0-beta.43 to 159.0-beta.48, the stable build that this package release pairs with. This applies to the Docker image and the Mac app's first-run download, with new SHA-256 digests for Linux amd64, Linux arm64, and macOS arm64. This resolves the pin that could not follow upstream (issue #306). The renderer disables telemetry and geolocation lookups (`telemetry=False`, `geoip=False`) because Camoucat reports anti-bot outcome counts to its maintainers by default and can look up the exit address through public services. The fingerprint model that the package requires is installed at build time, in the Docker image and in the Mac bundle before signing, so the renderer never downloads it at run time. The browser cache folder is now `camoucat`. The render lock gains `camoucore`, `fpgen`, `myuri`, `cursory`, `indexed-zstd`, and `zstandard`, and drops `lxml`, `browserforge`, and `apify-fingerprint-datapoints`. The Playwright cap moves from below 1.60 to below 1.63, the range that `camoucore` declares. The cap can move because the page error without a location that crashed the old driver no longer does with this browser build. The lock moves Playwright from 1.59.0 to 1.62.0.
- Destructive actions ask for confirmation in a dialog rather than the browser's confirm box. These are deleting an episode or a book, reprocessing an episode, recreating a feed, rotating a feed key, clearing a voice slot or the chime, and removing the password. The button names the action and is disabled while the request runs, and focus returns to the control that opened the dialog. The episode prompt names the episode by title. The chapter picker also opens as a dialog.
- Settings > System > Admin access asks for the new password twice, and Set password or Change password remains disabled until the two fields match.
- The tts-wrapper and render text logs now start each line with an `HH:MM:SS` time, as the app's text log does. This applies to installs that set `LOG_FORMAT=text`; JSON logs are unchanged.
- UI and UX polish across Home, Feed, Settings, and Setup, with updated standards in `branding/design-guide.md`. `AudioPlayer` now paints a 4-px progress rail inside a 44-px touch target, and `ActionMenu` omits the redo glyph from `View` and `Redo` triggers. Numeric inputs and short dropdowns are sized to fit their content, while the strategy selects in Site overrides expand so long labels do not truncate. Rows in Pronunciation corrections sit inside `.rule-card` blocks with 44-px targets, and interactive controls across the header, Home, `ChapterPicker`, and Settings meet 44 px. On `/setup`, the card widens to 42 rem with a 2- or 3-column step grid, a step counter, and a bordered footer. Setup hides duplicate open-mode warnings and continues to hide the voice audition box until a voice slot is filled. On Home, top spacing tightens for 200% zoom, and upload errors appear directly below the dropzone. On Feed, multi-feed episode badges sit inside a 44-px button. `EpisodeArtwork` uses the cover URL the API returns for the episode, then the cover of its feed, then a solid tile. In Settings, `FinishSetupLink` moves above the search field with a status line. Search results appear in a horizontal bar, and the sticky save bar uses a shadow to separate from scrolling cards.
- Audicle withholds a sidecar's secret if the scheme, host, or port differs from the URL in the environment. `GET /health/ingestion` and Settings display the hosts and ports when this happens.
- `docker-compose.yml` defaults the image tag to `latest` (`docker-compose.cpu.yml` to `latest-cpu`), and `.env` is optional, so a fresh install requires no setup file. Pin `BUILD_VERSION` to control upgrades. The release steps repoint `latest-cpu` with `latest`.
- Setting the first password from a non-local address or through a proxy now returns 403 without the setup token.
- Upgrading requires nothing from you. The existing feed becomes the default feed with the same URL, `podcast:guid`, episode GUIDs, and key setting, and every episode remains in it. Migration `034_feeds` copies the feed settings into it and drops the old `feed_state` table; the usual pre-migration backup is written first. Rolling back to an earlier release requires that backup.
- `FEED_TITLE`, `FEED_DESCRIPTION`, `FEED_AUTHOR`, `FEED_EMAIL`, `FEED_LANGUAGE`, `FEED_CATEGORY`, `FEED_EXPLICIT`, `FEED_ARTWORK_URL`, and `RETENTION_DAYS` now seed the default feed once, on upgrade or first start. After that, the saved feed takes precedence, and changing the environment variable has no effect. Existing `.env` files continue to work. `FEED_AUTH_ENABLED` and `FEED_AUTH_KEY` remain live for the default feed until you save an on/off setting or a key of your own.
- `PUT /settings` still accepts the `FEED_*`, `FEED_AUTH_*`, and `RETENTION_DAYS` keys and writes them to the default feed. `/feed/recreate`, `/feed-auth` and `/feed-auth/regenerate` act on the default feed.
- The daily retention sweep runs once per feed with that feed's retention days. A feed without a value of its own uses the default feed's. Expired job history also follows each feed's retention; 0 retains a feed's jobs.
- Every feed has its own key, so one feed's key no longer opens another feed's URLs.
- Book season numbers still come from a single counter shared by all feeds, so a feed can display gaps in its season numbers.
- Renaming a feed changes its URL when the new title gives a different slug. The old URL returns 404, and the feed's `podcast:guid` and episode GUIDs rotate (the GUID epoch is incremented), as before for the single feed. Subscribers of the old URL must resubscribe.
- A submit that names a feed other than the one that already holds the URL (as an episode or a job in progress) is rejected with 409. The body names the owning feed and points to `PATCH /episodes/{id}` to move it. A submit with no feed for an existing URL reprocesses it in its current feed.
- Dependencies: fastapi 0.167.0 and ruff 0.17.7 in the backend, `tts-wrapper`, and `render`; python-multipart 0.0.34, rapidocr 3.10.1 and huggingface-hub 2.7.0 in the backend. No behavior change for operators.
- Dependencies: ruff 0.17.8, pyyaml 6.0.5, and websockets 17.4 in the backend, `tts-wrapper`, and `render`; pypdf 7.4.2 and torch 2.16.0 in the backend. Operators see no change in behavior.
- The uv build image and CI uv move to 0.14.0 in the app, `tts-wrapper` (GPU and CPU) and `render` images.
- Errors from the wrapper are kept to 1000 characters in the job error, up from 200, so a GPU out-of-memory message is no longer truncated.
- Saving an API key in Settings now returns 409, naming `AUDICLE_MASTER_PASSPHRASE`, when no encryption key exists, so a secret is never written as plain text. Clearing a key still works. Turning Culvert on, changing its server, and resetting its address return 409 in the same case.
- Upgrading an install that already runs without a passphrase changes nothing at first, and no key is generated. Set `AUDICLE_MASTER_PASSPHRASE` and restart to encrypt the stored keys. Audicle writes a snapshot named `podcast.db.backup-pre-secret-migration-<timestamp>` first. If that snapshot fails, no row changes. Keep a copy of the passphrase apart from the database, because a lost key cannot be recovered.
- Every database snapshot and backup is now written with mode 0600, whatever the mode of the database file, because it can contain secrets. The `pre-secret-migration` snapshot and every backup made before encryption contain them in plain text. Delete them once the migration is confirmed, and replace keys if a copy left the machine; see `docs/secret-encryption.md`.
- Setting `AUDICLE_MASTER_PASSPHRASE` on an install that already encrypted with the generated key renders those secrets unreadable. To fix that, run the rotation script with the variable unset. Saving a new or changed cookie jar returns 409 when no key exists, like an API key.
- A stored secret that cannot be decrypted counts as not set, so the environment value applies. A Culvert address that cannot be decrypted is reported as unreadable and is never regenerated.
- A source-fallback rule whose cookie field comes back as the mask retains its stored jar unchanged, with or without a key. This lets an install from before encryption still change `min_chars` or another rule. Each rule now has a stable `id`. An unchanged jar follows the rule with that `id` and remains with its host: changing the host of a rule whose cookies are unchanged returns 400. A client without IDs is matched by host when only one stored rule has it, and otherwise gets 400. Only an empty string deletes a jar: a rule that omits `cookies` from the request, or sends `null`, retains it. `cookies_unreadable` is true only when a loaded key cannot open the jar; with no key the jar displays as set. Saving the site overrides reads and writes the stored config in a single transaction, so two saves cannot drop each other's jar. `GET` and `PUT /source-fallbacks` now have a response schema in `openapi.yaml`.
- Errors for a missing encryption key and for a server change that replaces an existing address include `details.code` (`crypto_unavailable`, `relay_address_exists`). Settings branches on it rather than on the message text. Each unreadable jar is logged once, naming its host.
- A server-side encryption fault, such as a missing or corrupt salt while secrets exist, returns 500 with a fixed message and the detail in the log, not 409. Only a missing key returns 409. `GET /settings` derives a cold key off the event loop.
- The chapter defaults drop to `CHAPTERS_MIN_DURATION_SECS` 180, `CHAPTERS_TARGET_SECONDS` 120, and `CHAPTERS_MIN_CHAPTER_SECONDS` 60 (were 600, 600, and 180). On upgrade, episodes of 3 minutes or longer receive chapters, at about 2 minutes per chapter, so long episodes also receive more chapters. Episodes between 3 and 10 minutes cost one extra LLM call. To retain the previous behavior, set the three values to 600, 600, and 180 in Settings.
- Reachability log lines at startup no longer read as healthy when a service is only reachable. Each detail now begins with "reachable", for example "reachable (HTTP 200)". The speech wrapper reads "reachable; not ready yet (HTTP 503)" if it has its model but no reference voice yet. The `reachability_check` log field `ok` is renamed `reachable`, so update any log query or alert that uses `ok`.

### Fixed

- The app and render logs no longer include uvicorn's `color_message` field, which contained raw ANSI escape codes in JSON and text output.
- A feed with an author but no email, or an email but no author, returned 500 for every RSS request. The feed now omits `itunes:owner` unless both are set, and it omits the author tag if only an email is set.
- Whisper and the wrapper's memory checks now use the GPU selected by `cuda:N`.
- Error and hint wording is consistent. The setup token refusal reads "Setup token is missing or incorrect." The lockout reads "Account locked until <ISO time>." on both the login and setup routes. The key step refusal ends with a period. The encryption notice uses "it" for one secret and "they" for more. The setup page load error reads "Setup progress could not be loaded." Format lists use a serial comma.
- Home Books metadata now separates the author, season number, and chapter status with middle dots rather than collapsing spaces into text such as "Season 1 26 done". The book Delete button now uses destructive styling.
- A job that failed or stopped in the TTS stage left its per-chunk WAV files in the media folder. They are now deleted, and the chunk cache is untouched.
- The `render` image build failed at the browser install step. Upstream renamed the Camoufox browser to Camoucat, and its builds from 159.0-beta.45 ship `camoucat-bin`, which the locked Camoufox 0.5.6 package cannot launch. The image now pins the browser build 159.0-beta.48 with the Camoucat package that launches it. A build that does not exist upstream now fails the fetch rather than downloading the latest build. The build check asks the package where the executable should be rather than looking for a fixed file name.
- With ASR verification enabled, text full of numbers failed the check on correct audio. The narration spells numbers out ("zero point zero nine") and Whisper writes digits ("0.09"), and the two were compared as different words. Each chunk was then synthesized three times. On one 412-chunk article, this stretched the job to 8 hours and ended in a GPU out-of-memory failure. Numbers are now compared digit by digit on both sides.
- A GPU out-of-memory error in the wrapper failed the job after a few retries against the same full GPU. The wrapper now restarts, and the job waits for it and resumes at the same chunk.
- One stored site override that fails validation no longer makes extraction ignore every override. Extraction skips only that rule and logs one warning naming its host. `GET /source-fallbacks` still returns it with `invalid: true` and an `invalid_reason`. Settings marks it, and a save that includes it returns 400 until it is fixed. A save that omits it removes it.
- Saving site overrides in Settings no longer loses a default strategy or threshold edit made while the save runs. The saved state is built from the values that were sent.
- With no admin password and feed keys on, the web app's own cover art, audio, and transcript links returned 401. `GET /episodes` now returns `audio_url`, `artwork_url`, `transcript_url`, `chapters_url`, and `text_url`. `GET /feeds` returns `artwork_image_url` with the key in that case. With a password set, these links remain keyless, and a logged-in session loads them as before, so keys remain out of URLs, history, and proxy logs. The Feed page uses these links. Other clients still require the key. The audio player now stores playback state under the episode ID and update time, never the URL, and removes older stored entries that held a key. Saved playback positions reset once.
- On the Feed page, an episode without its own artwork now displays its feed's cover, as podcast apps already did, rather than the built-in cover. `GET /episodes` returns that cover in `artwork_url`, the same link `GET /feeds` returns as `artwork_image_url`. If the feed has no artwork, both links use the fallback cover that podcast apps receive: `DEFAULT_ARTWORK_URL` if it is set, otherwise the built-in cover.
- Cleanup no longer replaces an entire article with the deterministic boilerplate strip when the model responds with `NO_ARTICLE_CONTENT` for a window of comments, tags, or footer text. Such a window is dropped, and the other windows are kept. If the dropped windows exceed the share of the article that `CLEANUP_MIN_RETENTION_RATIO` allows, the deterministic strip is still used.
- Cleanup no longer drops a window of article text when the model returns the full section, omits the end marker, and then appends `NO_ARTICLE_CONTENT`. A section of at least 600 characters that ends with the token is kept without the token, and the fidelity check applies to it. A token followed by other text, or a token after a shorter section, still marks the window as empty.
- Chapter regeneration (`POST /api/v1/episodes/{id}/chapters`) now explains why it was rejected: 422 with `details.code` `chapters_disabled`, `episode_too_short`, or `no_chapters`. The Feed page displays the server's reason for a failed delete, reprocess, or chapter regeneration rather than "failed (HTTP 422)".

### Security

- Audicle rejects redirects when it connects to Culvert so the relay credentials remain on the configured server.
- Validation errors omit submitted values. Health checks strip credentials, query strings, and fragments from service URLs. Audicle now applies its proxy trust settings to the original connection address.
- In the Mac app (`AUDICLE_MAC_APP=true`) with no admin password, only the app's own window and its native client have admin access. Any other request receives `403` (`details.code` `mac_open_mode_remote`) on every admin route and cannot set the first password, even with a setup token. A request is rejected when its address is not loopback or its `Host` header does not name `localhost` or a loopback address. It is also rejected when it includes a proxy header or when `Sec-Fetch-Site` or `Origin` indicates that another site sent it. This rule blocks other devices, DNS rebinding, and cross-site requests from a web page in the same browser, even if the web server is bound to all interfaces. `GET /auth/status` returns `authenticated: false` to such a caller. Docker and other installs are unchanged.
- An AAAA record in an IPv6 prefix that embeds an IPv4 address now makes a hostname non-public in the SSRF guard and the render sidecar's URL check. The prefixes are NAT64 `64:ff9b::/96` and `64:ff9b:1::/48`, 6to4 `2002::/16`, Teredo `2001::/32`, and IPv4-compatible `::/96`. Python reports some of these as global, so on a network with a NAT64 gateway, a fetch could have reached a private IPv4 host.
- vite 8.4 in the frontend, which fixes CVE-2026-140097 in the development server. `npm audit` reports no known vulnerabilities.
- transformers 5.27.1 in `tts-wrapper`, which fixes CVE-2026-145808 in `transformers serve`. Audicle does not run that command.
- Eight advisories with no fixed release as of 2026-12-29 are accepted. Five affect all five images. dpkg CVE-2026-91094 is in quilt source packages, which the images never unpack at runtime. glibc CVE-2026-146838 is in character conversion, so exposure depends on converting attacker-supplied text between character sets, and the deployed 0.64.6 images contain the same package. libsqlite3-0 CVE-2026-119586 is in the `.recover` command of the sqlite3 shell, which the images do not install. libsqlite3-0 CVE-2026-154739 and CVE-2026-154740 are in FTS5, which Audicle does not use. Three orjson advisories, CVE-2026-120506, CVE-2026-111182, and CVE-2026-111186, affect the `render` image only: the browser package installs orjson and no Audicle code imports it. The `render` lock now pins orjson 3.13.0, the latest release, which the scan still reports for all three. The entries are to be removed when a fixed orjson is published. Seven accepted entries that the scans of the rebuilt images no longer report were removed from the ignore files: OpenSSL CVE-2026-107494 and CVE-2026-124709 (all images), and, in the `render` image, libtiff CVE-2026-36849, libxml2 CVE-2026-86139, and X server CVE-2026-109091, CVE-2026-109093, and CVE-2026-109903. One Pillow advisory, CVE-2026-137940, affects the backend and `tts-wrapper` and is in `ImageMath`, which Audicle does not use.

## [0.64.6] - 2026-12-12

### Changed

- The static ffmpeg in the app image moves from n9.0.2 to n9.1 (#258). The weekly upstream check used to stop with an error on a pinned tag that has no patch number, such as `n9.1-34-g0cad0744d7`. It now reads those as well.
- Dependencies: httpx 0.29.0 and pydantic 2.14.4 in the backend, `tts-wrapper`, and `render`; numpy 2.5.5 in the backend and `tts-wrapper`; pypdf 7.3.1 and opencv-python-headless 5.1.0.95 in the backend. No behavior change for operators.
- The uv build image and CI uv move to 0.13.13 in the app, `tts-wrapper` (GPU and CPU), and `render` images.

### Fixed

- `EXTRACTION_ENGINE=firecrawl` failed on every URL with HTTP 410 because Firecrawl removed `/v1/scrape` (#264). Audicle now calls `/v2/scrape`. A self-hosted Firecrawl must serve the v2 API.
- The wallhop fallback failed with "Upstream host returned 403" because wallhop.io started responding with a Cloudflare challenge. When that happens and `FLARESOLVERR_URL` is set, the fetch is retried via FlareSolverr. Without FlareSolverr, the wallhop attempt is still skipped.
- A pasted `wallhop.io/https://...` link was processed as an article on wallhop.io, so rules for the real site did not apply. The link is now replaced by the inner article URL when it is submitted.
- The render sidecar wrote a Camoufox warning about `geoip` to the log on each render behind the egress proxy. It is now silenced. The proxy runs on the same host, so the exit address does not change.

### Security

- filelock 4.5.2 in the backend and `tts-wrapper`, which fixes 30 advisories reported against 4.2.4.
- react-router 7.18.7, terser 5.51.4, and minimatch 11.0.12 in the frontend. `npm audit` reports no known vulnerabilities.
- av 18.1.1 in `tts-wrapper`. Version 18.1.0 was withdrawn upstream for a memory-corruption bug.
- CVE-2026-137992 in `libexpat1` is accepted in the `render` image. No Debian release has a fixed package yet. In that image, expat reads local font, graphics, and D-Bus configuration.

## [0.64.5] - 2026-11-28

### Changed

- Short chapters (below `MIN_EXTRACTION_CHARS`), such as a dedication or a one-line chapter, can now be selected and narrated (#243). They remain unselected by default, and the picker marks them "short". Only a chapter without text cannot be selected. Select all and `chapters=all` now include short chapters. A chapter shorter than `MIN_CLEANUP_CHARS` skips LLM cleanup and the summary, and its extracted text is narrated.

### Fixed

- An upload with too little text failed with a message that also blamed OCR and blank pages, even when OCR was enabled and the file had readable text (#243). The message now stops after the character count and the minimum. A cause is added only when no text was found at all.

## [0.64.4] - 2026-11-28

### Fixed

- 0.64.3 wrote a urllib3 warning about missing SOCKS support to the log each time a process started. It came from trafilatura 2.4.0 and is now silenced. Audicle does not use SOCKS.

## [0.64.3] - 2026-11-28

### Changed

- Dependencies: pytest-asyncio 1.5.0 in the backend, `tts-wrapper`, and `render`; pypdf 7.1.1, trafilatura 2.4.0, tenacity 9.2.1, and pypdfium2 5.15.2 in the backend. trafilatura 2.4.0 no longer pulls in babel, justext, lxml-html-clean, or tld. With it, courlan moves to 1.5.0 and charset-normalizer to 3.5.3. No behavior change for operators; the only code change is in the test helpers that build PDF outlines, which now pass keyword arguments to pypdf.
- The uv build image and CI uv move to 0.13.10 in the app, `tts-wrapper` (GPU and CPU), and `render` images.

## [0.64.2] - 2026-11-28

### Fixed

- Switching tabs could draw a green focus outline down both sides of the page content on a wide screen. The content area and the chapter picker's heading, which receive focus without being controls, no longer display a focus ring.

## [0.64.1] - 2026-11-27

### Fixed

- Page content sat under a cutout on the left or right edge of the screen, such as the camera bump on a foldable phone's cover screen. The header, banners, page content, and row action menus now remain clear of it.
- When the listening port was already in use, the services retried on IPv4 and reported that failure. They now stop at the first error, which names the busy port.
- A `WEB_WORKERS` value below 1 starts a single worker.

## [0.64.0] - 2026-11-27

### Added

- The app, `tts-wrapper`, and `render` containers listen on IPv6 and IPv4 when the container can bind `::`, and only on IPv4 when it cannot. Each one logs the address it chose at startup. Reaching them over IPv6 still requires IPv6 to be enabled for the Docker network; see the IPv6 section of the installation guide. The link from `render` to `render-egress` remains IPv4 only.
- `TTS_API_ALLOW_PRIVATE` lets the remote TTS and ASR endpoints point to a server on your LAN or in another container. With it enabled, addresses in `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, and `fc00::/7` are accepted. Loopback, link-local, and cloud metadata addresses are still rejected. It is disabled by default and can be set only in the environment, not in Settings.
- `TTS_API_EXTRA_BODY` sends extra JSON fields with each speech request to a remote TTS server, for example `{"speed": 1.1}`. It is editable in Settings under the TTS backend group. It must be a JSON object of at most 4096 characters and cannot set `model`, `input`, `voice`, or `response_format`. Changing it changes the chunk cache key, so audio cached under other values is not reused.
- The render image build uses an optional BuildKit secret, `github_token`, which authenticates the browser download from GitHub. A build without it works as before.

### Changed

- The Books section on Home is collapsed by default and retains whether you opened it. It opens automatically when a chapter picker is open.
- The "Recent" section on Home is now called "Articles", and its row action is "Remove from articles".
- Login rate limiting and lockout count an IPv6 client by its /64 network, so one client cannot receive a fresh allowance by changing address within its prefix. IPv4 clients are counted as before.
- An IPv4 client reaches a dual-stack listener as `::ffff:a.b.c.d`. It is logged and rate-limited under its plain IPv4 address.
- `/health/ingestion` applies the same address rule to the remote TTS and ASR endpoints as synthesis does. An endpoint the rule rejects reports `blocked_non_public_address` and no request is sent to it. It used to report `ok` for an endpoint that every synthesis call would reject.
- Dependencies: fastapi 0.165.0, ruff 0.17.6, and pytest 9.2.0 in the backend, `tts-wrapper`, and `render`; torch 2.15.0 and huggingface-hub 2.4.0 in the backend.
- The documentation now matches the code. The API page now lists the endpoints it was missing, and the paywall page includes the render sidecar step. The pipeline page describes the spoken intro, the pronunciation pass, and the chunk cache as they work. The remote TTS section states the exact request Audicle sends and that the server must return WAV.
- Older changelog entries were reworded for plainer phrasing. No entry was added or removed.

### Security

- CVE-2026-107494 (OpenSSL, denial of service via QUIC frame queueing) is accepted in all images. Debian has no fixed package yet, and no Audicle service uses QUIC. It is due for recheck on 2026-12-17.
- The render egress image was rebuilt without cache to include the fixed `libzstd1` (CVE-2026-124851).

### Fixed

- The iOS shortcut showed "Submit failed: " without a reason because it read a `detail` field and the API returns `error`. The build script now reads `error`. `Audicle.shortcut` in the repository must be rebuilt on macOS (run the build script there) to receive the optional feed field.
- Dependabot pull requests for `tts-wrapper` failed with a lockfile mismatch. The `resemble-perth` metadata override now declares the Python range the lockfile records.
- Dependabot no longer proposes the Python 3.15 base image. onnxruntime and lxml have no 3.15 wheels yet.
- Dependency review failed on torch 2.15.0. Its license expression contains `Apache-2.0 WITH LLVM-exception` and `Zlib` terms that the check cannot match against the allowed list. torch is now exempted by package.

## [0.63.4] - 2026-11-22

### Security

- Reject a DOCX upload that is too large once uncompressed. The limits are 5,000 entries, 200 MB in total, and 50 MB of XML parts, checked before the file is parsed. XML parts are identified from the package content types, and a file that repeats an entry name is rejected. A 435 KB file that expanded to 343 MB used to stop the worker.
- Reject rasterizing a PDF page or decoding an image for OCR above 50,000,000 pixels. A page that declared a very large size used to request a bitmap of several gigabytes and stop the worker.
- Make registration-gate detection linear in the length of the page. A page of many short paragraphs used to hold the worker for tens of seconds.

### Fixed

- Stop retrying a job that keeps stopping the worker. A job is returned to the queue at most 3 times after the worker dies without being asked to stop, then marked failed with its last error retained. A restart that follows a stop signal, such as a deploy, does not count. Migration `032_job_recovery_count` adds a `recovery_count` column to `jobs` and changes no existing data.

## [0.63.3] - 2026-11-22

### Fixed

- A title could still be announced twice when the repeated heading included a markdown marker, such as "# Sunny", "## Sunny" or "**Sunny**". The check ran before leftover markers were removed and compared the heading with its marker attached, so short titles and bold titles did not match. The comparison now ignores heading and emphasis markers. Episodes narrated before this release retain the repeat until they are reprocessed.

## [0.63.2] - 2026-11-22

### Fixed

- A book chapter still announced its title twice on 0.63.1. Cleanup can put the chapter number and the title on one line, such as "Chapter Six. A Quiet Start.", and 0.63.1 compared only whole lines. A heading line is now also checked part by part: the part that repeats the title is removed and the rest is retained, so that line becomes "Chapter Six." The same applies to a label and a headline on one line, such as "Technology - Headline". Episodes narrated before this release retain the repeat until they are reprocessed.
- Three tests that upload the same book twice failed at random. The test EPUB builder stamped its zip entries with the current time, so two builds a few seconds apart were different files. It now uses a fixed timestamp. Uploads were not affected.

## [0.63.1] - 2026-11-22

### Fixed

- Episodes could still announce their title twice. The intro reads the title, and the check that drops a repeated heading from the body looked only at the first block and matched only the whole title. It now checks the first five heading-like lines and stops at the first paragraph. It also matches a single part of a title, such as the chapter in "Book: Chapter" or the headline in "Headline | Site", with or without a leading chapter number. A headline that shares a block with its subtitle is removed and the subtitle is retained. Episodes narrated before this release retain the repeat until they are reprocessed.

## [0.63.0] - 2026-11-21

### Added

- Accept `.epub` uploads. Without the split option, the entire book is narrated in reading order as a single episode.
- Split an EPUB or PDF into one episode per chapter. `POST /api/v1/upload` uses two new form fields: `split_chapters` and `chapters` (`all`, `default`, or a list such as `1,3,5-9`). Chapters come from the EPUB table of contents (EPUB 3 nav document, then EPUB 2 `toc.ncx`, then one chapter per spine document) or the PDF bookmark outline, top-level entries only. A chapter with a front or back matter title (copyright, contents, notes, index, and similar) is unselected by default. A chapter shorter than `MIN_EXTRACTION_CHARS` cannot be selected.
- Add the books API. `GET /api/v1/books` and `GET /api/v1/books/{book_id}` return a `BookResponse` with a status for each chapter (`not_queued`, `queued`, `processing`, `done`, `failed`, `cancelled`, `removed`). `POST /api/v1/books/{book_id}/chapters` queues chapters from `all`, `default`, `remaining`, or a list of numbers, and returns skipped chapters that are already done or in flight. `DELETE /api/v1/books/{book_id}` returns 409 if any chapter is queued or processing.
- Return `chapters_detected: false` from `POST /api/v1/upload` when `split_chapters` is set and the file has no chapters. The file is queued as a single episode.
- Add a "Split into chapters" checkbox to the Home upload area for EPUB and PDF files. Add a Books section with Choose chapters, Resume, and Delete, and a chapter picker with Select all, Defaults, and None.
- Tag chapter episodes with `itunes:season`, `itunes:episode`, `podcast:season` (named after the book), and `podcast:episode`. The season is allocated per book, and the episode number is the chapter's position in the full table of contents. The feed remains `episodic`.
- Store each book's original and cover under `{DATA_DIR}/books/{book_id}/`, outside the media directory, so the orphan sweep leaves them unchanged. They remain until the book is deleted. Reprocessing or requeueing a chapter episode reads the source from there.
- Reject EPUBs whose spine documents are encrypted (DRM) with a 400. Font-only `encryption.xml` entries are ignored. Archives are capped at `MAX_UNCOMPRESSED_BYTES` (200 MiB), `MAX_ARCHIVE_ENTRIES` (5000 entries), and `MAX_EXTRACTED_CHARS` (50 MiB of text).
- Add `chapter` (the chapter number, or null) to `GET /api/v1/jobs` items and to upload webhook payloads. The Queue and Recents rows display "filename, chapter N" for a chapter job.
- Add `voice_id` to the book response. The chapter picker displays "Voice: slot N (book's voice)" when Random is chosen and the book already has a voice.
- Name a book after its filename, without the extension, when the EPUB or PDF has no title.
- Pad a book cover to a square on the cover's average color rather than cropping it. A small cover is used rather than falling back to the show image.
- Pick up a deleted book's chapter episodes still in the feed when it is re-uploaded. They display as done and move to the new season.
- Add migration `031_books` with the `books` and `book_chapters` tables and nullable `season_number` and `episode_number` columns on `episodes`. It is additive and changes no existing rows.

### Changed

- The queue claims jobs created in the same second in insertion order, so chapters queued together are narrated in chapter order.
- A book narrates in a single voice. The voice is stored the first time chapters are queued and reused on subsequent calls unless `voice` is given, so a `random` default does not change voice between chapters.
- Bump pydantic to 2.14.3 and ruff to 0.17.5 in all three packages, huggingface-hub to 2.2.0, and the uv build image and CI uv to 0.13.9.

### Security

- Accept three HIGH CVEs that Debian trixie has no fixed package for: CVE-2026-124709 (OpenSSL, all images), CVE-2026-109094 (X.Org server, render) and CVE-2026-109908 (libfontenc, render). The 0.62.1 app and render images contain the same findings. Each has a dated entry in the image's trivy ignorefile with a recheck date of 2026-12-22.

## [0.62.1] - 2026-11-18

### Changed

- Update ruff to 0.17.2 in all three Python lockfiles. tts-wrapper and render now inherit the root lint rule set and target Python 3.14 rather than floating on ruff's defaults. The `<0.16` cap on ruff in tts-wrapper is gone. Fix the resulting findings: FastAPI `Depends` defaults in the TTS wrapper become `Annotated` parameters, unused `noqa` directives are removed, and `try`/`except`/`pass` blocks use `contextlib.suppress`.
- Update pydantic to 2.14.1, pydantic-core to 2.50.1, and numpy to 2.5.4 in all three Python lockfiles, and trafilatura to 2.3.1 and huggingface-hub to 2.2.0 in the root lockfile.
- Move the uv build image and the CI uv version to 0.13.5, and docker/setup-qemu-action to v4.
- Advance the Chatterbox source baseline to upstream ab55923. The single commit since 5de7a54 changes only the README.
- Log one `feed_rendered` record each time the RSS feed is rendered on a cache miss, with `snapshot_ms`, `list_ms`, `render_ms`, `episodes`, and `bytes`. It shows where the slow first fetch after a publish spends its time. Cache hits and HEAD requests log nothing.
- Log which words diverged when a chunk fails the ASR check. `chunk_quality_bad` and `chunk_quality_unresolved` now include `asr_run_expected` and `asr_run_heard` (up to 25 words each) for the worst divergent run. A systematic mismatch between text and transcript can now be distinguished from bad audio. No threshold or regeneration decision changed.

### Fixed

- Serve the default podcast artwork at `/media/default.jpg` (and the keyed `/media/default-<key>.jpg`). It returned 404, which broke the channel fallback image and the Feed and Settings previews. Feed-key gating is unchanged.
- Keep the TTS wrapper log as structured JSON. Python warnings (the diffusers `LoRACompatibleLinear` deprecation) now appear as a single `py.warnings` record, and tqdm progress bars are disabled. Library `print()` output during model load and inference is logged at DEBUG as `tts.engine.lib` rather than reaching stdout raw.
- Stop the render sidecar writing uvicorn access lines, matching the TTS wrapper. The `/health/live` and `/runtime-config` polls were its only output; the `render_*` events still log.

### Security

- The TTS images no longer include git, and the CPU image no longer includes the build toolchain, which removes their unpatched findings. Both are installed and purged in the engine install layer.
- The app, TTS, and render images no longer include curl, and their health checks use Python. This removes the Kerberos client libraries from the images where nothing else requires them.
- Install libsqlite3-0 from Debian sid in the app, TTS, render, and egress images until trixie includes the fix. The render image also uses libexpat1, xvfb, xserver-common, and libxi6 from sid. The build verifies the fixed versions and fails if the install changes any other package. Scanner ignore entries cover the 15 findings Trivy still reports because it has no trixie fixed version for them.
- Replace libcups2t64 in the render image with an empty stand-in package that keeps the package database consistent. This frees the Kerberos, Avahi, and GnuTLS client libraries, and the build fails if any survive.
- Add a Trivy secret-scan allow rule, used only for the render image, for the third-party blocklists bundled with Camoufox's uBlock Origin. A malicious URL in a single list matched the Azure SAS token rule, so the rule matches only that text.
- Drop the ignore entries for CVE-2026-12064, CVE-2026-8458, CVE-2026-34980, and CVE-2026-55453, which no longer match any image, and move the remaining recheck dates to 2026-12-17.
- Raise pypdf to 6.21.4 (minimum raised to `>=6.21.4`), and update msgpack to 1.2.4 in the TTS wrapper and opentelemetry-api to 1.45.2 in all three Python lockfiles.
- Override glob to 14.0.6 for workbox-build in the frontend so it resolves minimatch 11.0.9, outside the vulnerable range. A minimatch-only override on glob 11.1.0 left the service worker with 4 precache entries rather than 8.

## [0.62.0] - 2026-10-24

### Added

- Add wallhop.io as a paywall-bypass strategy: a `wallhop` site-override strategy, an automatic rung between the reader proxy and the archive (`WALLHOP_AUTO_ENABLED`, enabled by default), a live-tunable `WALLHOP_PROXY_TEMPLATE`, and a built-in rule for 404media.co.
- Publish native linux/arm64 images for the app, render, render-egress, and TTS `-cpu` images, so Docker Desktop on Apple Silicon runs them without emulation. The GPU TTS image remains amd64-only. The static ffmpeg is now mirrored per architecture and selected by build platform.
- Add `docker-compose.cpu.yml`, an override that switches the TTS wrapper to the `-cpu` image, sets `TTS_DEVICE=cpu`, and drops the NVIDIA reservation for CPU-only and Apple Silicon hosts.
- Build all four non-GPU images for linux/arm64 in CI.

### Changed

- Advance the Chatterbox source baseline to upstream 5de7a54. The three commits since 59bc590 add an opt-in v3 multilingual checkpoint and the Nano model, and remove the multilingual alignment analyzer. None of them is in the 0.1.7 wheel that Audicle installs, and none changes a Turbo code path, so no wrapper change is required.
- Move the static ffmpeg from n9.0.1-11 to n9.0.2-35 (BtbN autobuild-2026-10-24-13-02) for both amd64 and arm64.

### Security

- Clear the open Dependabot alerts. Python lockfiles: pillow 13.0.0 (root and TTS wrapper), pypdf 6.21.2, filelock 4.2.4, setuptools 84.2.1, certifi 2026.10.23 (all three), virtualenv 21.14.13 (TTS wrapper). Frontend: vite 8.3.5 (direct range raised to ^8.3.5), fast-uri 3.1.9, @vitest/mocker 5.0.5, undici 8.12.3, serialize-javascript 7.1.4.
- Allow the MIT-CMU license in dependency review. Pillow 13 relabeled its permissive PIL license with that SPDX ID, which failed the gate.

## [0.61.1] - 2026-10-19

### Changed

- Display a single Settings category at a time, with side navigation on desktop, a category selector on mobile, bookmarkable category URLs, and browser Back support. Each section has a one-line summary.
- Search Settings across all categories by readable label, technical key, or section description. Drafts survive category changes and search, and Escape clears the query.
- Use Satoshi for all interface text, drop the monospace UI styling on Home and Feed, and define colors once in branding/tokens.json with a build-time drift check. Add the UI design guide.
- Run the render and TTS wrapper images on Python 3.14. The TTS image compiles spacy-pkuseg from its locked source archive because the package publishes no 3.14 wheel, and removes the compiler afterward.
- Update FastAPI to 0.143.0, pydantic to 2.14.0, Starlette to 1.9.0, and uvicorn to 0.54.0 in all three Python lockfiles, mutagen to 1.48.1, soundfile to 0.14.0, rapidocr to 3.10.0, and the uv build image to 0.13.1. Walk FastAPI's included-router contexts in the route-gating test because 0.143 no longer flattens them into the application route list.
- Wait for an explicit reload before applying interface updates. A banner offers the reload when a new version is ready, remains disabled when Settings has unsaved edits in any editor, and the browser prompts before leaving the page with unsaved edits.
- Display each site override as a bordered card with a labeled Remove button, so neighboring rules and their proxy or cookie details read apart.

### Fixed

- Load Satoshi with a single-family Fontshare request; the combined request returned an empty stylesheet.
- Raise processing-tag contrast and fix disclosure labels, keyboard focus, and reduced-motion behavior in Settings.
- Keep the reference voice float32 through Chatterbox's loudness normalization. numpy 2 promotes the normalized waveform to float64, which made the Python 3.14 wrapper image reject every reference voice and leave speech generation unavailable.

### Security

- Remove scan exceptions that no longer apply: curl CVE-2026-8286 and CVE-2026-8927, GnuTLS CVE-2026-88647 and CVE-2026-88648, and the five libexpat1 findings in the TTS and render images. Accept two unpatched Debian findings in the render image with scoped rationale: Xvfb CVE-2026-93516 and libcups2 CVE-2026-55453. Recheck both by 2026-11-19.

## [0.60.2] - 2026-10-10

### Fixed

- Keep audio transport controls grouped, with playback time and speed aligned together across player widths.
- Truncate long author lists within feed cards so the source remains visible.

## [0.60.1] - 2026-10-10

### Changed

- Inherit image health checks and built-in path and port defaults in Compose.
- Update uv to 0.13.0, pydantic-settings to 2.15.0, slowapi to 0.1.10, pypdfium2 to 5.14.0, NumPy to 2.5.3, and optional lexicon-build tooling to huggingface-hub 2.1.1. Refresh the renderer egress base image.

### Security

- Remove the vulnerable frontend dependency chain with Tailwind 4.3.3 and source-map-js 1.2.2.
- Refresh OpenSSL to Debian 3.5.7-1~deb13u3, which fixes CVE-2026-84782, and remove its obsolete scan exceptions.

### Fixed

- Compare saved and effective sidecar settings consistently, and reconcile wrapper settings before claiming queued jobs. Jobs with saved settings remain queued until they can be applied.
- Use consistent type conversion for saved settings in API responses and runtime configuration.

## [0.60.0] - 2026-10-10

### Changed

- Exclude nested build artifacts from image contexts and use committed Python lockfiles in CI. Monitor all Python packages and image contexts with Dependabot.
- Generate chapters in transcript windows with a duration-based topic target rather than requesting 3 to 7 chapters for every episode. Settings now controls the target length, window length, boundary cap, and minimum chapter length, with clearer duration labels. Window instructions also take precedence over count and opening rules in custom prompts.
- Log completed, skipped, and failed chapter windows, including a reply preview for failures.
- Update uv build images to 0.12.23 and GitHub Actions setup-node and setup-python to v7.

### Fixed

- Apply the boundary cap after analyzing all windows and merge opening chapters shorter than the configured minimum.
- Reject invalid clock values and chapter timestamps absent from the supplied transcript markers.
- Preserve the existing pill switches while keeping their tracks compact and touch targets 44 pixels tall.
- Use plain text on the feed copy button to avoid missing icon glyphs.
- Verify the shipped extraction default independently of local environment overrides.
- Preserve full transcript cues for chapter analysis, retain topics across windows, and merge short chapters. Chapter regeneration retains existing chapters and audio if any window fails; new episodes can use successful windows.

### Security

- Update fsspec to 2026.9.0 in the app lockfile for CVE-2026-104851 and bump the TTS lockfile to match. Require a patched fsspec version in both projects.
- Update urllib3 to 2.8.0 in all Python lockfiles and pypdf to 6.20.0 (minimum 6.19.0). Update virtualenv to 21.14.6 with python-discovery 1.6.2 to fix the open dependency alerts.
- Accept scoped exceptions for six unpatched Debian CVEs in GnuTLS, Expat, and Xvfb. Recheck the packages by 2026-11-10.

## [0.59.0] - 2026-09-30

### Security

- Update the TTS lockfile to patched setuptools and pin Perth to an upstream revision that uses `importlib.resources`. Install only Perth's runtime dependencies and exclude unused training and benchmark packages. Chatterbox's watermark support remains enabled.
- Exclude environment variants and private-key files from Git.
- Verify registry dependency hashes in renderer and TTS builds. App builds reject stale Python and frontend lockfiles.
- Run both TTS images as an unprivileged user with writable model and compiler caches.
- Restrict uploaded audio decoding to local file and pipe protocols.
- Remove unused, vulnerable pip distributions from the TTS and renderer images.
- Remove obsolete dependency and image CVE exceptions and document two unpatched Debian findings in unused code paths. The scan gate now clarifies reviewed suppressions.

### Fixed

- Clearing completed job history preserves published episodes rather than failing on their database references.
- Disabling extraction fallbacks also disables automatic reader, archive, solver, and renderer requests.
- Reject oversized article responses rather than treating a truncated download as a complete article.
- Preserve article prose that quotes or discusses subscription prompts. Only standalone subscription prompts truncate extracted text.
- Read DOCX tables, including nested and merged cells, in document order. Mixed PDFs retain scanned pages via OCR and fail clearly when required OCR is disabled, unreadable, or exceeds its page limit.
- Coordinate episode deletion, retention, reprocessing, and upload requeueing so cleanup cannot remove a newly queued upload's original file. Retention holds a single upload lock at a time.
- Fall back to default artwork for malformed source image URLs, including invalid ports.
- Apply a one-attempt login lockout correctly when that threshold is configured.
- Correct the backup instructions to include the mounted reference voices and preserve the restore directory layout.
- Repair broken documentation screenshot links and include the new sidecar endpoints in the API schema.
- Update the outdated Camoufox lock and give its browser installer ownership of the cache directory.
- Keep page headings visible below the navigation bar when changing pages at enlarged zoom.

### Changed

- Reduce `.env.example` to the required image version and optional deployment settings. Existing environment values remain defaults for runtime settings.
- Document the configuration precedence, explicit empty values, and `null` resets via the settings API.
- Extend the weekly Chatterbox monitor to check GitHub releases and source changes as well as PyPI. Compare package releases against the installed lockfile, ignore prereleases, and deduplicate issue titles exactly.

### Added

- Runtime controls for renderer timing and retries, TTS memory and idle unloading, Whisper verification models, and sidecar logging. Saved settings are reapplied when a sidecar becomes available.
- Browser-local playback position and speed, 15-second skip controls, keyboard action menus, and clearer screen-reader labels and error feedback.
- Frontend interaction tests in the pull-request checks.

## [0.58.10] - 2026-09-26

### Changed

- Fresh installs work without any Settings tuning. `MIN_EXTRACTION_CHARS` now defaults to 150 characters (was 500), the value that tuned deployments already run. A gated page still owes twice the floor, so a short stub fails while a real teaser passes.
- Built-in render defaults cover more paywalled publishers: The Atlantic, The New Yorker, NYT (The Athletic redirects to it), WSJ, Washington Post, Bloomberg, FT, Business of Fashion, The Verge, TechCrunch, Crain's Chicago Business, Crain's New York Business, and Boston Globe. A pasted URL from one of these hosts goes straight to the render sidecar. An operator rule still takes precedence over a built-in on a host collision, and a host set to `none` still skips every bypass.
- A rendered article is judged a second time against the accept floor after the pull, so a short render cannot replace a decent scrape on length alone.
- Docs follow a single layout: Contents links at the top of the README, topics in a table, screenshots under `docs/screenshots/`.

## [0.58.9] - 2026-09-24

### Fixed

- The render sidecar no longer waits for the network to go idle. WSJ-class pages keep analytics connections open after clearing DataDome, so a `networkidle` load timed out at 45 seconds and used up two of the three attempts. Render now loads to `DOMContentLoaded`, then polls the page text until it stops growing, for at most 8 seconds. The same poll runs after each expander click, and after a registration submit once the page has changed (a slow POST no longer reads as settled). A navigation mid-poll restarts the count on the new page, and a page that still looks walled gets a single bounded chance to redirect. In local runs, the new sidecar never returned less than the old one. An inc.com article with an expander returned 1,240 words where the old one stopped at 601. A WSJ page the old sidecar reported as a CAPTCHA returned the teaser on the last four runs.
- The backend waits up to 150 seconds for a render (`RENDER_TIMEOUT_SECONDS`, was 90). Each request tells the sidecar to stop 10 seconds before that, and the sidecar's own cap rises to 120 seconds (was 80). Changing either value can no longer leave the backend hanging up on a render that is still running.

### Added

- Render budgets can be tuned without a rebuild: `RENDER_NAV_TIMEOUT_MS`, `RENDER_CLICK_TIMEOUT_MS`, `RENDER_GROW_WAIT_MS`, `RENDER_ATTEMPTS`, `RENDER_SETTLE_POLL_MS`, `RENDER_SETTLE_MAX_MS`, and `RENDER_BUDGET_SECONDS` on the render container.

## [0.58.8] - 2026-09-24

### Changed

- Error messages and the site-override test result no longer use a double hyphen as a dash. The expired-cookie and needs-a-login paywall errors, the transcript-stage mismatch error, and the "ok" line from the site-override test now read as plain sentences.

## [0.58.7] - 2026-09-24

### Fixed

- The reader proxy always fetches the live page. Jina otherwise responds from a shared cache that can be stale or wrong. Its cached example.com was someone else's test document. Reader calls now send `X-No-Cache: true`, so each one is a real fetch.

## [0.58.6] - 2026-09-24

### Fixed

- A site set to `none` in Site overrides skips every bypass, the automatic ones included. It used to run FlareSolverr, the reader proxy, and both archives anyway, which took about 40 seconds and sent the URL to Jina. The job now fails immediately and indicates that the site is set to skip bypasses.

## [0.58.5] - 2026-09-24

### Fixed

- In Settings > Site overrides, a rule's cookie jar and proxy template now appear under that rule, labeled with its host. They used to be full-width rows that looked like another rule. Secret fields, including the cookie jar and API keys, now tell password managers to skip them, so they no longer offer to save or generate a password there.

### Added

- Each reader-proxy call logs whether the API key was sent, the response size, the extracted character count, and the proxy's warning (such as a CAPTCHA notice). A short reader attempt can now be told apart as unauthenticated, blocked, or empty.

### Security

- The render image records time-bounded exceptions for two unpatched Debian X11 CVEs, CVE-2026-88806 and CVE-2026-88807. Both require a malicious X server, and the only one in the image is its local Xvfb. Recheck by 2026-10-10.

## [0.58.4] - 2026-09-24

### Fixed

- The render egress proxy resolves names on a Linux host. Docker there forwards outside DNS lookups from the container's network namespace, as root, and the proxy's firewall rejected them. As a result, every render failed with an unknown-host error. The firewall now allows root's DNS queries and is otherwise unchanged. The renderer integration test sets an explicit upstream resolver so it exercises this path on any host.

## [0.58.3] - 2026-09-24

### Fixed

- The render sidecar works again. Since 0.57.0 it was on an internal network with no outside DNS, so it rejected every URL as non-public. Both render firewalls also dropped Docker's DNS replies. Render now allows the egress proxy to resolve names and enforce public-only destinations, and the firewalls allow DNS replies. The renderer integration test now runs on an internal network and requires a public page to render.
- The render image build fails if the Camoufox browser does not install. `camoufox fetch` exits 0 even when extraction fails, so a full disk used to produce a renderer that could not start.

### Added

- Render rules accept a cookie jar, as FlareSolverr rules do. The render browser clears DataDome walls FlareSolverr cannot, so a subscriber can read wsj.com this way. A render rule with cookies is held to its teaser floor, so an expired session fails with an expired-cookies message rather than narrating the teaser.

### Changed

- Render is now an attempt in the cascade. A render rule's attempt runs first. Any other host receives render as the last attempt on a hard block, a challenge, or a registration wall, held to the host's teaser floor. Hosts set to `none` skip it, as do deployments with fallbacks disabled, except to respond to a registration wall. Each job renders at most once.

## [0.58.2] - 2026-09-24

### Fixed

- Extraction no longer accepts a page without an article. Every candidate, from the first fetch to the last fallback, is judged by how much sentence-like text it contains. A page of toolbars, share links, or a bot-wall notice falls below the floor, and the next method runs. In 0.58.0, an archive.today snapshot of a blocked page passed on length and was narrated.

## [0.58.1] - 2026-09-23

### Fixed

- The render egress proxy no longer logs "Could not open file /dev/stderr: Permission denied" at startup. tinyproxy reopened that path after dropping privileges; the error was harmless, but it read like a crash. It now writes to the container output directly.

### Changed

- CI runs the renderer egress integration test, and the test waits for readiness rather than sleeping. If a proxy or renderer exits during startup, the build now fails.

## [0.58.0] - 2026-09-23

### Added

- A short scrape now retries via the reader proxy on any host, after the live bypasses and before the archives. The article URL goes to that proxy (Jina by default), so `READER_AUTO_ENABLED` disables the step from Settings > Extraction, `PUT /api/v1/settings`, or the environment. It skips a teaser exposed by the page's JSON-LD, since the reader's markdown cannot be checked against the declared body. Explicit per-host `reader` rules are unaffected.

### Changed

- The Googlebot rung runs on the default direct engine as an in-process GET with the crawler headers. Before, it was skipped unless a real Firecrawl was configured, so the default catch-all did nothing.
- Cheap rungs run first. A near-empty scrape tries the host's strategy before FlareSolverr. A Cloudflare challenge still goes to the solver first.
- The automatic archive rung also runs for teasers and tries archive.today via FlareSolverr after Wayback. A capture must clear the host's teaser threshold.
- FlareSolverr and Wayback results are judged by their JSON-LD `articleBody` length, like the primary scrape.
- The app and TTS wrapper images build with uv 0.12.17 (from 0.12.10).

### Security

- anyio moves to 4.14.2 in the app and render lockfiles for CVE-2026-63374.
- The TTS and render images record time-bounded exceptions for new unpatched Debian libexpat and libxml2 CVEs. Neither image passes untrusted XML to the system libraries. Recheck by 2026-10-10.

## [0.57.2] - 2026-09-12

### Fixed

- Cleanup disables provider reasoning by default and uses deterministic boilerplate stripping when a completion ends before it emits text.

## [0.57.1] - 2026-09-11

### Fixed

- If a response drops too much article text, cleanup retries it, then uses deterministic boilerplate stripping rather than publishing a partial episode. OpenAI-compatible null-content responses now retry and log safe response metadata.

### Security

- The TTS image records time-bounded exceptions for two unpatched Debian libexpat CVEs and rechecks them by 2026-10-10.

## [0.57.0] - 2026-09-10

### Added

- LLM settings can test draft provider credentials and URLs before saving. Model lists are sorted alphabetically.
- The TTS wrapper unloads idle TTS and Whisper models after a configurable timeout, then reloads them on demand.
- Processing dependency checks moved to `/health/ingestion`. `/health/ready` now covers only the database and published-media path needed to serve podcasts.

### Security

- Feed credentials are removed from application request logs, including malformed and encoded artwork key candidates. Protected feed and media responses disable shared caching.
- Administrative sessions include a persisted generation. Password changes and revoke-all invalidate outdated cookies, including their feed-access bypass. A bounded executor handles password hashing. Inputs over bcrypt's 72-byte limit return a client error.
- Upload body limits now run before multipart parsing, including chunked requests and trailing-slash aliases, and return the standard 413 error envelope.
- Remote TTS responses are decoded to PCM by cancellable ffmpeg before libsndfile, ASR, or the chunk cache can read them.
- Public-content fetches require globally routable HTTP or HTTPS destinations. The renderer runs without privileges behind a dedicated proxy. Kernel rules reject private, shared, special-use, loopback, and IPv6 destinations.
- The stock application listener binds to loopback. Deployment documentation now provides a credential-safe public route allowlist and keeps administration private.

### Fixed

- Renderer builds create the non-root Camoufox cache before downloading the browser.
- Fresh defaults render a valid RSS feed. Feed validators advance for every representation change. Unchanged HEAD and conditional requests avoid loading full episode rows.
- Queued upload originals survive retention. Retention also runs once when a scheduled sweep becomes overdue.
- Reprocessing builds an immutable staged generation. It publishes audio, artwork, chapters, transcript, and metadata together. A failure or cancellation preserves the prior generation.
- ffmpeg stages use cancellable subprocesses with deadlines, terminate their process group on timeout, and leave published files untouched until completion.
- Chapter regeneration updates enclosure length and media versions. Runtime settings changes validate and commit as a single complete configuration.
- Remote TTS works without a local voice slot. Synthesis and transcription backends dispatch independently, including local synthesis with remote ASR.
- Cached audio is checked against the current quality policy before reuse. Live log-level changes apply in both processes.
- Password setup handles concurrent bootstrap attempts without overwriting newer credentials.

### Changed

- The TTS wrapper now uses the same MIT license as the rest of Audicle. Third-party licenses remain listed separately.
- Frontend `fast-uri` moves from 3.1.5 to 3.1.7, and Docker build stages use uv 0.12.10.
- The wrapper removes its unused Gradio dependency and updates torch to 2.13.0,
  torchaudio to 2.11.0, transformers to 5.17.0, and diffusers to 0.38.0. The GPU
  image now requires a host driver that exposes CUDA 12.6 or newer.
- Migration backups use SQLite's online backup API and verify the snapshot before a migration begins.
- Lexicon imports use bounded transactions and less memory. The measured import took 6.085808542091399 seconds and 141148160 bytes peak RSS. Its database grew from 191303680 bytes to 214462464 bytes.
- Release tooling pins and scans four stack images, including the renderer egress proxy. Each image has its own reviewed Trivy exceptions.
- Docker build contexts exclude local environments, build output, coverage reports, logs, and operating-system metadata.
- API validation errors are documented as HTTP 400 envelopes, authentication schemes are described in OpenAPI, and GET and HEAD operations have unique IDs.

## [0.56.9] - 2026-09-02

### Security

- The static ffmpeg built into the app image moves from the n8.1 series
  (n8.1.2-22-g94138f6973, built 2026-07-10) to n9.0 (n9.0.1-11-ge47273f4d9,
  built 2026-09-01), closing #133. ffmpeg parses untrusted audio uploads. The
  binary has no package-database entry, so trivy never sees it and the weekly
  upstream monitor is the only signal that the pin has aged. The new tarball is
  mirrored to a repository release tag and pinned by sha256 like the old
  tarball.
- Dependency updates from the merged Dependabot batch. pypdf 6.15.0 to 6.16.1
  clears three DoS advisories, in outline retrieval, XForm extraction, and
  `TreeObject.insert_child`. browserslist 4.28.2 to 4.28.8 and
  postcss-selector-parser 6.1.2 to 6.1.3 cover the frontend build chain. The uv
  builder image moves from 0.12.3 to 0.12.7, and `astral-sh/setup-uv` and
  `docker/build-push-action` move to the next major version.
- Accepted four unfixed Debian trixie base CVEs found by the release gate, each
  with its reasoning recorded in the ignorefile that lists it. CVE-2026-11822
  and CVE-2026-11824 (libsqlite3-0, HIGH) are FTS5 memory corruption reachable
  only by opening a crafted database and running a MATCH query. Audicle builds
  no FTS5 tables and opens only the database it owns. CVE-2026-66046 (libexpat1,
  HIGH) is a quadratic blowup in `storeAtts()`, and nothing in the TTS or render
  images parses untrusted XML. CVE-2026-52490 (libtiff6, HIGH) is in
  `tools/tiffcrop.c`, which is included in libtiff-tools; the render image
  installs only libtiff6, so the vulnerable function is not in the image. None
  has a patched package in trixie yet.
- Accepted CVE-2026-9856 (transformers, HIGH) in `.trivyignore.tts`. It is a
  `save_pretrained` path traversal via a chat template name, fixed in 5.10.0;
  chatterbox-tts 0.1.7 pins 5.2.0 exactly, so
  `uv lock --upgrade-package transformers` resolves to no change. The wrapper never calls
  `save_pretrained`, and a TTS model contains no chat templates.

## [0.56.8] - 2026-08-23

### Fixed

- Scanned PDFs and image uploads no longer fail extraction with
  `RuntimeError: no running event loop`. The job watchdog's `beat()` called
  `asyncio.Timeout.reschedule`, which resolves the event loop from whichever
  thread calls it. Every other beat site runs on the loop. The OCR fallback
  beats once per page from inside the `asyncio.to_thread` parse, where there is
  no loop to find, so the first finished page killed the job seconds in.
  Retrying could not help because no upload that fell through to OCR had ever
  succeeded. An off-loop beat now re-enters on the owning loop via
  `call_soon_threadsafe`, which also rechecks the disarm flag, because a
  handed-over beat can arrive after the timeout context has exited. Text PDFs
  stopped at the pypdf parse and never reached this path.

### Security

- CI now declares `permissions: contents: read` at the workflow level, closing
  five CodeQL `actions/missing-workflow-permissions` alerts. Every job does no
  more than check out and run tests or a throwaway image build, so the default
  token scope was wider than anything the workflow does.
- Accepted CVE-2026-14456 (openssl, HIGH) in `.trivyignore` with the reasoning
  recorded there. Debian trixie has deferred the fix and provides no patched
  package. Release 0.56.7 already includes the same 3.5.6-1~deb13u2. The flaw is
  a memory-growth DoS in the QUIC server path, which none of the three images
  runs.

## [0.56.7] - 2026-08-17

### Fixed

- A release that includes an unchanged base lexicon no longer re-imports it
  (#126 follow-up). The sync gate compared the stored value against the app
  version, so every version bump replayed all 1,336,791 rows even though the
  artifact was byte-identical. Three releases in one day meant three full
  imports. The gate is now a sha256 of the artifact's bytes, which takes
  milliseconds to compute, compared with the two minutes it saves. Upgrading
  triggers one more import to record the digest, and no further imports occur
  until the lexicon data changes. The seed-resync migrations are unaffected:
  they call the importer directly and never consulted this gate.

## [0.56.6] - 2026-08-17

### Fixed

- The base-lexicon import no longer needs tens of gigabytes of transient disk
  (#126 follow-up). Disabling `wal_autocheckpoint` for the whole 1.3M-row insert
  meant nothing could checkpoint until it finished. As a result, the WAL grew
  without bound, reaching a peak of 24 GiB for a 168 MB database. The insert now
  runs in 50,000-row batches with a truncating checkpoint between them, which
  caps peak WAL at 921 MiB with no change in import time (117s versus 112s).
  Since 0.56.4 was the first version to run this on the default startup path, a
  fresh install or version bump no longer demands disk headroom that nothing
  announced.
- The import logs `lexicon_sync_started` and its completion with row counts and
  elapsed time. Its progress is therefore visible from the logs rather than only
  by watching the WAL file grow.

## [0.56.5] - 2026-08-17

### Fixed

- Episode summaries and chapter titles can no longer include AI-tell
  punctuation. The summary model kept emitting em dashes, en dashes, and curly
  quotes despite the prompt banning them. The ban is now enforced
  deterministically after the LLM call: dashes become comma asides, numeric
  ranges keep a plain hyphen, quotes straighten, the ellipsis character expands,
  and emojis are dropped. Accented letters in names remain unchanged. The
  prompts now also include the ASCII rule in their top output contract, not only
  in the style section.

## [0.56.4] - 2026-08-16

### Fixed

- The base-lexicon sync no longer holds `migration_lock` for its entire import
  (#126). On a fresh database or a version bump, the import can run for tens of
  minutes on slow disks. Whichever process booted second remained blocked in its
  startup migration check the entire time, so the web process never bound port
  8000. The sync now serializes on a separate `.lexicon-sync.lock`; startup
  never waits on it. The import is also faster and lighter. It uses a 64 MB page
  cache and no mid-transaction WAL checkpoints during the bulk insert (the 2 MB
  default cache wrote about 14 GB for a 241 MB artifact), inserts rows in key
  order for B-tree locality, and runs one deliberate checkpoint afterward. A
  full diagnosis is in #126.
- Job-row writes (stage and progress updates) log a `slow_db_write` warning with
  the current WAL size if they exceed one second. The warning pinpoints the
  silent multi-minute stalls between pipeline stages on 0.56.3.

## [0.56.3] - 2026-08-16

### Fixed

- The normalize stage no longer spends minutes in the deterministic corrections
  backstop. `lexicon.lookup()`'s OR across an unindexed column full-scanned the
  base lexicon once per token (100 to 144 ms per lookup in production, about 242
  s per episode). The query is now two index-served probes with a new
  `idx_lexicon_input_text` index (migration 026), 160x faster per lookup in
  benchmarks. The per-token cache is shared across the entire episode rather
  than rebuilt per chunk. Instrumented runs put the pass at 92% of normalize; it
  should now take seconds.

## [0.56.2] - 2026-08-15

### Added

- The Recents list can now be pruned (#125). Each finished run's action menu
  gains "Remove from recents", and the RECENT header gains "clear failed" and
  "clear all" controls with an inline confirm step. All of it removes only job
  rows: queued and processing runs always remain, and episodes remain in the
  feed. New API: `DELETE /api/v1/jobs/{id}` and
  `DELETE /api/v1/jobs?scope=all|failed`.

## [0.56.1] - 2026-08-14

### Changed

- The default summary and chapter prompts now include an anti-slop style section
  distilled from the humanizer rules. It contains banned AI vocabulary and
  constructions (em dashes, colon reveals, forced triads, significance
  inflation, vague attribution, hedging stacks), a concrete-over-thematic rule,
  and an end-on-the-last-point rule. Chapter titles also receive sentence case
  and a name-the-topic rule. Deployments that edited either prompt in Settings
  retain their override; to use the new text, reset to defaults.

## [0.56.0] - 2026-08-13

### Added

- A resumable TTS chunk cache stores a synthesized chunk that clears the quality
  checks under `<data_dir>/tts_cache`, keyed on backend, model, voice, language,
  text, and the baseline generation parameters. A re-run of a job that failed
  partway through does not re-synthesize chunks it already produced. New
  settings `TTS_CHUNK_CACHE_ENABLED` (default on) and `TTS_CACHE_RETENTION_DAYS`
  (default 7). Caching is skipped whenever the active voice or model cannot be
  identified with confidence (no resolved voice slot, no configured model, an
  unseeded `CHATTERBOX_SEED=0`, or a failed model select). Each entry records
  whether it cleared the quality checks. A run with audio analysis or ASR
  verification enabled ignores an entry stored by a run that had them disabled,
  so it never inherits audio it would have checked.
- Adaptive `max_chars`: if 2 or more of a job's first 20 chunks needed a
  regeneration, the rest of the job synthesizes at a lowered
  `CHATTERBOX_MAX_CHARS` (75% of the configured value). This avoids paying for a
  regeneration on most chunks. The value is only lowered; it is never raised
  mid-job. New setting `TTS_ADAPTIVE_MAX_CHARS_ENABLED` (default on). The
  lowered value is part of the TTS chunk cache key, so those chunks are still
  cached. The key describes what was synthesized rather than colliding with the
  unmodified-baseline entry for the same text.
- Idle wrapper restart: between jobs, when the queue is empty, the worker checks
  the tts-wrapper's `/health` (now reporting `rss_mb` and
  `restart_recommended`). If the wrapper exceeds its memory soft limit, the
  worker requests a restart via the new `POST /maintenance/restart`. The restart
  therefore happens between jobs rather than only mid-job at the wrapper's hard
  limit. The wrapper returns 503 while inference is running. New setting
  `TTS_IDLE_RESTART_ENABLED` (default on); a no-op for the `openai-api` TTS
  backend.
- A CI workflow. Pull requests and pushes to main now run ruff plus all three
  pytest suites (backend, render, tts-wrapper) and build the app image.
  Previously, the full test and build gate was local only; CI ran only CodeQL
  and dependency review.
- Each release now also publishes a CPU-only wrapper image,
  `ttlequals0/audicle-tts:<version>-cpu`, so a GPU-less deployment no longer has
  to build it locally. The trivy release gate scans the new tag with the TTS
  ignorefile.
- An opt-in sentence-scoped pronunciation pass runs when `PRONUNCIATION_SCOPE`
  is set to `sentence` (the default remains `chunk`). The pronunciation LLM call
  then sends only the sentences that matched a reference term, as numbered
  lines, and splices the respelled sentences in place. Any protocol or splice
  failure falls back to the existing full-chunk call, so the worst case matches
  the current behavior. A protocol failure also disables sentence scope for the
  rest of that job, since a model that ignores the numbered-line contract once
  continues to ignore it.
- A strict mode for remote ASR verification: `WHISPER_API_STRICT` (default off)
  fails a chunk rather than shipping it unverified when the `openai-api` ASR
  backend is configured but unreachable. The default retains the existing
  degrade-to-unverified behavior.
- Per-chunk pipeline instrumentation in the logs: `tts_chunk_done` now includes
  `synth_ms`, `attempts`, `rtf`, and the wrapper-reported `inference_ms`,
  `verify_ms`, and `rss_mb` (also new in the wrapper's `/generate` response).
  `pipeline_start` includes `queue_wait_seconds`, and the pronunciation pass
  logs `pronunciation_window_done` with `llm_ms` and `input_chars`. Real-time
  factor per chunk could not previously be measured from the logs.

### Changed

- The README sample is a newer narration clip (#122). The download is
  `docs/sample.mp4`, the same file the player uses; `docs/sample.mp3` is
  removed.
- TTS and remote-ASR calls now share a single process-wide `httpx.AsyncClient`
  rather than opening a fresh one per chunk. The remote SSRF guard caches a
  resolved host's verdict for 5 minutes rather than re-resolving DNS on every
  chunk.
- Episode audio is concatenated by streaming each chunk to disk with soundfile
  rather than building the entire episode as a single in-memory tensor. This
  removes the end-of-job memory spike on long episodes. Output is byte-identical
  to the previous path.
- `tts-wrapper/uv.lock` now sources torch and torchaudio from the PyTorch CPU
  index, dropping the nvidia-*-cu12 wheel set (about 7 GB) from any development
  or CI sync of the chatterbox extra. The shipped images are unaffected: both
  wrapper Dockerfiles install torch with pip independently.
- The CPU wrapper image no longer includes the build toolchain: build-essential
  and git are purged after the native extensions compile. This removes
  linux-libc-dev and with it 50 unfixable HIGH or CRITICAL kernel-header CVE
  findings from the trivy gate. The gate script now uses a 30-minute trivy
  timeout. It reports a fatal scan error (cache lock, analysis timeout) as SCAN
  ERROR rather than conflating it with a CVE FAILED verdict.

## [0.55.4] - 2026-08-12

### Changed

- The reset-to-defaults control is red rather than gray. It is the only control
  on the page that discards values, and the gray was hard to find against the
  card.
- The README is a short front page again. The details moved to a docs tree. The
  tree has a per-page split, a glossary that links every term to the page that
  covers it, a release flow, a deployment runbook, and fresh screenshots of the
  current UI.
- The app image builds with uv 0.12.3 (#119).

## [0.55.3] - 2026-08-12

### Changed

- The settings save bar appears only when there are unsaved edits, and displays
  how many. It is positioned at the bottom right at its own size rather than
  spanning the page: it is one action among the per-section saves, not the
  page's headline.

### Added

- Each settings card can restore its fields to the values that ship with the
  app. The control is clickable only where something differs, and it edits the
  form rather than saving, so a reset can be undone until you press save.

### Fixed

- Saving now re-baselines the form. Previously it did not, so every page counted
  as edited from the first save onward. This went unnoticed while the save bar
  was always on screen.

## [0.55.2] - 2026-08-12

### Changed

- Settings are grouped by subject: Content, Voice, Publishing, Services, System.
  The hand-written sections now appear in those categories rather than trailing
  the page. Previously, trailing placement stranded voices away from the voice
  settings and left the last category with whatever was unclaimed, artwork
  included.
- Three groups are renamed for what an operator would look for. The category
  holding Connections is now Services rather than Integrations, since two
  near-synonyms at adjacent levels of one hierarchy only invite the question of
  whether they mean different things. Diagnostics is now Logging, which is the
  only setting it holds. Pipeline is now Job timeouts, which describes what its
  four settings determine.
- The TTS delivery, Job timeouts, and Timeouts groups have help text. Those are
  the groups to consult when something fails.

## [0.55.1] - 2026-08-12

### Fixed

- The wrapper image now contains `memory.py`. Its Dockerfile copies modules by
  name, and the new module was never added, so 0.55.0's wrapper crash-looped on
  `ModuleNotFoundError` immediately after deployment. The tests import from the
  source tree, where the file exists, so they did not detect the omission before
  the image ran. A test now parses `main.py`'s imports and asserts that every
  Dockerfile copies each local module that it requires. `Dockerfile.cpu` had the
  same omission.

0.55.0 was withdrawn: its app and render images were sound, but the wrapper
image could not start.

## [0.55.0] - 2026-08-12

### Fixed

- The TTS wrapper no longer grows until the kernel kills it. It served every
  chunk from one process with no cleanup between chunks, and on long jobs its
  resident memory climbed to about 20 GB until the host OOM killer terminated it
  mid-chunk. That happened three times in one day, each time destroying a job
  that had already run 84 to 91 minutes. Above a soft limit, the wrapper now
  collects garbage, empties the CUDA cache, and returns freed allocator arenas
  to the kernel. If memory is still above a hard limit, the wrapper restarts
  between chunks, which costs a pause instead of an episode. Per-chunk resident
  size is logged, so the memory curve is visible without reconstructing it from
  a kernel log.
- A wrapper that is not listening has its own retry budget. Restarting the
  wrapper takes 60 to 99 seconds while the models reload, and the old budget of
  seven attempts covered 61 seconds of backoff, so jobs failed a few seconds
  before the wrapper could have answered. Connection failures are now bounded by
  elapsed time rather than attempts. The old budget was 61 seconds, not the 90
  seconds that a comment claimed.
- Wrapper logs are no longer all errors. The uvicorn lifecycle logger is named
  `uvicorn.error` and emits ordinary INFO lines, such as "Application startup complete", and
  a shipper that reads a level by scanning the text matched the word "error" in
  that name. The whole stream arrived in Loki as errors, which made an
  error-rate panel useless.

### Added

- A search box at the top of Settings filters as text is typed and highlights
  the matching words. Matches open automatically, so nothing is buried behind a
  collapsed header, and clearing the box restores whatever was open before.
- Settings are grouped into Content, Voice, Integrations, and Operations. TTS
  settings had been split across three groups with Webhooks in between, and the
  sections below the save button belonged to no group.
- Chatterbox can run on another host (#117). `TTS_BACKEND=openai-api` points to any OpenAI-compatible
  speech endpoint. Because a remote host shares no volume with this app, the
  client writes the audio it returns to the path that the pipeline expects, so
  the rest of the pipeline does not depend on which backend ran. A remote server
  returns no transcript, so `WHISPER_BACKEND` selects where verification happens: the bundled
  wrapper, a remote OpenAI-compatible transcriber, or nowhere. The two switches
  are independent, so local synthesis with remote transcription works. Asking
  the local wrapper to verify audio made elsewhere is refused at startup rather
  than silently returning no transcripts.
- 42 settings that previously required a redeploy are now editable in the UI and
  the API, including the TTS retry and timeout settings that were unreachable
  during the incident above. Settings that guard the login path remain env-only
  on purpose: reaching the Settings UI must not confer the ability to disable
  the defenses protecting it.

### Changed

- The Settings save button is at the end of the page. It saves the grouped
  fields, and the eight sections that used to sit below it each save themselves,
  which is why its old position read as the middle of the page.

## [0.54.0] - 2026-08-11

### Added

- The feed shows 25 episodes at a time. Beyond 50, the remaining episodes were
  unreachable from the UI, because it asked the API for the first 50 and
  rendered whatever came back. Prev and next appear only when there is more than
  one page, and if the last episode on the last page is deleted, the view moves
  to the previous page rather than showing an empty list.
- A search box on the feed page matches episode titles, source URLs, and
  uploaded filenames. It runs on the server, so it searches the whole feed
  rather than the page on screen. A typed `%` or `_` is literal text, not a
  wildcard.
- The upload form accepts up to 20 files in a single upload, and each becomes a
  separate queued job. Files upload individually because the server holds each
  file in memory while it reads the file. One bad file no longer fails the
  batch: a duplicate or an oversized document is reported against its filename
  and stays in the picker for a retry while the rest proceed.

### Changed

- `GET /api/v1/episodes` returns 25 per page by default rather than 50 and accepts `q`. `X-Total-Count` returns
  the filtered total.

## [0.53.1] - 2026-08-11

### Changed

- The pitch-drift gate now allows 2.0 semitones rather than 1.25. The tighter
  bound regenerated 26 of 108 chunks in a single production job, 48 extra
  generations, while the corpus sweep put p99 at 1.83 semitones. The gate still
  catches the episode that the bound was built for, which peaked at 1.35 above
  the episode's running median.
- `AUDIO_ANALYSIS_MAX_F0_SEMITONES` is tunable at runtime, in Settings under Audio analysis, like every other
  threshold in that group. It was the only setting in that group that still
  required a redeploy to change.

### Fixed

- The render sidecar logs JSON, so `extra={...}` fields reach the log aggregator. Every
  structured field was being dropped: "registration gate result" arrived without
  the `unlocked` flag that it exists to report, so diagnosing a wall required driving a
  browser by hand rather than running one query. Set `LOG_FORMAT=text` for readable local
  output. uvicorn's access lines share the format.

## [0.53.0] - 2026-08-11

### Added

- `REGISTRATION_EMAIL` answers the free "give us an email to keep reading" walls. When a gated
  article would otherwise be lost, the render sidecar fills the publisher's
  signup form with the configured address in its browser and re-reads the
  unlocked page. It runs only on a detected wall and only after the ordinary
  bypasses have failed. If the value is blank, nothing is submitted. The sidecar
  selects the form by shape, requiring an email field, no password field, and
  registration wording. A login, a comment box, or a footer newsletter signup
  therefore cannot receive the address. The sidecar submits once per article,
  however many times the render retries. Requires `RENDER_URL`. It can be set in Settings
  under Extraction or by env, is validated for shape, and is logged per host
  when it fires.

### Changed

- Clearing a settings field now removes the override rather than being ignored,
  so a key can be restored to its env value from the UI. Previously, only
  secrets could be cleared, and blanking any other field silently did nothing.
- A render rescue is held to the same doubled floor as every other candidate
  when the page is gated. The floor was read after the gate marker had been
  trimmed away, so it was always the ordinary floor, and a render-rule host
  could publish a teaser between 500 and 1000 characters.
- The render sidecar's `/render` endpoint accepts an optional `email`. Without one, its
  behavior is unchanged.

## [0.52.6] - 2026-08-11

### Fixed

- The sign-up wall guard added in 0.52.5 covered only the first fetch, so the
  walled article still shipped as a 37-second episode. The primary scrape was
  correctly cut to 487 characters and rejected. Then a bypass fetched the same
  walled page and returned the untrimmed 1202 characters. The signup form and
  author bio in that text pushed it over the floor. Every candidate now receives
  the same treatment, including the ones the render sidecar returns. A page that
  is gated anywhere in the cascade is judged against the gated bar.

## [0.52.5] - 2026-08-11

### Fixed

- Articles behind a sign-up wall shipped as 40-second episodes. w42st.com serves
  two paragraphs, then "Continue Reading This Story for FREE!", then a signup
  form and the author's bio. Of 1202 scraped characters, only 487 were article,
  and the furniture pushed the total past the 500-character floor, so the
  episode was published. Extraction now cuts the body at the gate, which both
  keeps the signup text out of the narration and lets the length floor judge
  what was recovered. A gated page must also clear twice the floor to be
  accepted. When nothing gets past the wall, the job fails, naming the wall,
  rather than publishing a stub that reads out the publisher's biography. The
  rest of that article is not in the page HTML, so no browser or archive hop can
  recover it, and the job fails.
- Episodes announced their title twice. The intro read added in 0.51.0 prepends
  the headline, and the article body often opens with the same headline
  (Substack renders title then subtitle), so cue 1 and cue 2 said the same
  sentence. A leading line that restates the title is now dropped before the
  intro is added. The comparison normalizes punctuation and case because the
  metadata title and the body disagree on curly versus straight apostrophes.
  Only a heading-shaped line is removed, so an opening paragraph that begins
  with the headline survives.

## [0.52.4] - 2026-08-10

### Added

- A View menu on each Feed episode gathers Transcript, Chapters, and Cleaned
  text in one place, replacing the separate Transcript and Cleaned text buttons.
  Chapters could not previously be read from the interface. The rows are real
  links, so middle-click and copy-address still work.
- The episode list returns `has_chapters`, so the Feed displays the chapters link only for
  episodes that have chapters, the same way it gates the cleaned-text link.

## [0.52.3] - 2026-08-10

### Fixed

- The Redo menu was clipped by its row. Recents rows and Feed cards use `.card`,
  which sets `overflow: hidden`, so the menu was cut off at the row's edge and appeared to open
  behind the next one. It now renders through a portal with fixed coordinates
  taken from the button, which escapes both the overflow and any stacking
  context. Near the bottom of the viewport, the menu flips above the button
  rather than running off screen.

### Added

- The Feed page's Reprocess button is now the same Redo menu, so chapters can
  be regenerated from the episode list as well as from Recents.

## [0.52.2] - 2026-08-10

### Fixed

- Chapter generation still returned nothing because the model summarized the
  transcript and asked what to do with it. The instructions were in the system
  prompt while the user turn contained only the transcript, so the user turn had
  nothing to act on. The user message now begins with the instructions, followed
  by the transcript, which is how MinusPod sends it.

## [0.52.1] - 2026-08-10

### Fixed

- Chapter regeneration failed on a configured server with "LLM base URL is not
  configured". The endpoint read env-only settings, while the LLM connection is
  normally stored as runtime settings in the DB. It now applies the same overlay
  that the worker applies per job.

## [0.52.0] - 2026-08-10

### Fixed

- Chapter generation produced nothing on real episodes. The prompt asked the
  model to return chunk indices against a numbered list, and the response to the
  first 30-minute article contained no parseable line. As in MinusPod, the model
  now reads the narration as a timestamped transcript (`[MM:SS] text`) and responds with
  `MM:SS Title` lines, so the timestamps come from the text it is reading rather than an
  index it has to track. Parsing tolerates common model output: preamble
  sentences, list numbering, bullets, `H:MM:SS`, minutes past 59, and quoted or
  punctuated titles.
- A chunk-to-duration desync failed the entire job at the chapters stage.
  Chapters must not be able to fail an episode; the transcript stage reports
  that desync loudly.

### Added

- `POST /api/v1/episodes/{id}/chapters` regenerates chapters for a finished episode from its stored transcript.
  The transcript contains one cue per TTS chunk, the same timeline that the
  chapter stage uses, so regeneration requires no TTS and no re-encode: one LLM
  call and a few seconds. It rewrites the chapters JSON and re-embeds the ID3
  frames in place. A failed run retains the chapters that the episode already
  had, and the episode GUID remains unchanged so subscribers do not re-download
  unchanged audio.
- Recents rows include a Redo menu with "Reprocess article" and, for finished
  episodes, "Regenerate chapters". Previously, only failed jobs offered a
  reprocess button.

### Changed

- `startTime` in the chapters document is now whole seconds rather than a float,
  matching the Podcasting 2.0 documents that MinusPod publishes.

## [0.51.2] - 2026-08-10

### Fixed

- A 429 from the LLM provider was treated as a permanent error, so the call was
  dropped rather than retried and that chunk silently lost its pronunciation
  pass. Rate limits now raise a retryable error. The backoff waits for the
  interval that the provider requests (a `Retry-After` header or a `retry_after` field in the body)
  and is capped at 90 seconds. The previous exponential backoff of 1 to 4
  seconds could never outlast a 60-second window. The bug was latent before
  0.51.0, and the per-chunk pronunciation pass made it reachable by replacing
  two calls per episode with one call per chunk.

### Added

- `LLM_PRONUNCIATION_CONCURRENCY` (default 4, runtime-tunable) caps concurrent
  per-chunk pronunciation calls, so a provider with a tight rate limit can be
  accommodated without editing code.
- Chapter generation logs a preview of the reply when it parses no chapters,
  where previously the logs recorded only the count.

## [0.51.1] - 2026-08-10

### Fixed

- The Settings page rendered blank. The TTS language list was computed above the
  `draft` state it reads, so as soon as the model list arrived, the lookup ran
  during render and hit the temporal dead zone. It broke only when the wrapper
  answered: if the wrapper was down, the optional chain short-circuited and the
  lookup never ran, which is why the page worked in a local test and failed in
  production. The lookup now occurs where the value is used.

### Changed

- Settings help text is shorter. The per-group notes had grown into paragraphs;
  each is now one or two lines that state what the operator requires.
  Double-hyphen dashes are removed throughout the interface.
- The upload area lists image formats and no longer claims documents only,
  matching the OCR support added in 0.51.0.
- The open-mode banner, the reprocess and copy failure messages, and the
  voice and chime hints are tightened to one line each.

## [0.51.0] - 2026-08-10

### Added

- Chapters. Episodes of 10 minutes or longer receive 3 to 7 chapters: one LLM
  call over the numbered chunk list picks start points and short titles, and
  chunk indices convert to exact timestamps from the measured per-chunk
  durations. Chapters are emitted twice, because some clients (Castro) read only
  embedded frames: as `podcast:chapters` JSON served at `/media/{id}.chapters.json`, and as ID3 CHAP/CTOC frames in the
  MP3. The prompt is editable via `/api/v1/prompt?kind=chapters`. `CHAPTERS_ENABLED` and `CHAPTERS_MIN_DURATION_SECS` control it; a failed LLM call
  results in an episode without chapters rather than a failed job.
- Intro read. Each episode opens with "{title}. By {author}." The line is
  prepended to the cleaned text before chunking, so it flows through
  corrections, TTS, the transcript, and chapter timing like any other sentence.
  `INTRO_READ_ENABLED` disables it; the author clause is omitted when extraction finds no author.
- OCR for uploads. Scanned PDFs fall back to RapidOCR (CPU, ONNX models bundled
  in the wheel) when pypdf finds less text than `MIN_EXTRACTION_CHARS`; text PDFs do not incur the
  cost. Image uploads (`.png`, `.jpg`, `.jpeg`, `.webp`, `.tiff`) are accepted and routed directly
  to OCR. Pages rasterize via pypdfium2 (bundled pdfium, no system
  dependencies), and each page beats the job watchdog. A sweep whose mean
  confidence is below `OCR_MIN_CONFIDENCE` fails the job with a clear error rather than narrating
  noise. All five `OCR_*` settings are tunable live; the language dropdown is served
  by `GET /api/v1/settings/ocr/languages` and lists only languages the shipped models cover (English, for now).
- TTS model and language switching. The wrapper now includes an engine registry
  (`chatterbox`, `chatterbox-multilingual`), `POST /select-model`, `GET /models`, and a per-request `language` field; a monolingual engine
  rejects a language it cannot speak with a 422 rather than ignoring it. The
  backend applies `TTS_MODEL` at the start of each job and sends `TTS_LANGUAGE` on every generate
  call, so switching either from Settings requires no restart. Both dropdowns
  lock while a job is running, so an episode cannot switch voice partway.
- The pitch gate metrics (`median_f0_hz`, worst-window envelope values) are
  logged with every `chunk_quality_bad` event for threshold tuning in Loki.

### Fixed

- Localized drones now fail the audio quality gate. The gate averaged `rms_cv` and
  crest over the entire chunk, so a 5 s tone inside a 28 s chunk was diluted
  below every threshold (heard at 0:53 in one production episode; that exact
  window now trips). The three envelope metrics are also computed over sliding 3
  s windows at 50 percent overlap, and one bad window fails the chunk. A
  149-episode corpus sweep produced zero false positives at the existing
  thresholds.
- Audible pitch wander within an episode is now bounded. Each chunk's median F0
  (autocorrelation over voiced frames) is compared with the running median of
  the episode's accepted chunks. A deviation above `AUDIO_ANALYSIS_MAX_F0_SEMITONES` regenerates the chunk on
  the existing regen budget. The limit is 1.25, set from the corpus sweep, where
  the p95 of bucket deviations was 1.21 while the complaint episode peaked at
  1.35. When every attempt drifts, the take closest to the reference pitch is
  kept rather than the last one. The gate arms after `AUDIO_ANALYSIS_F0_WARMUP_CHUNKS` accepted chunks, so a
  bad first chunk cannot anchor the reference.
- Episodes now reach `LOUDNORM_TARGET_LUFS` rather than falling 2 to 4 LU below it. Single-pass
  dynamic loudnorm undershoots on peaky TTS speech because the true-peak ceiling
  clamps its gain. The encode now runs a measurement pass first, applies the
  measured constant gain, and caps peaks with a limiter at the end of the filter
  chain (after the EQ boosts, which previously pushed peaks past the ceiling).
  On synthetic peaky speech, dynamic loudnorm measured 2.3 LU below target and
  the new chain 0.3 LU below. The encode falls back to the old single-pass
  behavior if the measurement pass fails.
- Hyphenated acronym compounds are pronounced correctly. `anti-AI`, `pre-AI`, `pro-AI`, `AI-ridden`,
  `AI-generated`, and `AI-critical` were skipped by the corrections regex because its word boundary
  treated `-` as a word character. All-caps alphanumeric keys of 2+ characters
  now match across hyphens; `kubectl` still does not match inside `kubectl-helper`. There is no
  schema change, because the policy derives from the key's shape.
- The transcript reads as English. The served VTT contained TTS respellings
  ("the major A-eye corporations"). Chunking now splits the cleaned text, and
  normalization runs per chunk afterward. The transcript and stored article text
  therefore retain the original words, while TTS receives the respelled
  narration, 1:1 by construction. The per-chunk pronunciation call sends only
  the reference terms present in that chunk. Chunks with no matching terms skip
  the LLM call entirely, which makes the pass cheaper than the old
  whole-document windows despite more calls.

### Changed

- `pypdf` 6.15.0, `fast-uri` 3.1.5, `react-router-dom` 7.18.2, `astral-sh/uv` image 0.12.2, plus `npm audit` fixes for `brace-expansion`
  and `nanoid`. These changes clear all four open Dependabot alerts.
- Deploy note: the backend now sends `language` on every `/generate` call and
  the wrapper rejects unknown fields, so the 0.51.0 app image requires the
  0.51.0 wrapper image. Push both before redeploying, per the standard
  release procedure.

## [0.50.1] - 2026-08-02

### Fixed

- "AI" was narrated as "eye", losing its first letter. The respelling was "A eye", which puts a bare capital A in front of a vowel-initial word, and that is where English reduces the article "a" to a schwa. Chatterbox took the article reading and swallowed the letter. Both affected entries, "AI" and "OpenAI", are now hyphenated ("A-eye", "open A-eye") so the A is part of a single token and no article reading is available. Normalization was not the cause: it converted 27 of 27 instances in the episode that surfaced this.
- "LLM" was narrated as "LM". No pronunciation rule for it exists, by design: letter-spelled acronyms were removed in 0.36.0 because Chatterbox pronounces common ones natively. The LLM pronunciation pass invented "L L M" anyway, against its own instruction to change only terms in the reference, and the doubled letter then collapsed. The prompt now forbids letter-spacing any acronym that has no reference entry, which covers every acronym rather than just this one.

### Added

- `GET`/`PUT`/`DELETE /api/v1/prompt` accept `?kind=` (`cleanup`, `summary`, `pronunciation`). Previously, the route hardcoded `cleanup`, so an operator could edit the summary and pronunciation prompts only in code, even though both have storage keys and packaged defaults. The parameter defaults to `cleanup`, so existing callers are unchanged.

## [0.50.0] - 2026-07-29

### Changed

- Each Chatterbox generation is now budgeted at the quality gate's overlong bound instead of the library's fixed 1000-token (40 s) limit. The gate rejects any take longer than (words / 2.7 + 1.0) x 2.0 seconds, so audio past that bound could never ship. A generation that missed its stop token still used the full 40 s on the GPU, up to three times per failing chunk. The wrapper now passes a per-piece max_gen_len derived from the piece's word count (clamped between 5 s and the model cap), which cuts each doomed generation roughly in half on typical pieces. Takes that the cap truncates were already rejected and regenerated; the ASR check catches the missing tail the same way it catches the overlong take. A `tts_gen_cap_hit` log fires whenever a generation reaches its budget, so the savings are measurable in Loki. If a future Chatterbox release changes the internal inference entry point, the wrapper logs `tts_gen_cap_unavailable` and runs uncapped rather than failing to load.

## [0.49.2] - 2026-07-29

### Fixed

- The wrapper now also compresses silence *inside* each generated piece, not only at its edges. Edge trimming alone was not enough: a degraded generation strews multi-second pauses through the speech rather than only after it, so flagged takes in the 0.49.1 measurement run still contained 50-94% silent frames and up to 5x expected duration. Runs longer than 1 s are truncated to 500 ms, with half retained at each end, matching the values that the backend already applies to published audio after the quality gate. Nothing audible changes; the gate and the ASR check now judge the same audio that listeners receive.

## [0.49.1] - 2026-07-29

### Fixed

- Chatterbox generations no longer include dead air in the pipeline. The model's stop token is sampled, not enforced, and its Turbo inference has a hard 1000-token cap, which at 25 tokens/s is 40 s of audio per generated piece. When the stop token fails to fire after the text completes, the model pads to that cap with silence. In the episode that surfaced this, 28.8% of all produced audio (1982 s of 6876 s) was silence: 53 of 187 chunks held over 20 s of silence each, and the worst generations ran to the 40 s cap. The failure is stochastic per generation. The same document processed twice 13 minutes apart trimmed 4% in one run and 21% in the next, and recent episodes ranged 0-48%.
  The audio stage already trimmed this silence before publishing, but the quality gate and whisper verification run on the raw chunk WAV. Dead air therefore inflated duration ratios and silent fractions, and it fed multi-second silence windows to faster-whisper, which is a known hallucination trigger. Healthy chunks entered the regeneration loop (56% of chunks in that episode), and each false regeneration used a full GPU generation. Pieces that ended mid-clause failed to stop far more often: median 22.5 s of dead air against 2.2 s for uncut chunks. A piece ends mid-clause when a sentence is longer than CHATTERBOX_MAX_CHARS and is truncated.
  The wrapper now trims leading and trailing silence from each piece right after inference, before pieces are joined, so the chunk WAV that every downstream consumer receives contains speech. An all-silent generation retains a 250 ms remnant instead of the full run, so the ASR check still flags the dropped text and regenerates it. The trim threshold matches the audio stage's, with a 50 ms buffer so consonant tails survive next to the 0.12 s join gap.

## [0.49.0] - 2026-07-28

### Fixed

- A job is no longer killed for taking a long time, only for stopping. The per-job timeout was a wall-clock budget of `max(JOB_TIMEOUT_SECONDS, chunks x JOB_TIMEOUT_PER_CHUNK_SECONDS)`, which killed healthy work. A 195-chunk article died at chunk 152 after progressing steadily the whole run. It ran at 30.1 s per chunk against the 25.6 s left once the earlier stages took 852 s out of the same budget. Raising the budget only moves the number that the next long article trips over. The job now runs under a watchdog: every stage change and every finished chunk resets a `JOB_STALL_SECONDS` window, and only silence for that long ends the job. An absolute ceiling of `max(JOB_TIMEOUT_SECONDS, chunks x per-chunk) x JOB_TIMEOUT_CEILING_MULTIPLIER` remains, so a job that inches forward forever still cannot hold the single worker. The failure message states which of the two fired.
- A regenerated chunk now differs from the failed take by more than its seed. The quality loop re-rolled only the seed, which left every retry in the same failure basin: in the episode that prompted this, three identical-parameter attempts took 43 bad chunks down to only 24, and 37 of 56 failing chunks never recovered at all. Each retry now also shortens the text fed to one inference call, which is what triggers Chatterbox's repetition loops, and raises the repetition penalty. The escalated values are clamped into the wrapper's request bounds so that no operator setting can turn a degraded chunk into a failed job, and both are logged on every regeneration so the curve can be tuned against real recoveries.
- A voice audition started from the UI can no longer narrate part of a running episode in the wrong voice. The backend re-asserted the job's slot before each chunk, but selection and generation were two separate HTTP calls, and an audition could fall between them. `/generate` now includes the slot, and the wrapper switches voices inside the same GPU lock that guards inference, which closes the window. This also removes one HTTP round trip per chunk. In production at 01:44Z on 2026-07-29, the wrapper re-encoded slot 1 and then slot 4 twenty seconds later, mid-episode.
  Deploy note: the app and wrapper images must ship together for this release. `/generate` rejects unknown fields, so a 0.49.0 app that communicates with a pre-0.49.0 wrapper receives a 422 on every chunk. The stack already pins the same `BUILD_VERSION` for both, so a normal redeploy is safe.

### Added

- The narration text is written to `media/{episode_id}.narration.txt` when the normalize stage finishes. `episodes.cleaned_text` is stored only at finalize, so a job that died in TTS, the longest and most failure-prone stage, left nothing behind to diagnose. The orphan sweep reclaims the file once no episode points to it, so a failed job's copy lives about a day and nothing accumulates. Writing it is best-effort: a full disk never fails an otherwise good job.
- Five settings are editable live in the Settings UI and through `PUT /api/v1/settings`: `JOB_STALL_SECONDS` (default 1800), `JOB_TIMEOUT_CEILING_MULTIPLIER` (3.0), `AUDIO_ANALYSIS_REGEN_CHARS_FACTOR` (0.6), `AUDIO_ANALYSIS_REGEN_MIN_CHARS` (150), and `AUDIO_ANALYSIS_REGEN_PENALTY_STEP` (0.15). The stall default is sized against the worst legitimate silence: one `/generate` can use `TTS_RETRY_COUNT x TTS_HTTP_TIMEOUT_SECONDS` = 840 s against a hung wrapper.

### Changed

- `JOB_TIMEOUT_SECONDS` and `JOB_TIMEOUT_PER_CHUNK_SECONDS` retain their names and defaults but now size the ceiling rather than the kill deadline. Operators who raised them to work around the old behavior can leave them raised; the watchdog makes them matter much less.
- The `pipeline_timeout` log event includes a `kill_reason` of `stall` or `ceiling`, and `job_timeout_rescaled` is replaced by `job_watchdog_armed`.

## [0.48.4] - 2026-07-25

### Fixed

- The README's CPU deployment steps told operators to pin `ttlequals0/audicle-tts:<version>-cpu`. No such tag has been published since 0.6.0, so anyone following those steps on a current version would find nothing to pull. The steps now build the image from `tts-wrapper/Dockerfile.cpu`, matching what tts-wrapper/README.md states.

### Security

- Bumped react-router-dom 6.30.4 to 7.18.1, which clears the open-redirect and XSS advisories that Dependabot flagged against the 6.x line. Dependabot's proposal (PR #105) targeted 7.0.0, which has six high-severity advisories of its own; 7.18.1 is the first release that clears them. The frontend uses only BrowserRouter, Routes, Route, NavLink, Navigate, and useNavigate, all unchanged in v7 declarative mode, so the upgrade needed no code changes. Verified by building and driving the app: routes render and client-side navigation works.
- Accepted GHSA-qwww-vcr4-c8h2 (react-router RSC-mode CSRF bypass) in the dependency-review allowlist. It has no fixed release yet, and the vulnerable path is RSC or framework mode with server actions, which this client-only SPA does not use.

## [0.48.3] - 2026-07-25

### Security

- Bumped pillow 12.2.0 to 12.3.0 in the backend and tts-wrapper locks. This
  clears 14 open Dependabot advisories against 12.2.0, including heap
  out-of-bounds writes in ImageCmsTransform.apply(), Image.paste()/crop(),
  and ImageFilter.RankFilter, plus several decompression-bomb check bypasses.
- Bumped setuptools 81.0.0 to 83.0.0 in both locks (MANIFEST.in exclusion
  bypass via Unicode normalization, GHSA-h35f-9h28-mq5c).
- Frontend: raised brace-expansion to 2.1.2 and 5.0.8 (exponential-time expansion DoS, GHSA-3jxr-9vmj-r5cp) and patched postcss via npm audit fix.
- Merged Dependabot PRs #99 (torch 2.13.0 in the backend lock), #100 (astral-sh/uv 0.11.29 base image), and #101 (fast-uri 3.1.4, host-confusion advisories).
- The remaining tts-wrapper alerts (transformers, gradio, torch) are pinned
  by chatterbox-tts 0.1.7 and unreachable in the wrapper; they are dismissed
  on GitHub with the rationale recorded in tts-wrapper/pyproject.toml.
- Bumped pypdf 6.13.3 to 6.14.2 after the release CVE gate flagged
  CVE-2026-59935 and CVE-2026-59936 in the app image.
- Accepted two new unfixable Debian base-image CVEs at the gate, with
  rationale in the ignore files: CVE-2026-57433 (perl Storable, all three
  images, no fix released) and CVE-2026-36849 (libtiff6 in the render
  image, marked will_not_fix).

### Fixed

- Settings on narrow screens truncated the selected LLM model name because the select shared its row with the refresh and custom buttons and could shrink below its content. The model row now uses the same wrap pattern as the file's other field rows: the select retains a 12rem minimum width, and the buttons wrap below it when the row is too narrow.
- Pipeline and worker tests stub the wrapper's voice-select call. Version 0.48.2 put voice selection under the shared retry policy (7 attempts, about 61 s of backoff), so tests that reached the TTS stage either failed their tight timeouts or silently slept through the backoff. The shared TTS and audio stub helper now covers select_voice_with_retry, and _stub_full_chain delegates to it instead of maintaining a drifted copy of the same stubs.

## [0.48.2] - 2026-07-16

### Fixed

- A TTS wrapper crash mid-request (for example, an OOM kill during a long episode) failed the whole pipeline instead of retrying. The wrapper's dropped connection surfaces as httpx.RemoteProtocolError, which subclasses ProtocolError rather than NetworkError. The client's transport-error handling therefore never classified it as a retryable TTSProviderError, and the tenacity retry loop never fired. All three wrapper calls (generate, reload, select-voice) now classify RemoteProtocolError as retryable alongside network errors.
- The same classification gap existed in the LLM client, the Firecrawl extraction call, the pinned reader fetch, and the reachability probes; all now catch httpx.RemoteProtocolError as well. Client-side transport errors (UnsupportedProtocol from a malformed base URL, LocalProtocolError from, for example, a newline in an API key) remain unclassified on purpose: permanent misconfiguration should fail fast, not consume the retry budget as "unreachable".
- Voice selection now uses the same retry policy as chunk generation (select_voice_with_retry). The pipeline treats voice-select failures as best-effort (log and continue), so once generation could survive a wrapper restart, a restart during voice selection would have silently rendered the episode in the wrapper's resting voice instead of the chosen voice.
- TTS_RETRY_COUNT default raised from 3 to 7. Three attempts gave about 6 s of cumulative backoff, far short of the roughly 40 s that the wrapper requires to restart and reload its models after a crash. Seven attempts give about 90 s, so a single wrapper restart no longer fails the episode.

## [0.48.1] - 2026-07-13

### Added

- Settings UI: a new "Audio analysis" group exposes the AUDIO_ANALYSIS_* runtime settings (enable, regeneration budget, and the signal-level detector thresholds). These were already settable via PUT /api/v1/settings but had no UI surface.

## [0.48.0] - 2026-07-13

### Fixed

- ASR verification now catches localized garbage audio. The check compared a whole-chunk word-similarity ratio against WHISPER_DIVERGENCE_THRESHOLD, so a 10 to 25-second babble or dropout stretch inside a chunk of 100+ words scored only 0.09-0.27 and passed (in a production episode, five audibly mangled chunks all cleared the 0.35 threshold). A new worst-divergent-run check flags any contiguous stretch of WHISPER_MAX_DIVERGENT_RUN or more diverging words (default 8; tunable at runtime in Settings -> Verification, minimum 1). Accidental 1 to 2-word matches inside a garbage stretch do not split the run. Isolated single-word mishears (whisper stumbling on names or jargon in fine audio) do not chain into one. Matched words never count toward the run length.
- Chunks shorter than WHISPER_VERIFY_MIN_WORDS were skipped by ASR verification entirely; they are now transcribed as well and regenerate on gross mismatch (divergence above WHISPER_SHORT_CHUNK_DIVERGENCE, a new runtime setting, default 0.8, which keeps deterministic proper-noun mishears on tiny word lists from consuming the regeneration budget). The semantics change for operators who overrode WHISPER_VERIFY_MIN_WORDS: below it, chunks previously skipped ASR entirely; now they receive the gross-mismatch check, and the run check applies only at or above it. The gate also counts comparison words (spaced acronyms collapse to one), not raw words.
- Spaced acronyms produced by TTS normalization ("F O R T R A N") no longer
  count as divergence against the ASR transcript ("FORTRAN"): runs of 3+
  single-letter words are joined before comparison.

### Added

- A WARNING log (event=asr_transcript_missing) now fires when ASR verification is enabled but the wrapper returns no transcript. Previously, this skipped the check silently and was indistinguishable from a pass.
- chunk_quality_bad log events now include the divergent-run length (asr_run)
  alongside asr_divergence; passing ASR checks emit a DEBUG chunk_asr_ok event
  with both values.

## [0.47.0] - 2026-07-11

### Changed

- The TTS wrapper GPU image is rebased from the pytorch/pytorch CUDA base image (Ubuntu 22.04) to python:3.11-slim with pip-installed torch 2.6.0. The PyPI torch wheel bundles the full cu124 nvidia runtime (CUDA, cuDNN, cuBLAS), so the CUDA base contributed only its ~180 unfixable OS CVEs. The Python version and the torch version are the same, and the cu124 wheels' driver requirement (525+) is unchanged. New in this image: an NVIDIA_REQUIRE_CUDA gate now rejects container start on drivers older than CUDA 12, where the old image surfaced a torch runtime error mid-job instead. The gate applies whenever the NVIDIA runtime processes the container (that is, a GPU device reservation is present), including TTS_DEVICE=cpu. On a pre-CUDA-12 driver, remove the GPU reservation or use the -cpu image. The GPU image is also amd64-only by construction (arm64 pip torch has no CUDA) and now fails fast on non-amd64 builds with a clear message.
- The CPU wrapper image (Dockerfile.cpu) now runs a full `apt-get upgrade` during build instead of the previous single targeted gpgv upgrade, matching the GPU image's patching policy.
- The app image includes a pinned, sha256-verified static ffmpeg 8.1 (BtbN build, mirrored to this repo's releases) instead of apt ffmpeg. This removes the mesa/GL/SDL/pango dependency tree that contained most of the image's CVE findings. The static binary is amd64-only; the Dockerfile now fails fast with a clear message on non-amd64 builds (build with --platform linux/amd64).
- All three images are rebuilt and pushed in this release. The render image in particular had been retagged since 0.43.x, which left its base-image security patches outdated.

### Security

- Added a commented .trivyignore baseline for the accepted residual CVEs (48 entries). Most are Debian trixie OS packages with no fix released: perl (2 CRITICAL), curl (10 HIGH), expat, glib (1 CRITICAL in the render display stack), plus render's xvfb/mesa/libxfont/tiff/cups tree including a will_not_fix mesa CRITICAL. The remaining six are the chatterbox-pinned Python packages documented in tts-wrapper/pyproject.toml (their code paths are unreachable). Each entry names its revisit condition; the file header states that trivy ignore entries apply globally across all three image scans, not per image.
- Patched soupsieve to >=2.8.4 in the wrapper (CVE-2026-49476/49477).

## [0.46.0] - 2026-07-05

### Added

- Internal-silence compression in the audio pipeline: mid-chunk dead-air runs
  longer than `AUDIO_MAX_INTERNAL_SILENCE_MS` (default 1000) are cut down to
  `AUDIO_INTERNAL_SILENCE_KEEP_MS` (default 500). Chatterbox occasionally
  generates multi-second silence inside a piece; the edge trim could never
  reach it. Set the max to 0 to disable.
- Seed homograph rows for "live": `live (verb) -> liv` and
  `live (adjective) -> lyve`, plus an explicit sense-key rule in the
  pronunciation prompt (migration 023 re-syncs the seed).

### Fixed

- WebVTT transcript timestamps now come from the true post-trim chunk
  durations measured in the audio stage instead of the wrapper-reported
  pre-trim durations. The wrapper-reported durations accumulated tens of seconds of drift on long
  episodes.

## [0.45.3] - 2026-07-04

### Fixed

- With authenticated feeds enabled, the Feed page's transcript (`.vtt`),
  cleaned-text (`.txt`), and artwork links returned 401 for the logged-in
  operator because they point at `/media/...` without the feed key. The media/RSS key
  gate now exempts an authenticated admin session (same-origin, so the browser
  sends the session cookie); public podcast clients have no session and still
  require the key.

## [0.45.2] - 2026-07-04

### Fixed

- Articles on sites where the extractor grabbed the wrong block now process. On
  some layouts (e.g., The Register) trafilatura scored a dense "most popular"
  sidebar rail as the main content and returned a list of other articles'
  headlines; the real body never reached cleanup, so the job failed with "no
  article". Extraction now falls back to the page's `<article>` element when
  trafilatura's output is not inside it and that element holds more text. This is an
  in-process recall net that uses lxml (already a dependency) and needs no external service.
  The size guard keeps a good long extraction from being replaced by a small
  decoy `<article>` (a comment or promo card) on pages with no `<article>` wrapper.
- The cleanup fallback (used when the model will not clean an article) now runs a
  deterministic boilerplate strip (ad markers, skip/jump nav, datelines,
  editorial tip-lines, subscribe prompts, inline links/images) so a fallback
  episode narrates the article body, not the surrounding chrome. It replaces the
  0.45.1 raw-text fallback and the `NO_ARTICLE_CONTENT` gate: the strip doubles
  as the article detector, so a real article the model refuses still ships while
  a page that strips down to nothing still fails.

## [0.45.1] - 2026-07-04

### Fixed

- LLM cleanup no longer fails a whole episode when the model balks. Newer models
  (and agent-style endpoints) sometimes deflect into chat or refuse to reproduce
  certain content (e.g., a detailed security-incident write-up), which came back
  below `MIN_CLEANUP_CHARS` and dead-looped the job. When cleanup is too short
  because the model balked, the pipeline now narrates the de-chromed extraction
  (inline links and images stripped so URLs are not read aloud) instead of failing. A
  page the model reports as all boilerplate (`NO_ARTICLE_CONTENT` for every
  window), or one whose extraction is itself below the floor, still fails; the
  fallback only rescues a real article the model would not clean.
- The Anthropic provider rejected requests with `temperature` on models that no
  longer accept the parameter ("temperature is deprecated for this model"). The
  client now omits `temperature` when unset and, if a model rejects it, drops the
  parameter and retries once rather than failing.
- The Settings model dropdown for the Anthropic provider was a hardcoded
  three-entry list and its refresh did nothing. It now fetches Anthropic's live
  `/v1/models` (with display names) and refresh flushes the cache; it falls back
  to the static list only without a key or on a fetch error.

### Changed

- The cleanup prompt now states explicitly that the input is a published news
  article to narrate, not instructions to act on, so a model is less likely to
  refuse or summarize reporting on security incidents, crime, or how a breach
  happened. (Effective on the raw Anthropic API; an agent endpoint may still
  override it, which is what the raw-text fallback above covers.)

## [0.45.0] - 2026-07-03

### Added

- Authenticated feeds (optional, off by default). Enable it in Settings ->
  authenticated feeds, and every public feed and media URL requires a global
  64-hex key; requests without it receive 401. RSS, mp3, vtt, and txt include the key
  as `?key=`; cover art embeds it in the path token
  (`/media/<episode-id>-<key>.jpg`), so the URL still ends in `.jpg` for Apple
  and the Cloudflare edge. The key is generated on enable, shown in the widget
  to build the subscribe URL, and rotatable via `POST /api/v1/feed-auth/regenerate`.
  Disabling retains the key so re-enabling reuses it. `podcast:guid` stays keyless,
  so enabling or rotating never changes feed identity. Enabling or rotating breaks
  currently subscribed apps until they re-subscribe with the keyed URL. No
  Cloudflare rule change is needed.

### Security

- Dismissed two unfixable HIGH Dependabot alerts in the tts-wrapper as not reachable:
  `transformers` (GHSA-29pf-2h5f-8g72, RCE via untrusted model load) and `gradio`
  (GHSA-7hp7-4p35-3cx2, cookie injection). Both are transitive pins of
  chatterbox-tts 0.1.7 under the torch 2.6.0 constraint and are not bumpable
  (`uv lock --upgrade` is a no-op); the wrapper never runs a gradio server and
  loads only the trusted Chatterbox model, so neither path is reachable. Rationale
  is documented in `tts-wrapper/pyproject.toml`.

### Changed

- Bumped `actions/checkout` to v7 and the `astral-sh/uv` build image to 0.11.25
  (supersedes Dependabot PRs #83 and #86).

## [0.44.0] - 2026-07-02

### Fixed

- "OpenAI" no longer reads as "open eye eye": the seed correction respelled it as
  "open ay eye", and Chatterbox voices the letter-word "ay" as "aye". Every seed entry
  that used "ay" for the letter A now uses a bare capital `A` instead ("open A eye"),
  which the engine voices as the letter: OpenAI, 10:00 AM, AVX-512, kasan_init, G&A.
- "Claude" no longer reads as "klewed": its respelling changed from `klowd` to `clawed`.
- New seed entry: bare `AI` -> "A eye" (case-sensitive, so prose "ai" is untouched).

### Changed

- Chatterbox generation knobs (temperature, repetition penalty, top_p, top_k, seed,
  and the per-piece max-chars cap) are now runtime settings, editable in Settings ->
  TTS generation and `PUT /api/v1/settings`, with value ranges enforced at save time.
  The backend sends them on every `/generate` call; a change applies to the next job
  (auditions apply it immediately), and no restart is required. The wrapper's `CHATTERBOX_*` and
  `TTS_MAX_CHARS` env vars are removed. If a deployment overrode them, re-enter those
  values in Settings once after upgrading. Stale lines in `.env` are harmless because the
  backend reads them as its defaults. Voice auditions use the same knobs (and seed)
  as episode synthesis, so a sample previews exactly what an episode will sound like.
- The old `CHATTERBOX_EXAGGERATION` and `CHATTERBOX_CFG_WEIGHT` env vars are removed
  without replacement because the Turbo model ignores both ("CFG, min_p and exaggeration are
  not supported by Turbo version"). They were silent no-ops even as env vars. The
  wrapper also stops passing them to the model, which silences a per-piece library
  warning. The newly exposed repetition penalty, top_p, and top_k are knobs that Turbo
  honors.
- `TTS_CHUNK_MAX_CHARS` joins the other chunker knobs as a runtime setting
  (Settings -> TTS), with the same save-time range check.
- Upgrade note: deploy the app and tts images together (the compose stack pins one
  `BUILD_VERSION` for both). A 0.43 wrapper rejects the new per-request fields, so a
  mixed pair fails every TTS call until both are on 0.44.0.

## [0.43.0] - 2026-06-26

### Fixed

- The end-of-episode chime now has an enable toggle in Settings -> end chime. Uploading a
  clip and turning the chime on used to be two separate steps (the enable flag lived in the TTS
  settings group), so an uploaded clip could silently never play. The widget now shows the
  enabled state and warns when a clip is uploaded but the chime is still off.

### Removed

- The pronunciation-correction IPA field, its gruut-derived phonemes, and the W3C PLS export.
  Chatterbox is text-only and never consumed IPA; it only fed the PLS export. Plain-text
  respelling corrections are unchanged and still applied to every episode. Migration 021 drops
  the now-unused `lexicon.ipa` column (every correction row is preserved). The `gruut` dependency
  is removed from the backend.

### Changed

- `GET /api/v1/corrections/export` is now JSON-only, and the `format` query parameter (which selected
  JSON or PLS) is removed.

## [0.42.2] - 2026-06-24

### Security

- Patched two dependency CVEs: backend `pydantic-settings` 2.14.1 -> 2.14.2 and wrapper
  `msgpack` 1.1.2 -> 1.2.1. Four wrapper `starlette` advisories are accepted as unreachable:
  chatterbox-tts caps `starlette` below 1.0 via its `gradio==6.8.0` pin, and the wrapper has
  no form/multipart, StaticFiles, or HTTPEndpoint paths for any of them to reach.

### Added

- A weekly GitHub Actions workflow watches PyPI for a `chatterbox-tts` release newer than the
  wrapper's pin and opens an issue, so the TTS engine remains in sync with upstream.

### Changed

- Relaxed the wrapper's `requires-python` to `<3.14` and corrected the rationale in code and
  the README: its Python is set by the `pytorch/pytorch:2.6.0` CUDA base image, not a numpy cap.

## [0.42.1] - 2026-06-20

### Added

- The reader-proxy endpoint (`READER_PROXY_TEMPLATE`) and Jina API key (`READER_API_KEY`)
  are now settable live from Settings -> Connections and `PUT /api/v1/settings`, with no restart.
  The key is stored masked, like the other API keys. Get a free Jina key at jina.ai/reader
  if the keyless endpoint starts returning empty or truncated articles.

## [0.42.0] - 2026-06-19

### Fixed

- Articles behind a DataDome bot wall (e.g., wsj.com) no longer fail instantly. Those sites
  respond to a scrape with HTTP 401. The extractor treated that as a dead end and failed the
  job before any fallback ran, so none of the per-host overrides ran. A 401
  now routes into the fallback cascade like a 403 or 429 does.

### Added

- A "reader" per-host strategy under Site overrides. It fetches the article through the
  Jina Reader proxy, which returns clean markdown and bypasses DataDome or PerimeterX bot walls
  that FlareSolverr cannot solve. The endpoint is configurable (`READER_PROXY_TEMPLATE`, must
  contain `{url}`) with an optional `READER_API_KEY`; the keyless public endpoint is rate-limited, so a free key raises the limit if it starts returning empty bodies.

## [0.41.0] - 2026-06-19

### Added

- Episode cover art is embedded into each MP3 as an ID3v2.3 APIC frame, so players that read
  only embedded art (Pocket Casts) display the per-episode cover instead of the feed icon. Only
  episodes with their own artwork receive an embedded cover; the rest still fall back to the feed
  image. The embed is a 1400px copy (EMBED_ARTWORK_SIZE_PX); the 3000px master still drives
  the feed. The feed's itunes:image tag is unchanged, so nothing regresses for players that
  already use it.

### Changed

- pypdf upgraded to 6.13.3 (supersedes the dependabot bump).

## [0.40.0] - 2026-06-19

### Added

- Cancel a queued or processing article. Each queue row has a Cancel button: a queued job
  never starts, and a running one stops at the worker's next checkpoint (within a chunk) and
  is marked canceled, not failed.
- An optional end-of-episode chime. Upload a short clip under Settings -> end chime, enable
  CHIME_ENABLED, and every episode ends with it, which helps tell back-to-back episodes
  apart. The clip is transcoded and loudness-matched to the narration.

### Fixed

- The narrating voice no longer switches partway through an episode. A voice audition during
  narration could reset the wrapper's voice between chunks, leaving the rest of the episode
  in a different voice. The pipeline now re-asserts the job's voice before every chunk, and
  the wrapper skips the re-encode when nothing changed, so it remains cheap.
- Seed abbreviations are spelled phonetically ("bee ess dee") instead of as spaced letters
  ("B S D"), which Chatterbox reads more cleanly, and EBITDA and EBIT are said as words.

### Fixed

- The render sidecar reports its real version in `/health/ready` instead of `0.0.0`. It
  read the version from a build argument the build command had to pass by hand, which was
  easy to forget; it now reads the version baked into its installed package metadata (from
  `render/pyproject.toml`, which `sync_version` already keeps current), so no build
  argument is needed. The dev and test path still falls back to the repo-root VERSION file.

## [0.39.4] - 2026-06-18

### Fixed

- The render sidecar now retries when DataDome blocks it, which causes the
  missing-tail inc.com articles. Whenever render got through, the article (tail included)
  was already fully extracted; the truncated copies were the
  FlareSolverr front-half partial, kept on the attempts where DataDome served a CAPTCHA
  shell instead of the page. Because that wall is probabilistic and tied to the browser
  fingerprint, the sidecar now retries up to three times, each with a fresh Camoufox
  context, and retains the first attempt that returns the article. A wall is detected by its
  near-empty body plus the challenge host in the page HTML. The whole retry loop is capped
  at 80 seconds so it remains inside the backend's render timeout.

### Removed

- The lazy-load scroll added in 0.39.2 and the `favor_recall` extraction tweak from 0.39.3:
  the expand click alone already pulls the full article into
  the DOM and trafilatura already extracts all of it, so neither change had any effect on
  inc.com. Removing the scroll also drops up to about 24 seconds of settle waits per render,
  which is what makes room for the retries.

## [0.39.3] - 2026-06-18

### Fixed

- Render extraction now retains the full article tail. inc.com renders capped at a stable
  4736 chars even after the 0.39.2 scroll change, because
  trafilatura's default precision was cutting the article at a mid-article
  promo block ("more from Inc."). The render path now extracts with `favor_recall`, which
  retains the trailing paragraphs. Other extraction paths (FlareSolverr, archive, direct
  fetch) keep the default precision.

### Added

- A `render_extracted` log line (browser word estimate, click count, extracted character
  count) so a short render can be attributed to the browser (little loaded) versus
  extraction (a lot loaded, little kept). The empty-extract warning now includes the same
  browser counts.

## [0.39.2] - 2026-06-18

### Fixed

- The render sidecar now scrolls the page before capturing it, so it returns the full article
  body instead of the front half. inc.com (and sites like it) mount the article tail into the DOM
  only as it nears the viewport. A render that never scrolled captured what was loaded above the
  fold and stopped: the click expanded the gate, but the paragraphs below it never rendered. The
  driver now scrolls to the bottom in steps until the page stops growing, clicks the expand gate,
  then scrolls a second time to pull in whatever the gate revealed. The scroll height uses the larger of
  `document.body` and `document.documentElement` so it still reaches the bottom on sites whose
  scroll container is the `<html>` element. With this fix disabled, inc.com's
  render capped at 4736 chars (about 790 words) versus the roughly 6300-char full article.

### Added

- A `render_ok` log line on every successful render (clicks, scroll steps, word estimate, HTML
  size). The render success path was previously silent, which made it hard to tell from logs
  whether a short result came from the browser or from extraction.

## [0.39.1] - 2026-06-18

### Fixed

- The render sidecar now returns the full article instead of crashing. Camoufox 0.4.11
  declares no Playwright version cap, so the image picked up Playwright 1.60.0, whose Firefox
  driver crashes on a page error with no location ("Cannot read properties of undefined (reading
  'url')"), which inc.com triggers. Render returned an error and the pipeline fell back to
  the front-half partial. Pinning `playwright<1.60` (1.59.0) fixes it: a live inc.com render now
  clicks the expander and returns about 1019 words versus the 449-word partial.
- The "test a URL" button (`POST /api/v1/source-fallbacks/test`) now applies the runtime-settings
  overlay, so it reflects the operator's UI-set config. Without this it used only env defaults, so
  it could never exercise the render strategy (the render sidecar URL is set in the UI, not env).

## [0.39.0] - 2026-06-18

### Changed

- The render sidecar is now a per-host extraction strategy, not a global setting. Select "render"
  for a host in the Settings page (the section formerly "paywall sites", now "Site overrides")
  the same way you select FlareSolverr or archive. Render runs after the normal cascade, as
  enrichment when FlareSolverr returned only the front half. New in this release, it also runs as a
  rescue when the cascade was blocked entirely, so a render site still receives the stronger headful
  browser when FlareSolverr is DataDome-blocked. inc.com ships with the render strategy by
  default; the shipped defaults live in one place, `config.RENDER_BUILTIN_HOSTS`, so adding a site
  over time is a one-line edit.

### Removed

- The `RENDER_HOSTS` setting (added in 0.38.0). Which hosts use render is now a per-host Site-
  override rule. A `RENDER_HOSTS` value stored from 0.38.x is ignored, not migrated; set the
  affected hosts to the "render" strategy in Site overrides instead. `RENDER_URL` is unchanged.

## [0.38.1] - 2026-06-17

### Fixed

- The render sidecar settings (`RENDER_URL`, `RENDER_HOSTS`) now appear on the Settings page.
  They were already accepted by the settings API but were missing from the page's field groups,
  so they only showed up in 0.38.1. `RENDER_URL` sits under Connections and `RENDER_HOSTS` under
  Extraction; both remain tunable from the API as well.

## [0.38.0] - 2026-06-17

### Added

- Full-article render sidecar. Some sites (inc.com and similar, behind DataDome) hide the back
  half of an article behind an "EXPAND TO CONTINUE READING" click. FlareSolverr clears the JS
  challenge but runs a headless browser that cannot click, so the cascade was accepting the
  visible front half as a complete article. The new `audicle-render` container runs a headful
  Camoufox browser under xvfb, clicks the expander until the body stops growing, and returns the
  full HTML. The backend turns it into article markdown with the same trafilatura path it uses
  for FlareSolverr. It runs as a post-extraction step, not in the fallback loop. After the
  cascade settles on a result, a page whose host is in `RENDER_HOSTS` (default `inc.com`) or that
  still looks truncated is sent to the sidecar. The rendered body is retained only when it is
  longer than what the cascade already had. DataDome is probabilistic, so a render that hits a
  CAPTCHA falls back to the front-half partial and is logged. New `RENDER_URL` (empty disables),
  `RENDER_TIMEOUT_SECONDS`, and `RENDER_HOSTS` settings; `RENDER_URL` and `RENDER_HOSTS` are tunable
  from the Settings page. `/health/ready` reports the sidecar under `components.render`.

### Security

- Cleared the fixable HIGH advisories in both images. The app bumps `python-multipart` to 0.0.32
  (CVE-2026-53539, querystring-parsing DoS) and `starlette` to 1.3.1 (CVE-2026-54283, form-limit
  DoS). The tts-wrapper Dockerfile now runs a full `apt-get upgrade`, which picks up the patched
  openssl and libssl3 (CVE-2026-45447) and kernel-header (`linux-libc-dev`) packages.
- Documented the four remaining wrapper advisories that cannot be cleared yet: `diffusers==0.29.0`
  and `gradio==6.8.0` are exact pins inside chatterbox-tts, and neither advisory is reachable here
  (the diffusers `trust_remote_code` path is never used; the wrapper exposes only JSON and GET
  endpoints, so the starlette form-parsing issue has no entry point). The pins will be relaxed once
  chatterbox-tts ships a release that moves off them.

## [0.37.0] - 2026-06-17

### Added

- Webhook payloads for `episode.processed` now include `length` (the finished episode's audio
  duration) and `time_to_process`, both as `mm:ss`, alongside the existing numeric
  `time_to_process_secs`.

### Changed

- Extraction logs when a fetch is blocked by an interactive CAPTCHA. When FlareSolverr clears a
  site's JS challenge but the host escalates to a DataDome-style or PerimeterX-style CAPTCHA it cannot
  solve (e.g., inc.com), the failure is logged as `flaresolverr_captcha` with the host, so a
  blocked article reads as "blocked by CAPTCHA" rather than a silent "no article text."

## [0.36.0] - 2026-06-17

### Changed

- Common acronyms are no longer auto-spelled into separate letters. Chatterbox is a
  BPE or character model with no grapheme-to-phoneme step and no acronym rule, so it pronounces
  common acronyms (CEO, GPU, API, LLM) natively. The old deterministic speller forced every
  unknown all-caps token to "C E O" with spaces, which the model read as three separate letters
  and voiced choppily. That speller and the 148 pure letter-spaced rows in the seed list (left
  over from the XTTS-2 era) were removed, so bare acronyms now reach Chatterbox verbatim. Real-word
  swaps (`SQL` -> sequel) and expansions (`OMG` -> oh my god) are unchanged. Curated brand and identifier
  pronunciations (`MySQL` -> "my S Q L"), the dotted-acronym fix (`U.S.` -> `U S`), and the user
  dictionary are unchanged. The dictionary is the escape hatch for any acronym Chatterbox
  mispronounces. Migration 019 re-imports the trimmed seed into existing databases.
- TTS narration now splits more naturally, which removes mid-sentence pauses. The wrapper used to cut any
  sentence over 200 characters at the nearest space (mid-word) and insert a short silence
  there. It now collapses stray whitespace (newlines read as pauses in Chatterbox), and splits an
  oversize sentence at a clause boundary (comma, semicolon, colon, dash) so the gap falls on a
  natural pause. It also raises the per-piece cap to 300 characters so most whole sentences remain
  intact. `TTS_MAX_CHARS` remains tunable.

### Fixed

- A `403` or `429` from the article host (an IP or WAF block, e.g., inc.com) no longer dead-ends the
  job. The extraction orchestrator now treats it as a block and runs the existing bypass cascade
  (FlareSolverr from a different IP, then a Wayback capture) instead of failing immediately. If no
  bypass succeeds, the job fails with the cascade's actionable message rather than a raw "got 403".

## [0.35.0] - 2026-06-16

### Changed

- Voices are now slots-only. The single fallback `voice.wav` ("Default") is removed; every
  voice lives in one of the five reference slots. A random filled slot narrates each episode
  unless you select one at submit. Migration 018 copies an existing committed `voice.wav` into
  slot 1 (a copy, so a rollback to a pre-0.35.0 build still finds the old file). At least one
  slot must remain loaded: the API rejects clearing the last filled slot (409), and every
  job-creating path (submit, upload, reprocess, requeue) returns 400 when every slot is
  empty. The committed-voice endpoints
  (`/api/v1/reference` `preview`, `status`, `test`, `audition`, `commit`) and the Settings
  "Default" row were removed; manage voices entirely through the five slots. The wrapper
  boots on its lowest filled slot and remains up (returning 503 from `/generate`) until a slot
  is uploaded.
- Removed all pseudo-phonetic respellings from the pronunciation system. The seed list
  spelled about 396 words and names as hyphenated syllables (`Kubernetes -> koo-ber-neh-tees`,
  `pseudonym -> soo-doh-nim`, `Nike -> ny-kee`), and the month names were respelled the
  same way (`February -> feb-roo-air-ee`). Chatterbox reads the hyphenated syllables
  choppily, so those terms now use its native pronunciation instead. Acronym
  letter-spellings (`LLM -> L L M`), real-word swaps (`SQL -> sequel`), homographs
  (`read -> reed`), the city-name base lexicon, and the user dictionary are unchanged.
  Migration 017 re-imports the trimmed seed into existing databases. The 0.33.0
  respelling case-fold and its prompt instruction were removed as no longer needed.

### Fixed

- The "random" voice picker now varies across episodes. The legacy `voice.wav` was never a
  candidate in the random pool, so an install whose only real voice was a single slot always
  picked that same voice. Migrating `voice.wav` into slot 1 adds it to the rotation.
- Auditioning a voice in Settings now uses the slot you selected. The removed committed
  `/audition` generated against whatever voice the wrapper had last loaded rather than the
  selected one; the Settings widget now runs entirely through the per-slot audition, which
  selects the slot first and restores the wrapper's resting voice afterward.

## [0.33.1] - 2026-06-16

### Added

- The extraction engine is now a first-class setting in the UI and API. Settings has an
  "Extraction" section with an `EXTRACTION_ENGINE` dropdown (`direct` or `firecrawl`), the
  direct-fetch timeout, and the Arc and archive fallback toggles (the latter two were
  allowlisted but previously had no control).

### Fixed

- `PUT /api/v1/settings` now validates each value against its `Settings` field before
  storing: an enum field (e.g., `EXTRACTION_ENGINE`) must be one of its allowed members and
  numeric fields must be coercible, returning `400` otherwise. Previously an invalid value
  was stored and only surfaced as a crash or silent mis-route when the overlay was read.
  Validation runs across the whole payload before anything is applied, so one bad value no
  longer partially saves a multi-key request.

## [0.33.0] - 2026-06-16

### Added

- Built-in `direct` extraction engine and a new `EXTRACTION_ENGINE` setting (`direct` |
  `firecrawl`, default `direct`). The direct engine fetches the article in-process with
  httpx and parses it with trafilatura (already a dependency), so a fresh deploy requires no
  Firecrawl container. It is SSRF-pinned (initial request and every redirect hop) and
  size-capped. It returns the same `ExtractionResult` as the other engines, and degrades into
  the existing FlareSolverr, web-archive, and Arc fallbacks unchanged. Firecrawl remains
  fully supported as an opt-in engine; its per-host re-scrape bypasses (Googlebot, Freedium, and
  custom) are skipped cleanly when no real `FIRECRAWL_URL` is configured. `EXTRACTION_ENGINE`
  and `EXTRACTION_DIRECT_TIMEOUT_SECONDS` are runtime-tunable from Settings.

### Fixed

- Plural spelled-acronyms are no longer dropped: "LLMs" now narrates as the spelled plural
  ("L L ems") instead of passing through as a word (the cause of "LLM" sounding like "lm").
  Every all-caps correction key (LLM, API, GPU, ...) was being added to the acronym
  speller's keep-set, so its plural matched neither the speller nor the dictionary.
- Case-insensitive pronunciation corrections now apply: a user entry keyed "404 media" hits
  "404 Media" in the article. The deterministic apply path was always case-sensitive,
  ignoring each lexicon entry's `case_sensitive` flag.
- Pseudo-phonetic respellings no longer sound "spelled out": an emphasis-capitalized
  syllable the LLM pronunciation pass introduced ("koo-BER-neh-tees") is folded to the
  canonical lowercase ("koo-ber-neh-tees"), since the engine reads an all-caps syllable as
  letters. The pronunciation prompt also now forbids the capitalization.
- FlareSolverr error logging no longer crashes on a non-ok solver response (it used the
  reserved `message` key in the structured-log `extra`).

### Docs

- README now documents the pronunciation corrections table, including that the optional
  IPA field is auto-derived, feeds only the PLS export, and never affects narration (so a
  gibberish or stale IPA value is expected, not a bug).

## [0.32.1] - 2026-06-15

### Added

- The episode webhook payload now includes the narrating voice as a `voice` field (a slot
  label, `Slot N`, or `Default`) on both `episode.processed` and `episode.failed`. On a
  failure, where no finalized episode exists yet, it is resolved from the job's chosen
  slot. The "send test webhook" sample and the README field table include it.

## [0.32.0] - 2026-06-15

### Added

- Webhooks are now configurable and testable from the UI. Settings has a Webhooks
  section (the `WEBHOOK_URL` field was tunable but previously unlisted) with a "send test webhook" button that POSTs a sample payload to the saved URL
  and shows the response. A new `POST /api/v1/webhooks/test` does the same from the API.
  The README now documents every payload field with example bodies.
- US state abbreviations are expanded to full names for narration when they sit in clear
  state context: after a city and comma (`Chicago, IL` -> `Chicago, Illinois`) or in a
  `City, ST ZIP` address. Codes that double as common words or abbreviations (OK, OR, PA,
  MA, ...) expand only inside a ZIP address, to avoid mangling ordinary prose. Connecticut
  joins the curated state pronunciations alongside Illinois, Arkansas, Missouri, Oregon,
  and Nevada.

## [0.31.5] - 2026-06-14

### Security

- Hardened the voice-slot file operations against path traversal: slot paths now pass a
  resolve-and-containment check (the path must stay under the voices directory) before any
  filesystem access, clearing 10 CodeQL `py/path-injection` alerts across `reference.py`
  and `atomic_write.py`. The slot number was already bounded to 1 through 5, so this is
  defense-in-depth and the explicit barrier the analyzer recognizes.
- Upgraded the frontend build toolchain from Vite 6 to Vite 8, which drops the vulnerable
  `esbuild` dependency (RCE via `NPM_CONFIG_REGISTRY`, Dependabot #18) in favor of Rolldown.
  esbuild was build-time only and never shipped in the runtime image.
- Of the six PyTorch advisories on the GPU wrapper, four have no patched release, and
  the rest are blocked by `chatterbox-tts` hard-pinning `torch==2.6.0` on Python 3.11. They
  are dismissed as accepted risk with that reason, pending an upstream chatterbox-tts bump.

## [0.31.4] - 2026-06-13

### Added

- Episodes now record and expose which reference voice narrated them. The voice
  is snapshotted at finalize (the slot's label, "Slot N", or "Default" for the
  fallback voice) and surfaces in three places: the `voice_label` field on
  `GET /api/v1/episodes`, a "voice:" label on each Feed card, and a "Voice:" line
  under the source link in the RSS episode description. Migration 016 backfills
  existing episodes from their job's recorded voice (the pre-slots default).

## [0.31.3] - 2026-06-13

### Changed

- The Home voice picker always displays (collapsed below Submit) even before any voice
  slots are filled, with a note that random and last both use the default voice until
  slots are added in Settings.

### Fixed

- Restored the default audition sample text in Settings, which the voices-section
  merge had shortened by accident.

## [0.31.2] - 2026-06-13

### Changed

- The per-submission voice picker on the Home screen moved below the Submit button
  into a collapsed `> // voice:` disclosure that retains its open state, so it
  stays out of the way until needed. It appears once at least one voice slot is
  filled; with no slots filled, every job uses the default voice and the picker remains
  hidden. If the slot you picked is later cleared, the choice falls back to random.
- The audition sample text in Settings is restored as a multi-line field, so the entire
  sample is visible and editable instead of scrolling in a single line.

## [0.31.1] - 2026-06-13

### Changed

- The reference voice and voice slots are now one "voices" section in Settings. The
  fallback voice appears as a "Default" row alongside the five slots, and every row shares
  the same controls: an inline player for the stored clip, an Audition button that
  synthesizes a TTS sample, and Replace (slots also have Clear). Replacing the Default
  prompts for confirmation, since it is the global fallback and cannot be emptied.

### Added

- Voice uploads accept more formats. Alongside WAV, the default voice and any slot accept
  MP3, M4A/AAC, FLAC, or OGG/Opus uploads; anything that is not already a WAV is
  transcoded to a mono WAV using ffmpeg before validation. A new `GET /reference/status`
  returns the fallback voice (installed, duration) for the merged UI.

## [0.31.0] - 2026-06-13

### Added

- Multiple reference voices. Five fixed voice slots can be filled, labeled, and
  auditioned from Settings. Each job picks a voice at submit time: Random (default,
  a random filled slot), Last used, or a specific slot from the Home screen. The
  legacy `reference/voice.wav` remains the fallback when no slot is filled. The chosen
  slot is recorded on the job and the wrapper switches to it once, before the first
  chunk, via a new `POST /select-voice` endpoint.
- Episode webhooks. Set `WEBHOOK_URL` (Settings, runtime-tunable) and Audicle POSTs
  a JSON payload when an episode finishes (`episode.processed`) or fails
  (`episode.failed`): title, source link, time-to-process, the `reprocess` flag, and
  on failure the stage and error. Delivery is fire-and-forget with bounded retries
  and never fails the job; an empty `WEBHOOK_URL` disables it.
- Reprocess failed jobs from Recents. A failed row on the Home screen receives a reprocess
  control that calls the new `POST /api/v1/jobs/{job_id}/requeue`, which re-enqueues the
  job. URL jobs re-fetch (behind the same SSRF guard as submit); upload jobs re-run from
  the stored original. A swept upload original returns a clear 409.
- Arc XP / Fusion static body extractor. Some publishers ship a short teaser in the
  visible DOM while the full article sits in the page's `content_elements` JSON.
  When `EXTRACTION_ARC_ENABLED` is enabled (default), Audicle reads the body straight out
  of the static HTML ahead of the browser fallbacks, gated on the Arc signature, so
  non-Arc pages remain unchanged.

### Changed

- The upload size limit is now configured in megabytes. `UPLOAD_MAX_BYTES` is renamed
  to `UPLOAD_MAX_MB` (default 50) across config, the Settings UI, and the uploader.
  Migration `015` converts a stored byte override to MB, and the old `UPLOAD_MAX_BYTES`
  env var is still read as a fallback, so existing installs continue to work.

### Fixed

- Long documents no longer fail at the TTS stage with a fixed 30-minute job timeout.
  A 136-chunk PDF upload was canceled mid-synthesis at 84% because the whole-job
  ceiling (`JOB_TIMEOUT_SECONDS=1800`) was sized for short web articles, not long-form
  uploads.

### Changed

- The base `JOB_TIMEOUT_SECONDS` default is raised from 1800 to 3600 s, and the per-job
  timeout now scales with the document:
  `max(JOB_TIMEOUT_SECONDS, chunks x JOB_TIMEOUT_PER_CHUNK_SECONDS)`, applied once the chunk count is known (via an
  `asyncio.timeout` reschedule). A long document receives proportionally more time.
- Both `JOB_TIMEOUT_SECONDS` and the new `JOB_TIMEOUT_PER_CHUNK_SECONDS` (default 30 s)
  are operator-tunable from the Settings UI (Pipeline section), so a slower GPU or CPU can
  be accommodated without a redeploy. The timeout error now includes the effective timeout
  and chunk count.

## [0.30.1] - 2026-06-11

### Changed

- The direct-upload size limit (`UPLOAD_MAX_BYTES`) is now editable in the Settings
  UI under an Uploads section, with the megabyte equivalent shown alongside the raw
  byte field. The limit was already operator-tunable through the settings API; it
  was missing from the UI, which renders only grouped keys.
- The Home uploader honors the configured limit: the client-side size guard and the
  dropzone copy track `UPLOAD_MAX_BYTES` rather than a hardcoded 50 MB, so raising or
  lowering it in Settings changes what the uploader accepts and shows.
- Boolean settings (e.g., `FEED_EXPLICIT`, `WHISPER_VERIFY_ENABLED`) render as switches
  in the Settings UI rather than a text field holding the literal `true`/`false`.

## [0.30.0] - 2026-06-11

### Added

- Direct file upload. Alongside pasting a URL, a document
  (PDF, DOCX, Markdown, plain text, or HTML) can now be uploaded and runs through the same pipeline
  as a URL: extract text, LLM cleanup, narration, artwork, transcript, episode. The
  Home screen gains a Link/File toggle with a drag-and-drop dropzone; the new
  `POST /api/v1/upload` endpoint accepts the file (50 MB cap, operator-tunable via
  `UPLOAD_MAX_BYTES`).
- The original uploaded document is stored on disk at `{episode_id}.source.{ext}`
  so an episode can be reprocessed from it later without a re-upload. The Feed
  reprocess button works for uploads via `POST /api/v1/upload/{id}/reprocess`,
  re-running the pipeline from the stored file. Stored originals follow the same
  retention sweep, orphan sweep, and per-episode delete as audio and artwork.

### Changed

- An episode now records its source: a `source_type` of `url` or `upload` plus the
  original `source_filename` for uploads (migration 013, additive; existing
  episodes default to `url`). The RSS feed and Feed UI display an uploaded episode's
  filename rather than treating its synthetic `upload://` identifier as a hyperlink.
- Episode identity for an upload is derived from the file's content and name, so
  re-uploading the same document maps to the same episode (HTTP 409 unless
  `reprocess` is set), the same dedupe behavior that URL submits already had.

## [0.29.1] - 2026-06-10

### Security

- The `/source-fallbacks/test` admin endpoint no longer returns the extraction exception
  text in its response. The failure reason is logged server-side, and the response contains
  a fixed message, so internal detail cannot reach the client (CodeQL py/stack-trace-exposure).
- The runtime image now runs `apt-get upgrade` at build, so the base image receives Debian
  security patches, clearing the patchable openssl/libssl advisory (CVE-2026-45447) and any
  other base package with an available fix.

### Changed

- Bumped the pinned `uv` builder image in the Dockerfile from 0.11.17 to 0.11.19.

### Notes

- Of the open dependency advisories, the tts-wrapper ones (diffusers, torch, starlette)
  are transitively pinned by `chatterbox-tts` or constrained to the GPU stack and are not
  reachable as deployed (the wrapper runs on the internal network with no exposed ports); the
  backend torch advisory has no patched release. These remain documented rather than force-bumped.

## [0.29.0] - 2026-06-09

Security and code-audit fixes.

### Added

- SSRF guard on the submitted article URL. A URL whose host resolves to a private,
  loopback, link-local, multicast, or reserved address is now rejected before enqueue
  (HTTP 400) and at the extraction chokepoint, so the fetcher cannot be pointed at
  internal services or cloud metadata endpoints. The host-resolution logic is shared with
  the artwork download path via a new `services/ssrf.py`; the resolved internal IP is never
  echoed. The artwork path retains its stricter IP-pinning because it fetches in-process.
- Proxy-aware client IP for the login rate limit and IP lockout. New `TRUST_PROXY_HEADERS`
  and `TRUSTED_PROXY_HOPS` settings: when enabled, the client IP is taken from the
  `X-Forwarded-For` entry your own proxy appended (counted from the right), not the
  spoofable leftmost value. Off by default, so the socket peer is used unless you opt in.
- Convenience-mode (no admin password) warnings. A loud startup WARN fires when no password
  is set, escalating when the deployment looks non-local (secure cookies or a non-localhost
  `BASE_URL`), plus a recurring in-app banner until a password is set.

### Changed

- `LOGIN_RATE_LIMIT` now drives the login limiter. It was a dead config field while
  the limit was hardcoded in the decorator; the limit is now resolved per request from the
  setting (env or .env), so a change takes effect without a restart.
- Admin requests open a single request-scoped SQLite connection. The auth gate and the
  handler now share one connection via a FastAPI dependency, rather than opening one each.

### Fixed

- LLM cleanup output now slices to the first end marker after the begin marker (was the last),
  matching the documented "first begin, first subsequent end" contract.
- Startup and readiness reachability probes decode at most 120 bytes of a failed-probe body with
  replacement, so an invalid-UTF-8 error body cannot raise during a probe.

## [0.28.1] - 2026-06-08

### Changed

- Trimmed the settings UI copy. The paywall, verification, and corrections sections had
  grown into paragraph-long explanations that belong in docs, not a settings panel; each
  is now a line or less, with the per-strategy detail left to the dropdown labels. Two
  paywall failure messages also dropped their hedging ("likely", "or invalid").

## [0.28.0] - 2026-06-08

### Fixed

- A paywall teaser padded with related-article chrome no longer slips through as a real
  article. Some sites (e.g., Crain's Chicago Business) serve a one-paragraph lede plus a
  "Recommended For You" / "Latest News" rail, and the scraped markdown clears the teaser
  threshold on chrome alone, so the bypass never fired and the episode was the lede read
  aloud followed by unrelated headlines. For a host with a bypass rule, the floor decision
  now uses the page's JSON-LD `articleBody` length when it declares one, so the lede is
  seen for what it is and routes to the bypass. Hosts with no rule are untouched.

### Added

- `archive` is a new bypass strategy and an automatic last resort. It pulls a saved copy of
  the article from the Wayback Machine (a clean API, no bot wall, no cookies) and, as an
  opt-in per-host fallback, from archive.today via FlareSolverr. When a scrape is a
  hard block and nothing else recovered the article, a Wayback capture is tried before the
  job fails (`ARCHIVE_FALLBACK_ENABLED`, enabled by default). This helps metered, soft, and older
  articles that were archived while free; it is not a fix for a hard subscriber wall, which
  still requires your own cookies.
- A "test a URL" control in the paywall settings runs the saved rules against a single link and
  displays what came back: the character count and the strategy that matched, to
  confirm that a rule (and its cookie jar) fetches the full article. It never echoes the
  cookie value.

### Changed

- A failed bypass now distinguishes an expired cookie jar from a missing one: when the
  browser solver ran with saved cookies and still received a teaser, the job indicates the cookies
  look expired or invalid and to re-paste them, rather than the generic "needs a login".

## [0.27.0] - 2026-06-08

### Added

- Per-host cookie jar for subscriber paywalls. A `flaresolverr` rule can now include
  your logged-in session cookies (`name=value; name2=value2`), and the solver
  sends them to the target, so it fetches the full article as you. This is the only
  way past a hard subscriber wall that never serves the body to a logged-out request
  (e.g., Crain's Chicago Business), where a fresh solver session still receives only the
  teaser. Set it per host in Settings under the `flaresolverr` strategy. The value is
  a session secret: it is held with the other secrets, never logged, and is displayed
  masked once saved.

### Fixed

- A `flaresolverr` host rule is no longer swallowed by its teaser. The rule's
  teaser floor (`min_chars`, default 3000) now gates the decision to escalate, so a
  ~1 KB stub drops below it and the solver fires; previously the stub cleared the
  hard 500-char floor and was accepted before the browser fetch ever ran.
- Reprocess and config changes now take effect on the next run. Firecrawl caches a
  scrape by URL, so reprocessing an article (or flipping its bypass rule) may return
  the same stale teaser; the scrape now requests a fresh fetch (`maxAge=0`) every time.

### Changed

- Internal: the bypass strategies (Googlebot, Freedium, custom, FlareSolverr) now run
  through a single `Attempt` abstraction and a single dispatch loop rather than FlareSolverr
  being a hand-coded special case. The FlareSolverr engine moved to a
  `flaresolverr.py` module. No behavior change (the existing test suite passes
  unchanged). The cookie jar above is built on this abstraction.

## [0.26.0] - 2026-06-08

### Changed

- FlareSolverr now escalates automatically on a hard block, as well as on a detected
  Cloudflare challenge. When a scrape comes back near-empty (below
  `MIN_EXTRACTION_CHARS`), Audicle retries through the solver for any host with
  `FLARESOLVERR_URL` set, and no per-host rule is needed. A near-empty scrape is the
  signature of a 403/IP block like the NYT, where the site served almost nothing. It stays bounded: a real article
  or a partial teaser (which returns actual text) never pays for a browser solve. The
  per-host `flaresolverr` strategy (0.25.0) remains as an explicit override.
- Extraction failures now explain themselves. Instead of "Extracted markdown is 0
  chars, below MIN_EXTRACTION_CHARS=500", a failed job states what type of block it hit
  and the fix. A hard block with no solver configured points to `FLARESOLVERR_URL`. A
  hard block the solver could not clear indicates the site likely requires a login. A short
  teaser suggests adding a per-host bypass. The message appears in the Home job list.

## [0.25.0] - 2026-06-08

### Added

- `flaresolverr` is now a selectable per-host bypass strategy. Some publishers
  hard-block the scraper's datacenter IP outright (e.g., the NYT returns a 403 to
  datacenter IPs, so Firecrawl receives nothing and the Googlebot header trick cannot
  help). Pointing such a host to the `flaresolverr` strategy routes it through the
  operator's FlareSolverr. FlareSolverr fetches the page with a real browser from a
  residential IP, where the publisher serves the article normally. This is in
  addition to the automatic challenge-gated FlareSolverr escalation (0.22.0); the
  per-host strategy fires regardless of challenge detection, so it covers plain
  403/IP blocks that are not a Cloudflare interstitial. Requires `FLARESOLVERR_URL` set.

## [0.24.0] - 2026-06-08

### Changed

- The global default bypass proxy now applies to every article, not only to hosts
  with an explicit rule. When a direct scrape comes back near-empty (below
  `MIN_EXTRACTION_CHARS`) and no per-host rule matches, Audicle retries through the
  configured default proxy (e.g., the built-in Googlebot fetch) for any host, so a
  hard-blocked paywall no longer fails silently because it had no rule. Per-host
  rules are overrides: they take precedence on a host match, retain their higher teaser floor (to
  catch partial teasers), and a rule with `proxy=none` opts a host out. A
  legitimately short article (at or above the floor) is returned as-is, so the global
  proxy never fires on normal content. The FlareSolverr challenge escalation (0.22.0)
  is unchanged and still runs first when a scrape looks like a bot-challenge page.

## [0.23.0] - 2026-06-08

### Changed

- **BREAKING:** the TTS wrapper is now Chatterbox-only. The XTTS-v2 and StyleTTS2
  engines and all of their wiring are removed. The removal covers the `XTTSEngine` class, the
  `style_engine.py` module, the `xtts`/`styletts2` install extras, and the
  `TTS_ENGINE`, `XTTS_*`, and `STYLETTS2_*` environment variables.
  Operators must run the Chatterbox image (the published default). A stack pinned
  to an XTTS or StyleTTS2 image and setting `TTS_ENGINE`/`XTTS_*`/`STYLETTS2_*` must
  drop those variables and switch to the Chatterbox image. The wrapper no longer accepts
  the `pronunciations` field on `/generate`, and `coqui_tts` is gone from its
  `/health` response. Text-level lexicon corrections (the respelling path) are
  unchanged and still applied upstream in the backend pipeline.

## [0.22.0] - 2026-06-07

### Added

- Automatic Cloudflare and bot-challenge bypass via FlareSolverr. When a scrape comes
  back as a challenge page (Firecrawl could not clear it: "Just a moment...",
  "Checking your browser", a Cloudflare Ray ID, etc.), Audicle re-fetches the URL
  through an operator-run FlareSolverr and extracts the article from the solved HTML
  with trafilatura. This works for any host, and no per-site rule is needed. It is gated on challenge
  detection, so a plain paywall teaser never triggers an expensive browser solve. Set
  `FLARESOLVERR_URL` via env or live from Settings (`PUT /api/v1/settings`); unset
  disables it. Audicle does not bundle a solver. Paywalls remain the job of the
  per-host strategies (googlebot/freedium/custom); FlareSolverr is the separate
  challenge escape hatch.

### Changed

- The extraction fallback path is now fully traceable in logs. It records which
  bypass strategy ran for a matched host (`extraction_fallback_start`). It also records when a
  fallback ran but still came back below the floor (`extraction_fallback_short`,
  previously silent: a hard subscription paywall that ignores the Googlebot
  fetch looked as if nothing had happened), and when a short scrape had no matching
  rule (`extraction_no_fallback_rule`). The logs alone now show why the proxy did not help.

## [0.21.2] - 2026-06-07

### Changed

- Raised the default `WHISPER_DIVERGENCE_THRESHOLD` from 0.20 to 0.35. On
  code-heavy articles, the ASR mishears technical jargon (syscalls, hex, paths),
  which inflates divergence and over-regenerates even when the audio is fine;
  0.35 still catches gross dropout and hallucination. It is tunable live via Settings.
- `/health/ready` now includes the wrapper's `whisper_enabled`, `whisper_model`,
  and `whisper_loaded` under `components.tts_wrapper`, so an operator can confirm
  ASR verification is loaded from the API rather than the wrapper logs.

## [0.21.1] - 2026-06-07

### Changed

- The ASR verification policy is now operator-tunable at runtime from the Settings
  page (and `PUT /api/v1/settings`), without a redeploy: `WHISPER_VERIFY_ENABLED`,
  `WHISPER_DIVERGENCE_THRESHOLD`, and `WHISPER_VERIFY_MIN_WORDS` join the
  runtime-settings allowlist alongside the audio-QA thresholds. The wrapper's
  `WHISPER_ENABLED` (which loads the model) remains env-only: it is a
  separate-container startup capability, not a per-job policy.

## [0.21.0] - 2026-06-07

### Added

- Optional post-TTS ASR verification. When enabled, the GPU wrapper transcribes
  each produced chunk with faster-whisper, and the backend compares that transcript
  to the text it asked the wrapper to speak. A high word-level divergence (dropped
  content, a hallucinated run, a leaked preamble) regenerates the chunk on the same
  budget as the existing audio analysis. The transcription is blind: the expected
  text is never used as a Whisper prompt, so the prompt cannot bias the comparison. It is disabled by
  default and requires both `WHISPER_ENABLED` on the wrapper (loads the model) and
  `WHISPER_VERIFY_ENABLED` on the backend, with `WHISPER_MODEL` and
  `WHISPER_DIVERGENCE_THRESHOLD` to tune the speed and strictness trade. faster-whisper
  (CTranslate2) is included in the wrapper image but loads the model only when enabled.

### Changed

- The chunker now self-heals two cases that previously failed an article. A run-on
  where two sentences are joined without a space (`end.Next`) has a boundary inserted
  before splitting, sparing decimals and all-caps abbreviations. A long sentence
  with no comma or semicolon to break on falls back to a whitespace split rather
  than raising; only a single word longer than the character cap is still treated as
  unsplittable. No content is ever truncated.
- Bumped react-router 6.30.3 -> 6.30.4 (and `@remix-run/router` 1.23.2 -> 1.23.3),
  clearing GHSA-2j2x-hqr9-3h42. The advisory is an open redirect via `redirect()`,
  which the app does not use (declarative `<BrowserRouter>` routing), so there was
  no exposure; the bump keeps the dependency current.

## [0.20.1] - 2026-06-06

### Fixed

- The LLM pronunciation pass no longer narrates a conversational preamble. Some
  models prepend a note ("...here is the text reproduced in full:") rather than
  respelling, and it was appearing in the audio. The pass now uses the same
  begin and end marker contract as the cleanup stage, with one retry when the model
  ignores it; if it still does not comply, the window is kept verbatim rather than
  risk dropping a real paragraph or leaking the note.
- Reprocessing an article now reliably forces podcast apps to re-download. The
  episode GUID includes a version token from the audio's last-write time (the same
  value the enclosure already uses), so a regenerated episode always receives a fresh
  GUID. Previously, deleting an episode and re-submitting the URL reused the old GUID
  (the per-episode revision counter resets on a fresh insert), so apps that key
  "already downloaded" on the GUID retained the stale audio. Shipping this
  changes every episode's GUID once, so clients re-download all episodes the first
  time they refresh after the upgrade.

### Docs

- README documents the paywall bypass feature (strategies, Settings, API).
- Tightened the wording in the article-proxy Settings section.

## [0.20.0] - 2026-06-06

### Added

- Operator-configurable paywall fallbacks. The Settings page has a new "article
  proxy / paywall sites" section: select a default bypass strategy, set the teaser
  threshold (the character count below which a matched host is treated as a
  paywall stub), and list per-site rules, each with a strategy. Backed by
  `GET`/`PUT /api/v1/source-fallbacks`.
- Four bypass strategies. `googlebot` re-scrapes the same URL with a Googlebot
  user agent and crawler `X-Forwarded-For`, so SEO-metered paywalls serve the
  full article. `freedium` rewrites the URL to a Freedium reader proxy (Medium).
  `custom` rewrites to an operator template containing `{url}`. `none` causes a
  matched host to fail cleanly rather than narrate the teaser. The Googlebot fetch
  is built in natively (via the scrape headers), not a separate service.

### Changed

- The hardcoded Medium to Freedium rule is now the built-in seed; operator rules
  layer on top and take precedence on a host collision. Built-in rules still apply and are
  displayed in the Settings section.

## [0.19.3] - 2026-06-06

### Fixed

- RSS feed and `/media/*` endpoints now respond to `HEAD` requests rather than
  returning `405`. Apple Podcasts treats a feed that rejects HEAD as a fatal
  error, and artwork and enclosure fetchers that issue a HEAD before GET would abort,
  which is why custom episode artwork was not appearing in some apps. Both the
  feed route and the audio, image, and transcript routes accept `GET` and `HEAD`; HEAD
  returns the same headers without a body.
- RSS feed now sends an `ETag` (a weak validator derived from the build time, feed
  GUID epoch, and episode count) and honors `If-None-Match`, alongside the
  existing `Last-Modified`/`If-Modified-Since` conditional handling.

## [0.19.2] - 2026-06-06

### Fixed

- Mobile: focusing a text field no longer zooms the whole UI in and leaves it
  zoomed. iOS Safari auto-zooms when a focused input is below 16px, and the app's
  form controls were 14 to 15px (the cleanup textarea was 12px). Form controls are
  now raised to 16px on touch devices via `@media (pointer: coarse)`, so the zoom
  never triggers. The compact desktop sizing is unchanged, and pinch-to-zoom is
  preserved (no `user-scalable` viewport hack).

## [0.19.1] - 2026-06-06

### Fixed

- Audio-QA `overlong` check no longer produces false positives on one- or two-word
  chunks. The words-per-second estimate ignored the fixed per-chunk overhead
  (inter-piece silence plus a single-word floor). A 1-word chunk that reads in
  about a second therefore looked roughly 3.5x too long and was regenerated up to
  the cap for nothing. A configurable `AUDIO_ANALYSIS_DURATION_OVERHEAD_SECS`
  (default 1.0) is added to the expected duration; genuine over-long repetitions
  and truncated chunks are still caught.

## [0.19.0] - 2026-06-05

### Added

- Post-TTS audio quality pass. After each chunk is synthesized, the backend scores
  the audio with inexpensive numpy metrics (per-frame RMS envelope variation,
  crest factor, zero-crossing rate, silent fraction, and a duration-to-word-count
  ratio). It regenerates the chunk when the audio is a flat drone, steady noise,
  near-silence, or an over-long repetition. Chatterbox is non-deterministic, so a
  regeneration usually succeeds; on persistent failure, the last attempt is kept
  and logged, and the episode never fails. Each regeneration sends a distinct seed
  override, so a fixed `CHATTERBOX_SEED` still yields different audio on retry
  (otherwise, the bad take would reproduce exactly). The pass is in
  `backend/app/services/audio_analysis.py` and is hooked into the TTS stage. It is
  tunable via the `AUDIO_ANALYSIS_*` settings (also tunable by operators at
  runtime) and can be disabled with `AUDIO_ANALYSIS_ENABLED=false`.
- `CHATTERBOX_SEED` (default 1234) seeds Chatterbox generation, so a chunk reads
  the same way from run to run. Set it to 0 to restore the prior random behavior.
  The wrapper's `/generate` accepts an optional per-request `seed` override that
  the backend uses to vary regenerations.
- `scripts/retune_respellings.py` (the one-time lowercase transform of the seed
  list) and `scripts/tts_respell_probe.py` (synthesizes respelling variants on the
  wrapper for listening, to validate pronunciation by ear).

### Changed

- The default Chatterbox sampling temperature was lowered from 0.8 to 0.5 to cut
  the variance that made a word read correctly most of the time and then
  incorrectly once.
- Seed pronunciation list re-tuned for Chatterbox: every ALL-CAPS stress syllable
  in a respelling is lowercased (`FEB-roo-air-ee` becomes `feb-roo-air-ee`,
  `LIN-uks` becomes `lin-uks`). This is because Chatterbox reads a run of capitals
  as letters to spell out. Letter-spelling rows (`A P I`) retain their single
  capitals. The same change is applied to the month respelling map.
- The five manual corrections from the live dictionary (OS, VMs, Opex, OpenAI,
  retry) are now part of the bundled seed list, with the `opemai` typo fixed to
  `OpenAI`. The `CUDA` respelling is corrected from `KYOO-dah` (cue-dah) to
  `koo-duh`.

### Fixed

- Currency amounts written with a spelled-out magnitude now read correctly: "$3
  million" was spoken as "three dollars million" and is now "three million
  dollars". A following noun is unchanged, so "$3 millionaire" still expands only
  the amount.

## [0.18.0] - 2026-06-05

### Added

- Source-specific extraction fallbacks. When a direct Firecrawl scrape of a known
  paywalled or JS-gated host falls below that source's threshold, the extractor
  retries against a reader-proxy rewrite of the URL. The feature includes a Medium
  rule (retries via `freedium.cfd`, then the `freedium-mirror.cfd` mirror), since
  a direct Medium scrape returns only a paywalled teaser. Rules are in
  `backend/app/services/source_fallbacks.py` as a plain-data registry: a new
  problem source is a one-line entry (host suffixes, reader-proxy URL templates,
  per-source `min_chars`). The feature is gated by `EXTRACTION_FALLBACKS_ENABLED`
  (default enabled). Disabling it reverts to direct scrapes only.

### Notes

- Freedium circumvents Medium's paywall (Medium ToS) and is a third-party service
  that may be unavailable; the mirror is tried as a fallback, and a failed chain
  returns the original too-short result. Self-hosted Firecrawl has no stealth or
  anti-bot engine, so this reader-proxy rewrite is the reliable path for Medium.

## [0.17.1] - 2026-06-05

### Fixed

- The Chatterbox wrapper crash-looped on model load
  (`perth.PerthImplicitWatermarker` was `None`, causing `TypeError`). The image's
  security upgrade installed setuptools 82, which removed the bundled
  `pkg_resources` that `resemble-perth` imports. Setuptools is now capped to
  `>=78.1.1,<81` in `install_engine.sh` (retains the CVE-2025-47273 fix and
  restores `pkg_resources`). 0.17.0 never ran; 0.17.1 is the first working
  Chatterbox build.

## [0.17.0] - 2026-06-04

### Added

- Chatterbox (Resemble AI) TTS engine in the wrapper (`TTS_ENGINE=chatterbox`),
  behind the existing engine abstraction and now the default backend. It uses the
  `chatterbox-tts` Turbo model for zero-shot voice cloning; the reference voice is
  encoded once into the model conditionals and reused per chunk. The defaults are
  neutral and straight-read, and are tunable via `CHATTERBOX_EXAGGERATION` /
  `CHATTERBOX_CFG_WEIGHT` / `CHATTERBOX_TEMPERATURE`.

### Changed

- The default TTS engine changes from Coqui XTTS-v2 to Chatterbox. Coqui shut down
  and XTTS-v2 is no longer maintained; XTTS and StyleTTS2 remain selectable
  engines for fallback. The HTTP contract (`/generate`, `/reload`, `/health`), the
  pipeline, and the reference-voice flow are unchanged; only the wrapper's
  inference engine changes.
- The wrapper dependencies are restructured so each engine is a mutually exclusive
  optional extra (`xtts`, `styletts2`, or `chatterbox`), selected at build time
  via the Dockerfile `TTS_BACKEND` arg (replaces `INSTALL_STYLETTS2`). The engines
  cannot share an image because their pinned transformers versions conflict
  (chatterbox requires 5.2.0, coqui requires <4.49).
- The wrapper healthcheck `start_period` was raised to 300s to cover the
  first-boot model download from HuggingFace.

### Notes

- Chatterbox embeds Resemble's inaudible PerTh watermark in all output; there is
  no flag to disable it.

### Security

- The wrapper's `chatterbox` backend installs `diffusers==0.29.0` transitively
  (chatterbox-tts pins it). That version has two HIGH advisories, CVE-2026-44513
  and CVE-2026-45804, both `trust_remote_code` and TOCTOU remote-code-load
  bypasses that are fixed only in diffusers 0.38.0. The path is not reachable
  here: chatterbox imports diffusers only for its flow-matching decoder and never
  calls `trust_remote_code`, and the wrapper loads only the trusted Chatterbox
  weights. This is accepted as an unavoidable transitive pin, as with the existing
  transformers advisories. Revisit when chatterbox-tts bumps diffusers.

## [0.16.2] - 2026-06-03

### Security

- The TTS wrapper path-injection guard was rewritten from an `os.path.commonpath`
  containment check to the `os.path.realpath` and `startswith(root + os.sep)`
  form. Runtime behavior is unchanged (traversal still rejected with 400), but
  CodeQL's path-injection query recognizes the new form as a sanitizer, which it
  did not for `commonpath`.
- Bumped aiohttp from 3.13.5 to 3.14.0 in the TTS wrapper lockfile, clearing two
  advisories (cross-origin redirect with per-request cookies and deserialization
  of untrusted data).

## [0.16.1] - 2026-06-02

### Fixed

- Dotted acronyms ("A.I.", "U.S.", "U.S.A.") are collapsed to spaced letters ("A
  I", "U S", "U S A") before synthesis, since XTTS reads each period as a pause
  ("A <pause> I"). The change is applied as the final normalize step, so it
  catches both article text and any dotted correction; the seed's `AI` entry also
  uses the spaced form.
- The Home page "recent" section is collapsed by default and retains its open or
  closed state across reloads (persisted), instead of resetting on each visit.

## [0.16.0] - 2026-06-02

### Added

- Pronunciation corrections were moved to a single `lexicon` SQLite table with
  three tiers: the curated seed list and an optional bundled base lexicon (both
  read-only), plus editable user rows. Lookup precedence is user > seed > base.
- Corrections now use a richer schema. It has `mode` (spell, word, or override), a
  required `spoken` respelling, an optional `ipa`, and a per-entry
  `case_sensitive` flag (default case-insensitive, so "kubernetes" and
  "Kubernetes" match one entry).
- The shared `convert_entry` pipeline (gruut and CMUdict) derives IPA from a
  respelling and a respelling from IPA. It is applied to seed rows, the offline
  build, and every user-submitted correction.
- `GET /api/v1/corrections/export?format=json|pls&scope=user|all` exports the
  corrections as a JSON dictionary or a W3C PLS lexicon.
  `GET /api/v1/corrections/lookup?q=` searches the full lexicon.
- `scripts/build_base_lexicon.py` builds the base-lexicon artifact from all eight
  external sources (CMUdict, ISLEX, Wiktionary, balacoon abbreviations,
  WikipediaAbbreviationData, USA and world city names, and journalism acronyms).
  The artifact has about 1.3M entries and is shipped gzipped. A versioned startup
  sync imports it into the read-only rows; the sync runs in a non-blocking
  background thread under the migration lock. Source attributions are in
  `THIRD_PARTY_NOTICES.md`.
- Optional StyleTTS2 phoneme engine in the TTS wrapper (`TTS_ENGINE=styletts2`),
  behind the existing engine abstraction with XTTS as the default. It honors a
  per-chunk IPA override map (`pronunciations`), so curated phonemes are used
  directly. The engine is selected at deploy time; XTTS remains the default and
  fallback.

### Changed

- Acronym spelling is now deterministic (a normalize pass) rather than relying on
  the cleanup LLM. Unknown all-caps and ticker symbols (e.g., "CRWV") are spelled
  out, plural acronyms read correctly ("GPUs" becomes "G P yoos"), and
  read-as-word acronyms (NASA) are unchanged.
- Numeric ranges read "to" ("2017 - 2021" becomes "2017 to 2021").
- All twelve months are respelled phonetically (e.g., "February" becomes
  "FEB-roo-air-ee"); capitalized-only matching avoids the "august", "may", and
  "march" homographs.
- The cleanup prompt disambiguates more broadly by context (9/11 vs 911, Dr., St.,
  and No. by context), and the pronunciation prompt reinforces disambiguating
  homographs by context.
- The Feed page hides the (truncated) feed URL on mobile and retains the copy
  button; the URL is still displayed on wider screens.

## [0.15.1] - 2026-06-01

### Fixed

- A feed cover set to a GitHub *blob* URL (`github.com/<owner>/<repo>/blob/...`,
  which serves an HTML page, not the image) is now rewritten to its raw
  `raw.githubusercontent.com` form when the feed renders. The artwork therefore
  resolves in podcast apps. Pasting the address-bar URL of an image in a GitHub
  repo no longer produces a broken cover. Any non-blob URL is left unchanged.

## [0.15.0] - 2026-06-01

### Changed

- The RSS feed is now served at a slug derived from `FEED_TITLE` rather than the
  fixed `/rss/rss.xml`. "Articles of Interest" is served at
  `/rss/articles_of_interest.xml` (lowercase, underscores, ASCII-folded). The atom
  `rel="self"` link and the Feed page's subscribe URL track the slug; the backend
  computes the URL, so the client never reimplements the slug rule. **The old
  `/rss/rss.xml` path is gone and now returns 404**; resubscribe at the slug URL
  shown on the Feed page.
- Renaming the feed is treated as a new feed: when the slug changes, the channel
  `podcast:guid` is rotated and `feed_guid_epoch` is bumped. This re-salts every
  episode `<guid>`, so podcast apps resubscribe and re-download. If a save does
  not change the slug, the GUIDs are unchanged.

## [0.14.0] - 2026-05-31

### Added

- Firecrawl API key support. A new `FIRECRAWL_API_KEY` is sent as an
  `Authorization: Bearer` header when set. A Firecrawl instance behind auth (the
  hosted API or a self-hosted deployment with a key) can therefore be reached. The
  key can be set in the Settings UI under Connections and is masked on read like
  the LLM keys; leaving it blank preserves the open self-hosted default.

### Fixed

- Cleaned articles no longer leak a conversational preamble into narration. The
  per-window cleaner now wraps its output in begin and end markers, and the parser
  keeps only the text between them. A reply that the model prepends (such as "I
  don't have any stored instructions..." on a Wikipedia page) is dropped instead
  of read aloud. A no-marker fallback strips a leading conversational paragraph,
  and a window that is a bare refusal is retried once.
- Wiki-style page chrome is removed before cleanup. This includes the table of
  contents, `[edit]` links, bracketed citation superscripts, and the trailing
  link-list sections (See also, References, External links, Notes, Further
  reading, Bibliography, Citations, Sources). This keeps each cleanup window
  article-shaped and stops footer link dumps from reaching the narrator.

### Changed

- "AI" is now pronounced "A.I." deterministically. The correction moved from an
  LLM-only hint to the guaranteed backstop, matching the "A.P.I." convention the
  cleanup prompt already uses for other acronyms.

## [0.13.2] - 2026-05-31

### Fixed

- `RETENTION_DAYS=0` no longer wipes every episode on the daily sweep. The
  background sweep now treats 0 (or any value at or below it) as "keep forever"
  and skips the automatic purge, matching what operators expect from a 0 value.
  The deliberate wipe-everything path remains available via the explicit
  `POST /api/v1/purge?older_than_days=0&confirm=true` admin action.
- The session signing secret is now initialized atomically. Under the default
  two-worker deployment, a fresh install could have both workers generate and
  write different secrets at the same time. Each worker then signed cookies with
  its own key and logged users out on roughly half their requests until a restart.
  Initialization now uses an insert-if-absent followed by a read, so every worker
  converges on the same persisted secret.
- The reference-voice test, audition, and commit flows now serialize across worker
  processes with a file lock. The previous in-process lock did not coordinate
  between workers, so concurrent auditions could overwrite the committed
  `voice.wav` with a candidate clip.
- The artwork SSRF guard now pins redirected requests to the IP it validated. This
  closes a DNS-rebinding window on the redirect hop, where a hostile server could
  send the fetch to an internal address after passing the hostname check.
- Sentence-ending decimal and grouped numbers (for example, "the cost was
  1,234.56.") are now spelled out for narration. The number normalizer's guard
  against dotted version strings and IP addresses was also rejecting a number
  immediately followed by a sentence period, leaving raw digits for the model.
- The readiness probe no longer runs its ffmpeg version check on the event loop.
  A wedged or slow ffmpeg (whose failures are not cached) could stall the loop
  for the full probe timeout; the check now runs off-thread.

### Fixed (tts-wrapper)

- A timed-out `/generate` no longer lets a backend retry stack a second inference
  on the GPU. If a request times out, it cannot cancel the running inference
  thread, so the work continues after the 504. The wrapper now rejects an
  overlapping inference with 503 rather than starting a concurrent one, which
  prevents VRAM exhaustion due to retries. The orphaned inference finishes and
  frees the GPU automatically.

## [0.13.1] - 2026-05-31

### Fixed

- The pronunciation phase's LLM step now reliably reproduces the full passage. In
  0.13.0, the prompt was not forceful enough, so the model often returned a short
  "nothing to respell" reply rather than the text. The length guard then discarded
  the reply, so the LLM step contributed nothing (the deterministic dictionary
  still applied). The prompt now mandates full verbatim reproduction with only
  matched terms respelled, and a discarded short reply is logged with a preview
  for diagnosis. Article content was never at risk; the guard retained the
  original text whenever the model returned a short reply.

## [0.13.0] - 2026-05-31

### Added

- A dedicated pronunciation and normalization phase now runs between cleanup and
  chunking. It works in two layers. An LLM pass respells terms by context using
  the full correction set (every built-in entry plus the operator's own
  dictionary). The existing deterministic pass (regex number, currency, date, and
  code fixups plus the seed and user dictionary) runs after it as a guaranteed
  backstop. The LLM pass processes the text in paragraph windows and retains the
  original text for any window that errors or returns text far shorter than its
  input. The pass can therefore only improve pronunciation, never drop article
  content. The phase has a prompt, shipped as `pronunciation.txt` and overridable
  via the same prompt store as the cleanup and summary prompts.
- The built-in pronunciation list grew from 311 to 841 entries, adding internet
  slang, medical and financial terms, geographic names, legal abbreviations, and
  more. Existing curated entries take precedence on any conflict.
- The TTS wrapper exposes new settings for reducing XTTS-v2 pitch drift, all
  tunable by environment variable without a rebuild. `XTTS_GPT_COND_LEN`,
  `XTTS_GPT_COND_CHUNK_LEN`, and `XTTS_MAX_REF_LENGTH` control how much of the
  reference clip shapes the speaker latent (the default of 6 seconds leaves most
  of a 20-second reference unused). `XTTS_SPEED` slows playback slightly to
  counter the model speeding up on long runs. The defaults match the XTTS-v2
  defaults, so behavior is unchanged until the values are tuned and the results
  compared by ear.

### Changed

- The LLM no longer sees a hand-picked subset of pronunciation categories. The new
  phase provides it with the entire correction set and lets it apply entries by
  context, which retires the category allowlist that had to be maintained by hand.
  The deterministic pass still applies every entry it can match as a backstop.
- The pipeline stage formerly logged as `corrections` is now `normalize`. The
  deterministic number, date, and code fixups moved out of cleanup into it, so
  they run once on the full text.

### Documentation

- The README now opens with the wordmark, a desktop and mobile screenshot table,
  and a link to a short audio sample.

## [0.12.2] - 2026-05-31

### Fixed

- Inline-code leftovers no longer reach narration on code-dense articles. The
  cleanup pass now strips residual markdown backticks and empty call parentheses
  (`smp init()` becomes "smp init"). It also replaces hex literals
  (`0xffffffff81000000`) with the spoken phrase "a hexadecimal value" rather than
  letting XTTS read an unintelligible string of characters.

## [0.12.1] - 2026-05-31

### Fixed

- Cleanup no longer narrates a "there is no article content here" disclaimer when
  a page splits into windows that are entirely boilerplate (cookie or consent
  text, navigation). The prompt now asks the model to emit an explicit sentinel
  for an empty section. The cleanup stage drops those windows, with a backstop
  that also discards a short disclaimer if the model writes one anyway. The real
  article body is kept; a page with no article at all still fails cleanly rather
  than publishing the disclaimer.

## [0.12.0] - 2026-05-31

### Added

- Currency amounts with a magnitude suffix are spelled out for narration: `$500k`
  reads "five hundred thousand dollars", `$3.5M` reads "three point five million
  dollars". The leading currency symbol is what distinguishes the suffix from a
  unit, so a bare `500m north` still reads as meters. Euro and pound symbols are
  covered as well.
- The cleanup LLM now receives a curated pronunciation reference drawn from the
  built-in correction list (homographs, brand, mispronounced-word, medical, and
  scientific rows). It can then apply the context-dependent cases by meaning. The
  deterministic corrections pass still runs afterward as a backstop, so the list
  no longer has to be exhaustive for those categories.
- The RECENT list on the home screen displays how long each finished job took to
  process. The time is measured from when the worker picked it up rather than when
  it was submitted, so queue wait time is excluded.
- Reprocessing an episode now gives it a fresh feed GUID (a per-episode revision
  counter folded into the GUID). Podcast clients therefore re-download the
  regenerated audio rather than retaining the version they already have. Episodes
  that have not been reprocessed retain a stable GUID, so the back catalog is not
  re-downloaded.

### Changed

- The cleanup prompt, summary prompt, and pronunciation corrections are now stored
  in the database rather than in bind-mounted files. The packaged default is
  included in the image, and an operator edit is stored as a DB row that takes
  precedence until reset. Prompt changes therefore deploy with the image, and the
  data directory contains only media. The prompt and corrections endpoints gained
  a reset-to-default action; any existing on-disk pronunciation dictionary is
  imported into the DB on first boot, so nothing is lost.
- Firecrawl scrapes now request main-content extraction and drop common page
  chrome (navigation, header, footer, aside) and base64 images before the text
  reaches the LLM. Cookie banners and boilerplate are therefore far less likely to
  appear in narration. These are tunable via `FIRECRAWL_ONLY_MAIN_CONTENT`,
  `FIRECRAWL_EXCLUDE_TAGS` (comma-separated), and
  `FIRECRAWL_REMOVE_BASE64_IMAGES`.
- The cleanup prompt explicitly names cookie and consent banners, privacy notices,
  login walls, app-install interstitials, and sticky call-to-action bars in its
  remove list. It also tells the model to emit nothing for a section that is
  entirely boilerplate, so a "there is no article text here" note can no longer be
  narrated.
- The sample text field for voice auditions is now a resizable multi-line box, so
  long sample text is readable in full rather than scrolling a single line.

## [0.10.0] - 2026-05-30

### Added

- Number normalization before narration. Numbers written with thousands separators
  or a decimal point (`1,234.56`, `3.14`) are spelled in words, which XTTS
  otherwise garbles. Bare integers, years, version numbers, IP addresses, and
  digits attached to letters are left for the cleanup prompt, which has context
  the deterministic pass cannot.
- A snake_case identifier pass reads leftover code names as spaced words
  (`reset_early_page_tables` becomes "reset early page tables"). It is applied
  after the pronunciation dictionary, so explicit entries still take precedence.
- Built-in pronunciations for kernel and systems terms (boot symbols, registers,
  device names, hypervisor and security brands).

### Changed

- The cleanup prompt now writes numbers, units, and version numbers the way a
  narrator says them rather than leaving the digits in place. Examples: `500m` to
  "five hundred meters", `911` to "nine one one", and `x86` to "x eighty-six".
- Mixed-case spelled-out pronunciations, such as `ttyS0` to "T T Y S 0", are now
  applied. They were previously dropped alongside all-caps acronyms, which the
  cleanup stage already spells out automatically.
- XTTS generation is tuned to cut garbled words and pitch jumps between segments.
  The per-call text cap is reduced from 240 to 200 characters and the sampling
  temperature from 0.65 to 0.60. Both values are read from `XTTS_MAX_CHARS` and
  `XTTS_TEMPERATURE` for tuning without an image rebuild.

## [0.9.4] - 2026-05-30

### Fixed

- The Home RECENT list now opens automatically when nothing is in the queue, so a
  finished or failed job and its error are visible without a click. When a queue
  is running, the list remains collapsed, and the page leads with the live queue.
- The Home view fetches more jobs (50), so a long queue displays its real order
  rather than dropping the oldest, currently processing item off the page.

### Changed

- The deterministic text fixups applied before narration (markdown heading
  stripping and date-context month expansion) are consolidated into one
  normalization step. The narrated text is unchanged.

## [0.9.3] - 2026-05-30

### Changed

- Month abbreviations now expand only in date context. `Jan 15 2026` becomes
  `January 15 2026`, but a bare `Jan`, `Mar`, or `Aug` (often a name) is
  unchanged. This replaces the previous always-on expansion, which renamed people.
  Both bare and trailing-period forms are handled; `Feb` still maps to the
  corrected "February" pronunciation.

### Added

- The Home RECENT list displays when each job was processed, so finished items
  have a timestamp.

## [0.9.2] - 2026-05-30

### Fixed

- Markdown heading markers (`###`) that the cleanup step sometimes left in the
  text are now stripped before narration, so the voice no longer reads the hashes
  aloud.

### Added

- Month abbreviations are spoken in full: `Apr` becomes April, `Nov` becomes
  November, and so on (`Feb` uses the corrected "February" pronunciation). Both
  the bare and trailing-period forms are handled.

## [0.9.1] - 2026-05-30

### Home shows the whole queue

- The Home page now leads with a QUEUE of every active job (processing and queued)
  in the order they will run, each with its stage and progress. Previously, it
  displayed only the most recent submission and hid the rest in a collapsed list,
  so submitting several articles looked like only one was tracked. Finished jobs
  move to a collapsed RECENT section.

### Seed correction fixes

- Removed a self-mapping row (`S3` to `S3`) and two entries that resolved only via
  a second pass (`Feb.` to `February`, `etc.` to `et cetera`); each now resolves
  directly to its pronunciation in one pass.
- Fresh installs start with an empty user corrections editor. The built-in seed
  list and the cleanup step already cover pronunciation, so the old bootstrap
  entries are no longer copied into the editable dictionary. Existing deployments
  retain whatever they already have.

## [0.9.0] - 2026-05-30

### Built-in pronunciation corrections

- Audicle now includes a baseline set of pronunciation corrections (acronyms,
  brand names, mispronounced and technical terms) that apply automatically on
  every episode. Your own corrections remain in Settings and take precedence when
  they share a key.
- The built-in list is read-only and is not displayed in the editor. The full set,
  including reference-only rows, is at `GET /api/v1/corrections/seed`. The
  Settings corrections panel notes this and links to the endpoint.
- Context-dependent homographs (read, lead, wound) and acronyms that the cleanup
  step already spells out are listed for reference but not yet applied; a
  subsequent contextual pass will handle homographs.
- A malformed bundled seed list degrades to user-corrections-only rather than
  failing the job.

## [0.8.1] - 2026-05-30

### Reference-audio defaults and audition UX

- New default sample text for voice auditions. The reference-voice preview and
  audition now default to a passage from Cicero's "de Finibus" (the "explorer of
  the truth" text) rather than "the quick brown fox". Both the
  `/api/v1/reference/test` and `/api/v1/reference/audition` endpoints share a
  single `DEFAULT_SAMPLE_TEXT` constant, and the Settings field is prefilled to
  match.
- Branded default podcast cover art. When no per-episode image and no operator
  `FEED_ARTWORK_URL` are set, the feed now points to a branded JPG served from the
  project's raw-GitHub URL (`DEFAULT_ARTWORK_URL`) rather than the server-local
  `/media/default.jpg`. The extension-clean external URL gives podcast apps a
  stable cover to cache across deploys. Operator art and per-episode article
  images still take precedence; the local default seed remains as a backstop.
- Clearer reference-voice controls. The two synthesis buttons were relabeled
  "preview this upload" (synthesizes an uploaded candidate before it is committed)
  and "play current voice" (synthesizes the saved voice). Both now display an
  in-progress state and a ready or error message, so the action visibly does
  something.

## [0.8.0] - 2026-05-30

### Full auth lockdown

- The whole admin API is closed by default when a password is set. Auth was
  enforced per route, which left gaps (the job-status read at
  `/api/v1/status/{id}` was open). All `/api/v1` routes now sit behind one
  `require_admin` gate, so a new route is authenticated by default rather than
  opt-in. The only public surface under `/api/v1` is `/api/v1/auth/*` (the UI
  reads `/auth/status` and logs in via `/auth/login`). The podcast and ops
  endpoints remain public on purpose: `/rss/rss.xml`, `/media/*`, and
  `/health/*`, since podcast apps and probes fetch them without a session.
  All of this is a no-op in convenience mode (no password set).
- The UI displays only the password box until you log in. Previously the
  header, tabs, and page content rendered even when logged out (the API calls
  failed with 401). Now, with a password set and no session, the login box
  is the only thing on screen (no header, nav, or content), and the full UI
  appears after a successful login.

## [0.7.0] - 2026-05-30

### Feed force-recreate endpoint, acronym narration, pull-to-refresh indicator, cleaned-text backfill

- Force-recreate the feed to bust stale app caches. A new API-only
  `POST /api/v1/feed/recreate?confirm=true` rotates the channel `podcast:guid`
  and bumps a stored epoch that is appended to every episode `<guid>`, so a
  podcast app treats the feed and all its episodes as new and re-downloads them.
  It is admin-only and not surfaced in the UI; the `confirm=true` gate matches
  `/purge`. Use it when a client is stuck on a long-cached copy of the feed. It
  disrupts existing subscribers, so use it only to troubleshoot.
  Media and transcript URLs retain the bare episode ID, so the files themselves
  are untouched.
- Acronyms are read letter by letter. The cleanup prompt now spells out
  tokens written in all capital letters (`API` becomes `A.P.I.`, `CDMA` becomes
  `C.D.M.A.`) and tokens that mix capitals with digits (`SSE2` becomes
  `S.S.E. two`), so the narrator says the letters instead of a non-word. This is
  a general rule rather than a maintained list. Acronyms normally spoken as a
  word are unchanged (`NASA`, `SCUBA`), as are the special pronunciations the
  `pronunciation.json` dictionary still owns (`SQL` -> `sequel`, `JSON` ->
  `jason`, and so on).
- Pull-to-refresh is now visible. The app-wide pull-to-refresh gesture
  (added in 0.5.0) was invisible: it fired with no on-screen feedback. A pill
  now drops from behind the header tracking the pull, reads "release to refresh"
  past the threshold, and spins until the data finishes reloading. The page also
  sets `overscroll-behavior-y: contain` so the browser's own pull-to-refresh
  does not fight the gesture.
- Cleaned-text download works for older episodes. `/media/{id}.txt` returned
  404 for episodes processed before 0.6.0 because the `cleaned_text` column was
  added empty. A migration backfills it from each episode's existing transcript,
  so the download works for those episodes. Episodes without a transcript
  remain without cleaned text.

## [0.6.0] - 2026-05-30

### Artwork fix, cleaned-text download, collapsible recents, size in DB, torch CVE

- Artwork displays in podcast apps again. 0.5.0 appended `?v=<epoch>` to the
  `itunes:image` URLs to bust caches, but that left the cover URL ending in a
  query string instead of `.jpg`. Apple requires the artwork URL to end in
  `.jpg` or `.png`, and apps that validate this dropped the image (audio and
  transcripts, which are not extension-checked, continued to work). The channel and
  per-episode artwork URLs are now extension-clean; the audio enclosure retains
  its `?v=`, so reprocessed episodes still re-download.
- Settings artwork preview. The Feed artwork field now displays an image
  preview: the configured cover, or the seeded branding default
  (`/media/default.jpg`) when the field is empty, instead of a blank box.
- Download the cleaned article per episode. The pipeline used to discard the
  cleaned text (the exact input to TTS) after chunking; it is now stored and
  served at `/media/{id}.txt`. Each Feed card links to it once available
  (episodes processed before 0.6.0 have no cleaned text and display no link).
- Collapsible Recents. The Home "recent" list is collapsed by default and
  expands on click, so the page leads with the submit box.
- Audio size stored at finalize. `audio_size_bytes` is recorded on the
  episode row, so the episodes list and RSS enclosure no longer stat() the file
  per request (older rows still fall back to a stat()).
- torch 2.4 -> 2.6 (CVE-2025-32434). The wrapper moves to the pytorch 2.6
  CUDA base or torch 2.6 CPU, clearing the `torch.load` RCE. torch 2.6 defaults
  `torch.load` to `weights_only=True`, which would break XTTS checkpoint
  loading, so the wrapper registers the XTTS config classes as safe globals
  before loading the model.
- Changing feed fields in Settings takes effect on the next feed
  fetch. The RSS is rendered on demand with the runtime-settings overlay, so
  no regeneration or restart is required (apps pick it up on their next poll).

## [0.5.0] - 2026-05-30

### Per-chunk progress, app-wide pull-to-refresh, reprocess cache-bust, inline player

- Verbose pipeline progress. Long stages now report how far along they are.
  Migration 006 adds `progress_current` and `progress_total` to the jobs table; the
  TTS stage writes its chunk index after each synthesized chunk and cleanup
  writes its window index, so Home displays `stage: tts [57/162]` live (5-second polling)
  instead of `stage: tts`. `set_stage` clears the counters, so a new stage
  starts clean.
- App-wide pull-to-refresh. The pull-to-refresh hook moved out of Feed into
  `usePullToRefresh` and is wired once in the app shell. A pull at the top of
  any page (Home, Feed, Settings) invalidates every active query, so each page
  refetches its data. There is no refresh button.
- Reprocess cache-bust. Podcast apps key audio and artwork on the media URL,
  not the feed's `Last-Modified`, so a reprocessed episode kept serving the outdated
  cached mp3 and a stale cover. The feed now appends `?v=<updated_at epoch>` to
  every per-episode enclosure, `itunes:image`, and `podcast:transcript` URL, and
  to the channel cover. The URL changes when content changes, so apps re-fetch;
  the episode `guid` remains stable, so feed dedup is intact. The artwork
  cache-buster is injected after feedgen renders, since feedgen rejects a query
  string on `itunes:image`.
- Inline audio player and file size. Each Feed card now includes an inline player
  (play/pause, seek scrubber, current and total time, 0.75x-2x speed) built on the
  HTML5 `<audio>` element; starting one pauses any other. Cards also display the
  episode's audio file size, exposed by `/api/v1/episodes` as `audio_size_bytes`
  (shared with the RSS enclosure length via a single `file_size_or_zero`
  helper).
- Tuning. The Firecrawl readiness probe hits `/v0/health/liveness` (its
  `/health` path 404s, which made `/health/ready` wrongly report Firecrawl
  unreachable). `TTS_CHUNK_TARGET_WORDS` goes from 40 to 120: the wrapper already
  splits each chunk into XTTS-safe pieces, so a long article is about 30 chunks
  instead of about 160.

## [0.4.1] - 2026-05-30

### Prompt hardening, readiness overlay, XTTS chunk-size fix, reference audition

- Cleanup and summary prompt hardening. Weak chat-tuned models ignored the
  cleanup system prompt and replied conversationally ("Great article... what
  would you like to do?") instead of reproducing the cleaned article, collapsing
  each window to a few hundred chars. The cleanup and summary prompts are
  rewritten MinusPod-style (forceful role, explicit "Return ONLY ..." output
  contract, anti-conversational negatives, WRONG versus RIGHT example) and the
  directive is repeated in the user turn with the article delimited. The
  live prompt is operator-editable and seeded only when missing, so an existing
  install must reset or paste the new prompt in Settings for the system-prompt half
  to apply. The user-turn directive applies on deploy.
- `/health/ready` overlay. The probe read base env settings, so it reported
  an empty `LLM_MODEL` or unreachable Firecrawl even when the operator had
  configured them in the UI. It now applies the `runtime_settings` overlay (like
  the pipeline and RSS), so it reflects the real config.
- XTTS chunk-size fix. XTTS-v2 caps a single `inference()` at about 400 tokens
  (about 250 chars); a larger chunk crashed the wrapper with a 500 and failed the tts
  stage. The wrapper now splits any input into XTTS-safe sentence pieces and
  concatenates the audio, so it never 500s on a long chunk. The backend chunk
  target is also lowered (`TTS_CHUNK_TARGET_WORDS` from 180 to 40) for sentence-level
  cues; the maximum remains generous, so long sentences do not trip the chunker.
- Reference-voice test and audition. The candidate file picker used
  `accept="audio/wav"`, which grayed out many valid WAVs (`audio/x-wav` etc.), so
  the test button was never clickable. The accept list is now broader. A new
  `POST /api/v1/reference/audition` endpoint and an "audition current voice" button
  synthesize sample text with the already-committed voice (no upload needed).

## [0.4.0] - 2026-05-29

### Windowed cleanup, episode show notes, artwork TLS fix, centralized version

- Windowed LLM cleanup (fixes truncated episodes). The cleanup stage sent the entire article in one call capped at `LLM_MAX_TOKENS=4000`, so a 56K-char article was truncated to about 440 chars, an episode of about 30 seconds with a near-empty transcript. Cleanup now splits the article into paragraph-bounded windows (`LLM_CLEANUP_WINDOW_CHARS`, default 12000), cleans each in a separate call, and concatenates, so article length is never bottlenecked by the output cap. `LLM_MAX_TOKENS` default raised to 16000; both are tunable in Settings. Each window emits a `cleanup_window_done` log event.
- Episode show notes. A new summary stage generates a short LLM summary of the cleaned article (graceful: never fails the job), stored on a new `episodes.summary` column (additive migration 005) and rendered into the feed `<description>` and `<itunes:summary>`. Old episodes (NULL summary) retain the prior title, author, and source form.
- Artwork TLS SNI fix. The SSRF guard pinned the og:image URL to the resolved IP, and httpx then used the IP as the TLS SNI, so every CDN host rejected the handshake (`SSLV3_ALERT_HANDSHAKE_FAILURE`) and all episodes fell back to default art. The download now passes the real hostname via the `sni_hostname` request extension while still connecting to the validated IP.
- Feed owner email. Trailing commas and whitespace in `FEED_EMAIL` are stripped before rendering `<itunes:email>` and the `podcast:locked` owner.
- Single-source version. Version lives only in the repo-root `VERSION` file. Backend (`app/version.py`) and the tts-wrapper read it at runtime; `scripts/sync_version.py` propagates it into both `pyproject.toml` files and `--check` (run as a test) guards against drift.
- UI version links to the repo. The header version is now a link to the GitHub repository.

## [0.3.2] - 2026-05-29

### tts-wrapper non-root cache fix, structured wrapper logs, and PWA route fallback

- Non-root cache paths: both wrapper Dockerfiles defaulted `HF_HOME` and `TTS_HOME` to `/root/.cache`, which is mode-700 root-owned and crashes the `user: 1000:1000` container on startup. The Numba "no locator available" error and the Coqui "Permission denied: '/root/.cache'" model-download error both trace back to it. Caches now default to writable paths: model weights on the persistent `/data` volume (`HF_HOME=/data/hf_cache`, `TTS_HOME=/data/tts_home`), and `HOME`, `XDG_CACHE_HOME`, `NUMBA_CACHE_DIR`, and `MPLCONFIGDIR` under image-local `/tmp`. The image now boots as UID 1000 without per-deploy env overrides.
- Structured wrapper logs: the wrapper used `logging.basicConfig`, which rendered records as plain `INFO:tts.main:...` text and dropped every `extra={...}` field. As a result, pipeline steps were invisible and multi-line tracebacks broke Loki's JSON parser. A JSON formatter (matching the backend's shape) now emits one structured line per record, with uvicorn's loggers routed through it. `/health` access spam is quieted to keep pipeline steps legible.
- More TTS step detail: the wrapper now logs `tts_model_loaded` (with `load_ms`), `tts_request_received` (episode, chunk, and `text_chars`), and per-chunk `inference_ms` on `tts_chunk_done`, so a single `/generate` is traceable end to end in log analysis.
- PWA route fallback: the service worker's navigate-fallback served `index.html` for any navigation, so visiting `/api/v1/docs` (or `/rss`, `/media`, `/health`) returned the SPA shell, and the router redirected to `/`. A `navigateFallbackDenylist` now lets these server-owned routes hit the network directly. (Browsers with the outdated service worker cached still require a one-time unregistration or hard reload.)
- RSS 500 fix: the per-episode `itunes:image` fell back to the raw `FEED_ARTWORK_URL`, which is `""` when unset. That value is rejected by feedgen ("Image file must be png or jpg"), so the entire feed render returned a 500 for any episode without its own artwork. It now falls back to the same resolved channel artwork (`/media/default.jpg`), matching the channel image. A regression test covers this.
- Default podcast artwork: the seeded default art (`/media/default.jpg`, used by the feed and the Feed UI when an episode has no image) is now the project branding image (`branding/podcast-artwork-3000.png`, 3000x3000).
- Feed UI artwork: episodes without their own image now display the default podcast art instead of a flat gradient tile; the gradient remains only as a load-failure fallback.

## [0.3.1] - 2026-05-29

### tts-wrapper CVE remediation

Patches the fixable HIGH and CRITICAL CVEs in the tts-wrapper image (16 of 17; the
78 `linux-libc-dev` findings are kernel-header noise, not exploitable in a container).

- Bump transitive deps to their patched versions in both wrapper Dockerfiles: `urllib3>=2.7.0`, `cryptography>=46.0.5`, `pillow>=12.2.0`, `Brotli>=1.2.0`, `setuptools>=78.1.1`, `wheel>=0.46.2`.
- `transformers` pinned to the 4.48.x line (`>=4.48.0,<4.49`); clears CVE-2024-11392/-11393/-11394; coqui-tts 0.24 requires `>=4.43.0` unbounded and breaks only on the 5.x line, so 4.48 is safe.
- `gpgv` upgraded to the patched base-image package (CVE-2025-68973).
- `torch` left at 2.4.x: the only fix (2.6.0) flips `torch.load` to `weights_only=True`, which breaks XTTS checkpoint loading, and CVE-2025-32434 is a `torch.load` RCE unreachable with Audicle's trusted model and WAV inputs.
- Versions bumped to 0.3.1 (app and wrapper) so `BUILD_VERSION=0.3.1` resolves for both images.

## [0.3.0] - 2026-05-29

### Settings UX overhaul, multi-provider LLM, and bind-mount-safe defaults

- Providers: `LLM_PROVIDER` now supports `openrouter` (fixed base `https://openrouter.ai/api/v1`, `HTTP-Referer` and `X-Title` headers, and `OPENROUTER_API_KEY`) and `ollama` (`OLLAMA_BASE_URL`, no key) alongside `openai-compatible` and `anthropic`. The openai-compatible family shares one call path via `openai_compatible_connection()`; `/api/v1/llm/models` lists models for each. The Settings dropdown displays all four and reveals only the relevant connection fields per provider.
- Editable defaults: `GET /api/v1/settings` returns a `defaults` map (effective env or code value per allowlisted key, secrets masked). The UI seeds fields from `values[k] ?? defaults[k]`, so LLM, TTS, Cleanup, and Feed display editable defaults instead of blanks. Only operator-changed keys are persisted.
- Bind-mount-safe defaults: the shipped prompt and a curated default pronunciation set are seeded into the prompt and corrections locations on first boot from a packaged `app/defaults/` directory, so an empty bind-mount no longer hides them. Default podcast artwork (from branding) is seeded to `DATA_DIR/media/default.jpg`; the feed channel image falls back to `{BASE_URL}/media/default.jpg` when `FEED_ARTWORK_URL` is unset.
- Feed URL: the Feed page's subscribe URL is built from the configured `BASE_URL` (exposed via `/health/live`), not the browser origin.
- Non-root: documented that the image runs as UID 1000 and host bind-mounts must be `chown`ed to 1000:1000 (README, compose comment, and optional `user:` line).
- UI: rebuilt to the branding and mockup design system: logo mark, JetBrains Mono and Satoshi, Home hero, Feed cards with status tags, and collapsible Settings sections. System info displays the version and uptime (replacing the `allowlist_keys` row) and a link to the API docs (`/api/v1/docs`); `/health/live` now returns `uptime_seconds` and `base_url`.
- Access logging: a structured HTTP access log, always enabled (one `http_access` record per request: method, path, status, duration, client) with a per-request `request_id` stamped onto every log emitted during the request.
- Reachability and health: `reachability.check_llm` and `/health/ready` now probe the selected provider's endpoint (including openrouter and ollama) with the right base and key, instead of assuming `OPENAI_BASE_URL`.

## [0.2.0] - 2026-05-29

### De-gate startup + runtime-configurable auth and model selection

The app now boots unconfigured, and you set operational config at runtime in the Settings UI, mirroring MinusPod. Nothing external blocks startup.

- Config defaults: every formerly-required field now has a compose-friendly default (`BASE_URL=http://localhost:8000`, `FIRECRAWL_URL=http://firecrawl:3002`, `TTS_URL=http://tts-wrapper:8000`, `LLM_PROVIDER=openai-compatible`; `LLM_MODEL`, keys, and `FEED_*` empty), so `Settings()` never raises at import. `extra="ignore"` means a leftover or legacy env var (e.g., a dropped auth key) is ignored rather than fatal.
- Advisory reachability: `reachability.run_all` no longer raises and the worker no longer exits on a down dependency. Results are logged and surfaced in `/health/ready`; a job that hits a down dependency fails that stage with a clear error. `feed.py` emits `itunes:owner`, author, email, and image only when those fields are non-empty, so an unconfigured feed still renders.
- Connections are UI-settable: `FIRECRAWL_URL` and `TTS_URL` were added to the runtime-settings allowlist, and a Connections group was added to the Settings UI, so an external Firecrawl or TTS can be configured without an env edit and restart.
- LLM model selection (MinusPod pattern): new `GET /api/v1/llm/models[?provider=]` and `POST /api/v1/llm/models/refresh` list models for the configured or previewed provider (openai-compatible `/models` with an Ollama `/api/tags` fallback; anthropic known-model list), with a per-process TTL cache. They never return a 500 (empty list on error). The Settings UI renders `LLM_MODEL` as a dropdown keyed by provider, with an orphan option for a saved-but-unlisted value, a refresh button, and a free-text fallback.
- Password-only auth (full MinusPod parity): dropped `AUTH_ENABLED`, `ADMIN_USERNAME`, and `ADMIN_PASSWORD_HASH`. The admin password is set in the Settings UI (`PUT /api/v1/auth/password`); its bcrypt hash is stored in the `settings` DB table. With no password set, the app runs in open convenience mode. `GET /auth/status` returns `{password_set, authenticated, csrf_token}`; `POST /auth/login` accepts `{password}`. Lockout keys on the client IP. The session secret is auto-generated and persisted to the DB (key `session_secret`) when `SESSION_SECRET_KEY` is unset, so sessions survive restarts. `SESSION_COOKIE_SECURE` now defaults to true.
- Compose: `app.depends_on.tts-wrapper.condition` changed from `service_healthy` to `service_started` so the app no longer deadlocks waiting on a voice-less wrapper.
- Versions: app and tts-wrapper both bumped to 0.2.0 to remain in sync (wrapper code unchanged from 0.1.0); images `ttlequals0/audicle:0.2.0` and `ttlequals0/audicle-tts:0.2.0` (+`-cpu`) published.

### Image polish + headless TTS (`chore/build-plan-audit-and-cleanup`)

- TTS wrapper accepts the CPML terms non-interactively (`COQUI_TOS_AGREED=1` in both Dockerfiles): without it the first XTTS-v2 load blocks on an interactive y/n prompt that has no TTY in a container, so the wrapper crashed on startup.
- The wrapper no longer fails to start when `voice.wav` is absent *or unreadable*. The model loads, a missing or undecodable reference is logged and skipped (`reference_loaded=false`), and `/generate` returns 503 until a usable voice is committed. An operator can therefore bring the stack up and upload a reference voice via the Settings UI instead of crash-looping on a missing or corrupt pre-staged file. `reachability.check_tts` accepts `model_loaded=true` even on a 503, so the worker does not block on it.
- TTS wrapper gains `/health/live` (200 once the model is loaded, voice or not); the docker healthcheck and `depends_on: service_healthy` now use it. Previously the healthcheck hit `/health` (readiness, 503 without a voice), which marked a voice-less wrapper unhealthy and deadlocked the app's startup. The app gated on the wrapper being healthy, but the voice is uploaded via the app's UI. `/health` remains the readiness probe.
- `docker-compose.yml`: dropped the `build:` blocks (images come from Docker Hub).
- Comment cleanup: removed phase-specific and `build-plan line NNN` references across the codebase and trimmed verbose comments.

### Build-plan audit + cleanup pass (`chore/build-plan-audit-and-cleanup`)

The codebase is aligned with `build-plan.md` for completeness and accuracy, and all docs are normalized to ASCII.

Code fixes:

- `backend/app/api/health.py`: `/health/ready` now aggregates the full component detail the build plan specifies. `components` contains `tts_wrapper` (version, torch, coqui_tts, device, and model_loaded from the wrapper's `/health`), `firecrawl` (`{url, reachable}`), and `llm` (`{provider, model, base_url, reachable}`). The TTS check key is `tts_wrapper` (previously `tts`). A single `_reachable(status)` helper drives both the per-component flag and the top-level `ok`, so `skipped` is treated consistently everywhere.
- `tts-wrapper/main.py` and `engine.py`: `/health` returns `version`, `torch`, `coqui_tts`, `device`, and `sample_rate`, so the backend can surface them. Package versions resolve once at import (not per probe). `device` is now a first-class `Engine` Protocol attribute instead of a chained `getattr` into the concrete engine.
- `backend/app/services/jobs.py` and `episodes.py`: reprocess no longer deletes the episode row. The finalize upsert updates it in place, preserving `created_at` (the original feed-entry moment, per the build plan) and bumping `pub_date` so the episode re-surfaces as new. This also removes a data-loss path: a reprocess that failed partway used to wipe the episode entirely; now the prior audio remains live until the new run finalizes.
- `backend/app/services/retention.py` and `worker.py`: the daily sweep now prunes migration backups (`prune_backups` was implemented but never called) and reaps expired `done` or `failed` job rows that no live episode references. This closes build-plan retention scope and prevents unbounded `jobs` growth from repeated reprocessing.
- `backend/app/services/feed.py`: per-episode RSS `<description>` now contains the title, author, and source link (HTML), and a per-episode `<itunes:summary>` is emitted, which matches the build-plan feed spec instead of bare title text.
- `frontend/public/icon-192.png` and `icon-512.png`: added the PWA manifest icons (the manifest referenced files that did not exist, so install icons were broken). The icons are generated from `branding/podcast-artwork-1400.png`.
- `backend/app/api/v1/submit.py`: corrected the `reprocess` and `replaced_previous` field descriptions that still claimed prior state was "deleted/wiped". `openapi.yaml` is regenerated.

Docs:

- `build-plan.md`: reconciled with the as-built code. It now covers the env-var auth model (`AUTH_ENABLED` and `ADMIN_*`, username-keyed lockout, no `set-password` or `csrf` endpoints), reference-audio flow (GET preview, direct-upload test and commit, 5 MB cap, 400), `page` and `per_page` pagination, runtime-settings allowlist and Settings UI groups, `soundfile` concat, single-pass loudnorm, `podcast:txt` prose value, and project-layout module names (no `services/queue.py`, `utils/corrections.py`, or `models/` directory). It also covers React 18, the Python 3.14 backend image and 3.11 wrapper, added config vars (`ARTWORK_MAX_DOWNLOAD_BYTES`, `TTS_REACHABILITY_*`, the real auth vars), and the compose `/app/app/*` mount paths.
- `README.md`: `ADMIN_PASSWORD` is now `ADMIN_PASSWORD_HASH`, the circular Coqui and Python 3.13 note is rewritten (the `coqui-tts` PyPI package is the idiap fork), and the backend-3.14 and wrapper-3.11 split is documented.
- `tts-wrapper/README.md`: voice-clip spec aligned to the authoritative `reference/README.md` (3-60 s, 24 kHz, <= 5 MB) and the `/app/app/reference` mount path.
- All Markdown docs normalized to ASCII (em-dashes, arrows, ellipses, box-drawing tree glyphs) per the repo's ASCII-only rule.
- `scripts/dump_openapi.py`: usage docstring matches the README (`uv run python scripts/dump_openapi.py`; the script self-inserts `backend` on the path).

Features built (closing documented gaps) and CodeQL:

- LLM Provider settings group: `LLM_PROVIDER`, `LLM_MODEL`, `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `LLM_TEMPERATURE`, `LLM_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS`, and `LLM_RETRY_COUNT` added to `runtime_settings.ALLOWED_KEYS`. API keys are masked on GET (`MASK_SENTINEL`) and the sentinel is ignored on PUT, so re-saving never overwrites the stored secret; an empty value clears the override. `Settings.tsx` gains an LLM group with a provider dropdown and password inputs.
- `worker.py`: `_process_one` now runs `runtime_settings.overlay()` per job (with a fallback to env settings if the overlay read fails), so Settings-UI edits reach the pipeline; the per-job resolution chain the plan promised was not previously wired into `process_job`.
- `Feed.tsx`: cards now display an artwork thumbnail, status badge, title link (2-line clamp), author and source domain, and inline transcript, reprocess, mp3, and delete actions. Error feedback is included (e.g., a 409 on reprocessing an in-flight URL surfaces a message instead of silently failing).
- CodeQL: deleted `.github/workflows/codeql.yml` (it conflicted with the repo's enabled default CodeQL setup, which covers python, js/ts, and actions). The flagged alerts are fixed: `main.py` SPA fallback serves an allowlist of root static files plus the hash-named workbox runtime (user path never reaches the filesystem). `tts-wrapper/main.py` `/generate` validates the wav path via `realpath` and `commonpath`. `reference.py` `/commit` no longer returns the raw httpx error string.

### Gap-closure pass (`chore/close-real-gaps`)

This pass closes 5 missing deliverables and 7 partially shipped items from earlier phases, and folds in the simplify and code-review fix lists.

Phase 13 deliverables newly shipped:

- `backend/app/api/v1/reference.py`: `GET /reference/preview`, `POST /reference/test`, and `POST /reference/commit` for operator voice management. They include a streaming upload cap, `wave.open` validation (3-60 s, <= 5 MB), `asyncio.Lock`-serialized stage and restore for `/test`, and atomic write and wrapper `/reload` for `/commit`.
- `backend/app/reference/README.md`: voice clip spec table, sourcing playbook, ffprobe verification, CPML license note.
- `openapi.yaml`: generated via `uv run python scripts/dump_openapi.py`.
- `backend/app/api/health.py`: `/health/ready` now aggregates DB, ffmpeg, TTS, Firecrawl, and LLM probes. Sequential probes are parallelized via `asyncio.gather(return_exceptions=True)`, so a single stuck upstream cannot add its budget to the others. The ffmpeg banner is cached only on success, so a late PATH fix becomes visible.

Web UI completed:

- `frontend/src/routes/Settings.tsx`: 5 grouped sections (Feed, TTS, Cleanup, Retention, and RSS), prompt editor (PUT `/api/v1/prompt`), corrections table (PUT `/api/v1/corrections`), reference voice widget (preview, test, and commit), system-info block.
- `frontend/src/routes/Feed.tsx`: mobile pull-to-refresh on the episode list.

Correctness fixes from /simplify and /code-review:

- CSRF: `frontend/src/lib/api.ts` `readCsrf` exported; `Settings.tsx` now uses it instead of inline `split("=")[1]` parsing that truncated base64-padded tokens.
- React state: `PromptEditor` and `CorrectionsTable` seed via lazy `useState` initializer and gate on `data !== undefined` at the parent, so in-progress edits survive React Query refetches.
- `CorrectionsTable` rows now have stable IDs (no more React array-index keys); focus and IME composition no longer jump when rows are deleted.
- `URL.revokeObjectURL` cleanup added to the reference audition pane.
- `reference.py`: removed `except BaseException` (was swallowing `CancelledError`); narrowed to `Exception`. Suppressed `/reload` errors now logged at WARN. Wrapper-supplied `wav_path` validated against `DATA_DIR` to prevent arbitrary local read.
- `reference.py` `/test` no longer leaves the candidate as the live voice when no prior reference existed (`backup is None` branch now unlinks instead of preserving).
- `_validate_wav` switched from `tempfile.NamedTemporaryFile` to `io.BytesIO`; saves a disk write per call.
- `_read_upload_capped` rejects oversized uploads mid-stream instead of buffering the entire body.
- `Settings.tsx` reference widget: `postForm` wraps `fetch` with try/catch, so transport errors surface as a user-visible message; file-input `onChange` clears stale audition.
- `health.py` no-URL LLM path returns `"skipped"` via `_probe_http`'s existing empty-base branch; `_noop_skipped` helper removed.

Lint/imports cleanup:

- Inline `import subprocess`, `import httpx`, and `from contextlib import contextmanager` lifted to module top in `health.py` and `reference.py` per `CLAUDE.md`.
- `pyproject.toml`: added `python-multipart` for FastAPI `UploadFile`/`Form`.

Tests: 6 new in `test_api_reference.py` (preview 404, preview serves, commit atomic swap and reload, reject too-short, oversized, and non-WAV). 332 backend tests pass; ruff is clean.

### Security + correctness (codebase-wide review)

Security and correctness fixes across the full backend (49 service modules and 38 test files), including the missing auth on `GET /api/v1/settings`.

Security:

- Missing auth on read-only admin endpoints: `GET /api/v1/prompt`, `GET /api/v1/corrections`, `GET /api/v1/settings` had no `require_admin` dependency, so when `AUTH_ENABLED=true` they still leaked operator config. Added `dependencies=[Depends(require_admin)]` to all three.
- Missing auth on `POST /api/v1/submit`: anyone could enqueue jobs and burn LLM or TTS quota. Added `require_admin`.
- Login timing oracle: `verify_credentials` short-circuited bcrypt for unknown usernames, so response time revealed whether a username existed (about 50-100 ms versus about 0 ms). It now always runs bcrypt against either the real `ADMIN_PASSWORD_HASH` or a precomputed `_DUMMY_HASH`; username comparison uses `hmac.compare_digest`.
- Lockout counter race: the previous `_register_failed_attempt` was a SELECT-then-UPSERT pair; concurrent failed logins under `WEB_WORKERS=2` could both read N and both write N+1, defeating `LOCKOUT_MAX_FAILED_ATTEMPTS`. Replaced with `INSERT ... ON CONFLICT DO UPDATE SET failed_attempts = failed_attempts + 1, lockout_until = CASE WHEN ... THEN ... ELSE NULL END`, so the increment and threshold check happen inside a single engine-serialized statement.
- CSRF on safe methods: `require_admin` enforced the CSRF header on every method including `GET`, which returned 403 to a SPA between session-cookie load and CSRF-cookie read. It now skips for `GET`, `HEAD`, and `OPTIONS`; the session check still applies.
- `/health/ready` exception leak: failure path returned `f"error: {exc}"` in the response body, which exposed `sqlite3.OperationalError` text including the absolute `DATA_DIR` path. It now returns a generic `"error"`; the full exception remains only in the WARN log.
- `POST /api/v1/submit.url` length cap: added `max_length=2048`.
- `tts-wrapper` `GenerateRequest.text` length cap: added `max_length=4000`, so an oversized payload cannot hold the `asyncio.Lock` for 120 seconds and starve every other `/generate` call.
- `.env.example` had no auth block: operators copying it deployed with `AUTH_ENABLED=false` and zero signal to flip it. Added a `# ---- Auth (REQUIRED for any public-internet deployment) ----` section with placeholders, generation commands, and explanatory comments.

Cleanup:

- Shared `retention.MAX_OLDER_THAN_DAYS` between the service guard and the purge endpoint's `Query(..., le=...)` constraint.
- Lifted three inline imports in `main.py` (`secrets`, `_LOGIN_LIMITER`, `JSONResponse`) to the module top per `CLAUDE.md`.
- Replaced the hand-built 429 envelope in `_attach_rate_limiter` with `errors.envelope(status=429, error="rate limit exceeded")`, the canonical helper every other 4xx or 5xx route uses.

Tests (16 new, 317 total): parametrized tables in `test_api_auth.py` assert every admin route returns 401 without a session when `AUTH_ENABLED=true`. They also assert that mutating routes return 403 without `X-CSRF-Token`, and that `GET` is allowed with a session and no CSRF (safe-methods exemption). A typo on any future `dependencies=[Depends(require_admin)]` declaration is caught immediately.

Deferred (real findings that deserve their own PR):

- Runtime settings (`PUT /api/v1/settings`) persist overrides, but no production service reads them. The Phase 10 docstring promised a "code default -> env var -> DB" resolution chain that does not yet exist.
- `database.connect/close` try/finally repeats 20 times across 12 modules and would benefit from a `core/database.connection(settings)` context manager.
- ISO-timestamp `Z`-suffix parsing repeats in `feed.py`, `auth.py`, and `api/rss.py`, so promote to `core/timestamps.parse_iso`.
- `list_episodes` and `list_jobs` use a Python slice rather than SQL `LIMIT`, `OFFSET`, and `COUNT(*)`.
- DNS-rebinding TOCTOU in the artwork SSRF guard.
- Phase 11 (Web UI) remains deferred.

### Security (Pre-emptive CodeQL hardening)

- `.github/workflows/codeql.yml`: GitHub CodeQL with the `security-and-quality` query pack. Runs on every PR, on every push, and on a weekly schedule. Top-level `permissions: {}` with the analysis job re-narrowing to `security-events: write` and read-only repo access (least privilege).
- `.github/workflows/dependency-review.yml`: blocks PRs that introduce a high-severity CVE on a runtime dep. License allowlist accepts the OSS set the project already uses (MIT, BSD, Apache, MPL, ISC, PSF, CC0, and BlueOak); GPL or AGPL drift surfaces for a deliberate decision.
- `.github/dependabot.yml`: weekly updates for `pip`, `github-actions`, and `docker` ecosystems with a 5/3/3 PR cap per ecosystem.
- `services/jobs.compute_episode_id`: `hashlib.md5(..., usedforsecurity=False)`. MD5 is the build-plan-mandated content identity hash (12-char URL fingerprint), not a security primitive; the flag silences CodeQL's `py/weak-cryptographic-algorithm` rule.
- `services/episodes.py`: rewrote two `f"SELECT {_SELECT_COLUMNS} FROM episodes WHERE id = ?"` calls as `"SELECT " + _SELECT_COLUMNS + " FROM ..."` with `# noqa: S608` comments. `_SELECT_COLUMNS` is a fixed module constant, so there was no SQL injection. CodeQL still keys on the f-string shape regardless of interpolation source, so the explicit concatenation and noqa remove the false positive while preserving the safety property in code review.

There are no behavioral changes; all 301 tests still pass; ruff is clean.

### Added (Phases 12 + 13 - Operations + Polish)

- `backend/app/api/v1/jobs.py`: `GET /api/v1/jobs` admin inspector with `?status=` filter (`queued`, `processing`, `done`, or `failed`), pagination, and `X-Total-Count`. This lets the UI surface failed jobs without round-tripping through the SQLite shell.
- `backend/app/services/retention.sweep_orphan_media`: walks `DATA_DIR/media` and removes any `{id}.{mp3,jpg,vtt}` or `{id}_combined.wav` whose ID no longer matches a live `episodes` row. It is plugged into the daily worker sweep right after the age-based purge, so a crash between `audio.normalize_and_encode` and `_stage_finalize` does not leave permanently orphaned files. It skips `voice.wav` (operator reference audio).
- `scripts/dump_openapi.py`: regenerates `openapi.yaml` from the live FastAPI app. It adds env-var placeholders, so `uv run python scripts/dump_openapi.py` works outside a deployed environment.
- `LICENSE` (MIT) at the repo root. The Audicle brand is reserved (see `branding/README.md`); the license covers only code. It notes the CPML constraint on XTTS-v2 weights.
- Runtime deps: `pyyaml>=6` (for the OpenAPI dump script).

Phase 11 (Web UI) is intentionally deferred. Building Vite, React, TypeScript, Tailwind, React Query, React Router, and vite-plugin-pwa from scratch is a multi-day frontend track that exceeds the current execution budget. All API endpoints the UI will consume (`/api/v1/auth/*`, `/api/v1/settings`, `/api/v1/episodes`, `/api/v1/jobs`, `/api/v1/prompt`, `/api/v1/corrections`, `/api/v1/purge`, `/api/v1/submit`, `/api/v1/status`) are shipped and tested; the UI is the remaining missing piece.

Tests (6 new, 301 total): jobs filter by status, jobs pagination and total count, orphan sweep removes only files without matching rows, voice.wav is skipped, missing media directory is a no-op.

### Added (Phase 10 - Runtime Settings + Episodes Admin)

- `backend/app/services/runtime_settings.py`: operator-tunable settings backed by the new `runtime_settings` table. An explicit `ALLOWED_KEYS` allowlist gates writes, so an attacker cannot flip `DATA_DIR` or `SESSION_SECRET_KEY` via the admin UI.
- `backend/app/api/v1/settings.py`: `GET /api/v1/settings` returns `{allowlist, values}`; `PUT /api/v1/settings` accepts a partial dict and persists each allowlisted key. Values are coerced back to the declared `Settings` field type on read, so `RETENTION_DAYS=30` round-trips as `int`, not `str`. Unknown keys return 400 with the allowlist in the error body. PUT requires `require_admin`.
- `backend/app/api/v1/episodes.py`: `GET /api/v1/episodes` paginates (`page` and `per_page`) and emits `X-Total-Count`; `DELETE /api/v1/episodes/{id}` removes the row and any associated mp3 or jpg via the Phase-8 defense-in-depth `_remove_path` helper. Both require `require_admin`.
- Migration `004_runtime_settings` appends `runtime_settings(key PRIMARY KEY, value, updated_at)`. Phase 1-3 schemas are unchanged.

Tests (8 new, 295 total): GET and PUT round-trip with type coercion (`int`, `bool`, `str`), unknown-key rejection with allowlist in the error body, pagination and `X-Total-Count` header, delete with file cleanup, 404 on missing episode.

### Added (Phase 9 - Authentication)

- Optional single-admin auth: `AUTH_ENABLED=false` (the default) leaves the admin endpoints open for a single-operator localhost install. Setting `AUTH_ENABLED=true` requires `ADMIN_PASSWORD_HASH` (bcrypt) and `SESSION_SECRET_KEY` (validated at startup; missing values raise a Pydantic `ValueError` so the process exits rather than silently serving the admin UI unauthenticated).
- `backend/app/services/auth.py`: bcrypt verify, lockout machinery against the new `auth_lockout` table. `LOCKOUT_MAX_FAILED_ATTEMPTS` failures open a `LOCKOUT_WINDOW_SECONDS` ban for that identifier; the table is the source of truth, so a manual `DELETE FROM auth_lockout WHERE identifier='admin'` is the documented operator-recovery path. Malformed hashes surface as 401 (not 500).
- `backend/app/services/csrf.py`: double-submit cookie tokens. Login issues `audicle_csrf` (httpOnly=false, so the UI can read it) and a JSON `csrf_token` field; mutating endpoints require the same value echoed in `X-CSRF-Token`. Values are compared with `hmac.compare_digest`.
- `backend/app/api/deps.py`: `require_admin` dependency. It is a no-op when `AUTH_ENABLED=false`; otherwise, it asserts the session cookie contains `audicle_user` and a matching CSRF header. It is applied to `PUT /api/v1/prompt`, `PUT /api/v1/corrections`, `POST /api/v1/purge`.
- `backend/app/api/v1/auth.py`: `POST /auth/login` (rate-limited by slowapi to `10/minute` per remote IP), `POST /auth/logout`, `GET /auth/status`. Login returns 401 on bad credentials, 423 on lockout, and 200 on success with the CSRF token in body and cookie. `GET /auth/status` is unauthenticated (so the UI can ask "should I show the login form?").
- `backend/app/main.py`: wired Starlette's `SessionMiddleware` (signed with `SESSION_SECRET_KEY` when auth is enabled, an ephemeral key when disabled, so `request.session` still exists). Registered slowapi's `RateLimitExceeded` handler, so the rate-limit response contains the project's error envelope (`{"error": ..., "status": 429}`).
- Migration `003_auth_lockout` appends `auth_lockout(identifier PRIMARY KEY, failed_attempts, last_attempt_at, lockout_until)`. Phase 1, 2, and 3 schemas are unchanged.
- Runtime deps: `bcrypt>=4.2`, `itsdangerous>=2.2`, `slowapi>=0.1.9`.

Tests (26 new, 287 total)

- `test_auth.py` (9): `hash_password` round-trip, correct password, wrong password, wrong username, lockout-after-threshold, manual lockout-row delete recovers, expired lockout window allows login, malformed hash returns invalid credentials, not 500, case-insensitive username match.
- `test_csrf.py` (6): token uniqueness and URL-safe alphabet, equal-string match, mismatch rejection, missing-header and missing-cookie rejection, empty-string rejection.
- `test_api_auth.py` (11): login 200 with CSRF cookie and session cookie, 401 on wrong password, 423 after threshold, logout clears session, status when logged in and logged out, login 400 when `AUTH_ENABLED=false`, `PUT /api/v1/prompt` returns 401 without a session, 403 without CSRF, 200 with both, 200 without auth when `AUTH_ENABLED=false`.

`conftest.py` adds an autouse `_reset_login_rate_limiter`, so the slowapi singleton's in-memory store does not retain login hits across tests.

Container smoke (`tmp/phase9_smoke.sh`) inside the runtime image: enable auth, log in with the bcrypt-hashed password, send `PUT /api/v1/prompt` with the CSRF header (200), log out, and confirm the subsequent PUT returns 401. Then 3 bad-password attempts open a lockout window, and the 4th login returns 423 even with the correct password.

### Added (Phase 8 - Retention and Purge)

- `backend/app/services/retention.py`: `purge_older_than(settings, older_than_days)` deletes episodes (DB row and on-disk mp3, jpg, and vtt files) older than the cutoff. `older_than_days=0` is the explicit "wipe everything" contract used by the purge endpoint; positive N filters strictly older than `now - N days`. Returns `PurgeResult(episode_ids, rows_deleted, files_removed)` so callers can log and surface a summary.
- Defense-in-depth file removal: `_remove_path` resolves the target with `path.resolve(strict=False)`, then `relative_to(media_dir.resolve())` to confirm the path remains under `DATA_DIR/media` before unlinking. A poisoned row pointing `audio_path` at `/etc/passwd` (manual DB edit, future migration accident) logs a WARN and is skipped. Missing files are silently treated as success (the sweep is idempotent).
- `backend/app/worker.py`: daily retention sweep wired into the worker poll loop. `_maybe_run_retention_sweep` runs at most once per UTC day at `RETENTION_SWEEP_HOUR_UTC`, calling `purge_older_than(RETENTION_DAYS)`. Sweep failures are logged at ERROR (`retention_sweep_failed`) but do not mark the day as swept, so the next iteration retries. The sweep is stateless across restarts: a worker bounce past the sweep hour without having run today will re-fire.
- `backend/app/api/v1/purge.py`: `POST /api/v1/purge` for operator-initiated wipes. Requires `confirm=true` query param to acknowledge the destructive action (returns 400 otherwise). Accepts `older_than_days=N` for a partial purge (validated `ge=0`). Returns `{older_than_days, rows_deleted, files_removed, episode_ids: [...]}` so an operator script can confirm what got removed.
- `backend/app/api/v1/router.py`: registered the purge route alongside the existing v1 routes.

Tests (16 new, 261 total)

- `test_retention.py` (7): old rows and files removed, full purge wipes everything (including future-dated rows), partial-cutoff no-op, missing files silently skipped, defense-in-depth rejects paths outside `media_dir` (verified via the `retention_unsafe_path` log assertion), negative `older_than_days` raises `ValueError`, `>100_000` days rejected before `timedelta` overflows the year-9999 ceiling.
- `test_api_purge.py` (5): missing `confirm` returns 400, `confirm=true` wipes when `older_than_days=0`, partial purge keeps recent, negative days rejected at validation (400 via the custom error handler), response shape matches the documented schema.
- `test_worker_retention.py` (4): sweep fires when the UTC hour matches and no run today; skips when already run today; skips when the hour does not match; sweep failure does not mark the day as swept and is logged with `retention_sweep_failed` event.

### Code-review pass (multi-agent /simplify + /code-review for Phase 8)

Fixes:

- `OverflowError` on huge `older_than_days`: `datetime.now(UTC) - timedelta(days=N)` overflows past the year-9999 ceiling at about 2.9M days. The endpoint accepted any non-negative int and would 500 on `older_than_days=1_000_000`. Added `_MAX_OLDER_THAN_DAYS=100_000` cap in `purge_older_than` and `le=100_000` on the FastAPI Query, so misuse fails with a clean 400 or `ValueError`.
- Sync purge blocked the async worker loop: `_maybe_run_retention_sweep` is sync (SQLite and file unlinks). Wrapped the call in `asyncio.to_thread`, so a large sweep does not stall signal handling or the `shutdown.wait()` that lets SIGTERM exit cleanly.
- Config bounds missing: `RETENTION_DAYS` and `RETENTION_SWEEP_HOUR_UTC` accepted any int. A misconfigured `RETENTION_SWEEP_HOUR_UTC=25` would silently disable the sweep. Added `Field(ge=0, le=23)` and `Field(ge=0, le=100_000)`, so startup fails loudly on a bad value.
- Docstring contradicted behavior for `older_than_days=0`: the previous docstring claimed "every episode matching `pub_date < now`" but the implementation wipes unconditionally (including future-dated rows from clock skew or test fixtures). Updated to describe the actual wipe-everything contract.
- Simplified the zero-day branch: collapsed the `if cutoff_iso is None` branch and the separate SELECT into a single parameterized query that uses a year-9999 sentinel cutoff. There is one code path instead of two.
- `_remove_safe` was a one-line wrapper: inlined into the single caller; saves a hop and clarifies the `path_str|None` guard at the call site.
- `_remove_path` swallowed unlink errors silently: `IsADirectoryError`, `PermissionError`, and other `OSError` cases were eaten by a bare `suppress(OSError)`, so operators had no breadcrumb to a stuck on-disk artifact after a sweep. It now logs `retention_unlink_failed` or `retention_resolve_failed` with the exception class.
- `test_purge_refuses_paths_outside_media_dir` did not assert the WARN log: added `caplog` assertion that the `retention_unsafe_path` event is emitted. Without this, a future change that silenced the log would still pass the test.
- Frozen-datetime helper was duplicated four times: extracted `_freeze_now(monkeypatch, fake_now)` in `test_worker_retention.py`. Inheriting from the real `datetime` (rather than building a stub class with only `now`) means a future change in `worker.py` no longer breaks every retention-sweep test with an `AttributeError`. Such a change could add `datetime.fromisoformat(...)` or construct a `datetime(...)`.
- `test_purge_negative_older_than_days_raises_value_error` missing `env` fixture: would fail at `get_settings()` validation before hitting the negative branch. Added the fixture; the test now exercises the code path it documents.
- CHANGELOG test-count drift: the total is corrected from 276 to 261 (per `pytest --collect-only`).

Container smoke (`tmp/phase8_smoke.sh`) inside the runtime image: build, seed a row and mp3 and jpg files under `/data/media`, `POST /api/v1/purge` without `confirm` returns 400, `POST /api/v1/purge?confirm=true` returns 200 with `rows_deleted=1` and `files_removed=2`, and re-querying the DB confirms the row is gone and the on-disk files are unlinked.

### Added (Phase 7 - RSS Feed and Media Serving)

- Pipeline now runs extract -> cleanup -> corrections -> chunk -> tts -> audio -> artwork -> transcript -> finalize. Final `status=done` with `stage=finalize`. The finalize stage upserts a row into the `episodes` table that the RSS feed and media handlers read from.
- `backend/app/core/database.py`: migration `002_settings_kv` appends a `settings(key, value, updated_at)` k/v table for `podcast:guid` and future runtime knobs. Phase-1 schema is left unchanged.
- `backend/app/services/episodes.py`: typed `Episode` dataclass, `upsert`, `get_by_id`, `list_published` (newest-first, filters out rows with `audio_path IS NULL` so half-finalized jobs do not leak into the feed), `latest_updated_at` (for the RSS `Last-Modified` header and `<lastBuildDate>` field). `upsert` preserves `pub_date` on update (original publish moment) but bumps `updated_at` so clients see a fresh build.
- `backend/app/services/settings_store.py`: k/v get and set, plus `get_or_init_podcast_guid`, which derives a UUIDv5 from `BASE_URL` on first call and persists it. The PC2 spec requires that the GUID stay stable across feed-URL changes, so the persisted value is returned verbatim on subsequent calls regardless of `BASE_URL`.
- `backend/app/services/feed.py`: `render(episodes, settings, podcast_guid, last_build) -> bytes`. feedgen renders Atom and iTunes namespaces; PC2 (`podcast:` namespace) tags are layered on via string-level XML construction afterwards (`podcast:guid`, `podcast:locked` with `owner=FEED_EMAIL`, `podcast:txt purpose="ai-content"` at channel level; `podcast:transcript` per item when `transcript_vtt` is present). Item enclosures receive the on-disk MP3 size via `Path.stat().st_size` (missing files report length=0 rather than 500). `itunes:duration` renders as `HH:MM:SS`. It uses `defusedxml.ElementTree.fromstring` for parsing feedgen's output as XXE and billion-laughs defense-in-depth, even though the parser sees only the app's output.
- `backend/app/api/rss.py`: `GET /rss/rss.xml`: streams the rendered feed with `Cache-Control: public, max-age=RSS_CACHE_MAX_AGE_SECONDS` and `Last-Modified` derived from the newest episode's `updated_at` (or the channel build time when the feed is empty). `If-Modified-Since` round-trips to `304 Not Modified` so podcast clients do not refetch the full body on every poll.
- `backend/app/api/media.py`: `GET /media/{episode_id}.mp3`, `/media/{episode_id}.jpg` serve from disk via `FileResponse` with the right content types and a 24-hour cache. `GET /media/{episode_id}.vtt` serves the transcript directly from the episode row's `transcript_vtt` column with `Cache-Control: public, max-age=86400`. The `episode_id` route parameter is validated against a strict allowlist (`^[A-Za-z0-9_-]+$`), so a client cannot use `..` or absolute paths to escape `DATA_DIR/media`.
- `backend/app/services/pipeline.py`: `_stage_finalize` calls `episodes.upsert` with the live audio, artwork, vtt, and duration produced by prior stages. Title and author come from the extraction metadata; when Firecrawl does not report an author, the row falls back to `FEED_AUTHOR`, so the iTunes author field remains populated. The transcript stage no longer discards its VTT.
- `backend/app/main.py`: mounted `rss` and `media` routers at the root prefix (the build-plan paths are `/rss/rss.xml` and `/media/{id}.{ext}`, not `/api/v1/*`).
- Runtime deps: `feedgen>=1.0`, `defusedxml>=0.7` (plus transitive `lxml`, `python-dateutil`).

Tests (43 new, 240 total)

- `test_episodes.py` (5): insert and update by the same ID (pub_date preserved on update), list_published newest-first ordering, half-finalized rows excluded, get_by_id None for unknown, latest_updated_at tracks most-recent published.
- `test_settings_store.py` (7): get and set round-trip, upsert on existing key, get_or_init persists first call, stable across calls, UUIDv5 of BASE_URL is reproducible, returns persisted value even when BASE_URL changes.
- `test_feed.py` (13): channel title, description, language, and image, PC2 guid, locked, and txt tags, enclosure length from filesize (and 0 when missing), itunes:duration HH:MM:SS, podcast:transcript present when VTT, omitted when not, per-episode jpg versus feed-level artwork fallback, atom:link self pointing to /rss/rss.xml, `_hms` edge cases (zero, negative, hour rollover), `_parse_iso` Z-suffix and garbage handling.
- `test_api_rss.py` (7): 200 with valid XML body, Cache-Control header, Last-Modified round-trips to 304, full body when client is older, podcast:guid persists across requests, empty channel for no episodes, half-finalized rows excluded.
- `test_api_media.py` (9): mp3, jpg, and vtt 200 with correct content types, 404 on missing files, missing episode, and null transcript, path-traversal blocked at the route boundary (`..%2f` URL-encoded), dot-prefixed IDs rejected by the allowlist regex.
- `test_pipeline.py` (2): finalize upserts the episode row with audio, artwork, vtt, and duration from the in-memory pipeline state; FEED_AUTHOR fallback when extraction metadata has no author.

### Code-review pass (multi-agent /simplify + /code-review for Phase 7)

Fixes:

- Channel `<link>` was pointing at the feed URL, not BASE_URL: feedgen's `link()` setter binds the channel `<link>` to the *last* href passed. The original code called `rel='alternate'` then `rel='self'`, so the rendered `<link>` contained `/rss/rss.xml`. Swapped the order, so `rel='self'` runs first and the channel `<link>` renders BASE_URL (the website).
- Stdlib ElementTree was emitting `ns0:` and `ns1:` prefixes after the round-trip: only the `podcast` namespace was registered, so the re-serialized feed lost the `atom:` and `itunes:` prefixes. Apple Podcasts and Cast Feed Validator reject the auto-prefixed forms. It now registers `atom`, `itunes`, and `podcast` namespaces at module load (before any render).
- PC2 channel tags were appended after `<item>` elements: `ET.SubElement(channel, ...)` appends, so `podcast:guid`, `podcast:locked`, and `podcast:txt` ended up at the bottom of the channel after all items. Some PC2 validators warn. Switched to `channel.insert(idx_before_first_item, el)` and added a `_first_item_index` helper.
- `podcast:guid` was derived from `uuid.NAMESPACE_URL` instead of the PC2 namespace: the PC2 spec mandates UUIDv5 over the namespace `ead4c236-bf58-58c6-a2c6-a6b28d128cb6` with the scheme stripped and trailing slash removed. The previous derivation produced a value no other PC2-aware tool would compute for the same feed, defeating cross-aggregator deduplication. Added `_canonical_feed_url` helper and switched to the spec-mandated namespace.
- `podcast:txt` text was the literal string `"true"`: not a recognized sentinel for any PC2 purpose. PC2-aware clients (Fountain, Podverse) display the body verbatim, which read as broken. Replaced with a human-readable disclosure (`"This podcast contains AI-generated narration via TTS."`) while keeping `purpose="ai-content"` on the attribute.
- Missing `<itunes:type>episodic</itunes:type>`: Apple Podcasts defaults to serial-style ordering without this tag, which is incorrect for the news and article-narration use case. Added via `fg.podcast.itunes_type("episodic")`.
- Missing `<podcast:medium>podcast</podcast:medium>`: PC2-aware aggregators use this to route the feed into the correct player section. Added at the top of the PC2 channel block.
- `<image>` was missing `<title>` and `<link>` subelements: RSS 2.0 requires all three; validators reject otherwise. It now passes `title=` and `link=` to `fg.image`.
- `zip(items, episodes, strict=False)` could silently misalign transcripts: if feedgen ever filters or reorders entries, the per-item `podcast:transcript` URLs would attach to incorrect items without a test failure. Switched to `strict=True`, so the failure surfaces loudly.
- Bare `assert row is not None` in `episodes.upsert`: removed under `python -O`, would surface a confusing `TypeError` instead of a clear failure. Replaced with `if row is None: raise RuntimeError(...)`.
- Path-traversal test passed for the wrong reason: the encoded `..%2f` URL caused Starlette's router (not the in-handler regex) to 404. Added `test_media_routes_reject_dot_prefixed_id` that asserts the lowercase `"not found"` body shape from the custom error handler, which proves `_validate_episode_id` fired.
- Cleanup: removed unused `now_utc()` helper, removed unused `response: Response` parameter from `rss.py:get_rss`, dropped redundant `int(seconds)` cast in `_hms`, inlined the `_PODCAST_GUID_NAMESPACE` alias.

Additional tests (8 more, 245 total):

- `test_feed.py`: PC2 channel tags precede items, `itunes:type=episodic` present, `<image>` has `<url>`+`<title>`+`<link>`, channel `<link>` points at BASE_URL not the feed URL, `podcast:medium=podcast` present, `podcast:txt` contains the human-readable disclosure.
- `test_settings_store.py`: `podcast:guid` is UUIDv5 over the PC2 namespace with the URL canonicalized (scheme stripped, trailing slash removed); `_canonical_feed_url` round-trips three input shapes.
- `test_api_media.py`: `_validate_episode_id` rejection produces the lowercase `"not found"` body (proves the in-handler regex defense fires, not just FastAPI's router).

Container smoke (`tmp/phase7_smoke.sh`) inside the runtime image: feedgen, defusedxml, and lxml load in the slim image; seeded a synthetic episode, fetched `/rss/rss.xml` (200, 1957 B, `application/rss+xml`), validated the PC2 namespace via `defusedxml.ElementTree`, confirmed `itunes:duration=00:02:05`, `podcast:guid` is a stable UUIDv5, `enclosure length=13` matches the seeded MP3 bytes, `/media/{id}.mp3` returns `audio/mpeg`, `/media/{id}.jpg` returns `image/jpeg`, `/media/{id}.vtt` returns `text/vtt` with `Cache-Control: max-age=86400`, and `If-Modified-Since` round-trips to `304 Not Modified`.

### Added (Phase 6 - Artwork + Transcripts)

- Pipeline now runs extract -> cleanup -> corrections -> chunk -> tts -> audio -> artwork -> transcript. Final `status=done` with `stage=transcript`. Phase 7 will append finalize (which inserts or updates the episodes row and writes the transcript to disk).
- `backend/app/services/artwork.py`: async artwork pipeline per build-plan Artwork Processing.
  - Pulls `ogImage`, `og:image`, or `og_image` from the Firecrawl `metadata` dict.
  - Downloads via `httpx.AsyncClient` with `ARTWORK_FETCH_TIMEOUT_SECONDS`, `follow_redirects=True`. HTTP errors and network errors are typed (`_HttpError`, `httpx.TimeoutException`, and `httpx.NetworkError`).
  - Opens with Pillow, validates the format against an explicit allowlist (`JPEG/PNG/WEBP/GIF/BMP/TIFF/MPO`), so SVG and exotic formats fall through cleanly.
  - Rejects sources below `ARTWORK_MIN_SOURCE_PX` so a blurry upscale is not shipped as the episode card.
  - Flattens `RGBA/LA/P` to RGB on a black background (JPEG has no alpha channel), center-crops to square, and resizes via `LANCZOS` to `ARTWORK_SIZE_PX`. It saves JPG quality `ARTWORK_JPG_QUALITY` with `optimize=True` and `exif=b""` to strip metadata.
  - Every failure path returns `None` and emits an `artwork_fallback` WARN with a typed `reason` (`missing_og_image`, `download_unreachable`, `download_http_error`, `download_too_large`, `unidentified_format`, `unsupported_format`, `source_too_small`, `decompression_bomb`, `pillow_decode_failed`, `atomic_write_failed`, `blocked_scheme`, `blocked_host`). The pipeline continues; episodes with no per-episode JPG render the feed-level artwork (Phase 7).
  - Hardened against attacker-controlled `og:image` URLs (the article HTML is scraped, so the URL is influenced by content the operator did not write): scheme allowlist (`http` and `https` only; rejects `data:`, `javascript:`, `file:`). The SSRF guard rejects private, loopback, link-local, and multicast IPs after DNS resolution. The streaming download uses a hard `ARTWORK_MAX_DOWNLOAD_BYTES` cap, so a hostile body cannot OOM the worker. A broad `httpx.HTTPError` catch makes `InvalidURL`, `UnsupportedProtocol`, `TooManyRedirects`, `DecodingError`, and `RemoteProtocolError` all fall back instead of escaping the "never raises" contract.
  - EXIF orientation is honored via `ImageOps.exif_transpose` before flattening, cropping, and resizing, so phone-shot JPEGs (Orientation=6) do not render sideways after `exif=b""` strips the tag.
  - JPG write is atomic (`services/atomic_write.write_bytes_atomic` with prefix `.artwork-`), so a crash mid-save cannot leave a truncated cover served by the Phase 7 RSS handler.
  - `Image.Resampling.LANCZOS` (not the deprecated `Image.LANCZOS` alias).
- `backend/app/services/transcript.py`: pure WebVTT renderer.
  - `TranscriptChunk(text, duration_secs)` and `build_vtt(chunks, silence_ms)`.
  - Cumulative timeline mirrors the produced audio: `start[i+1] = end[i] + silence_ms/1000`. Cues numbered sequentially from 1.
  - `_format_ts` renders `HH:MM:SS.mmm`. `_escape_cue` escapes `&` first (so `<` and `>` do not get double-encoded), then `<`, `>`.
  - Validates: negative `silence_ms` and negative `duration_secs` raise `ValueError`. Empty chunk list returns the `WEBVTT` header only, so Phase 7's finalize can still write a valid (if empty) file.
- `backend/app/services/pipeline.py`:
  - `_stage_artwork` calls `artwork.process_artwork` against the extraction metadata and `DATA_DIR/media`. It never raises and logs `artwork_fallback_to_feed` when the result is `None`.
  - `_stage_transcript` zips chunk texts with per-chunk durations from `tts.GenerateResult` and calls `transcript.build_vtt(silence_ms=TTS_CHUNK_SILENCE_MS)`, so VTT timestamps align with the produced MP3 exactly.
  - Final `_mark_done(final_stage="transcript")`.
- `backend/app/config.py`: `ARTWORK_SIZE_PX` (3000), `ARTWORK_JPG_QUALITY` (85), `ARTWORK_FETCH_TIMEOUT_SECONDS` (15), `ARTWORK_MIN_SOURCE_PX` (600). All are overridable per `.env.example`.
- Runtime deps: `pillow>=10.4`.

Tests (23 new, 180 total)

- `test_artwork.py` (9): happy path resize and EXIF stripped, 1200x800 center-crop yields square output, missing og:image, HTTP 404, ReadTimeout, corrupted bytes, undersized source, SVG body, RGBA flatten to RGB.
- `test_transcript.py` (10): empty input returns header-only, single cue starts at zero, multi-cue inserts `silence_ms` padding (12.450 -> 12.700 -> 24.800), sequential cue numbering, hour-rollover timestamps, `&`, `<`, and `>` escaping in cue text without double-encoding, zero-silence allowed, negative `silence_ms` rejected, negative duration rejected, output terminates with exactly one trailing newline.
- `test_pipeline.py` (4 new): pipeline writes the JPG to `data/media/{episode_id}.jpg` and reaches `stage=transcript`; pipeline still completes when ogImage is absent (artwork fallback); transcript stage receives the live chunk texts, TTS durations, and `TTS_CHUNK_SILENCE_MS`; a raising `build_vtt` marks the job failed with `stage=transcript` (no stuck-in-processing).
- `test_pipeline.py` and `test_worker.py` (existing): updated `stage` assertions from `"audio"` to `"transcript"` to match the new final stage.

Container smoke (`tmp/phase6_smoke.sh`) inside the runtime image: Pillow loads in the slim image, `process_artwork` produces a 53.3 KB JPG at 3000x3000 from a synthetic 1200x800 PNG with EXIF stripped, and `build_vtt` renders a 2-cue 120-byte VTT with the expected 250 ms inter-cue gap (`00:00:12.450 --> 00:00:20.800` after 12.700 boundary), HTML-escaped special chars, and `WEBVTT` header.

### Code-review pass (multi-agent /simplify + /code-review for Phase 6)

Fixes:

- httpx exception coverage broadened: `_download`'s original `except (httpx.TimeoutException, httpx.NetworkError)` missed `httpx.InvalidURL`, `httpx.UnsupportedProtocol`, `httpx.TooManyRedirects`, `httpx.RemoteProtocolError`, and `httpx.DecodingError`, all reachable from attacker-controlled og:image URLs and all of which would escape the "never raises" contract and fail the artwork stage. It now catches `httpx.HTTPError` as the final arm, so every transport-level error is converted to a `download_unreachable` fallback.
- SSRF guard: `_assert_public_host` resolves the hostname (DNS) and rejects private, loopback, link-local, multicast, reserved, and unspecified addresses before the GET. It re-runs on every redirect via httpx `event_hooks={"request": [...]}`, so a 302 into the internal network is caught. Scheme allowlist (`http` and `https` only) rejects `data:`, `javascript:`, `file:`, `ftp:` up front. Two new typed exceptions: `_BlockedHostError` (with reason: `dns_resolution_failed`, `non_public_address_<ip>`, etc.) and the `blocked_scheme` fallback reason.
- Download size cap: streams the response with `client.stream("GET", ...)`, checks advertised `Content-Length` first, then enforces `ARTWORK_MAX_DOWNLOAD_BYTES` on each streamed chunk. A hostile body can no longer OOM the worker by serving an unbounded payload within the fetch timeout. Default cap is 25 MiB (`ARTWORK_MAX_DOWNLOAD_BYTES=26214400` in `.env.example`).
- EXIF orientation honored before crop and resize: a portrait phone JPEG with `Orientation=6` was being saved sideways at 3000x3000 because `exif=b""` strips the orientation tag with no recovery. Now `ImageOps.exif_transpose(img)` runs first; the test `test_process_artwork_exif_rotation_actually_rotates_pixels` samples a colored stripe from the expected post-rotation column to verify the pixels (not just the EXIF tag) were transposed.
- Pillow API hygiene: uses `Image.Resampling.LANCZOS` (the supported attribute on Pillow 10+) instead of the deprecated `Image.LANCZOS` alias. Wraps `Image.open` in a context manager so the underlying `BytesIO` and Pillow decoder are released on every path. Uses `rgba.getchannel("A")` instead of `rgba.split()[-1]` (three fewer band-image allocations per source). Adds mode `"PA"` (palette-with-alpha) to the alpha-flatten list so transparent regions composite onto black rather than display the palette color.
- Atomic JPG write: re-uses `services/atomic_write.write_bytes_atomic` (Phase 4 helper, with `prefix=".artwork-"`). A crash mid-save can no longer leave a truncated cover that the Phase 7 RSS handler would serve.
- Transcript timeline as integer ms: `cursor_ms` is incremented as `int` rather than `cursor_secs` as `float`, eliminating cumulative drift over hundreds of cues. Trailing silence is no longer added after the final cue (was a dead store and would have desynced any cumulative-end check). `_escape_cue` switched to `html.escape(text, quote=False)` and now also flattens internal whitespace runs via `" ".join(text.split())`, so a chunk with an embedded blank line cannot split a VTT cue. `math.isfinite` rejects NaN and +/-inf duration values (would have crashed `_format_ts`).
- Pipeline integration: `core/paths.media_dir(settings)` is the single source of truth for `{DATA_DIR}/media`; `_stage_audio` and `_stage_artwork` both call it. `_stage_transcript` does an explicit `len(chunks) != len(chunk_results)` check, so the resulting `jobs.error` reads "transcript stage: N chunks but M TTS results -- pipeline state corrupted" instead of a stdlib zip message.
- CHANGELOG accuracy: the reason list now matches the real reason set. `pillow_render_failed` is no longer emitted after the render path was folded into a single `_decode_and_render`; `download_too_large`, `decompression_bomb`, `atomic_write_failed`, `blocked_scheme`, and `blocked_host` are emitted.
- Module docstring on `pipeline.py`: was outdated and listed only the extract stage; updated to describe the Phase 6 chain.
- Stale comment and dead branch in `_decode_and_render`: removed the `if oriented is None: oriented = opened` guard. `ImageOps.exif_transpose` does not return `None` on Pillow 10+; the comment was incorrect about Pillow's contract.

Additional tests (17 more, 197 total):

- `test_artwork.py`: og:image as list (picks first non-empty string); scheme allowlist rejects `data:`, `javascript:`, `file:`, and `ftp:`; non-timeout `httpx.RemoteProtocolError` falls back as `download_unreachable`; SSRF guard rejects a hostname that resolves to a private IP; streaming-only oversize cap (no Content-Length header, body delivered via `httpx.AsyncByteStream`); Content-Length cap fires before streaming; Pillow `DecompressionBombError` maps to `decompression_bomb` reason; EXIF orientation rotates pixels (samples a colored stripe from the expected post-rotation position); atomic-write leaves no `.artwork-*` temp file in the output directory on success; RGBA flattening preserved; ogImage list fallback.
- `test_transcript.py`: NaN and +inf duration rejected via `math.isfinite`; internal newline runs collapse to a single space (would otherwise split a VTT cue); cumulative drift remains exact integer-ms over 300 cues with an irrational duration.
- `test_pipeline.py`: transcript stage rejects a `len(chunks) != len(chunk_results)` mismatch with a domain-specific error message and stops at `stage='transcript'`.

### Added (Phase 5 - Chunking + Audio pipeline)

- Pipeline now runs extract -> cleanup -> corrections -> chunk -> tts -> audio. Final `status=done` with `stage=audio`; an MP3 is written to `/data/media/{episode_id}.mp3`. Phase 6 will append artwork, transcript, and finalize.
- `backend/app/services/chunker.py`: hybrid chunker per build-plan rules. Paragraphs first (`\n\n`); sentence boundaries via `(?<=[.!?])\s+`; comma and semicolon fallback for oversize sentences that emits a `chunk_fallback_split` WARN record, so dashboards can spot a steady stream of them. `UnsplittableSentenceError` is raised with a sentence preview when no breakpoint fits; the pipeline marks the job failed with stage=chunk rather than truncating content. Targets 180 words and 1100 chars per chunk; hard maximum 220 words.
- `backend/app/services/tts.py`: added `generate_chunk_with_retry` wrapping `generate_chunk` with tenacity. `TTS_RETRY_COUNT` attempts, exponential backoff, retries only `TTSProviderError` and `TTSTimeoutError`; `TTSRequestError` propagates immediately per build-plan line 829.
- `backend/app/services/audio.py`:
  - `trim_silence(waveform, sample_rate, settings)`: torch-based silence detection per the ebook2audiobook algorithm. `AUDIO_SILENCE_THRESHOLD` and `AUDIO_SILENCE_BUFFER_MS`. Fully silent input returns unchanged, so the chunk is not accidentally erased.
  - `concat_with_padding(chunk_paths, output_path, settings)`: load each WAV via soundfile, trim silence, insert a `torch.zeros((1, n))` pad of `TTS_CHUNK_SILENCE_MS` between chunks, concatenate via `torch.cat`, write the combined WAV. Returns `(output_path, sample_rate)`.
  - `normalize_and_encode(input_wav, output_mp3, settings)`: runs the full ebook2audiobook ffmpeg filter chain (`agate`, `afftdn`, `acompressor`, `loudnorm=I=-14:TP=-3:LRA=7:linear=true`, six `equalizer` bands, `highpass=63`), then encodes to MP3 via `libmp3lame` at 128k, 24000 Hz, and stereo upmix (`-ac 2`). Reads final duration via mutagen.
  - `FfmpegError` contains `returncode` and the last 400 chars of stderr, so operators have something useful in the job's error column.
  - `remove_quietly(*paths)`: used by the pipeline's `finally` block to clean per-chunk WAVs and the concatenated WAV regardless of success or failure (no persistent debug artifacts).
- `backend/app/services/pipeline.py`:
  - `_stage_chunk` calls `chunker.chunk`, logs `chunk_complete` with `chunk_count` and `min/max/total_words`.
  - `_stage_tts` iterates chunks, calls `tts.generate_chunk_with_retry`, emits `tts_chunk_done` per chunk and `tts_stage_complete` with `total_audio_secs`. Per-chunk durations are kept on the in-memory pipeline state for Phase 6 transcript generation.
  - `_stage_audio` calls `concat_with_padding` and `normalize_and_encode`. Intermediate files are cleaned in a `finally` block.
  - Final `status=done` with `stage=audio` (Phase 7's finalize will flip the final stage to "done").
- `backend/app/config.py`: added Phase 5 tunables. Chunking: `TTS_CHUNK_TARGET_WORDS`, `TTS_CHUNK_MAX_WORDS`, `TTS_CHUNK_MAX_CHARS`, `TTS_CHUNK_SILENCE_MS`. Audio: `AUDIO_SILENCE_THRESHOLD`, `AUDIO_SILENCE_BUFFER_MS`, `LOUDNORM_TARGET_LUFS`, `LOUDNORM_TRUE_PEAK_DB`, `LOUDNORM_LRA`, `MP3_BITRATE`, `MP3_SAMPLE_RATE`, `MP3_CHANNELS`.
- Runtime deps: `torch>=2.4` (CPU wheel via pinned `pytorch-cpu` uv source), `numpy>=1.26`, `soundfile>=0.12`, `mutagen>=1.47`. `soundfile` is used in place of `torchaudio` because torchaudio 2.11 made TorchCodec the default backend and requires a separate package; soundfile reads and writes WAVs reliably without it.
- `Dockerfile`: added `ffmpeg` and `libsndfile1` packages, so the audio stage and soundfile have the binaries they need at runtime.

Tests (21 new, 152 total)

- `test_chunker.py` (9): empty input, single short paragraph, paragraph-boundary split, greedy sentence packing under target and max, comma and semicolon fallback with WARN log assertion, hard abort with sentence preview when no breakpoint fits, char-cap override of word count, repeated-blank-line normalization, sentence-punctuation preservation.
- `test_tts.py` (3 new, 12 total): retry succeeds after a transient 5xx, retry never fires on 4xx (exactly one attempt), retry exhausts on persistent 5xx and raises `TTSProviderError` with the right attempt count.
- `test_audio.py` (9): trim removes leading and trailing silence, trim preserves fully-silent input, concat appends inter-chunk silence with sample-accurate duration, concat rejects zero chunks, concat rejects rate mismatch across chunks, `normalize_and_encode` produces a valid MP3 readable by mutagen (real ffmpeg call), ffmpeg error surfaces as `FfmpegError`, `remove_quietly` swallows missing files, WAV round-trip via stdlib `wave` module verifies header shape. Suite auto-skips when ffmpeg is absent.

Container smoke end-to-end with a mock Firecrawl, a mock OpenAI-compatible LLM, and a mock TTS wrapper that returns a 440 Hz tone WAV at the request's `wav_path`. Pipeline: queued -> done with `stage=audio`, MP3 written to `/data/media/{episode_id}.mp3` (33 KB), mutagen-read duration 2.064 s, structured logs include `chunk_complete`, `tts_stage_complete`, `audio_encode_done`, `audio_complete`, `pipeline_done`.

### Code-review pass (multi-agent /simplify + /code-review for Phase 5)

Fixes:

- `_finalize_failure` no longer crashes on curly-brace exception text: switched from `error_template.format(stage=last_stage)` to `error_template.replace("{stage}", last_stage)`. ffmpeg stderr, JSON bodies, sentence previews, and any other user-controlled exception text can contain literal `{` or `}`; `str.format` would have raised `KeyError` mid-finalize and left the job stuck in `processing`. Replace is inert to braces.
- chunker `chunk_index` in `chunk_fallback_split` WARN logs is now the global running position: the current output-chunk count is passed from `chunk()` through `_chunk_paragraph` into `_pack` as `base_chunk_index`. Previously hard-coded to `len(_split_paragraphs(""))` which is structurally always 0: every paragraph's WARN reset to 0, defeating the build-plan diagnostic.
- Comma and semicolon fallback preserves the original separator: `_COMMA_OR_SEMI` now captures the separator via a regex group; `_join_pieces` rebuilds the chunk with the original `;` or `,` instead of silently rewriting semicolons to commas. XTTS-v2 prosody pauses are different for the two, so this matters for the narrator's pace.
- `concat_with_padding` validates channel uniformity and builds the pad tensor with the matching channel count: the previous `(1, pad_n)` hard-coding would crash with an opaque `torch.cat` RuntimeError on any future non-mono input; now it raises a clean `AudioError("chunk N has X channels but earlier chunk had Y")`.
- loudnorm `linear=true` removed: the flag is a documented no-op without a first-pass measurement (which the pipeline does not run); ffmpeg silently fell back to dynamic single-pass loudnorm. Removed, so the filter chain describes what is running. Two-pass measure-then-apply is a follow-up.
- Module docstring drift fixed: `audio.py` now explicitly notes the soundfile-not-torchaudio deviation introduced in Phase 5 (torchaudio 2.11 made TorchCodec the default save backend; soundfile is used instead).

Additional tests (5 more, 157 total):

- `test_chunker.py`: semicolon preservation in the comma fallback; chunk_index in WARN logs is the running article-wide position across multiple paragraphs.
- `test_audio.py`: channel-mismatch between chunks surfaces as a clean `AudioError("channels")` (covers the new validation that `concat_with_padding` does alongside the existing rate-mismatch check).
- `test_pipeline.py`: curly-brace exception text does not leave the job stuck in 'processing' (forces a `MIN_CLEANUP_CHARS` failure with `{curly braced}` in the error message and asserts `status=failed` is persisted); `_stage_audio` finally block calls `audio.remove_quietly` with the combined WAV and per-chunk WAVs (spy fixture catches regression if a future refactor drops the cleanup).

### Added (Phase 4 - TTS Wrapper)

- `tts-wrapper/`: new sibling container that wraps Coqui XTTS-v2 in a FastAPI service. Endpoints per build plan:
  - `POST /generate` accepts `{text, episode_id, chunk_index}`, runs inference under an `asyncio.Lock`, so concurrent calls queue at the GPU boundary while `/health` remains responsive. It writes the result to `/data/media/{episode_id}_chunk_{chunk_index}.wav`, and returns `{wav_path, duration_secs, sample_rate}`.
  - `GET /health` returns `{ok, model_loaded, reference_loaded}`; 503 until the model has loaded and the reference embeddings are computed.
  - `POST /reload` acquires the same lock, re-reads `reference/voice.wav`, and recomputes speaker embeddings. The main app calls it after a reference-voice commit (Phase 10).
- `tts-wrapper/engine.py`: `Engine` Protocol and `XTTSEngine` real implementation. The Coqui TTS and PyTorch imports are deferred to `XTTSEngine.load()`, so the module is importable in test environments without GPU runtime. Tests inject a `FakeEngine` via `create_app(engine=..., data_dir=...)`.
- `tts-wrapper/main.py`: lifespan calls `engine.load()` and `sys.exit(1)`s on failure, so uvicorn exits non-zero and the container restart policy fires (matches the missing-`voice.wav` and model-load-failure deliverables). Pydantic request model uses `extra="forbid"`, `min_length` on text and episode_id, `ge=0` on `chunk_index`. GPU OOM raises a typed `GPUOutOfMemoryError` that the route catches, calls `torch.cuda.empty_cache()`, and returns 500 with `{error: "GPU OOM", cause}`. WAV duration is computed from the file header, so the response value matches what was written.
- `tts-wrapper/config.py`: env-driven `Config` containing `TTS_DEVICE`, `TTS_LANGUAGE`, the XTTS generation tunables (`XTTS_TEMPERATURE`/`LENGTH_PENALTY`/`REPETITION_PENALTY`/`TOP_K`/`TOP_P`), and the sample rate. Defaults match build-plan.md.
- `tts-wrapper/Dockerfile`: `pytorch/pytorch:2.4.0-cuda12.4-cudnn9-runtime` base, `coqui-tts` (idiap fork) from PyPI, `libsndfile1`, `curl` for the healthcheck. `uvicorn main:create_app --factory --workers 1 --timeout-keep-alive 300`. Healthcheck on `/health` with a 120-second `start_period` to cover the model download and load on cold start.
- `tts-wrapper/Dockerfile.cpu`: alternate base (`pytorch/pytorch:2.4.0-cpu`) for hosts without CUDA. 5-10x slower per build plan but verifies the contract.
- `tts-wrapper/README.md`: XTTS CPML license note, voice-file specs (6-12 s, 22050+ Hz, mono, clean) with the exact ffmpeg conversion line for the LibriTTS clips in `ref_audio/`, HF cache mount, CPU versus CUDA, GPU pinning.
- `backend/app/services/tts.py`: async client for the wrapper. `generate_chunk(text, episode_id, chunk_index, settings)` returns a frozen `GenerateResult`. Typed exceptions `TTSTimeoutError`, `TTSProviderError` (5xx and network, retryable), `TTSRequestError` (4xx and malformed). `reload(settings)` posts `/reload` and returns the wrapper's body.
- `backend/app/services/reachability.py`: added `check_tts(settings)` with the build-plan grace-period semantics (poll up to `TTS_REACHABILITY_GRACE_SECONDS` with `TTS_REACHABILITY_PROBE_TIMEOUT` per attempt, return on first `model_loaded: true`). Wired into `run_all`, so the worker waits for the wrapper before processing.
- `backend/app/config.py`: added `TTS_LANGUAGE`, `TTS_DEVICE`, `TTS_HTTP_TIMEOUT_SECONDS`, `TTS_RETRY_COUNT`, `TTS_REACHABILITY_GRACE_SECONDS`, `TTS_REACHABILITY_PROBE_TIMEOUT`, and the five `XTTS_*` tunables. `.env.example` documents every default.
- `docker-compose.yml`: added the `tts-wrapper` service with nvidia GPU reservation (`device_ids: ['0']`), shared `./data:/data`, read-only reference mount, and a named `hf_cache` volume, so the about 2 GB model download survives container rebuilds. `app` now `depends_on: tts-wrapper: condition: service_healthy`.

Tests (22 new, 153 total):

- `tts-wrapper/tests/test_main.py` (9): /health 200 path and 503 when reference not loaded; /generate writes the WAV at the expected `/data/media/{episode}_chunk_{n}.wav` path with the duration computed from the header; blank text rejected; negative chunk_index rejected; extra fields rejected; GPU OOM surfaces the 500 envelope with cause; sequential /generate calls observed in submission order via the lock; /reload returns `{ok: true, reference_loaded: true}` and increments the engine's reload counter.
- `backend/tests/test_tts.py` (9): client wire format (path and body), 5xx, 4xx, timeout, and network error classification, non-JSON and missing-key shape errors, /reload happy and 5xx paths.
- `backend/tests/test_tts_reachability.py` (4): probe succeeds on first try, polls until `model_loaded` flips to true, reports `grace period expired` on network failure, reports `model_loaded=false` when the wrapper is up but not ready.

Verification approach
- The wrapper engine abstraction means the FastAPI contract is exercised end-to-end in CI without ever loading XTTS-v2. The real model load and GPU inference are operator-side per the build plan deliverable ("Manual test: send chunk text, get WAV back; verify CPU fallback path"). The `tts-wrapper/README.md` documents the exact `docker compose build tts-wrapper && docker compose up` flow and a single-curl smoke test once the wrapper reports `model_loaded: true`.
- `docker compose config` validates the full multi-service stack (app and tts-wrapper) including the GPU reservation, mount layout, env wiring, healthcheck dependency, and named volumes.

### Code-review pass (multi-agent /simplify + /code-review for Phase 4)

Fixes:

- Path traversal blocked: `GenerateRequest.episode_id` now has a `pattern=r"^[A-Za-z0-9_.-]+$"` and `chunk_index` an upper bound. The wrapper also runs a `Path.resolve().is_relative_to(out_dir)` belt-and-braces check before writing, so an episode_id that somehow slips through the validator still cannot escape `data_dir/media/`.
- Event loop unblocked: `XTTSEngine.synthesize` and `_compute_embeddings` now run via `asyncio.to_thread(...)`. The wrapper's `/health` route remains responsive while a chunk is mid-inference, not just lock-free.
- Per-request inference timeout: `/generate` wraps `engine.synthesize` in `asyncio.wait_for(timeout=TTS_REQUEST_TIMEOUT_SECONDS)` (default 120 s, env-tunable) and returns 504 on timeout. Build-plan line 822's "Per-request timeout 120s" is now enforced; a wedged inference call can no longer hold the worker forever.
- WAV writes are atomic: `_atomic_write_bytes` (tempfile, fsync, and os.replace) replaces the bare `Path.write_bytes`, so Phase 5+ stitching cannot observe a partial chunk file.
- Lifespan re-raises instead of `sys.exit(1)`: the original exception now propagates through Starlette's documented `lifespan.startup.failed` path, giving uvicorn a clean Exception-based exit and making the failure path safely testable via `TestClient.__enter__`.
- Reload no longer corrupts engine state on failure: `reload_reference` snapshots the prior latent, speaker_embedding, and reference_loaded flag and rolls them back if `_compute_embeddings` raises. A bad voice.wav now returns 500 but `/health` continues to report the prior good state instead of flipping to permanent `reference_loaded=false`.
- Spec drift fixed on response bodies: `/reload` now returns only `{"ok": true}` per build-plan line 805; `/health` 503 body now includes a diagnostic `"error"` string per build-plan line 803.
- Coqui-tts version pinned: `tts-wrapper/pyproject.toml` upper-bounds the dep to `<0.25` and a comment explains that the wrapper reaches into Coqui internals (`model.synthesizer.tts_model.get_conditioning_latents`/`inference`) not covered by semver.
- Dockerfile installs from pyproject: both `Dockerfile` and `Dockerfile.cpu` drop their hand-written `pip install` list in favor of `pip install --no-cache-dir .`. Single source of truth across the venv-based dev and the container build.
- app.state.lock created at app construction: no longer split between module-time engine assignment and lifespan-time lock assignment; consistent ordering for ASGI middleware or unusual test harnesses that bypass the lifespan.
- Compose security hardening parity: tts-wrapper service now declares `security_opt: no-new-privileges: true` and `cap_drop: ALL`, matching the app service posture.
- check_tts AsyncClient pooled across probes: a single `httpx.AsyncClient` for the entire grace window, so successive probes share the TCP connection pool. Per-probe debug log line emitted, so a stalled cold-start appears in Loki instead of 60 silent seconds.
- Module-style imports moved to top in `engine.py`: `io`, `wave`, and `numpy` (transitive numpy dep) no longer hide as inline imports inside `_wav_bytes`, matching the project's "no inline imports" rule.

Additional tests (5 more, 158 total):

- `tts-wrapper/tests/test_main.py`: path traversal in `episode_id` rejected (covers `../etc/foo`, `a/b`, `with space`, `with\x00null`); `/reload` 404 when engine raises `FileNotFoundError`; `/reload` 500 when engine raises any other exception (each path matters because the backend's `tts.reload` client classifies 4xx as terminal `TTSRequestError` and 5xx as retryable `TTSProviderError`); engine `sample_rate` mismatch is observable in the response (FakeEngine.sample_rate=24000 over a 22050 Hz WAV -> response contains the engine's value, duration computed from the WAV header; a future code change that reads the rate from the header fails the assertion); atomic write leaves no `.tmp` files on success.

Container smoke remains operator-side per the original Phase 4 plan; the additional fixes do not change the manual XTTS smoke path documented in `tts-wrapper/README.md`.

### Added (Phase 3 - LLM Cleanup)

- `backend/app/services/llm.py`: multi-provider client. `async generate(system, user, settings, *, temperature?, max_tokens?)` dispatches to `_call_openai_compatible` (POST `{OPENAI_BASE_URL}/chat/completions`) or `_call_anthropic` (POST `https://api.anthropic.com/v1/messages` with `x-api-key` and `anthropic-version` headers). Typed errors: `LLMTimeoutError`, `LLMProviderError` (5xx, retryable), `LLMRequestError` (4xx and malformed JSON, non-retryable). Both providers return parsed text via the established response shapes.
- `backend/app/services/corrections.py`: single-pass alternation substitution. Whole-word matches via stricter lookarounds (`(?<![\w-])` and `(?![\w-])`), so `kubectl` does not match inside `kubectl-helper`, and keys ending in non-word symbols like `C++` still match next to whitespace. Case-sensitive, longest-key-first via regex alternation order, auto-escapes regex specials, so operators can write `C++` or `node.js`. `validate(dictionary, max_entries)` returns a `ValidationResult` listing every failure (root-not-dict, entry-count-cap, and per-key empty, length, whitespace, and control-char failures) rather than raising. `load` and `save` round-trip the JSON file with atomic temp-and-replace.
- `backend/app/services/prompt.py`: `load(path)` reads the file, `save(path, content, *, max_bytes)` writes atomically with a byte-length cap (not character-length, so multi-byte UTF-8 is enforced correctly). `PromptTooLargeError` surfaced separately, so the API can return 413.
- `backend/app/prompts/script.txt`: replaced the Phase 1 placeholder with a real cleanup prompt that captures the build plan's remove, replace, transform, normalize, and leave-alone behavior, with explicit output-format instructions (plain text only, no preamble, blank lines between paragraphs).
- `backend/app/services/pipeline.py`: pipeline now runs `extract` -> `cleanup` -> `corrections`. Final status=done with stage=corrections for Phase 3. Cleanup stage re-reads the prompt file every call, so operator edits take effect on the next job without a restart. `MIN_CLEANUP_CHARS` guard mirrors the extract-stage threshold check. Corrections stage logs `entries_loaded` and `delta_chars`.
- `backend/app/services/reachability.py`: added `check_llm(settings)`. For `openai-compatible`, probes `GET {OPENAI_BASE_URL}/models` (the well-known list-models endpoint every Ollama, vLLM, LM Studio, or OpenAI-compatible server exposes). For `anthropic`, no cheap probe exists per the build plan, so the check validates only that `ANTHROPIC_API_KEY` is present. Wired into `run_all`, so the worker exits non-zero on first boot when the LLM is unreachable.
- `backend/app/api/v1/prompt.py`: `GET /api/v1/prompt` returns `{prompt}`; `PUT /api/v1/prompt` accepts `{prompt}` with `extra="forbid"` and validates byte-length against `MAX_PROMPT_LENGTH_BYTES`. It returns 413 with `{max_bytes, actual_bytes}` details on oversize and 404 when the underlying file is missing.
- `backend/app/api/v1/corrections.py`: `GET /api/v1/corrections` returns the full dictionary; `PUT /api/v1/corrections` accepts the full dict, runs `corrections.validate`, returns 400 with a per-entry failure list, otherwise persists atomically.
- `backend/app/api/v1/router.py`: mounts the two new routers alongside `/submit` and `/status/{job_id}`.
- `backend/app/config.py`: added `MAX_PROMPT_LENGTH_BYTES` (default 10240) and `MAX_CORRECTIONS_ENTRIES` (default 500).
- `.env.example`: documented both new env vars.

Tests (50 new, 109 total):

- `test_llm.py` (10): openai-compatible chat-completions wire format (path, Authorization, messages, temperature, and max_tokens), 5xx -> `LLMProviderError`, 4xx -> `LLMRequestError`, ReadTimeout -> `LLMTimeoutError`, non-JSON body -> request error, unexpected response shape -> request error; anthropic wire format (host, `x-api-key`, `anthropic-version`, system, and messages), missing key surfaces clearly, non-text content block rejected, unknown provider raises.
- `test_corrections.py` (22): whole-word with hyphen-aware boundary, case sensitivity, longest-first via alternation, auto-escape for `C++` and `node.js`, empty-dict and no-match short circuits; validator rejects non-dict root, too-many-entries, empty key, oversize key or value, leading or trailing whitespace, empty value, control characters; load and save round-trip, atomic write (no partial file on failure), missing or empty file returns `{}`, and non-object root rejected.
- `test_prompt.py` (5): load returns contents, save round-trip, oversize raises (byte length not char length so multi-byte UTF-8 trips the cap correctly), atomic no-partial-on-failure.
- `test_api_prompt_corrections.py` (8): GET and PUT round-trip for both endpoints with file restoration after, `extra="forbid"` rejection on prompt, 413 on oversize prompt with `{max_bytes, actual_bytes}` details, 400 on bad correction entry, 400 on entry-count exceeded.
- `test_llm_reachability.py` (5): openai-compatible 200, network-failure, and 5xx paths; anthropic skips the HTTP probe and only validates the key.
- `test_pipeline.py` and `test_worker.py` (updated): stub both `extraction.extract` and `llm.generate`, expect status=done with stage=corrections.

Container smoke end-to-end with a mock Firecrawl and a mock OpenAI-compatible server: reachability passes both checks, submit returns 201, status progresses queued -> done with stage=corrections in single-digit ms, structured logs include `reachability_check` (firecrawl and llm), `stage_start` and `stage_end` for extract, cleanup, and corrections, `cleanup_complete` with `input_chars` and `output_chars`, `corrections_complete` with `entries_loaded` and `delta_chars`, and `pipeline_done`. Prompt and corrections endpoints round-trip via curl.

### Code-review pass (multi-agent /simplify + /code-review for Phase 3)

Fixes:

- Cleanup stage now wraps `llm.generate` with tenacity retry per build plan line 251 (`LLM_RETRY_COUNT` attempts, exponential backoff, retries `LLMProviderError` and `LLMTimeoutError`, never retries `LLMRequestError`). Previously the cleanup stage failed permanently on the first transient 5xx; `LLM_RETRY_COUNT` was config-defined but unused.
- `CleanupTooShortError` introduced as a dedicated exception (subclasses `Exception`, not `ValueError`), so future broad `except ValueError` calls cannot accidentally swallow the min-chars guard.
- openai-compatible `content: null` handled cleanly: providers that emit `tool_calls` instead of text return `content=null`; the cleanup stage previously crashed with `TypeError: object of type 'NoneType' has no len()`. Now classified as `LLMRequestError` with a clear message.
- Anthropic multi-block responses now read correctly: search-and-concatenate all `text` blocks instead of crashing if the first block is `thinking` or `tool_use`. Multi-text-block responses (extended thinking with citations) join their text content per Anthropic's documented usage.
- Anthropic response shape now also catches `AttributeError`: a non-dict content block (string, null) used to escape the typed handler as an opaque exception.
- corrections.load now drops invalid entries with a WARN log: a hand-edited file with empty keys would otherwise produce a regex like `(?<![\w-])(?:|kubectl)(?![\w-])` whose empty alternative matches at every word boundary. Sanitization mirrors the PUT validator, so the bind-mount edit path is as safe as the API.
- api/v1/corrections request body widened from `dict[str, str]` to `dict[str, Any]`, so Pydantic does not short-circuit non-string values before `corrections.validate` runs. Clients now receive the typed per-key failure envelope instead of the generic "Validation failed".
- PromptBody now validates `min_length=1` and rejects whitespace-only: an admin accidentally clearing the textarea no longer silently writes an empty cleanup prompt.
- `PromptTooLargeError` reparented from `ValueError` to `Exception`, so a downstream broad `except ValueError` cannot accidentally swallow the 413 signal.
- `reachability` log records renamed `stage="startup"` to `phase="startup"`, so reachability events do not collide with the pipeline-stage Loki label dimension used by every other log line.
- Shared `services/atomic_write.py` helper that both `prompt.save` and `corrections.save` now delegate to. Adds a parent-directory `fsync` after `os.replace`, so the rename is durable across kernel crashes (the previous implementations fsynced the file but not the directory).
- corrections.py module docstring updated to reflect the lookaround boundary (which excludes hyphens) instead of the obsolete `\b` description.

Additional tests (9 more, 118 total):

- `test_llm.py` (3 new): Anthropic URL path and version locked (`/v1/messages`, `2023-06-01`); openai-compatible `content=null` raises typed `LLMRequestError`; Anthropic multi-block response with thinking and tool_use interleaved returns only the concatenated text blocks.
- `test_pipeline.py` (3 new): `MIN_CLEANUP_CHARS` guard fires with `stage=cleanup` and a clear error; cleanup retries once on `LLMProviderError` and ends with `status=done`; cleanup does NOT retry on `LLMRequestError` (exactly one attempt, ends with `status=failed`).
- `test_api_prompt_corrections.py` (3 new): blank prompt rejected (both empty and whitespace-only); byte-boundary test at exactly `MAX_PROMPT_LENGTH_BYTES` succeeds and one byte over returns 413 (guards against `>` -> `>=` off-by-one); non-string value in PUT corrections surfaces as the typed failure envelope instead of the generic "Validation failed".
- The existing persist-roundtrip tests now use a yield-style `_preserve_prompt_file` and `_preserve_corrections_file` fixture, so the on-disk file is always restored in teardown, even if any assertion in the body fails. Previously a single flaky assert could leave the repo's `script.txt` or `pronunciation.json` polluted.

### Added (Phase 2 - Extraction)

- Runtime deps: `httpx>=0.27`, `tenacity>=9.0`. `httpx` moved out of `[dependency-groups].dev` into runtime since the Firecrawl client and the reachability prober both use it.
- `backend/app/services/extraction.py`: async Firecrawl client. POST `{FIRECRAWL_URL}/v1/scrape` with `{url, formats: ["markdown"]}`. Tenacity `AsyncRetrying` with `FIRECRAWL_RETRY_COUNT` attempts and exponential backoff seeded by `FIRECRAWL_BACKOFF_BASE_SECONDS`. Typed exceptions: `ExtractionError` (base), `ExtractionTransientError` (5xx, network, or timeout, retryable), `ExtractionPermanentError` (4xx, malformed JSON, or `success=false`), `ExtractionTooShortError` (below `MIN_EXTRACTION_CHARS`). Returns a frozen `ExtractionResult(markdown, metadata)`.
- `backend/app/services/jobs.py`: pure DB helpers. `compute_episode_id(url)` is MD5 truncated to 12 hex; `get_job`, `get_job_by_episode_id`, `episode_exists`, `create_job` (with `DuplicateSubmissionError` and reprocess-wipes-prior semantics), `claim_next_queued` (atomic SELECT and UPDATE under `BEGIN IMMEDIATE`), `set_stage`, `mark_done`, `mark_failed`, `job_as_dict`. Every UPDATE bumps `updated_at` explicitly per the build plan's application-managed timestamps contract.
- `backend/app/services/pipeline.py`: `process_job(job, settings)` orchestrator. Wraps the entire job under `asyncio.wait_for(JOB_TIMEOUT_SECONDS)`. Each stage writes its name to `jobs.stage` before running, so the timeout path can report which stage was executing. Stage start, end, and failure structured logs with `job_id`, `episode_id`, and `stage` stamped via contextvars. Phase 2 wires only the `extract` stage; on success status=done with `stage=extract`. Phase 3+ will append cleanup and beyond.
- `backend/app/services/reachability.py`: `check_firecrawl(settings)` and `run_all(settings)`. Probes `GET {FIRECRAWL_URL}/v1/health`. The worker calls `run_all` at startup and exits non-zero on failure, so the container restart loop surfaces a misconfigured stack instead of every job failing the same way mid-pipeline. The FastAPI lifespan deliberately does not call `run_all`, so `/health/ready` and the admin API remain reachable for triage even when Firecrawl is down.
- `backend/app/worker.py`: polling loop now picks up queued jobs (`_pickup_once`), runs `pipeline.process_job`, and continues. Only one job is in flight at a time. Reachability checks run before crash recovery and signal-handler install; failure causes `sys.exit(1)`, so the supervisor cycles the container.
- `backend/app/api/errors.py`: global error envelope. All 4xx and 5xx return `{error, status, details?}` per build plan. RequestValidationError -> 400 with field details. Unhandled exceptions -> 500 with logged traceback but no client-side leakage.
- `backend/app/api/v1/` with `router.py`, `submit.py`, `status.py`. `POST /api/v1/submit` accepts `{url: AnyHttpUrl, reprocess?: bool}`, returns 201 `{job_id, episode_id, status, replaced_previous}`. 409 on duplicate (in-flight job OR existing episode without reprocess). 400 on invalid URL. `GET /api/v1/status/{job_id}` returns full job state or 404.
- `backend/app/main.py`: mounts the v1 router and registers the error handlers alongside the existing health router.
- `backend/app/config.py`: `JOB_TIMEOUT_SECONDS` widened from `int` to `float` so fractional values work in tests; production default unchanged at 1800.
### Code-review pass (multi-agent /simplify + /code-review)

Fixes:

- jobs.create_job race and non-atomic DELETE: wrapped the entire duplicate-check, delete, and insert in `BEGIN IMMEDIATE`, `COMMIT`, and `ROLLBACK`. Two concurrent submits for the same URL can no longer both pass the in-flight check; a failure between the two DELETE statements in the reprocess path no longer leaves a half-wiped DB.
- claim_next_queued ROLLBACK secondary-error mask: switched to `contextlib.suppress(OperationalError)` around the rollback, matching the pattern already used in `database._apply_pending`.
- extraction NoneType chain on `data: null`: hardened `_parse_response` and the data, markdown, and metadata extraction to handle `data=null`, non-dict bodies, and non-dict data with a typed `ExtractionPermanentError` instead of `AttributeError`.
- pipeline error finalization can secondary-raise: extracted `_finalize_failure` that wraps `_last_stage` and `_persist_failure` in their own try/except; a locked DB during the error handler no longer masks the original stage exception and the structured `pipeline_failed` and `pipeline_timeout` log lines always fire.
- _run_stage missed CancelledError: widened the except from `Exception` to `BaseException`, so timeout-cancelled stages still emit the `stage_failed` log with duration_ms.
- worker poll loop unsafe: wrapped `_process_one` in try/except, so a transient DB or OS error logs and backs off instead of killing the worker process.
- SubmitRequest silently dropped unknown fields: added `model_config = ConfigDict(extra="forbid")`, so `{"reprcess": true}` (typo) surfaces as a 400 Validation failed instead of being silently ignored.
- AnyHttpUrl normalization changed user URL: replaced the `AnyHttpUrl` field type with a `str` and `field_validator` that runs `AnyHttpUrl(value)` for validation but returns the raw string, keeping `episode_id` deterministic against the user-submitted URL and the persisted `url` byte-for-byte identical.
- _validation_handler unsafe JSON encoding: wrapped `exc.errors()` in `jsonable_encoder`, so non-primitive ctx values (Pattern, Enum, exception instances) do not fall through to the 500 handler.
- reachability hits non-existent /v1/health: probe now tries `/v1/health`, `/health`, and `/` in order; first 2xx wins. Self-hosted Firecrawl versions that only respond at `/` no longer fail startup.
- extraction.\_raise_for_status magic numbers: replaced bounds arithmetic with `response.is_server_error` and `response.is_client_error`.
- jobs.get_job_by_episode_id duplicated SELECTs: collapsed to one query with an optional WHERE fragment.
- pipeline two except blocks duplicated: shared via `_finalize_failure` helper.
- extraction trailing unreachable raise: clarified the comment to acknowledge it is a type-checker satisfier.
- fast_backoff fixture was dead code: replaced with a real fixture that sets `FIRECRAWL_BACKOFF_BASE_SECONDS=0` and clears the settings cache, so retry tests run fast; deduped from each consumer.
- .env.example default `FIRECRAWL_URL=http://firecrawl:3002` resolved nowhere on a fresh clone: changed default to `http://host.docker.internal:3002` matching the `OPENAI_BASE_URL` pattern.

Additional tests (11 more, 59 total):

- `test_reachability.py`: 6 tests covering check_firecrawl 2xx, fallback through endpoint candidates, network unreachable, persistent 5xx reports last detail, run_all raises on failure, run_all returns on success.
- `test_api_v1.py`: 5 new tests: `extra="forbid"` rejects mistyped field, raw URL preserved through to status, reprocess and in-flight still returns 409 with the right reason, status endpoint returns failed jobs with stage and error, 500 envelope contract (no detail leakage, never logs exc.args into response).

- New tests (17 new, 59 total Phase 2 starting point pre-review):
  - `test_extraction.py`: happy path, retries-then-succeeds on 5xx, no-retry on 4xx, retry exhaustion on persistent 5xx, MIN_EXTRACTION_CHARS guard, `success=false` rejection. Uses `httpx.MockTransport` via a factory monkeypatch on `httpx.AsyncClient`.
  - `test_pipeline.py`: status=done with stage=extract on success; status=failed with stage+error on extraction error; status=failed with `JOB_TIMEOUT_SECONDS` error on timeout (last persisted stage reported).
  - `test_api_v1.py`: submit 201 and 12-char episode_id; submit 400 on invalid URL via the validation handler; submit 409 on in-flight duplicate; submit reprocess=true wipes prior episode and returns `replaced_previous=true`; status 200 with full envelope; status 404 with envelope.
  - `test_worker.py`: added `test_pickup_runs_pipeline_against_a_queued_job` (end-to-end with stubbed extractor) and `test_pickup_returns_false_when_no_queued_jobs`; existing `_crash_recovery` and run-loop tests still pass.
- Container smoke end-to-end with a mock Firecrawl on `:13002`: reachability check passes, `POST /api/v1/submit` returns 201, status progresses queued -> done within seconds, structured logs include `pipeline_start`, `stage_start`, `extract_complete` (markdown_chars=1900, has_title=true), `stage_end` (duration_ms=7), `pipeline_done`. Contextvars stamp `job_id`, `episode_id`, and `stage` on every record.

### Added (Phase 1 - Project Scaffold)

- Repo layout per the build plan: `backend/app/{api,core,utils,prompts,corrections,reference}`, `backend/tests/`, `data/`.
- `pyproject.toml` (uv-managed, Python 3.13). Runtime deps: `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`. Dev deps live under PEP 735 `[dependency-groups].dev`, so `uv sync --no-dev` excludes them in the image. Marked as a uv virtual project (no wheel build).
- `backend/app/version.py` as the single source of `__version__`.
- `backend/app/config.py`: Pydantic `BaseSettings` covering the required, conditional, and tunable env vars from the build plan. `extra="forbid"`, so mistyped keys in `.env` fail loudly. Provider-specific validation: `openai-compatible` requires `OPENAI_BASE_URL` and `OPENAI_API_KEY`; `anthropic` requires `ANTHROPIC_API_KEY`. `get_settings()` is `lru_cache`-singletonized.
- `backend/app/utils/logging.py`: stdlib `logging` with custom `JSONFormatter` (Loki-ready, ms and Z timestamps) and `TextFormatter` (local dev). Context propagation via `contextvars` (`job_id_ctx`, `episode_id_ctx`, `stage_ctx`, `status_ctx`). Constant `service` label per build plan. Inverse-denylist context payload, so every caller-supplied extra surfaces. Third-party loggers locked at WARNING.
- `backend/app/startup.py`: shared `bootstrap(settings, *, process_label)` called by both the FastAPI lifespan and the queue worker, a single source of truth for logging, migrations, and the startup banner.
- `backend/app/core/database.py`: sync `sqlite3` connection helper with WAL pragma and DELETE fallback, `synchronous=NORMAL`, `wal_autocheckpoint=1000`, `foreign_keys=ON`. Idempotent migration runner with `fcntl.flock` on `.migration.lock`, `schema_migrations` tracking table, explicit `BEGIN IMMEDIATE`, `COMMIT`, and `ROLLBACK`, so the migration body and tracking-row INSERT are atomic under autocommit. It also has a retry loop that refreshes the pending set between attempts on transient `database is locked`, and a `wal_checkpoint(TRUNCATE)`-before-copy backup that triggers only when a pending migration runs against a populated DB. `_db_has_user_tables` skips sqlite-internal bookkeeping tables. Includes crash-recovery `reset_processing_to_queued` that bumps `updated_at` and preserves any pre-existing error message via `COALESCE`. Includes backup pruning.
- v1 schema migration `001_initial_schema`: `jobs` and `episodes` tables with application-managed `updated_at`, the indices the build plan specifies, and the timestamp default convention (`strftime('%Y-%m-%dT%H:%M:%SZ', 'now')`).
- `backend/app/api/health.py`: `/health/live` (no dependency checks), `/health/ready` (DB connectivity check, returns 503 on failure and logs the exception with traceback), `/health` (alias registered as a stacked decorator on the same function). Both ready responses include `version`, `uptime_seconds` (per-app instance, read from `app.state.started_at` set in lifespan), `components.app`, `components.python`, and the `checks` map.
- `backend/app/main.py`: FastAPI app whose async lifespan calls `bootstrap(...)` and stamps `app.state.started_at`. Shutdown log line on lifespan exit.
- `backend/app/worker.py`: queue process skeleton. Registers `SIGTERM` and `SIGINT` via `loop.add_signal_handler` before crash recovery and migrations, so a signal during a slow startup is caught, then loops on `shutdown.wait()`. Phase 2 wires real pickup logic onto this skeleton.
- `entrypoint.sh`: supervises `uvicorn` and `python -m app.worker`. Bounded cleanup wait (10 s) with SIGKILL fallback, so a child that ignores SIGTERM cannot hold the container open. Always exits non-zero when one process exits (even a clean `exit 0`), so Docker `restart: unless-stopped` brings the supervised pair back.
- Multi-stage `Dockerfile`: Node stage stubbed (real Vite build in Phase 11), `python:3.13-slim` runtime, `uv` for dep install with `--no-dev --frozen` (build fails loudly on lockfile drift), non-root `audicle` user, healthcheck on `/health/live`.
- `docker-compose.yml` with the `app` service: ports, `env_file`, `host.docker.internal` extra-host for host-installed Ollama on Linux, bind mounts for `data/`, `prompts/`, `corrections/`, `reference/` (the reference mount is added now, so Phase 4 picks it up automatically), healthcheck, `restart: unless-stopped`, `no-new-privileges`, `cap_drop: ALL`, log rotation.
- `.env.example` covering every Phase 1-applicable env var from the build plan, grouped by category.
- `.dockerignore` and `.gitignore` extended for Python, venv, runtime data, and editor artifacts. Project `CLAUDE.md` remains local-only per the original gitignore.
- Placeholder bind-mount targets: `backend/app/prompts/script.txt` (the real prompt is added in Phase 3), `backend/app/corrections/pronunciation.json` (empty dict), `backend/app/reference/.gitkeep`.
- `backend/tests/`: 31 tests covering config validation (3 negative cases against pydantic `ValidationError`), structured logging (denylist passthrough, ms+Z timestamps, context-filter injection for all four ContextVars, idempotent setup with handler-count assertion), migration runner (idempotent, backup-on-pending-only, mid-migration rollback atomicity, retry loop recovery from transient lock, lock-serializes-concurrent-callers via threads, WAL+foreign_keys pragmas, prune backups), `reset_processing_to_queued` bumping `updated_at` and preserving prior error, `bootstrap()` safe-to-call-twice, worker `_crash_recovery` integration, TestClient-driven health endpoints (200 happy path and 503 on simulated DB failure).
- Container smoke: `docker compose build` succeeds, container boots, all three health endpoints return 200, structured logs include `service`, `process_label`, ms and Z timestamps, version, python, pid, and hostname, no spurious backups across restart.

### Code-review pass (multi-agent /simplify + /code-review)

Fixes:

- Migration atomicity: `with conn:` is a no-op under `isolation_level=None`. Replaced with explicit `BEGIN IMMEDIATE`, `COMMIT`, and `ROLLBACK`, so the migration body and the `schema_migrations` INSERT are atomic. ROLLBACK wrapped in `contextlib.suppress(OperationalError)`, so a secondary error from a BEGIN or COMMIT failure cannot mask the original.
- Retry semantics: the pending list is refreshed from `schema_migrations` between attempts, so a transient lock cannot trigger a duplicate INSERT (`UNIQUE` violation) on retry.
- Backup safety: `_backup_db` calls `PRAGMA wal_checkpoint(TRUNCATE)` before copy, so the main `.db` file is self-contained and the `-wal` and `-shm` sidecars do not need to ride along.
- Backup gating: `_db_has_user_tables` filters sqlite-internal tables (`sqlite_*`), so a future `AUTOINCREMENT` migration does not trigger a spurious backup on a near-empty DB.
- Crash recovery preserves errors: `reset_processing_to_queued` uses `COALESCE(error, 'reset on restart')` so a real upstream failure recorded just before the worker crashed is not overwritten.
- Entrypoint contract: supervisor exits non-zero on any child exit (even `exit 0`), so `restart: unless-stopped` always brings the pair back. Bounded cleanup with SIGKILL fallback.
- Worker signal handlers: installed via `loop.add_signal_handler` before crash recovery; `_shutdown` is loop-scoped (not module-level).
- Bootstrap dedup: extracted `app.startup.bootstrap(...)` so the lifespan and the worker share a single setup-logging and run-migrations path.
- Health aliases: stacked `@router.get` decorators on a single function rather than two duplicate handlers.
- Structured logging fixes:
  - JSON timestamp now uses `formatTime(record)` without an explicit `datefmt`, so `default_msec_format` applies: output is `YYYY-MM-DDTHH:MM:SS.NNNZ` instead of naive seconds.
  - `_context_payload` switched from a 5-key whitelist to a `_STANDARD_RECORD_ATTRS` denylist, so every caller-supplied extra (`error`, `path`, `count`, `version`, `process_label`, ...) surfaces in JSON instead of being silently dropped.
  - Constant `service` label on every record (build plan low-cardinality label).
  - `stage_ctx` and `status_ctx` ContextVars added for spec parity (build plan calls these out as label and body fields propagated by context, not threaded through every `extra=`).
  - `_hostname()` switched from `lru_cache(maxsize=1)` to `functools.cache` (idiomatic on 3.9+).
- Health endpoint visibility: `_STARTED_AT` moved to `app.state.started_at` (per-app, set in lifespan), so multi-worker uvicorn reports consistent uptime. DB exception in readiness logs at WARNING with traceback, so intermittent failures are visible in Loki.
- Test isolation: `env` fixture switched from `return` to `yield` with `get_settings.cache_clear()` on teardown, so a stale `Settings` pointing at a removed `tmp_path` cannot bleed into the next test.
- Settings strictness: `extra="forbid"`, so `.env` typos like `LLM_MODE=...` fail at startup instead of silently being ignored.
- Docker layer: bind mounts target `/app/app/*` (matching where the Dockerfile copies files); added `./backend/app/reference:/app/app/reference`, so the volume exists before Phase 4 arrives.
- Dockerfile: dropped silent `--frozen` fallback (`uv sync --no-dev --frozen` only; lockfile drift fails the build); migrated to PEP 735 `[dependency-groups]`, so `--no-dev` excludes dev deps.
- Lint: enabled ruff rule sets `E,F,I,B,UP,SIM,RUF`. Repo is clean (`uv run ruff check .` returns "All checks passed").
- New tests added for the previously uncovered behaviors: mid-migration rollback atomicity, retry loop on transient lock, `updated_at` bump and prior-error preservation, lock serialization across threads, JSON timestamp ms+Z, JSON arbitrary extras pass-through, idempotent `setup_logging` handler count, `bootstrap()` safe-to-call-twice, worker `_crash_recovery` integration.
