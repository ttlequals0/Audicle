# API and webhooks

The API lives under `/api/v1`, with interactive docs at `/api/v1/docs` (linked from Settings > System > System info) and a checked-in schema at `openapi.yaml`. Every `/api/v1` endpoint except `/auth/*` requires the session cookie once an admin password is set. Mutating requests also require the CSRF double-submit header (`X-CSRF-Token`, echoing the `audicle_csrf` cookie or the `csrf_token` from login). Without a password, the app runs in open convenience mode and requires neither. A missing or expired session returns 401, an incorrect CSRF token 403.

## Sidecar settings

`GET /api/v1/settings/sidecars` returns `render` and `tts_wrapper` groups. Each contains saved `values`, environment or code `defaults`, `available`, and `pending`. Defaults are empty when the sidecar cannot be reached; saved overrides remain visible.

`PUT /api/v1/settings/sidecars` accepts partial updates grouped by sidecar. For example:

```json
{"render":{"RENDER_ATTEMPTS":2},"tts_wrapper":{"TTS_IDLE_UNLOAD_SECONDS":600}}
```

Send `null` for an individual setting to reset it. The app stores desired values in its database and reconciles them with the sidecars. Before claiming a queued job, the worker applies saved wrapper settings. For wrapper TTS, jobs with saved settings remain queued until those settings can be applied. A wrapper restart during an active job restores its environment defaults until the next job sync. Keep intentional startup values such as `WHISPER_ENABLED` in Compose. Rendering options apply per extraction request; logging and wrapper controls apply live. These endpoints require the same administrator session and CSRF token as other settings changes. The sidecars' internal `/runtime-config` endpoints must not be exposed publicly.

## Common endpoints

| Area | Endpoints |
|---|---|
| Auth | `GET /auth/status`, `POST /auth/login` (rate-limited; 423 when locked out), `POST /auth/logout`, `PUT /auth/password`, `POST /auth/revoke-sessions` |
| Setup | `GET /setup/state`, `PUT /setup/feed-access`, `POST /setup/complete`, `GET /setup/encryption-key`, `POST /setup/encryption-key/acknowledge` |
| Submit | `POST /submit` (URL), `POST /upload` (one file per request; the UI loops for batches), `POST /upload/{episode_id}/reprocess`, `GET /status/{job_id}` |
| Books | `GET /books`, `GET /books/{book_id}`, `POST /books/{book_id}/chapters`, `POST /books/{book_id}/m4b`, `GET /books/{book_id}/m4b`, `GET /books/{book_id}/m4b/download`, `DELETE /books/{book_id}` |
| Jobs | `GET /jobs?status=&page=&per_page=` (`X-Total-Count` header), `POST /jobs/{id}/requeue`, `POST /jobs/{id}/cancel`, `DELETE /jobs/{id}`, `DELETE /jobs?scope=all` or `failed` (only finished runs; queued and processing jobs are retained) |
| Episodes | `GET /episodes?page=&per_page=&q=&feed=` (paginated, `X-Total-Count` header reports the filtered total, `q` matches title, source URL, and uploaded filename), `PATCH /episodes/{id}` (move to another feed), `DELETE /episodes/{id}`, `POST /episodes/{id}/chapters` |
| Feed | `GET/POST /feed-auth`, `POST /feed-auth/regenerate`, `POST /feed/recreate?confirm=true` (GUID reset for the default feed; every subscriber of it re-downloads; returns `podcast_guid` and `guid_epoch`). See [Feeds and feed rules](#feeds-and-feed-rules) for the per-feed routes |
| Feeds | `GET/POST /feeds`, `GET/PATCH/DELETE /feeds/{id}`, `POST /feeds/{id}/recreate`, `GET/PUT /feeds/{id}/auth`, `POST /feeds/{id}/auth/regenerate`, `POST/DELETE /feeds/{id}/artwork`, `GET/PUT /feed-rules` |
| Culvert | `GET/PUT /culvert` (`enabled`, `server_url`, `confirm`; a server change with an existing address returns 409 without `confirm: true` and `details.code` `relay_address_exists`), `POST /culvert/rotate`, `POST /culvert/reset?confirm=true`. `GET /culvert` never returns the relay address, route token, or secret. `PUT /culvert` also returns `feed_auth_turned_on`. See [Culvert](culvert.md). `GET /feeds` returns `remote_feed_url`, null when Culvert is disabled |
| Settings | `GET/PUT /settings` (the runtime allowlist), `GET/PUT /settings/sidecars`, `GET /settings/ocr/languages`, `GET/PUT/DELETE /prompt?kind=` (`cleanup`, `summary`, `pronunciation`, `chapters`), `/corrections` (GET, PUT, DELETE, plus `/seed`, `/lookup`, `/export`), `GET/PUT /source-fallbacks`, `POST /source-fallbacks/test` (see [Site override rules](#site-override-rules)) |
| Voice | `/reference/slots` (list, upload, delete, rename, preview, audition), `/chime` (GET, POST, DELETE, `/preview`), `GET /tts/models` |
| LLM | `GET /llm/models`, `POST /llm/models/refresh`, `POST /llm/test` |
| Ops | `POST /purge?confirm=true&older_than_days=N` (default `0` wipes every episode; returns the removed IDs), `POST /webhooks/test` |
| System | `GET /system/status` (admin session). Returns `version`, `uptime_seconds`, and three blocks. `llm` includes `configured`, `provider`, `model`, and `last_call`. `tts` includes `backend`, `configured`, `available`, `degraded`, `probed`, `detail`, `model_loaded`, `reference_loaded`, `device`, `checked_at`, and `last_job`, which is recorded only from the synthesis calls. `culvert` includes `enabled` and `status`, null when Culvert is disabled. `available` is `true`, `false`, or null until a probe for the current speech settings completes, and a probe that raises counts as failed. `degraded` is `true` when the engine responds but reports no reference voice, and `detail` is then "no reference voice". `last_call` and `last_job` contain `at`, `outcome` (`success` or `failure`), and `error_class`, plus `provider` and `model` for `last_call`. `?probe=1` forces a fresh speech probe, at most one per 5 seconds. Otherwise, the probe is cached for 120 seconds. The cached probe is discarded when the speech backend, its address, its API key, or its access settings change. The endpoint never calls the LLM. See [System status](DEPLOYMENT.md#system-status) |
| Updates | `GET /system/updates` (admin session). Returns `current` (`version`, `release_date`), `stable` and `edge` (`version`, `release_date`, `url`, `notes`, or null), and `channel` (`stable` or `edge`). It also returns `update_available`, `enabled` (the update-check setting), and `mac_download_url` (null when the release has no DMG). When `enabled` is false and `refresh` is not set, the response comes from the cache and Audicle sends no request to GitHub. Results are cached for 6 hours. `?refresh=true` forces a check, at most once per 30 seconds, and a failed check returns 502 with "Update check failed; GitHub may be unreachable". `GET/PUT /settings/update-check` read and set `enabled` (default `true`) and `channel` (default `stable`); any other `channel` returns 400 with "channel must be stable or edge". |
| Mac app | `GET /app/update` (outside `/api/v1`; for the Mac app's launcher, not for other clients). Returns `update_available`, `version`, `release_url`, and `mac_download_url`. It returns 404 unless Audicle runs as the Mac app, and 403 unless the request comes from the loopback address and sends the launcher secret header. It never forces a check |
| Health | `GET /health/live`, `GET /health/ready` (also `/health`), `GET /health/ingestion` (outside `/api/v1`, no login) |

`POST /submit` and `POST /upload` accept an optional `voice` (a slot number 1 to 5, `last`, or `random`), an optional `feed` (see [Feeds and feed rules](#feeds-and-feed-rules)), and a `reprocess` flag; a duplicate source returns 409 unless `reprocess` is true. Both return 400 until a voice slot is filled, unless TTS runs on a [remote backend](voices-and-tts.md#running-tts-on-another-host).

## First-run setup

`GET /setup/state` returns `complete`, `password_set`, and `token_required` (whether this caller must send the setup token to set the first password). It also returns `steps` (`password`, `ai_provider`, `voice`, `feed`, `feed_access`, each from live state), `is_mac_app`, `crypto_ready`, `key_source` (`env`, `generated`, or `none`), and `key_acknowledged` (whether you confirmed saving the generated key). It is readable without a session only when no admin password exists; afterward, it requires a session like every other route. It never returns the key or the token.

`PUT /setup/feed-access` accepts `{"choice": "culvert" | "own_address" | "local_only"}`. Choosing `culvert` enables the relay and requires a key on every feed. Both other choices disable the relay and leave feed keys and network rules unchanged. Audicle saves the choice and relay settings together. Failures return the same errors as `PUT /culvert`, including 400 for an invalid server URL and `409` with `details.code` set to `crypto_unavailable` for a missing encryption key. The setup page checks `crypto_ready` before offering Culvert.

`POST /setup/complete` marks setup finished with or without a password. It can be repeated. Once you set a password, both setup writes require a session and a CSRF token.

`GET /auth/status` includes `setup_complete`, `setup_needed`, and `setup_token_required`. Audicle sends you to `/setup` when setup is unfinished and you have no password, configured provider, voice, or custom feed title or author. Only that page requests `GET /setup/state`.

`GET /setup/encryption-key` returns `{"key": "..."}` for the generated key, with `Cache-Control: no-store`, at most 30 times per hour per client. `POST /setup/encryption-key/acknowledge` records that you saved it and returns `{"key_acknowledged": true}`; it can be repeated. Both routes verify the session themselves. They return `404` unless the key is the generated file and `409` ("Set the admin password before viewing the encryption key.") when no admin password exists. Without a signed-in session they return `401`, and `403` for a `POST` without a valid CSRF token. The key remains readable after you acknowledge it. The server never logs it.

If `setup_token_required` is true, send `X-Audicle-Setup-Token` with `PUT /auth/password` to set the first password. A missing or incorrect token returns 403 with "Setup token is missing or incorrect." Repeated failures from one address return 423 with "Account locked until" and an ISO 8601 time. A login during a lockout returns the same 423 message. Changing an existing password does not use the token. If an install already has a password and never started setup, `GET /setup/state` returns `complete: true`.

`GET /settings` returns an `encryption` object with `crypto_ready`, `key_source`, `plaintext_secrets`, `unreadable_secrets`, and `key_acknowledged`. The last is true once you confirm saving the generated key. The Settings page reads its key reminder from this object.

The interactive docs and `openapi.yaml` list every route and its request schema.

## Books and chapter splitting

`POST /upload` accepts `.epub` as well as the other document types. Two optional form fields turn an EPUB or PDF into a chapter-split book:

| Field | Meaning |
|---|---|
| `split_chapters` | `true` to split into one episode per chapter. Default `false`. Any type other than EPUB or PDF returns 400. |
| `chapters` | Which chapters to queue: `all`, `default`, or a list such as `1,3,5-9`. Requires `split_chapters` (400 otherwise). |

| Case | Result |
|---|---|
| `split_chapters` false | One episode. |
| Chapters found, no `chapters` field | 201 with the book and its chapter list; nothing is queued. |
| Chapters found, `chapters` given | 201 with the book; those chapters are queued in the same call. |
| Same file uploaded again with `split_chapters` | 200 with the existing book and the current chapter status; nothing is duplicated. |
| No chapters found | One episode is queued, and the response is the usual `SubmitResponse` with `"chapters_detected": false`. |

An invalid archive, a DRM-protected EPUB, an archive over the size or entry limits, or an incorrect `chapters` value returns 400. Only top-level entries of the EPUB table of contents or the PDF bookmark outline become chapters. See [How it works](how-it-works.md#books-and-chapters) for detection and limits.

```bash
curl -b cookies.txt -H "X-CSRF-Token: $CSRF" \
  -F "file=@book.epub" -F "split_chapters=true" \
  http://your-server:8000/api/v1/upload
```

```json
{
  "book_id": "b1c2d3e4f5a6",
  "title": "Example Book",
  "author": "A. Author",
  "filename": "book.epub",
  "format": "epub",
  "season_number": 1,
  "has_cover": true,
  "voice_id": null,
  "created_at": "2026-11-21T09:30:00Z",
  "counts": {"not_queued": 27, "queued": 0, "processing": 0, "done": 0, "failed": 0, "cancelled": 0, "removed": 0},
  "can_resume": false,
  "chapters": [
    {"index": 1, "title": "Prologue", "word_count": 1952, "default_selected": true,
     "selectable": true, "short": false, "requested": false, "status": "not_queued", "episode_id": "c7d8e9f0a1b2"}
  ],
  "queued": [],
  "skipped": [],
  "m4b_state": "none",
  "m4b_stale": false,
  "m4b_download_available": false
}
```

`GET /books` returns the same objects with `chapters` as an empty list. `title` is the title stored in the file, or the filename without its extension when the file has none. `voice_id` is the voice slot the book narrates in, or null until chapters are first queued. A chapter's `status` is one of `not_queued`, `queued`, `processing`, `done`, `failed`, `cancelled`, or `removed`. It is read from the chapter's latest job; `removed` means the episode was published and has since been deleted by you or by retention.

`POST /books/{book_id}/chapters` queues chapters and requires a loaded voice, like upload:

```json
{"chapters": "remaining", "voice": "2"}
```

| `chapters` | Queues |
|---|---|
| `all` | every selectable chapter, including short ones |
| `default` | the chapters selected by default |
| `remaining` | chapters you queued earlier that are not done and not running (failed, cancelled), skipping any chapter whose episode was deleted after it was published |
| `[1,3,5]` or `"1,3,5-9"` | those chapters |

The response is the book with `queued` (chapter numbers) and `skipped` (chapters already done or in flight, not selectable, or already requested by another call). A failed or cancelled chapter listed by number is queued again. A chapter number out of range, a chapter with no text named explicitly, or a malformed value returns 400; an unknown book returns 404. A book narrates in one voice: `voice` is stored on the book the first time chapters are queued, and subsequent calls reuse it unless `voice` is given.

`DELETE /books/{book_id}` returns 409 if a chapter job is queued or running, or if Audicle is building the audiobook. On success, it returns 204 and removes the book, original file, and cover. Published episodes remain in the feed. To reprocess a chapter, use `POST /upload/{episode_id}/reprocess` or `POST /jobs/{id}/requeue` before deleting the book. Both require the original file.

`POST /books/{book_id}/m4b` queues an audiobook build and returns 202 with the status object. A second call while a build is queued or running returns the current status and does not queue another. `GET /books/{book_id}/m4b` returns the same object:

| Field | Meaning |
|---|---|
| `state` | `none`, `queued`, `building`, `ready`, or `failed` |
| `stale` | `true` when a chapter's audio was regenerated, a chapter gained or lost audio, or `M4B_BITRATE_KBPS` changed since the build |
| `chapters_included`, `chapters_total` | chapters in the file, and chapters in the book |
| `skipped` | `[{index, title, reason}]` for omitted chapters |
| `size_bytes`, `duration_secs`, `bitrate_kbps`, `built_at` | describe the last good file; null until a build has succeeded |
| `error` | the reason when `state` is `failed`; cleared when a new build is queued |
| `download_available` | `true` when a good file exists, whatever `state` is |

`GET /books` and `GET /books/{book_id}` include `m4b_state`, `m4b_stale`, and `m4b_download_available`, the same values as the status object, so a list requires no extra request per book.

`GET /books/{book_id}/m4b/download` serves the file as an attachment with Range support and `Cache-Control: private, no-store`. It requires the admin session, returns 404 until a build has succeeded, and is never accessible with a feed key. A stale file can still be downloaded. After a failed rebuild, or while another build is queued or running, the last good file is still served and `state` and `error` describe the newer build. See [How it works](how-it-works.md#audiobook-export).

In `GET /jobs`, a chapter job has `source_filename` set to the book's filename and `chapter` set to its number. `chapter` is null for every other job.

The feed is served at `/rss/{slug}.xml`. Media is served under `/media/`: `{id}.mp3`, `{id}.vtt`, `{id}.chapters.json`, `{id}.txt` (the cleaned article), and `{id}.jpg`, plus uploaded feed images under `feed-art/`. Both are outside `/api/v1` and, with [authenticated feeds](feeds-and-podcasting.md#authenticated-feeds) enabled, require the feed key. Published URLs add `?v=<generation>` to non-artwork media. The artwork filename includes the generation.

## Feeds and feed rules

A feed is one podcast with its own URL, key, and retention. Read [Multiple feeds](feeds-and-podcasting.md#multiple-feeds) for how inheritance, keys, and assignment work. All routes below require the admin session and CSRF header like the rest of `/api/v1`. In paths, `{id}` accepts a feed ID or its slug.

| Route | Purpose |
|---|---|
| `GET /feeds` | List feeds, default first, with effective values |
| `POST /feeds` | Create a feed; only `title` is required (201) |
| `GET /feeds/{id}` | Read one feed |
| `PATCH /feeds/{id}` | Update fields; `null` returns a field to inherit |
| `DELETE /feeds/{id}?confirm=true` | Delete the feed and its episodes (204) |
| `POST /feeds/{id}/recreate?confirm=true` | Rotate that feed's `podcast:guid` and episode GUIDs |
| `GET`, `PUT /feeds/{id}/auth` | Read or toggle that feed's key requirement |
| `POST /feeds/{id}/auth/regenerate` | New key for that feed (3 per hour) |
| `POST /feeds/{id}/artwork` | Upload the feed's image (multipart field `file`); returns the feed |
| `DELETE /feeds/{id}/artwork` | Remove the uploaded image; returns the feed, and succeeds if there is none |
| `GET`, `PUT /feed-rules` | Read or replace the host rules |
| `PATCH /episodes/{id}` | Move an episode to another feed |

```bash
curl -b cookies.txt -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"title": "Long Reads", "retention_days": 30}' \
  http://your-server:8000/api/v1/feeds
```

```json
{
  "id": "3f9a1c0d7b2e",
  "slug": "long_reads",
  "is_default": false,
  "title": "Long Reads",
  "description": "Articles read aloud by Audicle.",
  "author": "",
  "email": "",
  "language": "en-us",
  "category": "News",
  "artwork_url": "",
  "artwork_uploaded": false,
  "artwork_source": "builtin",
  "artwork_image_url": "/media/default-3f9a1c0d7b2e.jpg",
  "explicit": false,
  "auth_enabled": false,
  "retention_days": 30,
  "inherited": ["description", "author", "email", "language", "category", "artwork_url", "explicit", "auth_enabled"],
  "episode_count": 0,
  "feed_url": "http://your-server:8000/rss/long_reads.xml",
  "remote_feed_url": null,
  "created_at": "2026-12-26T10:00:00.000000+00:00"
}
```

The values are the effective values. `inherited` lists the fields that currently follow the default feed, and it is empty for the default feed. `feed_url` includes `?key=` when the feed has auth enabled. `remote_feed_url` is the address via [Culvert](culvert.md), or null when Culvert is disabled. The create body accepts `title` plus any of `description`, `author`, `email`, `language`, `category`, `artwork_url`, `explicit`, `auth_enabled`, and `retention_days`. `PATCH` accepts the same fields and `title`. A field you leave out is unchanged, and one sent as `null` is reset to inherit (the title cannot be reset). A title that maps to a slug that another feed uses returns 409, and an invalid value returns 400. A non-empty `artwork_url` must be an absolute `http://` or `https://` URL with a host. Audicle rejects credentials, invalid ports, spaces, and control characters. Otherwise, the request returns 400 with "Artwork URL must be an absolute http or https URL with a host." An empty string or `null` clears it, and a URL that is already stored is not changed. A rename changes `feed_url` and rotates the feed's GUIDs.

`artwork_uploaded` is true when the feed has its own uploaded image. `artwork_source` names the image the feed uses: `upload`, `url`, `default_feed_upload`, `default_feed_url`, or `builtin`. `artwork_image_url` is the link to that image. It includes the feed's key when its auth is enabled and no admin password is set. A feed with no image of its own receives the same fallback its RSS feed uses: `DEFAULT_ARTWORK_URL` when set, otherwise the built-in cover, `/media/default-<feed id>.jpg`. An episode with no cover of its own links its feed's image, so `artwork_url` in `GET /episodes` ends in that fallback as well. `artwork_url` keeps its meaning as the effective artwork URL setting. The upload route accepts a JPEG or PNG. It returns 400 for a file that is not an image, is in another format, is below the minimum size, has dimensions that are too large, or is over the size limit. Both artwork routes change the feed's RSS ETag. On the default feed they also change the ETag of every feed that uses the default feed's image. See [Feed artwork](feeds-and-podcasting.md#feed-artwork).

```bash
curl -X PATCH -b cookies.txt -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"retention_days": null}' \
  http://your-server:8000/api/v1/feeds/long_reads
```

`DELETE` returns 400 without `confirm=true`, 404 for an unknown feed, and 409 for the default feed, active jobs (staging, queued, or processing), or an audiobook build in progress.

`POST /feeds/{id}/recreate?confirm=true` returns the same body as `/feed/recreate`:

```json
{"podcast_guid": "7a1d3c52-6f0e-5b8a-9c41-2d6e8f0a1b3c", "guid_epoch": 1}
```

The per-feed auth routes return the same shape as `/feed-auth`:

```json
{"enabled": true, "key": "9e1f...64 hex characters...b7", "keyed_feed_url": "http://your-server:8000/rss/long_reads.xml?key=9e1f...b7"}
```

`PUT /feeds/{id}/auth` accepts `{"enabled": true}` and sets the toggle on that feed, which stops it following the default feed. Enabling auth here or via `PATCH /feeds/{id}` creates a key if the feed has none. Existing keys remain valid. `regenerate` returns 409 when auth is disabled.

### Feed rules

`GET /feed-rules` returns the rules, sorted by host. `PUT /feed-rules` replaces the entire list. It is atomic: an invalid host, a repeated host, or an unknown feed returns 400 and leaves the stored rules unchanged. `feed` is an ID or slug.

```json
{"rules": [{"host": "example.com", "feed": "long_reads"}]}
```

The response lists each rule with its feed as `{id, slug, title}`:

```json
{"rules": [{"host": "example.com", "feed": {"id": "3f9a1c0d7b2e", "slug": "long_reads", "title": "Long Reads"}}]}
```

A rule matches the host or any subdomain of it; the longest matching host takes precedence. Rules apply only to new submissions.

### Choosing a feed on submit, upload and books

`POST /submit`, `POST /upload` (a form field) and `POST /books/{book_id}/chapters` accept an optional `feed`, an ID or slug. An unknown feed returns 404. The `SubmitResponse` and the upload and book responses include the resolved feed as `feed`: `{id, slug, title}`. Job list items, job requeue responses, and the items in `GET /episodes` also include `feed`.

Without `feed`, `/submit` picks the feed of an existing episode or in-flight job for the same URL, then a feed rule, then the default feed. An upload uses the default feed when no `feed` is given, or the existing feed for a re-upload. `POST /books/{book_id}/chapters` accepts only the feed that the book is already in; to change it, move an episode of the book.

`GET /episodes` accepts `feed` (ID or slug) to list one feed's episodes; `X-Total-Count` follows the filter. Each item includes `audio_url`, `artwork_url`, `transcript_url`, `chapters_url`, and `text_url`. They are relative links. They include the feed's key when its auth is enabled and no admin password is set. With a password set, they have no key, and a logged-in session loads them without one. `chapters_url` and `text_url` are null when the episode has no such document.

### Moving an episode

```bash
curl -X PATCH -b cookies.txt -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"feed": "long_reads"}' \
  http://your-server:8000/api/v1/episodes/a1b2c3d4e5f6
```

```json
{
  "id": "a1b2c3d4e5f6",
  "feed": {"id": "3f9a1c0d7b2e", "slug": "long_reads", "title": "Long Reads"},
  "moved_episode_ids": ["a1b2c3d4e5f6"]
}
```

The episode retains its GUID. A chapter of a book moves the entire book, and `moved_episode_ids` lists every chapter. An unknown episode or feed returns 404.

### Feed conflicts

Naming a feed for a URL that already has an episode, or a job in progress, in a different feed returns 409. A book upload or chapters call that names a feed other than the book's also returns 409. The body names the owning feed:

```json
{
  "detail": "this URL already has an episode in feed 'Audicle'; move it with PATCH /api/v1/episodes/{id} to publish it elsewhere",
  "feed": {"id": "0123456789ab", "slug": "audicle", "title": "Audicle"}
}
```

Submitting the same URL to the same feed retains the existing behavior: 409 unless `reprocess` is true.

### Existing routes

`POST /feed/recreate`, `GET/POST /feed-auth`, and `POST /feed-auth/regenerate` act on the default feed. `PUT /settings` accepts its `FEED_*` metadata and `RETENTION_DAYS`. To change `FEED_AUTH_*`, use `/feed-auth`. `GET /settings` returns the default feed's settings. `POST /purge` covers every feed.

## Site override rules

`GET /source-fallbacks` returns `default_proxy`, `min_chars`, and the `rules`. `PUT` replaces them. Each rule has `id`, `host`, `proxy`, `custom_template`, `cookies`, `cookies_unreadable`, `invalid`, and `invalid_reason`.

- `id` is a short hex string the server assigns when a rule is saved without one. It remains with the rule across saves, and no two rules in a config share one. Send it on every save of an existing rule. Rules saved before IDs existed receive one on the first `GET`.
- `cookies` is never returned in clear. It is the mask `********` when a jar is stored; otherwise, it is an empty string. In a request, the mask, `null`, or leaving the field out means unchanged, an empty string deletes the jar, and any other value is a new jar and requires an encryption key (`409` without one).
- An unchanged jar remains with the stored rule that has the same `id`, even when rules are removed or reordered. It also remains with that rule's host. If the host differs from the stored host, the save returns `400` and stores nothing: resend the cookies, or send an empty string. A host change with a new value or an empty string is fine.
- If an unchanged rule has no `id`, or its `id` is not stored, it takes the one stored rule with the same host when exactly one remains. Otherwise, the save returns `400` (ambiguous cookie jar: resend the rule with its `id` or with the cookie value) and stores nothing. A rule with no stored host is new and has no jar.
- `cookies_unreadable` is true only when an encryption key is loaded and cannot open the stored jar. With no key, the jar is reported as stored and not flagged. Send new cookies to replace an unreadable jar, or an empty string to delete it.
- `invalid` is true for a stored rule that fails validation, and `invalid_reason` explains why (otherwise `false` and an empty string). Extraction skips an invalid rule and retains the rest. `GET` still returns it, and a `PUT` that includes it returns `400` with the reason and stores nothing. A `PUT` that omits it removes it.

`POST /episodes/{id}/chapters` returns 422 with one of three `details.code` values:

- `chapters_disabled`: chapters are disabled.
- `episode_too_short`: the episode is shorter than `CHAPTERS_MIN_DURATION_SECS` (default 180 s). `details` also includes `duration_secs` and `min_duration_secs`, both in seconds.
- `no_chapters`: the rebuild produced fewer than 2 chapters. The existing chapters are retained.

Errors use `{error, status, details?}`. `details.code` is a stable machine-readable value. `crypto_unavailable` is a `409` for any save that requires an encryption key when none exists. `relay_address_exists` is the `409` from `PUT /culvert` for a server change that would replace an existing address. The `error` text is for people and may change.

## Webhooks

Audicle can POST a JSON payload to a URL of yours every time an episode finishes (`episode.processed`) or fails (`episode.failed`), for example to ping Slack or start a downstream job. Set `WEBHOOK_URL` under Settings > Services > Webhooks; leave it blank to disable it. The "Send test webhook" button fires a sample at the saved URL and displays the response, so you can wire up a receiver first.

Payload fields:

| Field | Type | When | Meaning |
|---|---|---|---|
| `event` | string | always | `episode.processed` or `episode.failed` |
| `episode_id` | string | always | the episode's stable ID |
| `title` | string | always | episode title (falls back to the filename or URL) |
| `voice` | string | always | the reference voice that narrated it: a slot label, `Slot N`, or `Default` |
| `source_type` | string | always | `url` or `upload` |
| `url` | string | url jobs | the source article URL |
| `source_filename` | string | upload jobs | the uploaded document's name |
| `chapter` | integer or null | upload jobs | the chapter number for a job from a chapter-split book, else null |
| `reprocess` | bool | always | true if this run was a reprocess, not a first pass |
| `time_to_process_secs` | number or null | processed | seconds from claim to finish (null for very old jobs) |
| `time_to_process` | string or null | processed | the same time as `mm:ss` |
| `length` | string or null | processed | the episode's audio length as `mm:ss` |
| `feed_id` | string or null | always | the ID of the feed the episode belongs to |
| `feed_slug` | string or null | always | that feed's slug |
| `feed_title` | string or null | always | that feed's title |
| `error` | string | failed | the failure message |
| `stage` | string | failed | the pipeline stage that failed (e.g., `tts`, `extract`) |

A finished URL episode:

```json
{
  "event": "episode.processed",
  "episode_id": "a1b2c3d4e5f6",
  "title": "An Interesting Article",
  "voice": "Morgan",
  "source_type": "url",
  "url": "https://example.com/article",
  "reprocess": false,
  "feed_id": "3f9a1c0d7b2e",
  "feed_slug": "long_reads",
  "feed_title": "Long Reads",
  "time_to_process_secs": 246.0,
  "time_to_process": "04:06",
  "length": "12:30"
}
```

A failed job:

```json
{
  "event": "episode.failed",
  "episode_id": "a1b2c3d4e5f6",
  "title": "https://example.com/article",
  "voice": "Default",
  "source_type": "url",
  "url": "https://example.com/article",
  "reprocess": false,
  "feed_id": "3f9a1c0d7b2e",
  "feed_slug": "long_reads",
  "feed_title": "Long Reads",
  "error": "TTS unreachable",
  "stage": "tts"
}
```

An upload episode has the same shape, with `"source_type": "upload"` and a `"source_filename"` and `"chapter"` instead of `url`. The test button's payload adds `"test": true` so your receiver can tell it from a real run.

### `update.available`

The daily update check also sends `update.available` once per version, if a newer release exists on the selected channel. It goes to the same `WEBHOOK_URL` as the episode events and has no episode fields, so a receiver must branch on `event`:

```json
{
  "event": "update.available",
  "version": "0.60.0",
  "channel": "stable",
  "release_date": "2026-12-20",
  "release_url": "https://github.com/ttlequals0/Audicle/releases/tag/v0.60.0"
}
```

Delivery is fire-and-forget: a background task with a timeout (`WEBHOOK_TIMEOUT_SECONDS`, default 10 s), so a dead or slow receiver never delays or fails the episode. A connection error or a 5xx response is retried up to 3 attempts in total with backoff; a 4xx response is logged and not retried. Payloads are not signed. `POST /api/v1/webhooks/test` sends the sample once, with no retries, and returns `{ "delivered", "status_code", "error" }`, or 409 when no `WEBHOOK_URL` is set.

[< Docs index](README.md)
