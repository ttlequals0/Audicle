# Secret encryption

Audicle encrypts the secrets it keeps in its database. A copy of the database file, or a backup of it, does not give up those secrets without the key. This page covers what is encrypted, where the key comes from, what happens on an existing install, and how to rotate or recover the key.

## What is encrypted

| Secret | Where it is saved |
|---|---|
| LLM API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) | Settings > Services > LLM |
| `FIRECRAWL_API_KEY`, `READER_API_KEY` | Settings > Services > Connections |
| `TTS_API_KEY`, `WHISPER_API_KEY` | Settings > Voice > TTS backend |
| The Culvert address: route token, instance secret and slug key, plus the pending secret of a rotation in progress | Created when Culvert is turned on |

Each value is stored as `enc:v1:<nonce>:<ciphertext>`. The cipher is AES-256-GCM with a random 12-byte nonce for every write. A value saved as an empty string is not a secret and stays as it is.

## What is not encrypted

| Value | Why |
|---|---|
| The admin password | Stored as a bcrypt hash. It is checked, never recovered. |
| The session signing key | Read at start, before encryption is ready, to sign the first session cookie. |
| Feed keys (`FEED_AUTH_KEY` and each feed's key) | The operator must be able to read them, and they travel in feed URLs. |
| Cookie jars in host rules | Stored as saved. They are masked in API responses but not encrypted. See [Paywalled articles](paywalls.md#subscriber-paywalls-cookie-jar). |
| Values in the container environment | They never reach the database. |

## Where the key comes from

The encryption key is derived from a passphrase with PBKDF2-HMAC-SHA256 (600,000 iterations) and a random 16-byte salt. The salt is stored in the settings table as `provider_crypto_salt`. The passphrase comes from one of two places, in this order:

| Source | When | Where it lives |
|---|---|---|
| `AUDICLE_MASTER_PASSPHRASE` | Set in the environment. | The `.env` file or the deployment. It always wins over a generated key. |
| Generated key | A fresh install with no `AUDICLE_MASTER_PASSPHRASE`, no admin password and no stored secrets. | A file named `.encryption_key` in the data directory, mode `0600`. |

`GET /api/v1/settings` reports three fields under `encryption`. `key_source` is `env`, `generated` or `none`. `crypto_ready` says whether encryption is ready. `plaintext_secrets` counts the secrets still stored as plain text. None of them carries key material.

The web and worker processes start together. A lock on the data directory makes them agree on one generated key, and an existing key file is never replaced.

## Fresh install and existing install

On a fresh install the first start creates the key file. Nothing else is needed, and every secret saved afterward is encrypted.

An existing install that already runs without a passphrase is not changed. No key is generated, and its API keys and Culvert address stay as they are until `AUDICLE_MASTER_PASSPHRASE` is set. Audicle logs a warning at each start while no key is set.

Setting the passphrase and restarting migrates the existing plain-text rows to `enc:v1:` storage. The migration writes a snapshot of the database first, named `podcast.db.backup-pre-secret-migration-<timestamp>`, in the data directory. If the snapshot fails, the migration stops and leaves every row as it was. Each row is checked to decrypt to its original value before it is committed. The migration is safe to repeat, and it does nothing when no plain-text secret is left. The daily backup pruning removes old snapshots with the other migration backups.

## Without a key

With no key, Audicle cannot encrypt, so it refuses to save a secret instead of writing plain text.

- Saving an API key in Settings returns `409` and names `AUDICLE_MASTER_PASSPHRASE`. Other settings in the same request are not saved either. Clearing a key still works.
- Turning Culvert on, changing its server and resetting its address return `409` with "Secret encryption must be set up before Culvert can store its address." The Culvert response reports `crypto_ready`.
- A secret that cannot be decrypted is treated as not set, and the environment value applies. The log names the setting and never the value.
- A Culvert address that cannot be decrypted is reported as unreadable. Audicle never regenerates or clears it. Only an explicit address reset replaces the values.

## Losing the key

The passphrase or the key file cannot be recovered. Without it the stored secrets are lost for good. Re-enter the API keys in Settings, and reset the Culvert address, which changes every remote URL. Values given through environment variables still work.

- Keep a copy of the passphrase, or of `.encryption_key`, apart from the database.
- A database backup holds the salt and the encrypted secrets, but not the key. It restores only with the key from the install that made it.
- A key file beside the database does not protect a copy of the whole data directory. Set `AUDICLE_MASTER_PASSPHRASE`, kept outside the data directory, if that matters.

## Rotating the passphrase

Rotation runs offline. Stop the app and the worker first. They hold a shared lock on the data directory, and the script refuses to run beside them.

```bash
docker compose run --rm --no-deps --entrypoint python app scripts/rotate_master_passphrase.py
```

The script asks for the current passphrase, unless the install uses a generated key, and for the new one twice. It writes a snapshot named `podcast.db.backup-pre-secret-rotation-<timestamp>` first. It then re-encrypts every value under the new passphrase with a fresh salt in one transaction, and checks each value. Set `AUDICLE_MASTER_PASSPHRASE` to the new value before starting Audicle again.

When the old key was a generated key, the script renames `.encryption_key` to `.encryption_key.retired-<timestamp>` after every value is verified. It is never deleted. Keep it to open backups made before the rotation.

[< Documentation index](README.md)
