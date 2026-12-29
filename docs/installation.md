# Installation

You need Docker with Compose, or an Apple Silicon Mac for the [Mac app](#mac-app). The app boots unconfigured, and a fresh install requires no `.env`: Compose pulls the `latest` images. The first visit opens a setup page for the admin password, LLM provider, reference voice, and feed details (see First start).

```bash
git clone https://github.com/ttlequals0/Audicle && cd Audicle
docker compose up -d
```

To control upgrades, copy `.env.example` to `.env` and set `BUILD_VERSION` to the release tag you want to run. A pinned tag never changes; `latest` follows every release. On a host without a GPU, use `-f docker-compose.yml -f docker-compose.cpu.yml` for the CPU wrapper (`latest-cpu` by default).

## First start

Open `http://localhost:8000/`. If you use plain HTTP over a private network, disable Secure session cookie under Settings > System > Security before you set a password. Keep it enabled for HTTPS.

On a fresh install, `/setup` has five steps. Audicle adds a sixth if it generated your encryption key.

1. Admin password. Enter it twice, in Password and Confirm password. You are signed in once it is saved. "Continue without a password" retains open mode, where anyone who can reach the app can change its settings. It is not offered when a setup token is required.
2. AI provider. Select a provider, enter the key or base URL, choose a model, and test the connection.
3. Voice. Upload a reference clip into slot 1 and name it, or skip if your speech backend requires none. The step is done once a clip has a name. Audition, which plays a sample of the cloned voice, is optional.
4. Feed. Set the title, author, and optional artwork of the default feed, as a URL or an uploaded JPEG or PNG image.
5. Feed access. Choose the Culvert relay, your own address, or local network only. For local access, restrict connections in your firewall or reverse proxy. For Culvert, read the privacy notice and select "Turn on Culvert and continue" to enable the relay. Culvert requires an encryption key. Audicle generates one on a fresh install. See [Culvert](culvert.md) and [Secret encryption](secret-encryption.md).
6. Save your encryption key. Copy the key shown, store it outside the data folder, and select I saved this key and then Continue, or select Skip for now and confirm it later in Settings. Audicle uses it to encrypt the API keys, cookie jars, and Culvert address it saves. A copy is kept in the data folder as `.encryption_key`. If you lose the key, you must re-enter the saved secrets. Setting `AUDICLE_MASTER_PASSPHRASE` instead skips this step; see [Secret encryption](secret-encryption.md).

See [Web interface](web-interface.md#setup) for what each screen does and [Secret encryption](secret-encryption.md#viewing-the-generated-key) for the key.

On the AI provider, Voice, Feed, and Feed access steps, an unfinished step displays Do this later in Settings, and a finished step displays Continue. Progress comes from the server, so a reload resumes at the first step still open. The last screen explains that most podcast apps reject a feed with no episodes, so you create a first episode and then add the feed from the Feed page. Open Audicle ends setup.

An install that already has a password, or that is already configured, is not sent to the setup page. Until setup is complete, Settings displays a Finish setup link and a Skip setup button. Skip setup marks setup complete, so the link does not return after a reload.

Anyone who can reach Audicle can change settings until you set an admin password. The setup token protects only that first password.

- A direct connection to `localhost` or a loopback IP requires no token if the client also uses loopback. With a generated token, Audicle also accepts private and link-local client addresses, including Docker bridge addresses (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `fc00::/7`, and `fe80::/10`). The `Host` header must still name `localhost` or a loopback IP.
- Use the token for a LAN address or hostname, or if the request includes `X-Forwarded-*`, `Forwarded`, `X-Real-IP`, or `Via`. Set `AUDICLE_SETUP_TOKEN_REQUIRED=true` to require it even on loopback. The Mac app can still authenticate locally with its launcher secret.
- Run `docker compose logs app` and look for "First-run setup token". Each app process logs the generated token once at startup at WARNING level. Audicle stores it in the database and deletes it when you set the password. The API never returns it.
- To supply your own token, set `AUDICLE_SETUP_TOKEN` to at least 16 characters. It overrides the generated token. Remove it after setup.
- Enter the token when prompted in setup or Settings > System > Admin access. API clients send `X-Audicle-Setup-Token`. A missing or incorrect token returns 403 with "Setup token is missing or incorrect." Repeated failures trigger a lockout and return 423.

In the Mac app (`AUDICLE_MAC_APP=true`), open mode applies only to the app window. A request from another device, a reverse proxy, or a web page in a browser receives `403` until you set a password in the app window, and no setup token changes this rule.

You can install the web app on your phone from the browser's home screen menu.

The RSS feed is served at a slug derived from the feed name, so `FEED_TITLE="Articles of Interest"` becomes `/rss/articles_of_interest.xml`. The Feed page shows the exact URL with a copy button. Renaming the feed changes the slug and creates new feed and episode GUIDs, so subscribers resubscribe to the new URL.

## Mac app

On an Apple Silicon Mac with macOS 15 or later, Audicle also runs as an app without Docker. The app is signed with a Developer ID and notarized. It runs the web UI, the worker, the TTS wrapper, and the render service from a single bundle, and the TTS wrapper uses MLX on the Apple GPU.

1. Download `Audicle-<version>-arm64.dmg` from the [latest release](https://github.com/ttlequals0/Audicle/releases/latest).
2. Open the DMG and drag Audicle into Applications.
3. Open Audicle. A window displays the setup page. Follow the steps in First start. The app window requires no setup token.

On first launch, the app automatically downloads the speech model and then the 1268-MB browser that the render service uses. The status line displays "Downloading speech model" and then "Downloading browser". If a download fails, choose Download speech model and browser from the Audicle menu to retry. Episodes require the speech model. Without the browser, extraction still works via the other methods.

Data is stored in `~/Library/Application Support/Audicle`, and logs are stored in its `logs` folder.

Allow other devices on my network is enabled by default, so other devices can access the app on port 8000 once you set an admin password. Disable it in the Audicle menu to restrict the app to this Mac.

To build the app from source, see [macOS app packaging](../packaging/macos/README.md).

## Updating the Mac app

The Mac app learns of a release from its local server, which reads GitHub's release list (cached for 6 hours) and runs a scheduled check once a day. The launcher asks only the local server for update information. A release is announced only when its DMG, named `Audicle-<version>-arm64.dmg`, is attached to it.

An announced release appears in two places:

- The banner in the app window reads "Audicle {version} is available (release notes)." It adds a Download update link and the line "Quit Audicle, then drag the new app into Applications."
- The launcher adds an "Update available: {version}" item, with Download update and Release notes entries, to the Audicle menu and to the menu of the waveform icon in the menu bar. The first time a version is announced, the launcher posts a notification titled "Audicle {version} is available" with the text "Click to download the update." Clicking the notification opens the download.

To update:

1. Download the DMG via the Download update link in the banner, the Download update entry in either menu, or the release page.
2. Choose Quit Audicle from the Audicle menu or from the menu of the waveform icon in the menu bar.
3. Drag the new app into Applications and replace the old app.
4. Open Audicle.

Data is retained because it lives outside the app bundle, in `~/Library/Application Support/Audicle`.

To disable the daily check, open Settings, go to System status > Update settings, and switch off "Check for updates daily". The server then makes no scheduled request to GitHub, and the banner does not appear. The menu item and notification may still appear from the last cached release list, and Check for updates in the same panel fetches a new list on request.

## Services

| Service | Image | What it does |
|---|---|---|
| `app` | `ttlequals0/audicle` | FastAPI API, the web UI, the RSS feed, and the job worker |
| `tts-wrapper` | `ttlequals0/audicle-tts` | The Chatterbox TTS server, GPU-pinned by default |
| `render` | `ttlequals0/audicle-render` | Headful-browser sidecar for expand-gated pages; optional (the app falls back to the extraction cascade when it is down) |
| `render-egress` | `ttlequals0/audicle-render-egress` | Egress proxy that blocks renderer access to private and special-use networks |

The backend and wrapper share a `/data` volume so the backend can read the audio the wrapper produces. The wrapper is a separate container so GPU memory remains isolated.

Size the `./data` volume for the TTS chunk cache as well: it retains about 170 MB per hour of narrated audio under `data/tts_cache`, for `TTS_CACHE_RETENTION_DAYS` (default 7) days.

## IPv6

The app, `tts-wrapper`, and `render` listen on both IPv6 and IPv4 when the container can bind `::`. If it cannot, they fall back to IPv4 only. Each service opens a listening socket at startup (so IPv4 is never dropped) and logs the address it chose. IPv4 clients continue to work in both cases.

Docker networks are IPv4 only by default, so reaching a service over IPv6 requires two additional steps:

- Enable IPv6 for the Compose network (`enable_ipv6: true`) and make sure the Docker daemon supports it. On older daemons, you must also give the network an IPv6 subnet under `ipam`.
- Publish the port on an IPv6 host address alongside the IPv4 address.

```yaml
services:
  app:
    ports:
      - "127.0.0.1:8000:8000"
      - "[::1]:8000:8000"

networks:
  app-network:
    enable_ipv6: true
```

The link from `render` to `render-egress` is IPv4 only by design. It uses a fixed IPv4 address on an internal network, and the renderer blocks all other IPv6 traffic.

Enable `TRUST_PROXY_HEADERS` only behind a trusted proxy and set `TRUSTED_PROXY_HOPS` to the number of trusted proxies. Audicle handles forwarded addresses. Login limits and lockouts count mapped IPv4 addresses as IPv4 and group IPv6 clients by /64.

## File permissions

The app and TTS wrapper run as UID 1000. The renderer starts with limited privileges to configure its firewall, then drops to UID 1000. If you bind-mount host directories (or set `user:` in compose), make them writable by UID 1000. The app writes the database and media there and seeds the default prompt and corrections. Run this command to set the ownership:

```bash
chown -R 1000:1000 ./data ./backend/app/prompts ./backend/app/corrections ./backend/app/reference
```

When upgrading from a TTS image that ran as root, stop the stack and run `sudo chown -R 1000:1000 ./data` before starting the new image. Bind-mounted model caches retain their previous ownership; the image cannot change it.

## First-run model download

The first run downloads about 2 GB of model weights. They persist on the `./data` volume under `hf_cache/` and `tts_home/` (the wrapper sets `HF_HOME` and `TTS_HOME` there), so restarts load from disk.

## CPU-only deployment

On a host without a CUDA GPU, `TTS_DEVICE=cpu` alone is not enough: the stock compose file pins the CUDA image and reserves an NVIDIA device. The `docker-compose.cpu.yml` override swaps in the CPU image (`ttlequals0/audicle-tts:<version>-cpu`), sets `TTS_DEVICE=cpu`, and drops the GPU reservation. Expect generation to be 5 to 10 times slower.

```bash
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d
```

The override requires Docker Compose 2.24 or newer. To build the CPU image rather than pull it:

```bash
docker build --build-arg WRAPPER_VERSION=$(cat VERSION) -t ttlequals0/audicle-tts:<version>-cpu -f tts-wrapper/Dockerfile.cpu tts-wrapper/
```

### Apple Silicon

The app, render, render-egress, and TTS `-cpu` images are published for both linux/amd64 and linux/arm64. Docker Desktop on an M-series Mac pulls the arm64 variants and runs them natively; use the CPU override above. The GPU wrapper image (`ttlequals0/audicle-tts:<version>`) remains amd64-only, so do not use it on a Mac. The containers run TTS on the CPU; the [Mac app](#mac-app) uses the Apple GPU.

Give Docker Desktop sufficient memory for the TTS wrapper. It starts trimming memory at `TTS_MEMORY_SOFT_LIMIT_MB` (default 8000) and restarts at `TTS_MEMORY_HARD_LIMIT_MB` (default 14000). The VM must hold at least the soft limit plus the app and render containers. Increase the VM memory in Docker Desktop under Settings > Resources, or reduce both limits in `.env`.

## Required configuration

Set the public feed URL, an LLM connection and model, and a reference voice in Settings. Use Services > Connections for the public URL, Services > LLM for the AI provider, Voice > Voices for a reference clip, and Publishing > Feed for podcast metadata. The variables below are the same settings by name; see [Environment variables](environment-variables.md) for the full list.

| Variable | What it is | Example |
|---|---|---|
| `BASE_URL` | Public-facing URL for the feed and media | `https://podcast.example.com` |
| `FEED_TITLE` | Podcast title | `Drew's reading list` |
| `FEED_AUTHOR` | Author or itunes:author | `Drew K.` |
| `FEED_EMAIL` | Owner email (required by Apple) | `you@example.com` |
| `FEED_CATEGORY` | iTunes category ([valid list](feeds-and-podcasting.md#valid-itunes-categories)) | `Technology` |
| `FEED_LANGUAGE` | RFC 5646 tag | `en-US` |
| `LLM_PROVIDER` | One of the four [providers](llm-providers.md) | `openai-compatible` |
| `LLM_MODEL` | A model available from your configured provider | Select from the model list |

The admin password is set under Settings > System > Admin access (stored as a bcrypt hash in the database). Until it is set, the app runs in open convenience mode and shows a banner when `BASE_URL` is not localhost.

## Extraction out of the box

Extraction works with no extra services: the default `direct` engine fetches the page in-process and parses it with trafilatura. To use a self-hosted [Firecrawl](https://github.com/firecrawl/firecrawl) instead, set `EXTRACTION_ENGINE=firecrawl` and point `FIRECRAWL_URL` to it. The instance must serve the v2 API (`/v2/scrape`). Either way, JS-rendered and bot-gated pages fall back through the cascade described in [Paywalled articles](paywalls.md).

[< Docs index](README.md)
