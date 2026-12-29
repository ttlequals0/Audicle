# Secret encryption

Audicle encrypts the secrets it keeps in its database. A copy of the database file, or a backup of it, does not give up those secrets without the key.

> **Keep the key.** Losing the passphrase or the `.encryption_key` file loses the stored secrets for good. Setting `AUDICLE_MASTER_PASSPHRASE` on an install that already encrypted with the generated key file does not preserve the secrets. The new passphrase cannot open them, so they read as not set until the key is rotated with the script described in [Moving from the generated key to a passphrase](#moving-from-the-generated-key-to-a-passphrase). `GET /api/v1/settings` reports how many secrets the current key cannot open as `encryption.unreadable_secrets`, and Audicle logs a warning at each start while that count is not zero.

## What is encrypted

| Secret | Where it is saved |
|---|---|
| LLM API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) | Settings > Services > LLM |
| `FIRECRAWL_API_KEY`, `READER_API_KEY` | Settings > Services > Connections |
| `TTS_API_KEY`, `WHISPER_API_KEY` | Settings > Voice > TTS backend |
| The cookie jar of each per-host source rule | Settings > Site overrides |
| The Culvert address: route token, instance secret and slug key, plus the pending secret of a rotation in progress | Created when Culvert is turned on |

Each value is stored as `enc:v1:<nonce>:<ciphertext>`. The cipher is AES-256-GCM with a random 12-byte nonce for every write. A value saved as an empty string is not a secret and stays as it is. A host rule with no cookie jar is stored as before, so it saves without a key.

## What is not encrypted

| Value | Why |
|---|---|
| The admin password | Stored as a bcrypt hash. It is checked, never recovered. |
| The session signing key | Read at start, before encryption is ready, to sign the first session cookie. |
| Feed keys (`FEED_AUTH_KEY` and each feed's key) | The operator must be able to read them, and they travel in feed URLs. |
| Values in the container environment | They never reach the database. |

## Where the key comes from

The encryption key is derived from a passphrase with PBKDF2-HMAC-SHA256 (600,000 iterations) and a random 16-byte salt. The salt is stored in the settings table as `provider_crypto_salt`. The passphrase comes from one of two places, in this order:

| Source | When | Where it lives |
|---|---|---|
| `AUDICLE_MASTER_PASSPHRASE` | Set in the environment. | The `.env` file or the deployment. It always wins over a generated key. |
| Generated key | A fresh install with no `AUDICLE_MASTER_PASSPHRASE`, no admin password and no stored secrets. | A file named `.encryption_key` in the data directory, mode `0600`. |

`GET /api/v1/settings` reports five fields under `encryption`. None of them contains key material.

| Field | Meaning |
|---|---|
| `key_source` | `env`, `generated` or `none`. |
| `crypto_ready` | Whether a key is available. |
| `plaintext_secrets` | Secrets still stored as plain text. |
| `unreadable_secrets` | Encrypted secrets the current key cannot open. It is 0 when no key is available. A non-zero count means the key or the passphrase is not the one that encrypted them. |
| `key_acknowledged` | Whether you confirmed saving the generated key. |

The web and worker processes start together. A lock on the data directory makes them agree on one generated key, and an existing key file is never replaced.

## Viewing the generated key

When Audicle generated the key, two places display it. Both need an admin password and a signed-in session.

- The setup page displays it in the Save your encryption key step until you confirm it. The step has a Copy key button, an I saved this key checkbox, and a Skip for now button. The step is skipped when `AUDICLE_MASTER_PASSPHRASE` is set or when you have already confirmed the key.
- Settings > System > Admin access includes Show encryption key and Hide encryption key buttons. This remains available after you confirm the key, for any signed-in admin.

Until you confirm the key, a reminder sits above those buttons and a second one sits at the top of the Settings page, with a link that opens the section. Showing the key in Settings also displays the I saved this key checkbox. Selecting it confirms the key, removes both reminders, and displays "Key confirmed." in place of the checkbox. This is how an install that skipped the setup step confirms later.

Settings clears a shown key when you select Hide encryption key, collapse the section, leave the System category, or switch to another browser tab.

Who can read the key:

- Anyone signed in as admin can show the key, including anyone who holds an admin session cookie. The key opens every stored secret in a copy of the database, so protect the admin password and sessions like the key itself.
- The key routes return `409` while no admin password exists, and `404` when the passphrase comes from the environment or no key exists. Audicle never returns an environment passphrase.
- The response is sent with `Cache-Control: no-store`, is limited to 30 requests per hour, and is never written to the log. The browser retains it in page memory only while it is displayed.
- The limit applies to the key route and to the route that records your confirmation. It is counted per client address. Behind a reverse proxy every admin shares one count unless `TRUST_PROXY_HEADERS` is set.
- The setup state returns the source and whether you confirmed saving the key, never the key.

## Fresh install and existing install

On a fresh install, the first start creates the key file before the setup page loads. Nothing else is needed, and every secret saved afterward is encrypted. The setup page's Culvert choice relies on that key and is unavailable without one. `GET /api/v1/setup/state` returns `crypto_ready`, `key_source`, and `key_acknowledged`, never the key.

An existing install that already runs without a passphrase is not changed. No key is generated, and its API keys, cookie jars and Culvert address stay as they are until `AUDICLE_MASTER_PASSPHRASE` is set. Audicle logs a warning at each start while no key is set.

Setting the passphrase and restarting migrates the existing plain-text values to `enc:v1:` storage. The migration writes a snapshot of the database first, named `podcast.db.backup-pre-secret-migration-<timestamp>`, in the data directory. If the snapshot fails, the migration stops and leaves every value as it was. Each value is checked to decrypt to its original before it is committed, and no host rule is dropped. The migration is safe to repeat, and it does nothing when no plain-text secret is left.

## Moving from the generated key to a passphrase

An install that encrypted with the generated key file continues to work as it is. To switch it to a passphrase, rotate the key instead of only setting the variable.

1. Stop the app and the worker.
2. Make sure `AUDICLE_MASTER_PASSPHRASE` is not set in the shell that runs the script. If it was already added to `.env`, take it out for this one run.
3. Run the rotation script (see [Rotating the passphrase](#rotating-the-passphrase)). With a generated key it reads the key file as the current key and asks only for the new passphrase, twice.
4. Set `AUDICLE_MASTER_PASSPHRASE` to the new value and start Audicle.

If the variable was set first and Audicle already started, nothing is lost or rewritten. The affected secrets read as not set, `encryption.unreadable_secrets` is not zero, and the log includes a warning with the count only. Stop the app, remove the variable, and follow the steps above.

## Snapshots and backups hold secrets

Every database snapshot and backup can hold the secrets it was taken with.

- The `podcast.db.backup-pre-secret-migration-<timestamp>` snapshot holds the secrets in plain text, because it is taken before they are encrypted. So does every backup made before encryption was in place, including the usual pre-migration backups, `podcast.db.backup-<timestamp>`.
- They sit in the data directory next to the database. Audicle writes them with mode `0600`, whatever the mode of the database file.
- They are pruned with the other backups after `MIGRATION_BACKUP_RETENTION_DAYS` (30 by default).
- When `plaintext_secrets` is 0 and the app works with the stored keys, the migration is confirmed, and the snapshot and the older backups can be deleted by hand.
- If a copy of the data directory, a backup or a snapshot left the machine before the migration, treat its secrets as exposed. Replace the API keys at the provider, replace cookie jars by signing in again, and reset the Culvert address.

## Without a key

With no key, Audicle cannot encrypt, so it refuses to save a secret instead of writing plain text.

- Saving an API key in Settings returns `409` and names `AUDICLE_MASTER_PASSPHRASE`. Other settings in the same request are not saved either. Clearing a key still works.
- Saving a host rule with a new or changed cookie jar returns `409` with the same advice. A rule with no jar saves as usual. So does a rule whose jar comes back as the mask: the stored jar is kept as it is, with no key needed, so an install from before encryption can still change other rules. Clearing the jar works too, but only with an empty string: a rule that leaves `cookies` out, or sends `null`, keeps its jar.
- A warning box at the top of the Settings page lists a missing key, the number of secrets still stored as plain text and the number that cannot be read. It is absent when all is well. It displays the `AUDICLE_MASTER_PASSPHRASE` set-up hint only when no key is loaded. When a key is loaded but cannot read some secrets, the box advises restoring the previous passphrase or key file, or entering the secrets again. It also links to [Losing the key](#losing-the-key). The Culvert section leaves its switch off while there is no key, and a refused save displays the server's message beside the control.
- Turning Culvert on (in Settings or from the setup page), changing its server, and resetting its address return `409`. The message reads "Secret encryption must be set up before Culvert can store its address." The Culvert response reports `crypto_ready`. Every refusal for a missing key includes `details.code` set to `crypto_unavailable`.
- A secret that cannot be decrypted is treated as not set, and the environment value applies. Extraction gets no cookies from a jar that cannot be decrypted. The log names the setting and never the value.
- With no key, an encrypted jar still appears as set in Settings > Site overrides and is not flagged, because a key would open it. The warning box says the key is missing. With a key loaded that cannot open a jar, the rule reports `cookies_unreadable: true` and the field indicates that the cookies cannot be read with the current key. Saving it unchanged keeps the stored jar, so a restored key reads it again. Enter new cookies to replace it, or save an empty value to delete it. The note under the field mentions replacing only.
- An unchanged jar is matched to its stored rule by the rule's `id`, and it stays with that rule's host. If the host changes while the cookies are unchanged, the save returns `400` and nothing is stored. A client that sends no `id` is matched by host when exactly one stored rule has that host. Otherwise the save returns `400` as ambiguous, and nothing is stored.
- A Culvert address that cannot be decrypted is reported as unreadable. Audicle never regenerates or clears it. Only an explicit address reset replaces the values.

## Losing the key

The passphrase or the key file cannot be recovered. Without it the stored secrets are lost for good. Re-enter the API keys and cookie jars in Settings, and reset the Culvert address, which changes every remote URL. Values given through environment variables still work.

- Keep a copy of the passphrase, or of `.encryption_key`, apart from the database.
- A database backup holds the salt and the encrypted secrets, but not the key. It restores only with the key from the install that made it.
- A key file beside the database does not protect a copy of the whole data directory. Set `AUDICLE_MASTER_PASSPHRASE`, kept outside the data directory, if that matters.

## Rotating the passphrase

Rotation runs offline. Stop the app and the worker first. They hold a shared lock on the data directory from the start of the process, and the script refuses to run beside them.

```bash
docker compose run --rm --no-deps --entrypoint python app scripts/rotate_master_passphrase.py
```

The script asks for the current passphrase, unless the install uses a generated key, and for the new one twice. It writes a snapshot named `podcast.db.backup-pre-secret-rotation-<timestamp>` first. It then re-encrypts every value under the new passphrase with a fresh salt in one transaction, and checks each value inside that transaction. Set `AUDICLE_MASTER_PASSPHRASE` to the new value before starting Audicle again.

If the rotation itself fails, the script reports that the database was left unchanged and prints the error type and message. Once it reports the rotated count, the database holds the new key, and the new passphrase is the only one that opens it.

When the old key was a generated key, the script renames `.encryption_key` to `.encryption_key.retired-<timestamp>` after the rotation. It is never deleted. Keep it to open backups made before the rotation. If the rename fails, the script reports the failure, names the file, and exits with an error although the rotation is done. Move the file aside by hand so it is not taken for the current key.

[< Documentation index](README.md)
