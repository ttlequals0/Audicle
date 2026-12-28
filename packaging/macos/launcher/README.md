# Audicle macOS launcher

A Swift package that builds the `Audicle` executable, the menu bar and Dock app that runs Audicle on an Apple silicon Mac. It starts three bundled Python processes, shows the web UI in a window, and stops everything when you quit.

This is the first version. It has not been compiled or tested on a Mac yet. The app bundle script and the signing workflow do not exist yet either.

## Build and test

Building requires macOS 14 or later and Xcode command line tools (Swift 5.9 or later).

```
cd packaging/macos/launcher
swift build -c release
swift test
```

The tests cover everything that does not need AppKit: environment construction, the process plan, port selection, the restart policy, settings, update parsing, and the first-run script. `.github/workflows/macos-tests.yml` runs the same two commands on a macOS runner when files in this directory change.

## Bundle layout the launcher expects

The launcher reads these paths under `Contents/Resources`. A bundle script has to produce them.

| Path | Contents |
|---|---|
| `python/bin/python3` | Bundled Python with the backend and wrapper dependencies installed, including `uvicorn` and `huggingface_hub` |
| `app/backend` | The Docker `/app` layout: the `app` package, `VERSION`, and `static/ui` |
| `app/tts-wrapper` | The wrapper's flat module files, including `main.py` |
| `server.env` | A copy of `server.env` from this directory |
| `bin`, `lib` | Optional tools on `PATH` and libraries for `DYLD_FALLBACK_LIBRARY_PATH`, such as `ffmpeg` |

## Process model

| Order | Process | Command | Starts when |
|---|---|---|---|
| 1 | `tts-wrapper` | `python -m uvicorn main:create_app --factory --host 127.0.0.1 --port <free port>` | Immediately |
| 2 | `web` | `python -m uvicorn app.main:app --host <bind> --port 8000 --workers 1` | The wrapper responds on `/health/live` |
| 3 | `worker` | `python -m app.worker` | The web process responds on `/health/live` |

- The launcher runs uvicorn directly because the `listen.py` files in the backend and the wrapper bind port 8000 only. The wrapper requires a free port, which the kernel picks at each launch.
- `<bind>` is `127.0.0.1`, or `0.0.0.0` when Allow other devices on my network is on. The web port is 8000 unless the `port` default is set.
- Each child has its own process group and its own log file. The window opens when the web process is ready.
- If a child exits unexpectedly, the launcher restarts it after 1 s, then 3 s. A third failure of the same child within 60 s stops everything and shows an alert with an Open log folder button.
- On quit, the launcher sends SIGTERM to every child, waits up to 10 s, then sends SIGKILL to the process groups that remain.
- The launcher records child process IDs in `children.pids` in the data root. After a force-kill of the launcher, the next launch stops any leftover process only if its executable is this bundle's Python. There is no parent-death guard, so children can outlive a force-killed launcher until the next launch.
- Render service and local LLM service are not started. `RENDER_URL` stays unset, so the app falls back to its extraction cascade. Each service is one more entry in `ProcessPlan.make`.

## Where things live

Root: `~/Library/Application Support/Audicle`.

| Folder | Used for |
|---|---|
| `data` | `DATA_DIR`: database, media, the generated encryption key |
| `reference` | `REFERENCE_DIR`: reference voices |
| `prompts` | `PROMPTS_DIR` |
| `corrections` | `CORRECTIONS_DIR` |
| `logs` | `tts-wrapper.log`, `web.log`, `worker.log` |

Folders are created with mode 0700 and log files with mode 0600. A log file over 10 MB moves to `<name>.log.1` the next time its process starts. Model files go to the Hugging Face cache in the home folder.

## Environment the launcher sets

Children do not inherit the launcher's environment. Each receives `HOME`, `USER`, `TMPDIR`, `LANG`, the values in `server.env`, and the variables below. Per-launch values take precedence over `server.env`.

| Variable | Process | Why |
|---|---|---|
| `PATH`, `DYLD_FALLBACK_LIBRARY_PATH` | all | Point to the bundled `bin` and `lib` |
| `DATA_DIR` | all | Data folder under the root |
| `PYTORCH_ENABLE_MPS_FALLBACK=1` | all | Run operations that Metal lacks on the CPU rather than failing |
| `TTS_BIND_HOST=127.0.0.1` | wrapper | Keep the wrapper off the network |
| `TTS_SERVICE_SECRET` | wrapper, web, worker | Random per launch. The app sends it on every wrapper call |
| `TTS_REFERENCE_PATH` | wrapper | `<root>/reference/voice.wav`, so the wrapper and the app share voice slots |
| `REFERENCE_DIR`, `PROMPTS_DIR`, `CORRECTIONS_DIR` | web, worker | Writable folders outside the signed bundle |
| `WEB_WORKERS=1` | web, worker | One server process, so the worker and web agree on state |
| `TTS_URL=http://127.0.0.1:<port>` | web, worker | The wrapper's address |
| `AUDICLE_MAC_APP=true` | web, worker | The setup page reports it is running in the Mac app |
| `BASE_URL` | web, worker | Feed and artwork address: `http://localhost:<port>` normally, or the Mac's `.local` name or IPv4 address when other devices are allowed |
| `APP_BIND_HOST` | web | Bind address, same as the uvicorn `--host` value |
| `AUDICLE_APP_LAUNCHER_SECRET` | web only | Random per launch. Allows the app window to set the first password without a setup token |

`server.env` sets `TTS_DEVICE=mps`, `AUDICLE_SETUP_TOKEN_REQUIRED=true`, `SESSION_COOKIE_SECURE=false`, `PYTHONDONTWRITEBYTECODE=1`, and `PYTHONUNBUFFERED=1`. The cookie is not Secure because the window loads plain HTTP on loopback.

Secrets come from `SecRandomCopyBytes`. They live in launcher memory and in the child environment only. They are never logged or written to disk. `ProcessSpec.logDescription` is the only way a process spec is turned into text, and it masks every secret value.

## First run in the app window

With `AUDICLE_SETUP_TOKEN_REQUIRED=true`, the backend asks for a setup token from every caller unless the request includes the launcher secret and comes from a loopback address. The launcher installs a script in the window that adds `X-Audicle-Launcher-Secret` to two same-origin requests: `PUT /api/v1/auth/password` and `GET /api/v1/setup/state`. The script exists only while the server reports no password, runs in the main frame, and does nothing on any origin other than `http://localhost:<port>`. A page cannot read the secret from a variable, but `window.fetch.toString()` shows it, so the app's own scripts must stay trusted.

## What the launcher calls

| Call | Used for |
|---|---|
| `GET /health/live` on each process | Readiness |
| `GET /api/v1/auth/status` | Whether to install the first-run script |
| `GET /api/v1/jobs?status=processing` and `status=queued`, `per_page=1` | Job count from the `X-Total-Count` header: keep awake, quit and restart confirmations |
| `GET /api/v1/culvert` | Culvert state for the status line and keep awake |
| `GET /api/v1/feeds` | The feed address for Add to my phone |
| `GET https://api.github.com/repos/ttlequals0/Audicle/releases/latest` | Update notice every 6 hours |
| Hugging Face download of `mlx-community/chatterbox-turbo-8bit` | First-run model download |

Audicle has no launcher-only endpoints. The admin calls reuse the session cookie from the app window's web view, so they respond only after you sign in there, or while no password is set. Until then the job count reads as 0. The launcher sends no analytics and makes no other network calls.

## Menu and behavior

- Closing the window leaves Audicle running. Clicking the Dock icon reopens it. Quit stops everything.
- Allow other devices on my network is off by default and restarts the server when changed.
- Keep Mac awake while Audicle is working is on by default. It holds an idle-sleep assertion while any job is processing or queued, and never blocks display sleep.
- Keep Mac awake for Culvert is on by default. It holds the same kind of assertion while Culvert is on.
- Add to my phone displays a QR code for the default feed address.
- Download speech model appears while the model has not downloaded, and is also the retry after a failure. Progress appears in the status line.

## Not implemented yet

- Render service and local LLM service.
- Reconnecting Culvert after wake or a network change. The backend has no route for it.
- Rotation of log files while a process is running.
- A parent-death guard for children.
- The app bundle script, signing, notarization, and the app icon.
