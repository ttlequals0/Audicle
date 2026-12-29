# Deployment runbook

Operational reference for a running Audicle. Domains below are placeholders; substitute your own.

## Health

- `GET /health/live` is a liveness probe with no dependency checks. It returns `ok`, `version`, `uptime_seconds`, and `base_url`, so it is the fastest way to confirm which version is running.
- `GET /health/ready` checks the database and published-media directory (503 when either fails). Podcast delivery remains ready during ingestion-provider outages. `/health` is an alias.
- `GET /health/ingestion` checks the selected LLM, extraction, synthesis, and transcription dependencies. The renderer is optional: its status appears under `components` and never fails the check. A 503 means a selected dependency is not `ok`.
  - Remote speech and transcription endpoints (`tts_remote`, `asr_remote`) return `ok`, `http_<status>`, `unreachable_<error>`, `unreachable_dns_resolution`, or `blocked_non_public_address`. The last means the endpoint resolves to a private address and `TTS_API_ALLOW_PRIVATE` is disabled (or the address is loopback or link-local, which is never allowed). No request is sent.

Model loading time depends on the host and cached weights. `/health/ingestion` reports the wrapper unavailable until the wrapper's `/health` succeeds, and job requests wait up to `TTS_REACHABILITY_GRACE_SECONDS` (default 60 s) for startup.

## System status

The System status section at the top of Settings displays the version, the uptime, and a **System health** panel with a **Healthy**, **Warning**, **Critical**, or **Checking** summary. Select the panel to open its rows. `GET /api/v1/system/status` returns the same data to an admin session.

The endpoint reads what the worker recorded and never calls the LLM. The worker records the outcome of its latest LLM call (provider, model, and error class name only) and of its latest TTS job in the `service_events` table. The worker records a TTS outcome only from the synthesis calls. A job that synthesizes no chunk (all chunks cached) records nothing, and an error outside synthesis is not recorded as a TTS failure. The speech probe is cached for 120 seconds, and the cache is discarded when the speech backend, its address, its API key, or its access settings change. **Check now** on the **Speech (TTS)** row, or `?probe=1`, forces a fresh probe, at most once per 5 seconds. The **Test provider** button in Settings is not recorded.

In the response, `tts.available` is `true`, `false`, or `null`; it is `null` until a probe for the current speech settings has completed. If a probe raises, it counts as failed. `tts.degraded` is `true` when the engine responds but reports no reference voice.

| Row | Tone | Meaning | What to do |
| --- | --- | --- | --- |
| LLM provider | Neutral | No provider is configured, or no call has been recorded yet | Configure a provider under Settings > Services > LLM. The row updates after the next job |
| LLM provider | Healthy | The last call succeeded | Nothing |
| LLM provider | Warning | The last call failed. The row names the error class | Verify the API key, model, and base URL, and read the app log. The next successful call clears it |
| Speech (TTS) | Neutral | The engine is configured, but no probe has completed for the current speech settings. The detail reads "checking" | Wait a few seconds. The page rechecks |
| Speech (TTS) | Healthy | The last probe succeeded and the last TTS job did not fail | Nothing |
| Speech (TTS) | Warning | The engine responds, but the last TTS job failed. The row names the error class | Read the job error and the wrapper log |
| Speech (TTS) | Warning | The engine responds but reports no reference voice. The detail reads "no reference voice" | Add a reference voice to the speech engine, then select **Check now** |
| Speech (TTS) | Critical | The engine is not configured, not reachable, has no model or reference voice loaded, or returned an error. A line under the row gives the reason | Fix the cause, then select **Check now**. See [What the common failures mean](#what-the-common-failures-mean) |
| Culvert | Neutral | Connecting, or No status yet | Wait a minute |
| Culvert | Healthy | Connected | Nothing |
| Culvert | Warning | Reconnecting, Offline, Limited, or Relay version not supported | See [Culvert troubleshooting](culvert.md#troubleshooting) |
| Culvert | Critical | Address lost, Secret rejected, or In use by another instance | See [Culvert troubleshooting](culvert.md#troubleshooting) |

The Culvert row is hidden when Culvert is disabled. The summary is **Critical** when the speech engine is unavailable. It is **Warning** when the last LLM call failed, the last TTS job failed, or Culvert has a Warning or Critical state other than Reconnecting. Otherwise, it is **Checking** if the speech probe has not completed, and **Healthy** if it has. Neutral rows other than the speech row do not affect the summary.

## Logs

Logs are structured JSON written to stdout (`LOG_FORMAT=json`, the default, or `text` for readable local output). Use `docker compose logs app`, `tts-wrapper`, or `render` to read each container's logs. `LOG_LEVEL` and `LOG_FORMAT` are runtime settings for the app and worker, so logging can change without a restart.

Events worth alerting on or graphing:

| Event | Container | Meaning |
|---|---|---|
| `pipeline_failed` and `stage_failed` | app | A job failed; `stage` and the exception indicate where |
| `reachability_degraded` | app | Started with a dependency down; jobs that require it fail that stage until it recovers |
| `chunk_quality_bad` and `chunk_quality_unresolved` | app | The quality gate rejected a take (`chunk_quality_bad`) or gave up after the maximum regenerations and retained the best (`chunk_quality_unresolved`) |
| `tts_chunk_done` (`rss_mb` field) | tts-wrapper | Per-chunk resident memory; the growth curve of a long job |
| `tts_chunk_done` (`degraded_kept` field) | app | True when the chunk retained degraded audio after every regeneration; the early stop counts such chunks |
| `tts_aborted_unresolved` | app | The early stop failed a job whose narration the speech model could not read; the event includes `attempted`, `unresolved`, and the thresholds |
| `tts_memory_cleanup` | tts-wrapper | The soft limit fired; `reclaimed_mb` indicates what trimming reclaimed |
| `tts_memory_restart` | tts-wrapper | The hard limit fired; the wrapper restarts at the next chunk boundary. Expected on very long jobs, not an error |
| `whisper_remote_error` | app | Remote ASR failed; the chunk shipped unverified |

## What the common failures mean

- **`TTS unreachable: All connection attempts failed`**: nothing was listening at `TTS_URL` for longer than the connect budget (`TTS_CONNECT_RETRY_MAX_SECONDS`, default 180 s). A wrapper restart is covered by that budget; exceeding it means the wrapper remains down. Check its logs, then the host's kernel log for an OOM kill.
- **A job failed at `extract`**: the error names the fix. A hard block without a solver points to `FLARESOLVERR_URL`; a solver that could not clear it means the site requires a login; a short teaser means the fix is to add a [site override](paywalls.md).
- **A job killed by the watchdog**: the error indicates whether the stall window or the absolute ceiling fired; both are tunable under Settings > System > Job timeouts.
- **The wrapper restarts periodically during a very long job**: that is the memory ladder's hard limit firing at a chunk boundary, and the connect budget covers the restart. Investigate only if jobs fail, or the kernel log shows the OOM killer rather than a `tts_memory_restart` event.

## Rolling back

The stack pins `BUILD_VERSION` for all four images. Prepare the compatible data before starting an older version:

1. Restore the Compose file and environment that were included with the target version. A version before the renderer proxy cannot use the current four-image stack unchanged.
2. Test a compatible database backup with its matching media and reference voices in a separate instance. Include any environment-provided session secret.
3. Stop the current stack. Preserve its database, media, voices, environment, and Compose file as a rollback point.
4. Restore the tested data set, set `BUILD_VERSION`, and start the target stack.
5. Confirm with `curl -s https://your-server/health/live` that `version` matches. Then check `/health/ready` for podcast delivery and `/health/ingestion` for processing dependencies.

Version tags are immutable and remain on Docker Hub, so a rollback requires no rebuilding.

## Disk

- **Before any build**: run `df -h /` and `docker system df`. Do not prune unrelated images or caches unless the output shows that space is needed.
- `docker builder prune -af` reclaims the build cache. `docker image prune` reclaims nothing when every local image still has a named tag. Remove superseded version tags with `docker rmi` instead. Keep the deployed version and a single rollback candidate.
- The `./data` volume contains the SQLite DB, media, and the model caches (`hf_cache/`, `tts_home/`, about 2 GB). Retention (`RETENTION_DAYS`) bounds media growth.

## Data safety

- SQLite migrations use SQLite's online backup API to write a consistent timestamped snapshot before applying. Snapshots are pruned after `MIGRATION_BACKUP_RETENTION_DAYS`.
- A complete backup also requires the media directory, reference voices, session signing secret, and feed-authentication key. Restore those with the database into a separate test instance, run an integrity check, and verify the schema version and referenced media before replacing a running instance.
- `POST /api/v1/purge?confirm=true&older_than_days=N` deletes episodes and their files. The default `older_than_days=0` deletes everything, so pass a cutoff unless everything should be deleted.
- `POST /api/v1/feed/recreate?confirm=true` rotates every GUID in the default feed: all its subscribers re-download everything. `POST /api/v1/feeds/{id}/recreate?confirm=true` does the same for a single other feed. Recreating a feed is the blunt fallback; per-episode reprocess already bumps that episode's GUID.

For a complete operator backup outside migrations, stop the stack first. This prevents publication or retention from changing the database and files between copies. Then use SQLite's backup API and copy the media and reference directories before restarting.

Set `AUDICLE_BACKUP_DIR` to storage outside the checkout, preferably an encrypted off-host mount. The directory contains feed and session credentials.

```bash
umask 077
export AUDICLE_BACKUP_DIR=/secure/off-host-mounted/audicle-backup
mkdir -p "$AUDICLE_BACKUP_DIR"
chmod 700 "$AUDICLE_BACKUP_DIR"
python3 - data/podcast.db "$AUDICLE_BACKUP_DIR/podcast.db" <<'PY'
import sqlite3
import sys

with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as source, sqlite3.connect(sys.argv[2]) as destination:
    source.backup(destination)
    assert destination.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
PY
tar -czf "$AUDICLE_BACKUP_DIR/files.tgz" data/media backend/app/reference
install -m 600 .env "$AUDICLE_BACKUP_DIR/environment"
```

Test restoration in a separate data directory: copy the database snapshot, extract its matching files, and restore the saved environment. The example keeps the repository-relative bind-mount layout, so run the restored Compose stack from a separate checkout with these directories in place. Check the restored database read-only before starting the target image:

```bash
umask 077
export AUDICLE_BACKUP_DIR=/secure/off-host-mounted/audicle-backup
export AUDICLE_RESTORE_DIR=/secure/audicle-restore
mkdir -p "$AUDICLE_RESTORE_DIR"
mkdir -p "$AUDICLE_RESTORE_DIR/data"
cp "$AUDICLE_BACKUP_DIR/podcast.db" "$AUDICLE_RESTORE_DIR/data/podcast.db"
tar -xzf "$AUDICLE_BACKUP_DIR/files.tgz" -C "$AUDICLE_RESTORE_DIR"
install -m 600 "$AUDICLE_BACKUP_DIR/environment" "$AUDICLE_RESTORE_DIR/.env"
python3 - "$AUDICLE_RESTORE_DIR/data/podcast.db" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
print(connection.execute("SELECT name FROM schema_migrations ORDER BY rowid DESC LIMIT 1").fetchone()[0])
connection.close()
PY
```

## Security posture

- Set the admin password (Settings > System > Admin access) before exposing anything. Until then, the app runs in open convenience mode and indicates this in the UI.
- Login is rate-limited (`LOGIN_RATE_LIMIT`, default `10/minute`) with an IP lockout on repeated failures. IPv6 clients are keyed by their /64 network, so rotating addresses within a single /64 does not evade either. Behind a reverse proxy, set `TRUST_PROXY_HEADERS=true` and `TRUSTED_PROXY_HOPS`, or every client shares the proxy's IP for lockout purposes. Do not enable it without a trusted proxy in front.
- [Authenticated feeds](feeds-and-podcasting.md#authenticated-feeds) gate the public feed and media. The render sidecar and TTS wrapper are internal-only; never expose them.

Publish only `GET` and `HEAD` for the configured RSS path and referenced `/media/` assets. Keep `/`, `/api/v1/`, `/redoc`, health routes, and the app port (8000 unless `APP_PORT` changes it) on the private administration origin. Preserve feed-key query parameters and keyed artwork paths at the edge. Protected responses use `private, no-store`; bypass and purge shared caches when rotating a feed key.

The public proxy should use an explicit route allowlist:

```nginx
log_format audicle_public '$request_id $remote_addr $request_method $status $request_time';

upstream audicle_app { server app:8000; }

server {
access_log /var/log/nginx/audicle-public.log audicle_public;
error_log /dev/null crit;
location = /rss/your_configured_slug.xml {
    limit_except GET HEAD { deny all; }
    proxy_cache off;
    proxy_pass http://audicle_app;
}
location ~ "^/media/(default(-[0-9a-f]{64})?\.jpg|[0-9a-f]{12}\.(mp3|vtt)|[0-9a-f]{12}\.chapters\.json|feed-art/[0-9a-f]{12}-[0-9a-f]{16}(-[0-9a-f]{64})?\.jpg|[0-9a-f]{12}(-v([0-9a-f]{32}|[0-9]{1,20}))?(-[0-9a-f]{64})?\.jpg)$" {
    limit_except GET HEAD { deny all; }
    proxy_cache off;
    proxy_pass http://audicle_app;
}
location / { return 404; }
}
```

The example assumes the proxy shares a Docker network with the Compose `app` service. Change the upstream when the proxy runs elsewhere. The proxy's access log omits paths, query strings, and headers for every response, including rejected paths. The public server discards error logs because upstream errors may contain a credential-bearing URI; use the safe access status and request ID for diagnosis. Query strings do not participate in location matching, so the allowlist accepts the `?v=<generation>&key=<feed-key>` URLs emitted for audio, transcripts, and chapters.

Add a separate exact expression for `/media/<12-hex-id>.txt` only when cleaned article text should be public. Test RSS, public and keyed default artwork, uploaded feed artwork, old and new episode artwork, byte-range audio, transcripts, and chapters through the real public hostname. Confirm that `/api/v1/`, `/redoc`, health routes, and direct port 8000 access fail from outside the administration network.

If a feed key or session cookie reaches a log, deploy redaction first. Then purge shared caches, rotate the feed key or revoke all sessions, and remove retained log copies under the logging system's retention policy. Previously downloaded podcast files cannot be revoked.

The renderer reaches the internet only via `render-egress`. The renderer container has no direct public or private-network route, and the proxy rejects private, loopback, link-local, shared, multicast, and special-use IPv4 destinations. IPv6 renderer egress is disabled. Keep both sidecars on private container networks.

[< Docs index](README.md)
