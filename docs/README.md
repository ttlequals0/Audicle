# Audicle documentation

The [project README](../README.md) has the overview, screenshots, and a quick install. The pages below cover the details.

## Contents

- [How it works](how-it-works.md): the pipeline from URL to episode, covering the extraction cascade, LLM cleanup, chunking, TTS, the quality gates, and the wrapper's memory ladder
- [Installation](installation.md): requirements, quickstart, the Mac app, CPU-only deployment, and first-run configuration
- [Web interface](web-interface.md): the Home, Feed, and Settings pages, with screenshots
- [UI design guide](../branding/design-guide.md): colors, typography, components, settings navigation, and review checks for frontend work
- [Configuration](configuration.md): every settings category, what saves where, runtime versus env-only, and per-card reset
- [Environment variables](environment-variables.md): every variable, grouped, with the runtime-editable ones flagged
- [Voices and TTS](voices-and-tts.md): reference voice slots, models and languages, the end-of-episode chime, and running Chatterbox or Whisper on another host
- [LLM providers](llm-providers.md): the four providers, their keys, and what the LLM is used for
- [Feeds and Podcasting 2.0](feeds-and-podcasting.md): the RSS feed, multiple feeds and feed rules, authenticated feeds, chapters, artwork, iTunes categories, and retention
- [Culvert](culvert.md): Beta. Reach your feeds from anywhere via a relay, without an open port; what it does and does not do, what using it exposes, the key rule, and status troubleshooting
- [Secret encryption](secret-encryption.md): which secrets are encrypted, where the key comes from, upgrading, moving to a passphrase, backups that contain secrets, losing the key, and rotation
- [API and webhooks](api-and-webhooks.md): the REST surface and the episode webhooks
- [Paywalled articles](paywalls.md): bypass strategies, the render sidecar, registration walls, and subscriber cookie jars
- [Glossary](glossary.md): every term the app uses, defined and linked to the page that covers it
- [Releasing](releasing.md): how a release is versioned, built, gated, and shipped
- [Deployment runbook](DEPLOYMENT.md): health checks, logs, rollback, disk, and what the common failures mean

[< Project README](../README.md)
