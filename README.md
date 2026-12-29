<p align="center">
  <img src="branding/wordmark.svg" alt="Audicle" width="320">
</p>

# Audicle

Self-hosted Podcasting 2.0 service that turns saved articles into a personal podcast feed.

Paste a URL or upload a document (PDF including scanned, DOCX, EPUB, Markdown, text, HTML, or an image), wait a few minutes, and get an episode with cloned-voice narration, chapters, artwork, an LLM-written episode summary, and a WebVTT transcript. EPUB and PDF books can be split into one episode per chapter. One install can publish several feeds, each with its own URL, artwork, key, and retention. Subscribe in Pocket Casts, Overcast, or Apple Podcasts like any other show.

*Your reading list, as a podcast you own.*

## Contents

- [Why](#why)
- [Screenshots](#screenshots)
- [Sample](#sample)
- [Quickstart](#quickstart)
- [Documentation](#documentation)
- [What's in the repo](#whats-in-the-repo)
- [Development](#development)
- [Licensing notes](#licensing-notes)
- [LLM disclosure](#llm-disclosure)
- [Credits](#credits)

## Why

I read too much, I like my hands free on the go, and the existing article-to-audio tools either lock the audio in their app, charge per minute, or use voices that sound like an airport PA. I wanted something that:

- I control fully
- produces a real podcast feed any podcatcher can subscribe to
- uses my own voice (or any voice I have rights to)
- keeps my reading list private
- can be reached from anywhere through an optional relay, with no open port ([Culvert](docs/culvert.md), Beta)

That's what this is. No GPU? It runs on CPU as well, but slower. On an Apple Silicon Mac, the [Mac app](#mac-app) uses the Apple GPU.

## Screenshots

Home: paste a URL or drop files (up to 20 at once), and they join the feed.

<p align="center">
  <img src="docs/screenshots/home-desktop.png" alt="Home, desktop" width="600">
  <img src="docs/screenshots/home-mobile.png" alt="Home, mobile" width="190">
</p>

Feed: search and page through your episodes, with inline players, transcripts, and per-episode actions.

<p align="center">
  <img src="docs/screenshots/feed-desktop.png" alt="Feed, desktop" width="600">
  <img src="docs/screenshots/feed-mobile.png" alt="Feed, mobile" width="190">
</p>

Settings: browse one category at a time, or search across all settings.

<p align="center">
  <img src="docs/screenshots/settings-desktop.png" alt="Settings, desktop" width="600">
  <img src="docs/screenshots/settings-mobile.png" alt="Settings, mobile" width="190">
</p>

## Sample

A short clip of cloned-voice narration.

https://github.com/user-attachments/assets/b7dbbcd5-902d-4fed-a2df-32c972f4589f

[Download the MP4](docs/screenshots/sample.mp4)

## Quickstart

Audicle runs in Docker or as an app on an Apple Silicon Mac. Both boot unconfigured. The first visit opens a setup page for the admin password, LLM provider, reference voice, feed details, and feed access.

### Docker

You need Docker with Compose.

```bash
git clone https://github.com/ttlequals0/Audicle && cd Audicle
docker compose up -d
# Optional: copy .env.example to .env and pin BUILD_VERSION to a release tag.
```

The web UI is at `http://localhost:8000/`, and it installs as a PWA on a phone home screen. The Feed page shows the exact RSS URL to paste into a podcatcher.

Full setup, including CPU-only deployment, IPv6, and file permissions, is in [Installation](docs/installation.md).

### Mac app

The Mac app requires an Apple Silicon Mac with macOS 15 or later and runs without Docker.

1. Download `Audicle-<version>-arm64.dmg` from the [latest release](https://github.com/ttlequals0/Audicle/releases/latest).
2. Open the DMG and drag Audicle into Applications.
3. Open Audicle. The setup page appears in the app window.

On first launch, the app downloads the speech model and a 1268-MB browser. See [Mac app](docs/installation.md#mac-app) for details.

## Documentation

The full index is [docs/README.md](docs/README.md). Start with these:

| Topic | Covers |
|---|---|
| [How it works](docs/how-it-works.md) | Pipeline from URL to episode, extraction cascade, quality gates |
| [Installation](docs/installation.md) | Requirements, Mac app, CPU-only, Apple Silicon, IPv6 |
| [Web interface](docs/web-interface.md) | Home, Feed, and Settings pages |
| [Configuration](docs/configuration.md) | Every settings category, what saves where |
| [Environment variables](docs/environment-variables.md) | Every variable, runtime-editable ones flagged |
| [Voices and TTS](docs/voices-and-tts.md) | Voice cloning, running Chatterbox or Whisper on other hosts |
| [Feeds and Podcasting 2.0](docs/feeds-and-podcasting.md) | RSS feeds, multiple feeds, authenticated feeds, chapters, artwork, retention |
| [Culvert](docs/culvert.md) | Optional relay for remote feed addresses (Beta), with what it exposes |
| [Releasing](docs/releasing.md) | Versioning, build, CVE gate, shipping |
| [Deployment runbook](docs/DEPLOYMENT.md) | Health checks, logs, rollback, disk |

## What's in the repo

```
backend/        FastAPI app, SQLite, the job pipeline
tts-wrapper/    TTS model server (Chatterbox; separate GPU container)
render/         full-article render sidecar and its restricted egress proxy
frontend/       React + Tailwind operator UI
docs/           documentation and screenshots
data/           runtime artifacts (gitignored: SQLite, MP3, JPG, VTT)
docker-compose.yml
```

## Development

Backend:

```bash
uv sync
uv run pytest                              # 1000+ tests, a few minutes
uv run uvicorn app.main:create_app --factory --reload --app-dir backend
```

Frontend:

```bash
cd frontend
npm ci
npm run dev
```

Run `npm test` and `npm run build` from `frontend/` before submitting UI changes. The build fails on stale design tokens: edit `branding/tokens.json`, then run `node scripts/sync_design_tokens.mjs` from the repository root to regenerate the CSS.

Follow the [UI design guide](branding/design-guide.md) and include before-and-after screenshots for UI changes.

The `tts-wrapper/` and `render/` packages have their own test suites (`uv run pytest` in each). Lint with `uv run ruff check` from the root; one run covers everything. The OpenAPI schema lives at `openapi.yaml`; regenerate it with `uv run python scripts/dump_openapi.py`.

CodeQL runs on every PR via GitHub's default-setup code scanning (there is no in-repo workflow file for it).

## Licensing notes

The application code is MIT. A few things downstream of it have their own terms:

- **Chatterbox** is the TTS engine. The `chatterbox-tts` library and its model weights are MIT, so there is no non-commercial restriction on the model itself. Every output includes Resemble's inaudible PerTh watermark for provenance, with no flag to turn it off.
- **Runtimes**: the backend requires Python `>=3.13` and ships on `python:3.14-slim`. The wrapper and render images also use Python 3.14. The GPU wrapper image uses the CUDA 12.6 torch wheels and requires a host driver that exposes CUDA 12.6 or newer.

The Audicle name and logo are reserved; see `branding/README.md`.

## LLM disclosure

This project was developed with AI agents as a pair programmer. It was NOT vibe coded. I'm a systems engineer with 15+ years of professional experience; every architecture and design decision here is mine, not the AI's, and every line the LLMs wrote, I reviewed and tested myself.

## Credits

The paywall bypass strategies are inspired by [Ladder](https://github.com/everywall/ladder); see [Paywalled articles](docs/paywalls.md#credit).
