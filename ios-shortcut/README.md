# Audicle iOS Shortcut

Share an article link from any app on your iPhone and have Audicle turn it into a
podcast episode. Fire-and-forget: the shortcut submits the URL and notifies you
that it was queued; the episode appears in your feed when processing finishes.

## Download

Download the prebuilt [`Audicle.shortcut`](Audicle.shortcut) on your iOS device and
tap to import it, then continue to **Set up**.

## Build it (optional)

The shortcut is generated programmatically and signed with `shortcuts sign`, so
the build requires macOS.

```bash
python3 build-audicle-shortcut.py
# Output: Audicle.shortcut (in this folder)
```

The signed `.shortcut` imports on any iOS device.

## Set up

1. AirDrop or copy `Audicle.shortcut` to your iPhone and tap to import.
2. Open the shortcut in the Shortcuts app and tap Edit.
3. Edit the **Text** actions near the top:
   - Replace `https://YOUR-AUDICLE-HERE.example.com` with your Audicle server URL
     (no trailing slash).
   - Replace `YOUR-PASSWORD-HERE` with your Audicle admin password.
   - The third Text action is empty. To send every shared article to one feed,
     enter a feed slug or ID in it (for example, `long_reads`). If it is empty, the
     server selects the feed: a feed rule for the article's site, otherwise the
     default feed. See [Multiple feeds](../docs/feeds-and-podcasting.md#multiple-feeds).
4. The shortcut now appears in the Share Sheet for links and web pages.

The server URL and password are stored within the shortcut on your device. This is a
single-user tool; treat the shortcut as a stored credential.

## Use it

1. In Safari (or any app), open or select an article.
2. Tap Share, then **Audicle**.
3. A notification confirms "Queued for processing." The episode appears in your
   podcast feed once Audicle finishes extraction, cleanup, and TTS.

## How it works

The shortcut runs login and then submit in a single pass (password mode):

1. Detects the shared link.
2. `POST /api/v1/auth/login` with `{"password": ...}`. The server sets the
   `audicle_session` and `audicle_csrf` cookies and returns `csrf_token` in the
   response body.
3. `POST /api/v1/submit` with `{"url": ..., "feed": ...}`. An empty `feed` means no explicit choice. The
   `audicle_session` cookie is resent automatically by the Shortcuts cookie store; the shortcut adds the
   `X-CSRF-Token` header using the `csrf_token` from step 2.
4. If the response includes a `job_id`, it notifies "Queued for processing."
   Otherwise, it notifies "Submit failed: " followed by the response's `error`
   field. The prebuilt `Audicle.shortcut` shows a blank message instead; rebuild
   it on macOS to display the error text.

The shortcut does not poll for completion.

## Verify the server side first

If the shortcut misbehaves, verify that the server and request shape are correct before
debugging on the device:

```bash
AUDICLE_SERVER=https://audicle.example.com \
AUDICLE_PASSWORD=yourpassword \
AUDICLE_TEST_URL=https://example.com/some-article \
./verify-audicle-api.sh
```

The script logs in with a cookie jar, echoes the CSRF token on submit, and reports PASS
on `201` (queued) or `409` (already in your library, so authentication still worked). A
`401` or `403` means the session cookie or CSRF header was rejected. The script then checks
that `GET /api/v1/feeds` responds and that submit accepts a `feed` (the default
feed's slug), so a server that predates multiple feeds fails this check.

## Troubleshooting

Run the verify script first; it prints the server's `error` text and the HTTP
status, which the shortcut notification does not.

| Symptom | Cause or fix |
|---------|-------------|
| "Login failed" notification | Wrong password in the Text action, or the server has no password set (convenience mode; this shortcut targets password mode). |
| Submit fails, server error `login required` (401) | The session cookie was not resent. iOS Shortcuts normally shares cookies across requests in a run; if this persists, verify with `verify-audicle-api.sh` that the server side works. |
| Submit fails, server error `csrf token mismatch` (403) | The `X-CSRF-Token` header did not survive signing or was not echoed. Rebuild with `build-audicle-shortcut.py`. |
| Submit fails, server error `Episode already exists` (409) | The URL already has an episode. The shortcut never sends `reprocess`; resubmit from the web UI with reprocess to replace it. |
| Submit fails with 409 naming another feed | The URL already has an episode in a feed different from the one in the shortcut. Clear the feed text or move the episode on the Feed page. |
| Submit fails with 404 `feed not found` | The feed text is not a feed's slug or ID. Check the slug on the Feeds list in Settings. |
| Submit fails with 400 | The URL resolves to a non-public address, or every voice slot is empty. |
| Nothing in the Share Sheet | Re-import the shortcut, and share a link or web page rather than plain text. |

## API reference

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/v1/auth/login` | POST | Accepts `{"password"}`, sets the session and CSRF cookies, and returns `csrf_token` |
| `/api/v1/submit` | POST | Accepts `{"url", "feed"?}` and an `X-CSRF-Token` header, and returns `{job_id, episode_id, status, replaced_previous, feed}` (201) |
| `/api/v1/feeds` | GET | Lists feeds, default first |
| `/api/v1/auth/status` | GET | Reports `password_set` and `authenticated` (useful to verify your mode) |
