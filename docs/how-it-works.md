# How it works

The pipeline runs from a submitted URL (or uploaded document) to a finished episode.

```
        paywall bypass: a short scrape escalates through the host's strategy
        (Googlebot by default), FlareSolverr, the reader proxy, wallhop, then
        an archive (or a clean fail); a Cloudflare challenge goes to
        FlareSolverr first
        |
        v
URL --> extract (direct / Firecrawl) --> cleanup (LLM)
                                              |
                                              v
                     title/author intro line + summary (LLM)
                                              |
                                              v
                                      chunk text
                                              |
                                              v
                          normalize pronunciation per chunk
                          (LLM + base lexicon + corrections)
                                              |
                                              v
                                    TTS (Chatterbox)
                                              |
                                              v
                        quality gate: audio QA + optional
                        Whisper ASR verify --> regen on fail
                                              |
                                              v
                            audio (ffmpeg) + artwork + VTT
                                              |
                                              v
                               finalize (write DB + RSS)
```

## Extraction

The default `direct` engine fetches the page in-process and parses it with trafilatura. Set `EXTRACTION_ENGINE=firecrawl` to use a self-hosted Firecrawl instead. Either way, a failed or short fetch escalates through a cascade of fallbacks. JS-rendered and bot-gated pages fall back through Googlebot, FlareSolverr, the reader proxy, wallhop, the render sidecar, and the web archive. Per-host rules can route a site through a specific bypass. The whole cascade is covered in [Paywalled articles](paywalls.md).

Uploads skip the web-fetch cascade. DOCX paragraphs and tables are read in document order. PDF pages with usable text are read directly; scanned pages use on-device OCR (RapidOCR on CPU, models included in the image). Markdown, text, and HTML are read directly; image uploads use OCR. EPUB books are read in spine order. The `OCR_*` settings (page cap, DPI, confidence floor, language) are in Settings under Uploads.

### Books and chapters

With "Split into chapters" enabled, an EPUB or PDF becomes a book with one episode per chapter instead of one long job. A failure late in a long book then costs one chapter instead of hours of narration. Each chapter is a normal job with its own episode, so the pipeline, timeouts, retry, cancel, and reprocess work unchanged.

- **Where chapters come from.** For an EPUB, the table of contents: the EPUB 3 nav document, else the EPUB 2 `toc.ncx`, else one chapter per spine document. For a PDF, the bookmark outline. Only top-level entries count, and a chapter's text runs to the next top-level entry, so an entry such as "Notes" that spans many files remains one chapter. Audicle does not guess chapters from headings. A file with no usable chapters is queued as one episode. A PDF requires at least two usable outline items, and an EPUB requires at least two non-empty chapters.
- **Defaults.** Front and back matter (cover, title page, copyright, contents, dedication, epigraph, notes, index, bibliography, acknowledgments, about the author and similar) is not selected by default. A chapter shorter than `MIN_EXTRACTION_CHARS` is not selected by default but can be selected. A PDF chapter with images that OCR can read remains selected. A chapter with no text cannot be selected. A chapter shorter than `MIN_CLEANUP_CHARS` skips LLM cleanup and the summary, and its extracted text is narrated.
- **Limits.** An EPUB is rejected if its archive exceeds 200 MiB uncompressed or 5000 entries, or if it contains more than 50 MiB of text (fixed limits, not settings). An EPUB whose spine documents are encrypted is rejected as DRM protected; font-only obfuscation is ignored.
- **Statuses.** A chapter is `not_queued`, `queued`, `processing`, `done`, `failed`, `cancelled`, or `removed`. The status is derived on each read from the chapter's latest job and its episode.
- **Resume.** Resume queues the chapters you requested earlier that are not done and not running, so a failed chapter is rerun and finished chapters are not repeated. Finished audio chunks are reused through the [chunk cache](#the-chunk-cache) for `TTS_CACHE_RETENTION_DAYS`; after that, a single failed chapter is synthesized from the start.
- **One voice.** A book narrates in a single voice, stored when chapters are first queued.
- **Storage.** The original file and cover are stored in `{DATA_DIR}/books/{book_id}/`, outside the media directory, so the orphan sweep never removes them. They remain until the book is deleted. Deleting the book retains published chapter episodes in the feed, but they can no longer be reprocessed. Re-uploading the same file picks those episodes up: they display as done and move to the new season.
- **Cover.** A chapter episode uses the book's cover as its artwork. The cover is scaled to fit a square on a background of its average color rather than being cropped. A small cover is used rather than falling back to the show image.
- **Retention.** Chapter episodes follow `RETENTION_DAYS`. An expired or deleted chapter displays as `removed`, and Resume does not narrate it.

The feed tags chapter episodes with season and episode numbers; see [Feeds > Books and seasons](feeds-and-podcasting.md#books-and-seasons). The queue claims jobs created in the same second in insertion order, so chapters queued together run in chapter order.

### Audiobook export

Audicle exports each book as a single `.m4b` file. It joins the published MP3 files in chapter order, encodes them as mono AAC at `M4B_BITRATE_KBPS` (default 64 kbps), and adds a marker with each chapter title. The file includes the book title, author, and cover.

If the book has no cover, Audicle uses the feed artwork. It reads uploaded images and the default image from disk. For a remote URL, it uses the same size limit and address checks as episode artwork, with a short timeout. If the request fails, the build finishes without a cover.

- **Missing chapters.** A chapter with no published audio, or whose file is missing or unreadable, is omitted and listed under `skipped`. A book with no audio at all fails with an error.
- **Worker.** The worker starts the build between jobs and runs it alongside the queue, so it does not hold up narration. On shutdown, the worker stops the encode. A build interrupted by a restart is requeued.
- **Stale file.** The file is marked stale when a chapter is regenerated, gains audio, or the bitrate setting changes. It remains downloadable until a new build succeeds.
- **Failed rebuild.** A rebuild writes to a temporary file and replaces the old one only when it finishes. If it fails, the last good file, its chapters, size, and duration remain unchanged, and the status returns the error with `download_available` still true.
- **Storage and access.** The file is stored at `{DATA_DIR}/books/{book_id}/{book_id}.m4b` and is removed with the book. It is never part of a feed and requires the admin session.
- **End chime.** With the end chime enabled, each chapter's audio already ends with the chime, so it plays between chapters in the audiobook.

## Cleanup, summary, chunking, and pronunciation

Cleanup strips the page down to the article. The pipeline then prepends a "Title. By Author." line (`INTRO_READ_ENABLED`), has the LLM write the episode summary, and splits the cleaned text into TTS chunks. A chunk that contains a term from the base lexicon or your [pronunciation corrections](configuration.md#pronunciation-corrections) goes through the LLM pronunciation pass with only the matching terms in the prompt; a chunk with no match skips the LLM. The deterministic corrections then run over every chunk before synthesis. The stored cleaned transcript remains separate from the pronunciation-adjusted speech text.

The pronunciation pass normally sends each whole chunk to the LLM. `PRONUNCIATION_SCOPE=sentence` sends only the sentences that matched a correction term, as numbered lines, and splices the respelled sentences in place. That reduces tokens on long chunks with one correction in them. If the model breaks the numbered-reply format, the pass falls back to the whole-chunk call. After the first such failure, the job stops trying sentence scope, so if a model cannot follow the protocol, it costs one wasted call, not one per chunk.

The cleanup prompt is editable in Settings, and the [LLM provider](llm-providers.md) behind all three passes can be switched at runtime.

## Chunking and TTS

The normalized text is split into chunks sized for the TTS model (`TTS_CHUNK_*` settings). The chunker self-heals before TTS. It splits run-on sentences that arrive glued together (`end.Next`). When a long sentence has no comma or semicolon to break on, it falls back to a whitespace split rather than failing the job. Only a single word longer than the character cap is unsplittable.

Each chunk goes to the TTS wrapper, which narrates it by conditioning on your [reference voice](voices-and-tts.md). The wrapper can also be an OpenAI-compatible server on another host; see [remote backends](voices-and-tts.md#running-tts-on-another-host).

### The chunk cache

A chunk that clears the quality gates is also stored under `data/tts_cache`, keyed on everything that determines the audio: backend, model, voice, language, text, and the generation parameters. A re-run of a job that died partway, or a reprocess with unchanged settings, serves those chunks from disk rather than paying for synthesis. A hit skips only synthesis. The current quality gates still run on it, and with ASR verification enabled, the cached audio is re-transcribed. On the wrapper backend, nothing is cached when `CHATTERBOX_SEED` is 0 (random take every run) or when no model is selected. `TTS_CHUNK_CACHE_ENABLED` disables the cache. The daily sweep prunes entries older than `TTS_CACHE_RETENTION_DAYS` (default 7). Budget about 170 MB of disk per hour of narrated audio for the retention window (24 kHz, 16-bit mono WAV is 172.8 MB per hour).

### Adaptive chunk sizing

Some articles fight the model: dense punctuation, code, unusual names. When 2 of a job's first 20 chunks need a regeneration, the rest of that job synthesizes at 75% of `CHATTERBOX_MAX_CHARS`. That is cheaper than paying a regen on most chunks. The reduction is per job, never raised mid-job, and `TTS_ADAPTIVE_MAX_CHARS_ENABLED` disables it.

### Early stop

Some text is unreadable to the speech model, such as a page of benchmark tables. Every chunk then fails its checks, is regenerated, and still fails. Without a stop, such a job may tie up the GPU for hours and end in a GPU out-of-memory error.

The TTS stage counts chunks that kept degraded audio after every regeneration. The guard waits for `TTS_ABORT_MIN_CHUNKS` chunks (default 30) to be tried. After that, it stops the job when the degraded share reaches `TTS_ABORT_UNRESOLVED_RATIO` (default 0.3). The error reads, for example, "Narration stopped: 9 of the first 30 sections could not be read clearly. This usually means the article is mostly tables, code, or lists." If a webhook URL is set, the failure webhook fires. No episode is published, and the log includes a `tts_aborted_unresolved` event with the counts and thresholds.

A chunk counts when the take it kept is bad audio: a dropout, a drone, noise, or a transcript that does not match the text. A chunk kept for pitch drift alone does not count, because that take is usable. Chunks that failed once but passed on a regeneration do not count either. The `degraded_kept` field on each `tts_chunk_done` log line is true for the chunks that count.

A chunk served from the chunk cache counts as tried, and as degraded only if it fails the current checks. Jobs shorter than the minimum never stop this way. Healthy jobs leave only a small share of chunks degraded. A ratio of 0 disables the guard.

With the chunk cache enabled, chunks that passed are already stored, so a retry after changing a setting does not repeat them. A failed or stopped job deletes its per-chunk WAV files; the cache retains its copies. A reprocess runs the guard from the start. The rule is the same for book chapters, because each chapter runs through the same TTS stage.

## The quality gates

Every chunk passes a gate before the audio stage. A chunk that still fails after `AUDIO_ANALYSIS_MAX_REGEN` regenerations (default 2) does not fail the job: the last take is kept (or, for a pitch-only failure, the take closest to the reference pitch) and a warning is logged.

If too many chunks keep degraded audio, the job stops instead. See [Early stop](#early-stop).

The wrapper trims each generated piece's edge silence at the source. Chatterbox sometimes fails to stop after the text completes and pads to its 40 s generation cap with dead air. Trimming there means the gate, the ASR check, and the published audio all see speech rather than padding.

**Audio analysis** works at the signal level: it catches a take that came back as a flat drone, steady noise, dead air, or a pitch that drifted away from the episode's running median. A bad take is regenerated, and each retry differs from the last by more than a fresh seed. It also shortens the text sent per model call and raises the repetition penalty, because re-rolling the seed alone tends to produce the same failure. The thresholds and how hard each retry escalates are tunable live from the Audio analysis group in Settings.

**Informational metrics.** The audio analysis also logs six values. The `chunk_quality_bad` record includes them for failed takes and the `tts_chunk_done` record for every finished chunk, along with the existing signal metrics. They never fail a chunk, add a reason, or trigger a regeneration. They exist so thresholds can be tuned from real logs.

- `clipped_fraction`: the share of samples at or near full scale.
- `repeat_max_similarity`: the strongest repeating pattern in the loudness envelope across 3-second windows, from 0 to 1. A value near 1 suggests a short loop.
- `repeat_window_count`: how many windows scored 0.9 or higher on that repeat check.
- `expected_secs_punct`: the expected chunk duration with a pause added for each comma, sentence end, colon, semicolon, and ellipsis in the narration text.
- `duration_ratio_punct`: the actual duration divided by `expected_secs_punct`.
- `secs_per_input_char`: generated seconds per character of the chunk text before normalization.

**ASR verification** is an optional second check. With it enabled, the wrapper transcribes each chunk with faster-whisper and the backend compares that transcript with the text it asked for. Two signals come out of one comparison: overall word-level divergence (dropped content, a hallucinated run, a leaked preamble) and the longest contiguous stretch of diverging words. The second catches a few seconds of garbled audio within an otherwise fine chunk. Either one over its limit regenerates the chunk. The transcription is blind (the expected text is never fed to Whisper as a prompt). If a remote ASR backend is down, it normally degrades to shipping the chunk unverified. `WHISPER_API_STRICT` changes that to failing the chunk instead, for operators who want "verified or not shipped". Setup and tuning are in [Voices and TTS](voices-and-tts.md#asr-verification).

## The wrapper's memory ladder

The TTS wrapper serves hundreds of chunks from a single long-lived process, and resident memory grows as it does. Without intervention, the host's OOM killer may terminate the process mid-chunk and destroy a long job.

The wrapper checks its resident size after every chunk and logs it as `rss_mb` on each `tts_chunk_done` event, so the growth curve is visible in the logs:

| Stage | Trigger | Action |
|---|---|---|
| Measure | every chunk | log RSS |
| Soft clean | RSS above `TTS_MEMORY_SOFT_LIMIT_MB` (default 8000) | gc, CUDA, MPS, or MLX cache flush, `malloc_trim` (glibc only); logs what it reclaimed |
| Controlled restart | still above `TTS_MEMORY_HARD_LIMIT_MB` (default 14000) after cleaning | finish the in-flight response, then restart between chunks |
| VRAM restart | device VRAM at or above `TTS_VRAM_LIMIT_PERCENT` (default 90) after cleaning, and grown by at least 5 percent of the card since the wrapper started | finish the in-flight response, then restart between chunks |
| Idle restart | RSS above the soft limit when the job queue is empty | the worker asks the wrapper to restart via `POST /maintenance/restart`, so the reload happens between jobs rather than mid-episode |

On macOS, the wrapper reads its current resident size from the system. With `TTS_DEVICE=mps`, it measures VRAM as the Metal driver allocation against the recommended working-set size. With `TTS_DEVICE=mlx`, it measures VRAM as MLX active memory against the same budget. The same limits therefore apply to unified memory.

A restart the wrapper chooses happens at a chunk boundary, so the client receives the chunk it requested and only the next request meets a reloading wrapper. The backend tolerates that with a connection-retry budget (`TTS_CONNECT_RETRY_MAX_SECONDS`, default 180 s), sized to outlast the wrapper's cold start of 60 to 99 seconds while the models reload. If a chunk still runs out of GPU memory, the wrapper returns 503 with `restarting: true` and restarts immediately. The backend treats that as a wrapper restart and waits on the same connection budget. Set any limit to 0 to disable that stage.

After each finished job, if the queue is empty, the worker checks the wrapper's `/health`, which reports `rss_mb` and `restart_recommended`, and asks a wrapper over its soft limit to restart while nobody is waiting. The wrapper rejects the request with a 503 if an inference is still running. `TTS_IDLE_RESTART_ENABLED` disables this, and it never applies to the remote TTS backend.

## Audio, artwork, transcript, finalize

The chunk WAVs are streamed into a single file with soundfile (never the whole episode in memory simultaneously). ffmpeg then normalizes loudness and encodes the MP3; silence handling and encode settings are tunable under Audio output in Settings. Artwork is fetched from the article or falls back to the show image, and is embedded in the MP3 as well as served in the feed. The WebVTT transcript is built from the chunk timeline; [chapters](feeds-and-podcasting.md#chapters) come from the same timeline. Finalize writes the episode row, and the feed picks it up.

The narration text is written to `media/{episode_id}.narration.txt` before synthesis starts, so a job that dies in TTS leaves the text that broke it behind. The orphan sweep reclaims it once no episode points to it.

## The job queue

There is no message queue. SQLite handles the work queue with a single locked row update, and the pipeline runs in a worker process separate from the web server. That fits one or two operators but not fanning out across hosts.

A job is killed for stalling, not for taking a long time. Finishing a stage or a chunk resets a `JOB_STALL_SECONDS` window; only silence for that long ends the job. An absolute ceiling of `max(JOB_TIMEOUT_SECONDS, chunks x JOB_TIMEOUT_PER_CHUNK_SECONDS) x JOB_TIMEOUT_CEILING_MULTIPLIER` still applies, so a job that makes slow progress indefinitely cannot hold the worker. The failed job's error indicates which one fired. All four are tunable live from the Job timeouts group in Settings.

[< Docs index](README.md)
