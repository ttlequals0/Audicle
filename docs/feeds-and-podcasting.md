# Feeds and Podcasting 2.0

## The feed

The RSS feed is served at a slug derived from the feed name: `FEED_TITLE="Articles of Interest"` becomes `/rss/articles_of_interest.xml`. The Feed page always shows the exact URL to paste into a podcatcher. Renaming the feed changes the slug and generates new feed and episode GUIDs, so subscribers resubscribe to the new URL.

Episodes include a Podcasting 2.0 `podcast:transcript` (WebVTT), `podcast:chapters` (JSON), and the usual iTunes tags. A successful reprocess publishes a new immutable generation. Its token appears in the episode GUID, the media query string, and the artwork filename, so clients fetch a single consistent set of audio, artwork, transcript, and chapters. A failed or canceled reprocess leaves the previous generation published.

## Multiple feeds

One install can publish several podcasts. Each feed has its own subscribe URL, so you can keep, for example, news and long reads apart. Manage them in Settings > Publishing > Feeds or via the [feeds API](api-and-webhooks.md#feeds-and-feed-rules).

A feed owns:

| Item | Notes |
|---|---|
| Title and URL | The slug comes from the title, as for the single feed: "Long Reads" is served at `/rss/long_reads.xml`. |
| Metadata | Description, author, email, language, category, explicit flag, artwork URL, and an uploaded artwork image. |
| Key | Each new feed receives a 64-character hex key. If the default feed has none, Audicle creates one when you require a key. |
| Retention | How many days its episodes are retained. |
| Identity | Its own `podcast:guid`, so podcast apps treat each feed as a separate show. |

Only `title` is required to create a feed. The base URL, the fallback show image, and the other settings remain shared.

### The default feed

The feed you had before multiple feeds existed is the default feed. After an upgrade it retains its URL, `podcast:guid`, episode GUIDs, and subscribers, and every existing episode remains in it. The default feed cannot be deleted. Rename it if you want a different title; the URL changes with the title, as for any feed.

### Inheritance

A new feed starts with nothing set except its title. A field left unset follows the default feed: change the default feed's description and every feed that has not set its own picks it up. The inheritable fields are description, author, email, language, category, artwork URL, explicit, whether authenticated feeds are enabled, and retention days. Set a field on a feed to override it. To revert, reset the field in the UI, or send `null` for it in `PATCH /feeds/{id}`. The Feeds list displays the default feed's value as placeholder text for each field that a feed inherits. The title and the key are never inherited. An uploaded image is not inherited either; see [Feed artwork](#feed-artwork) for how a feed picks its image.

### Renaming

Renaming a feed changes its slug. The old URL returns 404, so subscribers require the new one. A rename also rotates that feed's `podcast:guid` and episode GUIDs, as in [recreating a feed](#recreating-a-feed). Two feeds cannot share a slug; if a title maps to a taken slug, it is rejected with 409.

### Keys

Every feed has its own key, so sharing one feed's URL exposes only that feed. A feed key opens that feed's RSS, audio, transcript, chapters, and text URLs and its cover art, and no other feed's. Only the on/off toggle inherits: a feed with no setting of its own follows the default feed's toggle, and the toggle can be set individually on a feed. A feed that has a key but authentication disabled serves keyless URLs. Enabling authentication later reuses the stored key.

Cover art includes its key in the path, as `/media/<id>-<key>.jpg`, and the key must belong to the feed the episode is in. An uploaded feed image is keyed the same way, as `/media/feed-art/<feed id>-<version>-<key>.jpg`, with the ID and key of the feed whose RSS links it. The built-in cover is linked as `/media/default-<feed id>.jpg`, or `/media/default-<feed id>-<key>.jpg` when that feed requires a key. It follows that feed's own setting, so a public feed's cover remains public while another feed is protected. The older shared `/media/default.jpg` still works and accepts any feed's key. Regenerating a feed's key breaks only that feed's subscriptions. You can also set the default feed's key in the environment. See [Environment variables](environment-variables.md#identity-and-feed).

### Which feed a new episode goes to

For each new submission Audicle selects the feed in this order:

1. The feed you chose, in the Home feed picker or as `feed` in the API (an ID or a slug).
2. A feed rule: a host mapped to a feed. A rule for `example.com` also matches `www.example.com` and every other subdomain. When several rules match, the longest host takes precedence.
3. The default feed.

Rules apply only to submissions made after the rule is saved. Adding or changing a rule never moves an episode that already exists. An upload has no source host, so it uses the feed you chose or the default feed.

One URL belongs to one feed, because the episode is identified by its URL. Resubmitting a URL without choosing a feed sends it to the feed that already holds it. Choosing a different feed for a URL that already has an episode, or a job in progress, in another feed is rejected with 409. The response names the feed that owns it and points to the move action.

### Moving an episode

Move an episode from its menu on the Feed page, or with `PATCH /episodes/{id}`. The episode retains its GUID, so podcast apps see it leave one feed and appear in the other without re-downloading it. Both feeds update. Moving a chapter of a book moves the entire book and all its chapters, because a book belongs to one feed. Its jobs move with it, so requeued jobs use the new feed.

### Books and seasons

Season numbers come from a single counter shared by all feeds. A feed that holds only some of your books can therefore show gaps, such as seasons 2 and 5 with nothing between them. Apps order by season number, so the gaps are harmless.

### Deleting a feed

Deleting a feed deletes its episodes, their media files, its books, and its host rules. It cannot be undone. The UI asks you to type the feed title. The API requires `confirm=true`. The API returns 409 while a job is staging, queued, or processing, or an audiobook is building. Cancel active jobs or wait for them to finish. The default feed cannot be deleted.

### Recreating a feed

Recreating a feed rotates its `podcast:guid` and the GUID of every episode in it, so apps re-download that feed's episodes. Other feeds are unchanged. Use `POST /api/v1/feeds/{id}/recreate?confirm=true`. The older `POST /api/v1/feed/recreate` does the same for the default feed.

## Books and seasons

Each chapter of a chapter-split book is an ordinary episode in the same feed. Chapter episodes include `itunes:season`, `itunes:episode`, `podcast:season` and `podcast:episode`. While the book exists, the `name` attribute on `podcast:season` gives its title. Other episodes have none of these tags. The channel remains `episodic`.

| Tag | Value |
|---|---|
| season | a single number per book, assigned in the order books are added and never reused |
| episode | the chapter's position in the book's full table of contents, so numbers remain stable regardless of which chapters you narrate |

Apps that read season tags can group a book's chapters and order them by episode number; apps that ignore them list chapters like any other episode. Chapter episodes follow the normal [retention](#retention) rules. The season and episode numbers are stored on the episode, so they survive deleting the book.

## Authenticated feeds

The feed is open by default: anyone with the URL can read it. Enabling "Require a key" for a feed, in Settings > Publishing > Feeds, adds a 64-hex key to every feed and media URL. The RSS, MP3, transcript, chapters, and text URLs use `?key=<key>`, and artwork uses `/media/<id>-v<generation>-<key>.jpg`. Podcast apps may drop query strings from image URLs, so artwork includes both tokens in the path. With the toggle enabled, a request without a valid key receives a 401. Protected responses use `Cache-Control: private, no-store`, so a shared cache cannot keep serving a revoked key.

The Feed page displays the subscribe URL with the key included. Regenerating the key changes every protected URL, so existing subscriptions need the new feed URL. Disabling authentication removes the key from generated URLs. The same controls sit behind `GET`/`POST /api/v1/feed-auth` and `POST /api/v1/feed-auth/regenerate`. Regeneration returns 409 while authentication is disabled and is rate-limited to 3 per hour. Re-enabling reuses the stored key.

The web app's pages load audio, transcripts, chapters, text, and cover art via links that `GET /episodes` and `GET /feeds` return. Without an admin password, those links include the feed's key because nothing else exempts the page. Anyone who can open the UI can already read every key from the API, so the links reveal nothing new. With a password set, the links omit the key, and a logged-in session loads them without one. Other clients still require the key.

With [Culvert](culvert.md) (Beta) enabled, every feed requires a key, and the switch cannot be disabled. A relayed request requires the feed's key, and the relay operator and Cloudflare can see it in transit. Each feed row then also offers its remote URL in the Copy URL menu and in the QR popup.

## Feed artwork

Each feed has its own show image. Open the feed in Settings > Publishing > Feeds and select "Upload image", or call `POST /api/v1/feeds/{id}/artwork`. Audicle accepts JPEG and PNG files that are at least `ARTWORK_MIN_SOURCE_PX` (600 by default) on each side and no larger than `ARTWORK_MAX_DOWNLOAD_BYTES`. It crops the image to a square, scales it to `ARTWORK_SIZE_PX` (3000 by default), re-encodes it as a JPEG, and drops the metadata. "Remove uploaded image" or `DELETE /api/v1/feeds/{id}/artwork` removes it.

A feed uses the first of these that exists:

1. Its own uploaded image.
2. Its own artwork URL.
3. The default feed's uploaded image.
4. The default feed's artwork URL.
5. The fallback cover: `DEFAULT_ARTWORK_URL` when set, otherwise the built-in cover.

Use an absolute HTTP or HTTPS URL without credentials, spaces, or control characters. An uploaded image takes precedence and remains in place when you set a URL. The editor displays which one is in use. An artwork URL set to an empty value skips steps 3 and 4.

The image is served at `/media/feed-art/<feed id>-<version>.jpg`. The version changes on every upload, so a new image receives a new URL and apps do not continue to show the old one. The old URL returns 404. The ID in the URL is always the feed that links it. With a key required, the URL includes that feed's own key and no other, so one feed's output never contains another feed's key. A feed that follows the default feed's image links it the same way. A feed with its key disabled links the image without one, so a followed default image is public via that feed even when the default feed requires a key. The version is that of the file served, so a new upload on the default feed changes the URL in every feed that follows it. Deleting a feed deletes its image.

## Episode artwork

Each episode's cover goes into the feed (`itunes:image`) and is embedded in the MP3 because some players (Pocket Casts among them) read only embedded art and ignore the feed tag. Episodes without their own cover fall back to the show image. The embedded copy is a 1400px JPEG (`EMBED_ARTWORK_SIZE_PX`) to reduce file size; the feed still serves the full 3000px master.

## Chapters

Episodes at least 3 minutes long (`CHAPTERS_MIN_DURATION_SECS`, default 180 seconds) are eligible for chapters by default. The episode player on the Feed page displays them in a chapter bar; see [Web interface > Feed](web-interface.md#feed). The LLM reads the full transcript text in 45-minute windows and marks topic changes and aims for chapters about 2 minutes long. A 3-hour episode uses 4 windows, so its chapter count can grow with its length. A window continues the previous topic rather than adding a chapter because a new window starts. Empty windows and windows shorter than the target are skipped, including a short final window. An eligible episode shorter than the target produces no chapters.

Chapter timestamps come from the measured audio timeline used by the transcript. Boundaries less than 60 seconds apart are deduplicated, and chapters shorter than the configured minimum merge into the previous chapter. The opening chapter at zero is always retained; a missing opening title becomes "Introduction". All eligible windows are analyzed before the boundary cap is applied. If the cap removes boundaries, the remaining changes are spread across the analyzed topics. An episode with fewer topic changes can have fewer chapters than the target implies.

Chapters are included as both a Podcasting 2.0 `podcast:chapters` JSON document in the feed and ID3 chapter frames in the MP3 because clients differ in what they read.

Settings > Publishing > Chapters provides the following controls:

| Setting | Default | Purpose |
|---------|---------|---------|
| `CHAPTERS_ENABLED` | `True` | Enable chapter generation |
| `CHAPTERS_MIN_DURATION_SECS` | 180 seconds | Minimum episode length eligible for chapters |
| `CHAPTERS_TARGET_SECONDS` | 120 seconds | Target chapter length |
| `CHAPTERS_WINDOW_SECONDS` | 2700 seconds | Analysis window: transcript span per LLM call |
| `CHAPTERS_MAX_BOUNDARIES` | 40 boundaries | Maximum topic changes, excluding the opening chapter |
| `CHAPTERS_MIN_CHAPTER_SECONDS` | 60 seconds | Minimum chapter length |

These values also work via `/api/v1/settings` and environment variables. The API accepts targets between 120 and 3600 seconds and windows between 600 and 10800 seconds. Caps are between 1 and 200 boundaries; minimum chapter lengths are between 30 and 900 seconds. The target cannot exceed the window, and the minimum cannot exceed the target. Generation clamps environment values to these ranges and relationships. Resetting a setting with `null` restores its environment or code default. To keep the former behavior of chapters only for longer episodes, set `CHAPTERS_MIN_DURATION_SECS` and `CHAPTERS_TARGET_SECONDS` to 600 and `CHAPTERS_MIN_CHAPTER_SECONDS` to 180.

The chapter prompt is editable via `/api/v1/prompt?kind=chapters`; existing custom prompts remain in use. Reset it with `DELETE /api/v1/prompt?kind=chapters` to use the current default. Window-specific instructions supply the time range, boundary allowance, and previous topic. They take precedence over count and opening rules in custom prompts. Each analyzed window makes a separate LLM call. Larger windows require more model context.

Regenerate chapters from the Feed page without re-synthesizing audio. If any window fails after retries, regeneration retains the existing chapters and audio. New episodes can use the successful windows. If fewer than 2 chapters survive, new episodes are published without chapters, and regeneration retains the existing chapters.

Episodes also open with a spoken "{title}. By {author}." line (`INTRO_READ_ENABLED`).

## Valid iTunes categories

`FEED_CATEGORY` (default `News`) is not validated by Audicle, but Apple's parser rejects anything not on its list. The current set (from Apple's RSS spec, May 2026):

```
Arts, Business, Comedy, Education, Fiction, Government, History,
Health & Fitness, Kids & Family, Leisure, Music, News, Religion & Spirituality,
Science, Society & Culture, Sports, Technology, True Crime, TV & Film
```

Subcategories are not displayed in the UI; set the top-level category. If Apple Podcasts displays your feed as "Unknown" after submission, it is almost always a category typo.

## Retention

A daily sweep runs from the worker at `RETENTION_SWEEP_HOUR_UTC` (default 07, UTC) and deletes episodes and finished jobs older than `RETENTION_DAYS` (default 90). `0` retains everything. Each feed has its own retention days. A feed that has not set its own uses the default feed's value, and the sweep runs once per feed with that feed's window. `POST /api/v1/purge?confirm=true&older_than_days=N` does the same on demand; the default `older_than_days=0` deletes every episode, so pass a cutoff when you mean one.

[< Docs index](README.md)
