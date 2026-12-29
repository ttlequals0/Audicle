# Glossary

Every term the app uses, in plain words, with a link to the part of the docs that covers it. If a word in the UI is not listed here, open an issue.

## A

**Adaptive chunk sizing**: After 2 of a job's first 20 chunks need regeneration, the rest of the job synthesizes at 75% of `CHATTERBOX_MAX_CHARS`. It applies per job and only lowers the size. [How it works > Adaptive chunk sizing](how-it-works.md#adaptive-chunk-sizing)

**ASR verification**: The optional quality gate that transcribes each generated chunk with Whisper and compares the transcript to the requested text; a chunk that diverges too far is regenerated. On a remote ASR backend, strict mode (`WHISPER_API_STRICT`) fails a chunk that cannot be verified rather than including it unverified. [Voices and TTS > ASR verification](voices-and-tts.md#asr-verification)

**Audio analysis**: The signal-level quality gate over every chunk. It catches drones, noise, dead air, pacing issues, and pitch drift, and triggers a regeneration. [How it works > The quality gates](how-it-works.md#the-quality-gates)

**Articles**: The Home section listing finished and failed jobs, where a failed job can be requeued and a finished job can regenerate its chapters. Running and waiting jobs appear in the queue above it. [Web interface > Home](web-interface.md#home)

**Audition**: Plays a short TTS sample of a voice slot from Settings before the slot is used for an episode. [Voices and TTS](voices-and-tts.md#reference-voice-slots)

**Authenticated feeds**: An optional 64-hex key on every feed and media URL, so only clients that hold it can read your feed. [Feeds > Authenticated feeds](feeds-and-podcasting.md#authenticated-feeds)

## B

**Book**: An EPUB or PDF uploaded with "Split into chapters", listed in the Books section on Home. It contains one row per chapter, a season number, a single narration voice, and the stored original under `{DATA_DIR}/books/`. [How it works > Books and chapters](how-it-works.md#books-and-chapters)

## C

**Chapter episode**: The episode created from a single chapter of a book. It includes season and episode tags in the feed and is a normal job and episode otherwise. It is not the same as Chapters below. [Feeds > Books and seasons](feeds-and-podcasting.md#books-and-seasons)

**Chapters**: Topic markers with titles, selected from transcript windows and included as Podcasting 2.0 JSON and ID3 frames in the MP3. [Feeds > Chapters](feeds-and-podcasting.md#chapters)

**Chime**: An optional short clip that plays at the end of every episode, so back-to-back episodes are easy to tell apart. [Voices and TTS > End-of-episode chime](voices-and-tts.md#end-of-episode-chime)

**Chunk**: A piece of the narration text, sized for a single TTS call. Episodes are synthesized chunk by chunk, and the quality gates judge each one. [How it works > Chunking and TTS](how-it-works.md#chunking-and-tts)

**Chunk cache**: Gate-passing chunks that are stored on disk and keyed on everything that determines the audio, so a re-run or reprocess with unchanged settings skips synthesis already completed. [How it works > The chunk cache](how-it-works.md#the-chunk-cache)

**Cleanup**: The LLM pass that strips an extracted page down to the article. Its prompt is editable. [How it works](how-it-works.md#cleanup-summary-chunking-and-pronunciation)

**Convenience mode**: The mode that applies until an admin password is set. Anyone who can reach Audicle can change settings, and the web app displays a warning. [Installation](installation.md#required-configuration)

**Cookie jar**: Your logged-in session cookies for a subscribed site, stored against its FlareSolverr or render rule, so articles are fetched as you. [Paywalls > Subscriber paywalls](paywalls.md#subscriber-paywalls-cookie-jar)

**Correction**: A row in the pronunciation table that holds a match term and the spoken form that the narrator should say instead. [Configuration > Pronunciation corrections](configuration.md#pronunciation-corrections)

## D

**Default feed**: The feed that exists on every install. It cannot be deleted, and every other feed inherits unset fields from it. A submission goes to it when you choose no feed and no feed rule matches. [Feeds > The default feed](feeds-and-podcasting.md#the-default-feed)

## E

**Extraction**: Turns a URL into article text using a cascade of engines and fallbacks rather than a single fetch. [How it works > Extraction](how-it-works.md#extraction)

**Extraction floor**: The `MIN_EXTRACTION_CHARS` setting (default 150 characters). A scrape below it counts as blocked and triggers the bypass cascade. [Paywalls](paywalls.md)

## F

**Feed key**: The secret in an authenticated feed's URLs. Each feed has its own, so sharing a single feed's URL exposes only that feed. Regenerating it breaks that feed's existing subscriptions on purpose. [Feeds > Keys](feeds-and-podcasting.md#keys)

**Feed rule**: A host mapped to a feed, such as `example.com` to "Long Reads". It applies to new submissions from that host and its subdomains, and the longest matching host takes precedence. It never moves an existing episode. It is also called a host rule. [Feeds > Which feed a new episode goes to](feeds-and-podcasting.md#which-feed-a-new-episode-goes-to)

**FlareSolverr**: A self-hosted real-browser proxy that Audicle can route hard-blocked hosts through. It is not bundled. [Paywalls > Hard blocks](paywalls.md#hard-blocks)

## H

**Hard block**: A site that responds to a scrape with a challenge page or near-empty 403 rather than a teaser. It is detected and routed via the solver automatically. [Paywalls > Hard blocks](paywalls.md#hard-blocks)

## I

**Idle restart**: The worker asks a memory-heavy wrapper to restart when the job queue is empty, so the model reloads between jobs. [How it works > The wrapper's memory ladder](how-it-works.md#the-wrappers-memory-ladder)

**Inherit**: A feed field left unset follows the default feed's value. Setting it overrides the default, and resetting it restores inheritance. [Feeds > Inheritance](feeds-and-podcasting.md#inheritance)

## J

**Job**: A single run of the pipeline for a single submission. Its states are staging, queued, processing, done, failed, or cancelled. Running jobs appear in the Home queue, and finished and failed jobs appear under Articles. [How it works > The job queue](how-it-works.md#the-job-queue)

**Job timeouts**: The watchdog policy. A job is terminated when it stalls (no progress for `JOB_STALL_SECONDS`), and an absolute ceiling also applies. [How it works > The job queue](how-it-works.md#the-job-queue)

## M

**Memory ladder**: The wrapper's self-defense against unbounded memory growth. It measures RSS per chunk, cleans above a soft limit, and restarts between chunks above a hard limit. [How it works > The wrapper's memory ladder](how-it-works.md#the-wrappers-memory-ladder)

## N

**Normalize**: The pipeline stage that rewrites cleaned text for narration. It uses an LLM pronunciation pass plus the base lexicon and your corrections. [How it works](how-it-works.md#cleanup-summary-chunking-and-pronunciation)

## O

**OCR**: On-device text recognition for scanned PDFs and image uploads (RapidOCR, CPU, models included in the image). [How it works > Extraction](how-it-works.md#extraction)

## P

**Pronunciation scope**: What each pronunciation LLM call sends, either the whole chunk (default) or only the sentences that matched a term, which are reinserted after respelling. [How it works](how-it-works.md#cleanup-summary-chunking-and-pronunciation)

## R

**Reference voice**: The short clip that a voice slot holds. The TTS model conditions on it to clone the voice. [Voices and TTS](voices-and-tts.md#reference-voice-slots)

**Registration wall**: A "give us an email to keep reading" gate. With `REGISTRATION_EMAIL` set, the render sidecar responds to the form and re-reads the unlocked page. [Paywalls > Registration walls](paywalls.md#registration-walls)

**Render sidecar**: The bundled headful-browser container that clicks expand-to-continue gates and responds to registration walls. It is optional, and the app continues to work when it is down. [Paywalls](paywalls.md#the-strategies)

**Reprocess**: Re-runs the entire pipeline for an existing episode. The episode's GUID revision increments, so subscribed clients re-download the new audio. [Web interface > Feed](web-interface.md#feed)

**Reset to defaults**: The per-card control on Settings that restores a card's environment or code defaults. It edits the form, and nothing changes until you save. [Web interface > Settings](web-interface.md#settings)

**Retention**: The daily sweep that deletes episodes older than `RETENTION_DAYS`. [Feeds > Retention](feeds-and-podcasting.md#retention)

**Runtime setting**: A setting editable from the UI or API without a restart. It is stored in the database and takes precedence over the env value. [Configuration](configuration.md)

## S

**Season**: The number that a book receives in the feed. It is one per book, assigned in the order books are added and never reused. Chapter episodes include it as `itunes:season` and `podcast:season`. [Feeds > Books and seasons](feeds-and-podcasting.md#books-and-seasons)

**Site override**: A per-host paywall rule that sets which bypass strategy a host receives, its teaser threshold, and optionally a cookie jar. [Paywalls](paywalls.md)

**Slot**: One of the five labeled reference-voice positions. [Voices and TTS](voices-and-tts.md#reference-voice-slots)

**Summary**: The LLM-written episode description in the feed. [How it works](how-it-works.md#cleanup-summary-chunking-and-pronunciation)

## T

**Teaser**: The free fragment that a paywalled site serves to a scraper. It is detected by length (or JSON-LD `articleBody` for hosts with a rule) and routed to a bypass rather than narrated. [Paywalls > Teaser detection](paywalls.md#teaser-detection)

**TTS backend**: Where synthesis runs, either the bundled wrapper or any OpenAI-compatible speech server on another host. [Voices and TTS > Running TTS on another host](voices-and-tts.md#running-tts-on-another-host)

**TTS wrapper**: The separate GPU container that runs Chatterbox. It conditions on your reference voice, trims edge silence, optionally transcribes for verification, and monitors its memory. [Installation > Services](installation.md#services)

## W

**Webhook**: The JSON POST that Audicle sends to your URL when an episode finishes or fails. [API and webhooks > Webhooks](api-and-webhooks.md#webhooks)

**Whisper backend**: Where ASR verification transcribes, either the bundled wrapper, a remote OpenAI-compatible transcription server, or off. [Voices and TTS > ASR verification](voices-and-tts.md#asr-verification)

[< Docs index](README.md)
