# Audicle macOS launcher

A Swift package that builds the `Audicle` executable, the menu bar and Dock app that runs Audicle on an Apple Silicon Mac. It starts up to four bundled Python processes, displays the web UI in a window, and stops everything when you quit.

This is the first version. On December 28, 2026, on an Apple M4 Mac with macOS 26.7.1, Xcode 27.3, and Swift 6.4.4, at commit 595e2d7, `swift build -c release` finished with 0 errors and 0 warnings. The same run passed 118 tests with `swift test`. The smoke test passed 20 of 20 runs under the system bash 3.2.57 with the render process included. The app was launched by hand at commit bc031b0, where it completed setup, downloaded the browser, and processed one article. The changes after bc031b0, which include the bind decision and `launcher.log`, have not yet run in a launched app. The bundle and signing scripts are in `packaging/macos`.

The launcher sets `APP_PORT`, `TTS_PORT`, and `RENDER_PORT`, which the `listen` modules read. A module that ignored them would bind port 8000. The launcher would then stop with a message because its listener check finds no listener of its own on the chosen port.

## Build and test

Building requires macOS 15 or later and Xcode command line tools (Swift 6.0 or later). The package declares `.macOS(.v15)` and builds in Swift 5 language mode.

```
cd packaging/macos/launcher
swift build -c release
swift test
```

The tests cover everything that does not require AppKit. The areas are environment construction, the process plan, port selection, the restart policy, settings, update parsing, the password state, the server gate, the first-run bridge's pure parts, and the parent-death guard. `.github/workflows/macos-tests.yml` runs the same two commands on a macOS runner when files in this directory change.

## Bundle layout the launcher expects

The launcher reads these paths under `Contents/Resources`. `packaging/macos/build_app.sh` produces them.

| Path | Contents |
|---|---|
| `python/bin/python3.14` | Bundled Python with the backend and wrapper dependencies installed |
| `parent_guard.py` | A copy of `Resources/parent_guard.py` from this directory, made by `build_app.sh` |
| `app` | The backend working directory: the `app` package, `VERSION`, and `static/ui` |
| `tts-wrapper` | The wrapper's flat module files, including `listen.py` |
| `render` | The render service's flat module files, including `listen.py` |
| `server.env` | Static defaults, from `packaging/macos/server.env` |
| `bin`, `lib` | `ffmpeg` and `ffprobe`, first on `PATH`, and optional libraries for `DYLD_FALLBACK_LIBRARY_PATH` |

The file is `packaging/macos/server.env`, and `build_app.sh` copies it. The parser and its tests are in this folder. The launcher expects the bundled file to provide these keys:

| Key | Value | Why |
|---|---|---|
| `TTS_DEVICE` | `mlx` | The wrapper runs the model with MLX on the Apple GPU |
| `AUDICLE_SETUP_TOKEN_REQUIRED` | `true` | Before a password exists, only the app's own window may set one without the setup token |
| `SESSION_COOKIE_SECURE` | `false` | The window loads plain HTTP on loopback, where a Secure cookie is not stored |
| `CAMOUFOX_BROWSER` | `official/159.0-beta.48` | The browser build that the first-run download fetches. It is not a secret, so it remains in every child's environment |
| `CAMOUFOX_BROWSER_SHA256` | 64 hex characters | The SHA-256 of that build's macOS arm64 release asset. The download is checked against it and removed on a mismatch |

The file may also set `PYTHONDONTWRITEBYTECODE` and `PYTHONUNBUFFERED`. Per-launch values take precedence over the file.

## Process model

Below, `python` means `python/bin/python3.14`, and `guard` means `parent_guard.py`. Every child runs as `python guard <module or script> <arguments>`.

| Order | Process | Command | Starts when |
|---|---|---|---|
| 1 | `tts-wrapper` | `python guard listen.py`, in `tts-wrapper` | Immediately |
| 2 | `render` (optional) | `python guard listen.py`, in `render` | The wrapper responds on `/health/live` and holds its port |
| 3 | `web` | `python guard app.listen`, in `app` | The render process responds on `/health/live` and holds its port, or is dropped (see below) |
| 4 | `worker` | `python guard app.worker`, in `app` | The web process responds on `/health/live` and holds its port |

- The `listen` modules read `APP_PORT`, `APP_BIND_HOST`, `TTS_PORT`, `TTS_BIND_HOST`, `RENDER_PORT`, and `RENDER_BIND_HOST` from the environment, and the launcher sets all six. The wrapper's and the render service's ports are free loopback ports that the kernel selects at each launch. The web port is 8000 unless the `port` default is set.
- Each child has its own process group and its own log file. The window opens when the web process is ready.
- If the web process or the worker exits unexpectedly, the launcher restarts it after 1 s, then 3 s. A third failure of the same child within 60 s stops everything and displays an alert with an Open log folder button.
- If the wrapper exits unexpectedly, the launcher stops every other process, then starts them all again with new service secrets and new ports. The web process and worker hold the old secret and address, so an old secret is never sent to an unverified listener. Three such exits within 60 s stop everything.
- On quit, the launcher sends SIGTERM to every child, waits up to 10 s, then sends SIGKILL to the process groups that remain.
- The launcher records child process IDs in `children.pids` in the root folder. After a force-kill of the launcher, the next launch stops any leftover process, but only if its executable is this bundle's Python.
- The render service runs headless with the egress filter on, and it starts no browser until a render is requested. It starts and responds on `/health/live` whether or not the browser has been downloaded. Without the browser, a render request fails, and the app falls back to its extraction cascade.
- A new service is one more entry in `ProcessPlan.make`. A process spec with a `port` receives the port checks described below, so a new service inherits them.

### The render process is optional

The app works without the render process: it falls back to its extraction cascade, as it does when `RENDER_URL` is unset. The render spec is therefore `optional`. Its readiness deadline is 30 s, where the other processes receive 3 minutes.

- An unexpected exit of the render process restarts the whole stack with new secrets and ports, as for the wrapper. It never respawns alone: while it is down, web and worker still hold its address and secret, and another local program could bind that port and receive render requests.
- Each of the following failures logs one line that names the reason, sets a per-run flag, and restarts the stack once without the render process:
  - The process cannot be started.
  - It does not respond on `/health/live` within 30 s.
  - The listener on its port is not the child.
  - Its port is busy and no other free port exists.
  - No free port exists for it at a start.
  - Its exit is the third stack restart within 60 s. The count then starts again for the other processes.
- The new start has no render process: the plan has three processes, and the environment of web and worker has no `RENDER_URL` and no `RENDER_SERVICE_SECRET`. The relaunch reads the network setting like any other start. A newer stop or restart cancels it.
- The flag lasts until the user starts or restarts the server. A restart from the menu resets it and both restart counters, so the next start tries the render process again and earlier crashes do not count against it. A restart after the network setting changes follows the same path.
- A fallback after the web process is already running restarts the web process and the worker, which interrupts a running job.
- The other processes are unchanged: the same readiness gates, the same give-up rules, and the same alerts.

### Parent-death guard

A force-killed launcher cannot run cleanup, so each child watches for it. The launcher creates a pipe per child, passes the read end as the child's stdin, and retains the write end. The write end is marked close-on-exec, so no other child inherits it. `parent_guard.py` starts a daemon thread that waits on stdin, checks again every second, and calls `os._exit(0)` at end of file or when its parent process is no longer the launcher. It then runs the real module with `runpy`, or the script when the first argument ends in `.py`. The kernel closes the write end when the launcher dies by any means, so the children exit within moments. The stub also puts the working directory on `sys.path`, as `python -m` does. The tests run the stub with the system Python.

## Where things live

Root: `~/Library/Application Support/Audicle`.

| Folder | Used for |
|---|---|
| `data` | `DATA_DIR`: database, media, the generated encryption key |
| `reference` | `REFERENCE_DIR`: reference voices |
| `prompts` | `PROMPTS_DIR` |
| `corrections` | `CORRECTIONS_DIR` |
| `logs` | `launcher.log`, `tts-wrapper.log`, `render.log`, `web.log`, `worker.log` |
| `cache/numba` | `NUMBA_CACHE_DIR` |
| `cache/matplotlib` | `MPLCONFIGDIR` |
| `cache/browser` | `XDG_CACHE_HOME` for the render service. Camoucat retains the browser in `camoucat` within it. It receives only a verified build |
| `cache/browser-staging` | `XDG_CACHE_HOME` for the browser download only. The render service never reads it |

Folders are created with mode 0700 and log files with mode 0600. A log file over 10 MB moves to `<name>.log.1` the next time its process starts; `launcher.log` follows the same rule when the app starts. Model files go to the Hugging Face cache in the home folder (`~/.cache/huggingface`) because the launcher does not set `HF_HOME`.

`launcher.log` is the launcher's own log. Each line is one event: a local ISO 8601 timestamp with milliseconds and UTC offset, a level (`INFO`, `WARNING`, or `ERROR`), and the message. Events include the app start with its version and commit, each process start and exit, the time each process takes to become ready, and every stack restart with its cause. Further events are the bind host and ports at each start, the download steps, and the app quit. A network change logs the restart with its cause, then the start. If a write fails, the launcher logs to the system log only. Every line also goes to the system log, where macOS masks the text as `<private>`. The file has mode 0600 and contains no secrets, environment values, file paths, host names, or network addresses other than the bind host. Messages contain process names, process IDs, ports, exit codes, and fixed text. Lines in the four process logs start with an `HH:MM:SS` time, except text that third-party code prints directly to standard output or standard error.

## Environment the launcher sets

Children do not inherit the launcher's environment. Each receives `HOME`, `USER`, `TMPDIR`, `LANG`, the values in `server.env`, and the variables below. Per-launch values take precedence over `server.env`.

| Variable | Process | Why |
|---|---|---|
| `PATH`, `DYLD_FALLBACK_LIBRARY_PATH` | all | Point to the bundled `bin` and `lib` |
| `DATA_DIR` | all | Data folder under the root |
| `NUMBA_CACHE_DIR`, `MPLCONFIGDIR` | all | Keep the numba and matplotlib caches under the root because the signed bundle is read-only and `HOME` is the real home folder |
| `PYTORCH_ENABLE_MPS_FALLBACK=1` | all | Run operations that Metal lacks on the CPU rather than failing |
| `TTS_BIND_HOST=127.0.0.1`, `TTS_PORT` | wrapper | Keep the wrapper off the network, on the free port |
| `TTS_SERVICE_SECRET` | wrapper, web, worker | Random at every start. The app sends it on every wrapper call |
| `TTS_REFERENCE_PATH` | wrapper | `<root>/reference/voice.wav`, so the wrapper and the app share voice slots |
| `RENDER_BIND_HOST=127.0.0.1`, `RENDER_PORT` | render | Keep the render service off the network, on the free port |
| `RENDER_SERVICE_SECRET` | render, web, worker | Random at every start. The app sends it on every render call. Web and worker receive it only when the render process is enabled |
| `RENDER_HEADLESS=true`, `RENDER_EGRESS_FILTER=true` | render | Render with no window, and block page requests to loopback and the local network |
| `XDG_CACHE_HOME` | render | `<root>/cache/browser`, where Camoucat finds the downloaded browser |
| `REFERENCE_DIR`, `PROMPTS_DIR`, `CORRECTIONS_DIR` | web, worker | Writable folders outside the signed bundle |
| `WEB_WORKERS=1` | web, worker | One server process, so the worker and the web process agree on state |
| `TTS_URL=http://127.0.0.1:<port>` | web, worker | The wrapper's address |
| `RENDER_URL=http://127.0.0.1:<port>` | web, worker | The render service's address. Not set when the render process is disabled |
| `AUDICLE_MAC_APP=true` | web, worker | The setup state indicates that the server runs in the Mac app |
| `BASE_URL` | web, worker | Feed and artwork address: `http://127.0.0.1:<port>` when the web process is bound to loopback, or the Mac's `.local` name or IPv4 address when it is exposed to the network |
| `APP_BIND_HOST`, `APP_PORT` | web | Bind address and port |
| `AUDICLE_APP_LAUNCHER_SECRET` | web only | Random at every web process start. Allows the app window to set the first password without a setup token |

Secrets come from `SecRandomCopyBytes`. They live only in launcher memory and in the child environment. They are never logged or written to disk. `ProcessSpec.logDescription` is the only way a process spec is turned into text, and it masks every secret value.

## One loopback address

The launcher uses the literal `127.0.0.1` for the window, the health checks, the API calls, the cookie lookup, and the navigation allow-list. It never uses `localhost`, which can resolve to `::1`. Another local process could listen there and would then receive the session cookie and the first-run secret. A link to any other origin, including `localhost`, opens in the default browser.

`BASE_URL` is `http://127.0.0.1:<port>` when the web process is bound to loopback. The backend accepts this: its setup-token rule treats a `127.0.0.1` Host header as local, and its open-mode warning treats a `127.0.0.1` base URL as local. The session cookie is host-only, so it belongs to `127.0.0.1`.

The port check connects to `127.0.0.1` and `[::1]` and binds `0.0.0.0` and `[::]`, so it finds a listener on any address of either family. The free-port picker returns only ports that pass the whole check.

## Network exposure follows the setting

The web process binds from the first launch according to Allow other devices on my network, which is enabled by default. The admin password plays no part in the decision, so setting the first password in the window causes no restart.

| Setting | Web process binds |
|---|---|
| Off | `127.0.0.1` |
| On | `0.0.0.0` |

- Every start reads the setting when it begins. The starts are the launch of the app, the Restart menu item, the restart of the stack after a process exits, and the relaunch without the render process. The web process does not change address between those starts. If the web process alone exits, it restarts with the same address.
- The menu item changes the setting and restarts the stack, with the same confirmation as the Restart item when jobs are running. Cancel leaves the setting as it was. Enabling the item with no admin password set is allowed. The restart covers the worker as well because both share `BASE_URL`.
- While no admin password is set, the server is in open mode. In that mode, the backend refuses every admin route, with a 403 and the code `mac_open_mode_remote`, unless the caller is the app's own window: a loopback peer, a local Host header, no proxy header, and no cross-site signal. A setup token does not change that. A device on the network therefore cannot use admin routes before a password exists.
- In open mode, the network can still reach the feeds and the media files. Each feed's own key setting applies, as in a Docker install.
- After a restart, the window loads the page it showed before, including the path and query. It loads the main page only when no page of the app was open.
- `ServerController` reads the setting at each start, and `ServerControllerTests` cover the bind host. Anything that watches the network, such as the address-change warning, does not restart the server.

## Credentials reach only the launcher's own server

Every action that sends credentials goes through a single gate, `ServerGate`. These actions are API calls, page loads and reloads, cookie reads, the menu actions that use them, and the first-run bridge. The gate is open only when the supervisor confirms three conditions for the current web child. It has answered its health check, it is the only listener on the configured port, and it runs on the current port.

- The readiness flag belongs to a single web child. It clears when that child starts, exits, or stops, and when the server stops.
- The same two checks apply to every child with a port. Before it starts, the port must pass the full IPv4 and IPv6 check. For the wrapper, the launcher picks another port when the check fails. For the web process, the launcher stops. For the render process, the launcher restarts the stack without it. After the child's health response, the child must be the only listener on its port.
- The listener check runs `lsof` as the current user, so it cannot see a listener owned by another user. The launcher does not use `proc_pidfdinfo`, which would avoid the subprocess.
- When the gate closes, the window stops loading and removes its user scripts and the message handler. It then loads `about:blank`, closes any popup, and cancels in-app navigation to the app's origin. When the gate reopens, the window loads the app.

## First run in the app window

With `AUDICLE_SETUP_TOKEN_REQUIRED=true`, the backend requires a setup token from every caller unless the request includes the launcher secret and comes from a loopback address. The window never puts that secret in page JavaScript. When the server indicates that no password is set, the window installs a first-run bridge:

- A page-world script wraps `fetch`. It holds no secret. It intercepts only `GET /api/v1/setup/state` and `PUT /api/v1/auth/password` on `http://127.0.0.1:<port>`. For those requests, it sends the method, the path, a short list of headers (`content-type`, `accept`, `x-csrf-token`), and the body to a native message handler. It then builds a `Response` from the reply. Any other request passes through unchanged.
- The native handler accepts a call only under three conditions. It must come from the main frame of the main web view at the exact origin. The gate must be open, and the request must match one of those two method and path pairs. The handler sends the request with `URLSession` to the fixed origin and adds `X-Audicle-Launcher-Secret` and the web view's cookies for that origin. It rejects redirects and replies with the status, the content type, and the body.
- `PUT /api/v1/auth/password` stores the session in the `audicle_session` cookie and the CSRF token in the `audicle_csrf` cookie via `Set-Cookie`. The native handler copies those two cookies into the web view's cookie store, so the page's session is the session that the route created. The route has no CSRF check of its own, so the forwarded CSRF header does not matter for it.
- The handler is registered only when `password_set` is false. It is removed once the password is set and whenever the gate closes.
- A script in the page can still call the handler for those two requests when it is registered. It cannot read the secret, and the capability ends when a password exists. The launcher secret changes at every web process start. The web child and the bridge read the same current value.

The allow-list, the request building, and the cookie rules are pure functions in `FirstRunBridge.swift`, with tests.

## What the launcher calls

| Call | Used for |
|---|---|
| `GET /health/live` on each process | Readiness |
| `GET /api/v1/auth/status` | Whether to install the first-run bridge |
| `GET /api/v1/jobs?status=processing` and `status=queued`, `per_page=1` | Job count from the `X-Total-Count` header: keep awake, quit and restart confirmations |
| `GET /api/v1/culvert` | Culvert state for the status line and keep awake |
| `GET /api/v1/feeds` | The feed address for Add to my phone |
| `GET /api/v1/app/update` on the local server, every 30 minutes while the server runs | Update notice |
| Hugging Face download of `mlx-community/chatterbox-turbo-8bit` | First-run model download |
| `render/fetch_browser.py` for the build in `CAMOUFOX_BROWSER` and the digest in `CAMOUFOX_BROWSER_SHA256` (runs `camoucat fetch`) | First-run browser download |

`GET /api/v1/app/update` is launcher-only: the server responds only to a loopback peer that sends the launcher secret, and the launcher sends no session cookie with the request. The server performs the release check, and the "Check for updates daily" switch in Settings controls it. The launcher does not contact GitHub. The other admin calls reuse the session cookie from the app window's web view, so they respond only after you sign in there or when no password is set. Until then, the job count reads as 0. The launcher sends no analytics. Its only network calls other than those to the local server are the two first-run downloads in the table.

## Menu and behavior

- Closing the window leaves Audicle running. Clicking the Dock icon reopens it. Quit stops everything.
- Allow other devices on my network is enabled by default. It takes effect at the next start of the stack, which the menu item triggers.
- Keep Mac awake while Audicle is working is enabled by default. It holds an idle-sleep assertion when any job is processing or queued and never blocks display sleep.
- Keep Mac awake for Culvert is enabled by default. It holds the same type of assertion when Culvert is enabled.
- Add to my phone displays a QR code for the default feed address. When the server is bound to loopback, the item appears only when Culvert is enabled.
- Download speech model and browser appears when the model or the browser has not been downloaded. It is also the retry after a failure. The status line shows Downloading speech model with a percentage, then Downloading browser without one.

## First-run downloads

After the server is ready, the launcher downloads what is missing, in this order, with the bundled Python.

1. The speech model, recorded in the `didPrefetchModel` setting.
2. The Camoucat browser, recorded in the `prefetchedBrowser` setting as `<build> <sha256>`. The step runs `python render/fetch_browser.py <build> <sha256> --install-to <root>/cache/browser` with the values of `CAMOUFOX_BROWSER` and `CAMOUFOX_BROWSER_SHA256`, and with `XDG_CACHE_HOME` set to `cache/browser-staging`. The step does not start when either value is missing from `server.env`. The download is 1268 MB and requires about 2475 MB on disk (computed from the asset, not yet measured on a Mac). The step reports no byte progress.

The two steps are recorded separately, and the model is not downloaded a second time after a browser failure. Quit cancels the running step.

The browser counts as done only if `prefetchedBrowser` equals the current pin, so an app version with a new pin fetches the new build. If the live cache already contains the verified pinned build, the script downloads nothing. The script fetches into the staging folder, checks the installed executable, version, build, and SHA-256 against the pin. Only then does it replace `cache/browser/camoucat` with the staging folder by an atomic rename. The render service never sees an unverified build, a new build replaces the old one, and a failure removes the staging folder and leaves the live cache unchanged. If the install has a different version or build, a different digest, or no digest, the script removes it. The script then prints an error event with `"permanent": true` and exits with code 3. If the fetch installed nothing, the exit code is 1 and the failure can be retried. The launcher also treats exit code 3 as permanent, because the event can arrive after the exit. The Docker image runs the same script and check in place, without staging.

- A permanent failure stores the pin in `failedBrowser`. The automatic download, which runs when the server is ready, skips the browser when `failedBrowser` equals the current pin.
- The menu item clears `failedBrowser` and tries once more. A successful fetch sets `prefetchedBrowser` and clears `failedBrowser`.
- Any other failure, such as a network error, is retried at the next launch and by the menu item.

The browser is not part of the app bundle. The app's signature and notarization do not cover it, and it runs with the ad-hoc signature it has when downloaded. Until the download completes, render requests fail and the app uses its extraction cascade. macOS displays a small system panel for about 1 s on the first render after each browser download. The uBlock Origin add-on is bundled in the browser build, so the first render downloads nothing more.

## Not implemented yet

- Reconnecting Culvert after wake or a network change. The backend has no route for it.
- Rotation of log files during a process run.
- Restarting only the web process. A change of the network setting restarts every process.
