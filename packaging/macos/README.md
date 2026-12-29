# macOS app packaging

These scripts build a self-contained Apple Silicon app (arm64, macOS 15.0 or later) and a DMG. They run only on a Mac. See Known gaps for the measured results and the open items.

The app bundles Python from python-build-standalone, the backend, the TTS wrapper, the render service, the built web UI, a static LGPL ffmpeg, and a Swift launcher. The launcher lives in `packaging/macos/launcher`; see its README for what it does.

## First build on a Mac: exact steps

No Apple credentials are needed for any step here. Signing is ad hoc, and the result runs only on the build Mac. Run every command from the repo root unless a step indicates otherwise.

1. Check the prerequisites.
   - `uname -sm` prints `Darwin arm64`, and `sw_vers -productVersion` prints 15.0 or later.
   - `xcode-select -p` prints a path. If not, run `xcode-select --install`.
   - `swift --version` prints 6.0 or later. If not, install a full Xcode.
   - `uv --version` prints 0.13.10 or later, and `node --version` prints 26.x.
   - `df -h /` displays at least 30 GB free. This figure is an estimate: torch, MLX, the ffmpeg sources, and the bundle are large, and the DMG adds a second copy of the bundle.
2. Compile and test the launcher first:
   ```
   cd packaging/macos/launcher
   swift build -c release 2>&1 | tee ~/audicle-swift-build.log
   swift test 2>&1 | tee ~/audicle-swift-test.log
   cd ../../..
   ```
   If the build fails, fix it before moving on.
3. Build ffmpeg with `packaging/macos/build_ffmpeg.sh`. It ends with `built ffmpeg 9.1 into dist/macos-cache/prefix`.
4. Build the app with `packaging/macos/build_app.sh`. It ends with `built dist/Audicle.app (<VERSION>)`, requires network access, and takes the longest.
5. Sign and package with `SIGN_IDENTITY=- packaging/macos/sign_and_package.sh`. The smoke test requires a valid signature, and ad hoc is sufficient.
6. Run the smoke test with `SMOKE_REFERENCE_WAV=/path/to/voice.wav packaging/macos/smoke_test.sh`. The WAV is a few seconds of clean speech that you own. Without the WAV, the `/generate` call is skipped. The first run downloads the MLX model, which may take a long time. Add `SMOKE_SKIP_TTS=1` to skip the wrapper. The smoke test starts the render service but never downloads its browser.
7. Launch the app by hand with `open dist/Audicle.app`. If macOS blocks it, use right-click, then Open. Look for:
   - a Dock icon and a menu bar item, then a window that displays the Audicle setup page within about a minute;
   - the status line moving from starting to running, and Download speech model and browser offering the first-run downloads;
   - four processes in `ps aux | grep -E 'listen.py|app.listen|app.worker'`, and none left after Quit;
   - after the speech model, the status line displaying Downloading browser until the 1268-MB browser download finishes;
   - an admin password set in the window without a setup token prompt;
   - a 403 with code `mac_open_mode_remote` for a request to the app from another device when no admin password is set;
   - the web process bound to `0.0.0.0` when Allow other devices on my network is enabled, which is the default.
8. Logs: The launcher writes `launcher.log` (its events with timestamps, no secrets), `tts-wrapper.log`, `render.log`, `web.log`, and `worker.log` under `~/Library/Application Support/Audicle/logs`. The alert shown on a startup failure includes an Open log folder button. The terminal output from steps 2 to 6 is the only other log, so keep it. Report the first compile error or the first `error:` line.

## Prerequisites

| Need | Why |
|---|---|
| Apple Silicon Mac, macOS 15 or later | The build checks `uname`. A Mac on macOS 26 works: the scripts pin every compile and download to macOS 15.0. |
| Xcode command line tools (`xcode-select --install`) | clang, make, git, Swift, `codesign`, `otool`. If `swift build` requires a full Xcode, install it. |
| uv 0.13.10 or newer | `uv export --locked` reads the repo lockfiles. Older uv rewrites the lockfile revision, and `lib.sh` stops if the system uv is older. Install it with `brew install uv`. |
| Node 26 and npm | The frontend build uses the same major version as the Dockerfile. |
| Network | PyPI, GitHub, ffmpeg.org, SourceForge, npm. |
| Free disk | The bundle is 2,378,352 KB on disk, and the DMG is 837,939,666 bytes, measured at commit 004ffcf. The cache size was not measured (torch and MLX are the bulk). |

The scripts are written for the bash 3.2 that macOS includes. `checksums.sh`, `build_app.sh`, `sign_and_package.sh`, and `smoke_test.sh` ran under bash 3.2.57. A full `build_ffmpeg.sh` build ran only under bash 5.2.15. `shellcheck` was run only on a Linux machine.

## Build order

Run from the repo root.

`PBS_SHA256` is already pinned. When `PBS_TAG` or `PBS_PYTHON_VERSION` in `versions.env` changes, refresh it with the next command.

```
packaging/macos/checksums.sh pbs
```

Review the printed `PBS_SHA256=...` line, then paste it into `packaging/macos/versions.env`. The script reads the value from the `SHA256SUMS` file of the python-build-standalone release and never edits a file. `build_app.sh` stops with an error if the value is empty.

```
packaging/macos/build_ffmpeg.sh
packaging/macos/build_app.sh
packaging/macos/sign_and_package.sh
packaging/macos/smoke_test.sh
```

| Step | Expected result |
|---|---|
| `build_ffmpeg.sh` | Ends with `built ffmpeg 9.1 into dist/macos-cache/prefix`. A second run prints `ffmpeg up to date`. |
| `build_app.sh` | Ends with `built dist/Audicle.app (<VERSION>)`. Takes the longest; the source builds and torch dominate. |
| `sign_and_package.sh` | Prints that it is ad-hoc signing, then `wrote dist/Audicle-<VERSION>-arm64.dmg`. |
| `smoke_test.sh` | Ends with `smoke test passed`. |

Every script stops at the first issue with a line that starts with `error:`. Read that line before anything else.

The smoke test selects three free loopback ports and passes them via `APP_PORT`, `TTS_PORT`, and `RENDER_PORT`, as the launcher does, so it needs no fixed port. It starts the TTS wrapper, the render service, the web process, and the worker together. The wrapper loads the MLX model at startup, so the first run downloads it to `~/.cache/huggingface` (`SMOKE_HF_HOME` overrides the location). That run may take a long time.

### Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `AUDICLE_MAC_CACHE` | all | Cache for downloads and native builds. Default `dist/macos-cache`. |
| `BUNDLE_ID` | `build_app.sh` | Bundle identifier. The default `com.audicle.app` is a placeholder; set a real identifier for a release. |
| `AUDICLE_ICON_SOURCE` | `build_app.sh` | Square PNG for the icon. The default is the podcast artwork in `branding/`. |
| `AUDICLE_SHOW_PIP_CHECK` | `build_app.sh` | `1` prints the `uv pip check` output, which is informational. |
| `SIGN_IDENTITY` | `sign_and_package.sh` | Developer ID Application identity name or SHA-1. Default `-` means ad hoc. |
| `NOTARY_PROFILE` | `sign_and_package.sh` | A `notarytool` keychain profile name. |
| `NOTARY_KEY_ID`, `NOTARY_ISSUER_ID`, `NOTARY_KEY_P8_BASE64` | `sign_and_package.sh` | App Store Connect API key, as an alternative to `NOTARY_PROFILE`. |
| `SMOKE_NO_GPU` | `smoke_test.sh` | `1` skips the MPS and MLX tensor checks (a Mac VM without a GPU). |
| `SMOKE_SKIP_TTS` | `smoke_test.sh` | `1` does not start the TTS wrapper, so no model is downloaded. |
| `SMOKE_REFERENCE_WAV` | `smoke_test.sh` | Path to a WAV of a few seconds of clean speech. When set, the test copies it to the wrapper's reference path and makes one short `/generate` call. Without the WAV, the call is skipped with a message. |
| `SMOKE_HF_HOME` | `smoke_test.sh` | Hugging Face cache for the test. Default `~/.cache/huggingface`. |

## Unsigned local build, then a signed one

An unsigned build requires no Apple account. With `SIGN_IDENTITY` unset, `sign_and_package.sh` signs ad hoc with the hardened runtime and the same entitlements as a release. The app runs on the build Mac. Other Macs will not open it.

A Gatekeeper-clean build requires a Developer ID Application certificate in the keychain and notarization credentials:

```
SIGN_IDENTITY="Developer ID Application: <your name> (<TEAM_ID>)" \
NOTARY_PROFILE=<keychain-profile> \
packaging/macos/sign_and_package.sh
```

`<your name>`, `<TEAM_ID>`, and `<keychain-profile>` are placeholders. Create the profile once with `xcrun notarytool store-credentials`. Nothing about an account is stored in this repo, and the scripts read credentials only from the environment. Signing with an identity but no credentials prints a warning and skips notarization.

## What each script checks

| Script | What it does and verifies |
|---|---|
| `lib.sh` | Shared helpers. Reads `VERSION`, sets `MACOSX_DEPLOYMENT_TARGET=15.0` for every compile and install, and holds the Mach-O minimum-OS check. |
| `versions.env` | Pins: minimum macOS, python-build-standalone tag `20261215` and Python 3.14.11, ffmpeg 9.1, LAME 3.100, and their checksums. |
| `checksums.sh` | Prints checksum lines. `pbs` reads the release `SHA256SUMS`. `ffmpeg` hashes the ffmpeg and LAME downloads. It never edits a file. |
| `build_ffmpeg.sh` | Builds static ffmpeg and ffprobe. Fails if the banner displays `--enable-gpl`, `--enable-nonfree`, or `--enable-version3`. It also fails if `ffmpeg -L` does not indicate LGPL or if any encoder, decoder, muxer, demuxer, filter, or protocol in the list below is missing. It fails as well if any load command is outside `/usr/lib` and `/System/Library` or if the binary requires a newer macOS. |
| `refresh_requirements.sh` | Regenerates `requirements-macos.txt` from `requirements-macos.in`. With `--check`, it fails if the pins are stale. Requires uv and network access, not a Mac. |
| `build_app.sh` | Builds the frontend, lays out the bundle, installs everything, then runs the checks listed below. The render service's modules and dependencies are part of the bundle; its browser is not. It also installs the render service's fingerprint model into the bundle before signing. |
| `sign_and_package.sh` | Signs every Mach-O inside-out with the hardened runtime, then the bundle. `python3.14` and the Playwright `driver/node` executable receive the JIT entitlements. Builds the DMG. Notarizes and staples when credentials are set. |
| `smoke_test.sh` | Checks the bundle shape, `Info.plist`, the signature, load commands, and the minimum-OS rule. Runs Audicle's real ffmpeg commands, imports the stacks, and runs an MPS and an MLX matrix multiply. It then starts the wrapper (`TTS_DEVICE=mlx`), the render service (headless, egress filter on), the web process, and the worker the way the launcher does. It checks `/health/live` on all three servers, that `POST /render` without the secret returns 401, and that the wrapper's `/health` returns `device: "mlx"`. When a reference voice is supplied, it also makes one short `/generate` call. Finally, it verifies that nothing in the bundle changed while the processes ran. |
| `entitlements.plist`, `entitlements-jit.plist` | See Entitlements. |
| `server.env` | Static defaults for the bundled processes. |

`build_app.sh` checks, in order:

1. `requirements-macos.txt` matches the lockfiles (`refresh_requirements.sh --check`).
2. The `mlx` and `mlx-metal` wheels it downloaded are tagged `macosx_15_0_arm64`.
3. Every package imports from the bundled Python. `torch` has no `+cpu` local version and includes built-in MPS. The installed versions of the Mac-only packages equal the pins. The wrapper modules `listen` and `mlx_engine` import with `TTS_DEVICE=mlx`. `perth.PerthImplicitWatermarker` is not `None` (the MLX engine applies the watermark by default and does not load without it). The render modules and `camoucat` and `playwright` import, and the Playwright `driver/node` executable is present.
4. After the launcher is built, no Mach-O file in the bundle has a minimum OS above 15.0. This is a hard failure without an override. The check reads `LC_BUILD_VERSION` and `LC_VERSION_MIN_MACOSX` using `otool -l`.

## Bundle layout

The launcher and the scripts agree on the following paths. Treat them as a contract.

| Path under `Audicle.app/Contents` | Holds |
|---|---|
| `MacOS/Audicle` | The Swift launcher. The executable target must be named `Audicle`. |
| `Resources/python` | python-build-standalone 3.14.11, with all dependencies in its `site-packages`. |
| `Resources/app` | Backend working directory: `app/`, `static/ui/` (the built UI), `VERSION`, `scripts/`. |
| `Resources/tts-wrapper` | Wrapper modules, including `listen.py` and `mlx_engine.py`. Its working directory. |
| `Resources/parent_guard.py` | The stub that starts every child and ends it when the launcher dies. Copied from `launcher/Resources`. |
| `Resources/bin` | `ffmpeg`, `ffprobe`. |
| `Resources/server.env` | Static defaults. |
| `Resources/licenses` | Audicle, ffmpeg, LAME, Python, and third-party notices. |
| `Resources/BUILD_INFO` | `key=value` lines: version, commit, minimum macOS, Python. |
| `Resources/render` | Render service modules, including `listen.py`, and a copy of `VERSION`. Its working directory. The browser is not here; see First-run browser download. |
| `Frameworks` | Empty. Reserved. |

The launcher runs the following commands, with `Resources` as `R` and `python3.14` meaning `R/python/bin/python3.14`:

| Process | Working directory | Command |
|---|---|---|
| Web | `R/app` | `python3.14 R/parent_guard.py app.listen` |
| Worker | `R/app` | `python3.14 R/parent_guard.py app.worker` |
| TTS wrapper | `R/tts-wrapper` | `python3.14 R/parent_guard.py listen.py` (`TTS_DEVICE=mlx` from `server.env` selects the MLX engine) |
| Render | `R/render` | `python3.14 R/parent_guard.py listen.py` (headless, with the egress filter on) |

Run the wrapper as a script, not with `-I`: `uvicorn` imports `main` via the script directory. Set `PYTHONDONTWRITEBYTECODE=1` (it is in `server.env`); the bytecode is precompiled, so the signed bundle never changes. The launcher sets the per-launch values that `server.env` omits. `DATA_DIR`, `REFERENCE_DIR`, `PROMPTS_DIR`, and `CORRECTIONS_DIR` are located under `~/Library/Application Support/Audicle`. The launcher also sets `APP_PORT`, `TTS_PORT`, and `RENDER_PORT` (free loopback ports), the bind hosts, `TTS_URL`, `RENDER_URL`, `BASE_URL`, the three secrets, `RENDER_HEADLESS`, `RENDER_EGRESS_FILTER`, and `PATH` that starts with `R/bin`. `smoke_test.sh` sets the same values, so it is a working example. The launcher does not set `HF_HOME`, `NUMBA_CACHE_DIR`, or `MPLCONFIGDIR`, and sets `XDG_CACHE_HOME` only for the render service and the browser download (a staging folder). The smoke test points `XDG_CACHE_HOME` and the other two to its temporary folder.

## How the dependencies are installed

Python is CPython 3.14.11 from python-build-standalone release `20261215`, file `cpython-3.14.11+20261215-aarch64-apple-darwin-install_only.tar.gz`. The tag includes 3.14.11. One site-packages runs both the backend and the wrapper test suites on 3.14, as measured with uv's 3.14.3 and not with this build. The backend requires 3.13 or newer, and the wrapper requires 3.14, so 3.14 is the single version that fits both. The archive checksum is pinned as `PBS_SHA256` in `versions.env` (see Build order for how to refresh it).

Install in the following order, all with `uv pip install --no-deps --no-config` into the bundled interpreter:

1. `uv export --locked --extra render` of the render lock, hash checked. It goes first, so it has the lowest precedence.
2. `uv export --locked` of the backend lock, hash checked.
3. `uv export --locked --extra chatterbox --extra whisper` of the wrapper lock, hash checked. The wrapper goes last, so its pins take precedence where locks differ. `resemble-perth` is a git pin and installs without hashes, as in `tts-wrapper/install_engine.sh`.
4. `requirements-macos.txt`, hash checked, installed from wheels downloaded for `macosx_15_0_arm64`.

The render lock pins 9 packages differently from the backend or wrapper lock: `annotated-doc`, `annotated-types`, `charset-normalizer`, `click`, `lxml`, `numpy`, `platformdirs`, `pygments`, and `python-dotenv`. Installing the render lock last would have downgraded `numpy` and `lxml` below the versions that the backend and wrapper suites ran against. It goes first, so the other locks take precedence. This ordering was chosen on Linux and has not been run on a Mac.

`--no-config` is required: the repo's unpinned `constraint-dependencies` entry conflicts with `--require-hashes`.

### torch

`[tool.uv.sources]` points `torch` and `torchaudio` to the PyTorch CPU index, so the lockfiles contain hashes for that index. The exports therefore omit both packages (`--no-emit-package torch`, and `torchaudio` for the wrapper). They come from `requirements-macos.txt`, pinned to the same versions as the wrapper lock and resolved from PyPI. The macOS arm64 wheel on PyPI is tagged `macosx_14_0_arm64`, includes built-in MPS, and is the default wheel. `refresh_requirements.sh` fails if the pins in `requirements-macos.in` differ from `tts-wrapper/uv.lock`. The backend lock pins a newer torch than the wrapper lock; the bundle uses the wrapper lock's version, which is the version that the backend suite ran against.

### MLX

`mlx==0.33.0`, `mlx-metal==0.33.0`, and `mlx-audio==0.6.13` are pinned in `requirements-macos.in`. PyPI publishes `macosx_15_0`, `macosx_26_0`, and `macosx_27_0` wheels for the first two. A build Mac on macOS 26 would select the newer wheels automatically, and those require macOS 26.2. The build therefore runs `pip download --platform macosx_15_0_arm64 --only-binary=:all:` into `dist/macos-cache/wheels-macos15`. It fails unless both files have that tag. Then, it installs from that folder using `--no-index --find-links`.

### Hashes

`requirements-macos.txt` is generated, not hand-edited. `refresh_requirements.sh` exports all three locks and resolves `requirements-macos.in` against them for macOS 15 on Python 3.14 using `uv pip compile --generate-hashes`. It retains only the packages that the locks do not already install: `miniaudio`, `mlx`, `mlx-audio`, `mlx-metal`, `sentencepiece`, `sounddevice`, `torch`, and `torchaudio`. Each pin lists every PyPI file hash for that release, so the platform tag, not the hash list, selects the wheel. The platform tag is enforced by the download flags and by the filename check above.

The committed file was generated on a Linux machine because the script requires only uv and network access. On the Mac, `build_app.sh` runs the `--check` form first. If the check reports a diff, run `packaging/macos/refresh_requirements.sh`, read the diff, and commit it. To bump the MLX stack, edit `requirements-macos.in`, then run the script.

## ffmpeg features Audicle uses

ffmpeg is built static, LGPL 2.1 or later, with `--disable-autodetect --disable-gpl --disable-nonfree --disable-version3 --disable-network`, plus `--enable-libmp3lame --enable-zlib`. Nothing else external is linked. `build_ffmpeg.sh` checks each item below in the finished binary.

| Type | Items | Where Audicle uses them |
|---|---|---|
| Encoders | `libmp3lame`, `aac`, `pcm_s16le` | Episode MP3 (`services/audio.py`), M4B audio (`services/m4b.py`), reference-voice and chime WAV. |
| Decoders | `mp3float`, `aac`, `flac`, `vorbis`, `opus`, `alac`, `pcm_s16le`, `pcm_s24le`, `pcm_f32le`, `mjpeg`, `png` | Uploaded audio (mp3, m4a, flac, ogg, opus, wav) and the cover image probed for M4B. |
| Muxers | `mp3`, `wav`, `ipod`, `mov`, `null` | Episode MP3, WAV transcode, M4B (`-f ipod`), loudnorm measurement (`-f null`). |
| Demuxers | `wav`, `mp3`, `aac`, `flac`, `ogg`, `matroska`, `mov`, `concat`, `ffmetadata`, `image2`, `jpeg_pipe`, `png_pipe` | Uploads, the M4B concat list, the chapter metadata file, the cover. |
| Filters | `agate`, `afftdn`, `acompressor`, `loudnorm`, `volume`, `equalizer`, `highpass`, `alimiter`, `aresample`, `aformat`, `anull` | The normalize chain in `services/audio.py`; `aresample` and `aformat` are inserted by ffmpeg for `-ar` and `-ac`. |
| Protocols | `file`, `pipe` | Every call passes `-protocol_whitelist file,pipe`. |
| Tools | `ffprobe` | `services/audio.py` `probe_duration`, used by the M4B build. |

The configure flags and the checks were exercised on x86-64 Linux with ffmpeg 9.1 and LAME 3.100 (flags minus the Apple ones, plus `--disable-x86asm`). Audicle's normalize chain, the MP3 encode, and an M4B with chapters and a cover ran correctly on that build. The macOS build also ran correctly (see Known gaps).

## First-run browser download

The render service drives a Camoucat browser (formerly Camoufox) that is not part of the bundle. The launcher downloads it on first use, after the speech model. The step runs `render/fetch_browser.py` from the bundle with the pinned build, its SHA-256, and `--install-to` the live cache. The Docker image runs the same script at build time, without `--install-to`.

| Item | Value |
|---|---|
| Build | `CAMOUFOX_BROWSER` in `server.env`, `official/159.0-beta.48`. It must match the `CAMOUFOX_BROWSER` ARG in `render/Dockerfile`. |
| Digest | `CAMOUFOX_BROWSER_SHA256` in `server.env`: the SHA-256 of the macOS arm64 release asset of that build. The Dockerfile contains the Linux digests as `CAMOUFOX_BROWSER_SHA256_AMD64` and `CAMOUFOX_BROWSER_SHA256_ARM64`. All three change together with the build. |
| Staging | The launcher runs the script with `XDG_CACHE_HOME` set to `cache/browser-staging`, a folder that the render service never reads. The script clears any leftover staging `camoucat` or `camoufox` folder, fetches there, verifies, and only then replaces `cache/browser/camoucat` with the staging folder by an atomic rename on the same volume. The live cache therefore receives only a verified build. A new build replaces the old one, and a superseded build is removed with it. On any failure, the staging folder is removed and the live cache remains unchanged. A rename across volumes is rejected and never falls back to a copy. |
| Verification | After `camoucat fetch`, the script finds the install folder in the staging cache. It requires that the executable exists, that the recorded version and build equal the pinned version and build, and that the recorded `sha256` equals the pinned digest. If the install has a different version or build, a different digest, or no digest, the script removes it and exits with code 3. The launcher treats that as a permanent failure. If the fetch installed nothing, or failed for any other reason, the script exits with code 1 and the step can be retried. |
| Fingerprint model | The package's fingerprint generator (fpgen) requires a model of about 1.5 MB (a 1,564,571-byte archive) in its `site-packages` folder. It downloads the model at launch if the model is absent. `build_app.sh` installs it with `render/fetch_browser.py --model-only` before signing and verifies the three model files and the `.pinned-model` stamp. The model is not platform specific, and the package verifies it against a pinned SHA-256. The first-run download writes nothing into the bundle: it exits with code 3 if the model is missing. |
| Why | With the previous package (camoufox 0.5.6), a build name that no longer exists upstream made the fetch silently download the latest build (3 GB). The download remained in the cache. `camoucat fetch` exits with 1 and installs nothing for a missing build (tested on Linux with 159.0-beta.99). The script retains its version, build, and digest checks. |
| Size | 1268 MB to download and 2475 MB extracted, computed from the macOS arm64 asset of 159.0-beta.48 (1 MB is 1048576 bytes). Not yet measured on a Mac. |
| Folder | `~/Library/Application Support/Audicle/cache/browser/camoucat`. Camoucat uses `XDG_CACHE_HOME`, so the render service runs with `XDG_CACHE_HOME` set to `cache/browser`, and the download runs with it set to `cache/browser-staging`. |
| Settings | `prefetchedBrowser` contains `<build> <sha256>` of the fetched browser. The browser counts as done only if that value equals the current pin, so an app version with a new pin fetches the new build. `failedBrowser` contains the pin after a permanent failure. The automatic download skips that pin, and Download speech model and browser clears it and tries once more. |
| Signature | The browser runs with the ad-hoc signature it has when downloaded. The app's signature and notarization do not cover it, and nothing re-signs it. |
| Until it finishes | The render service starts without the browser. A render request fails, and the app falls back to its extraction cascade. |
| Known behavior | macOS displays a small system panel for about 1 s on the first render after each browser download. The uBlock Origin add-on is bundled in the browser build, so the first render downloads nothing more (checked on the Linux build). |

The render process is optional. If it cannot start, does not respond within 30 s, or exits repeatedly, the launcher restarts the stack once without it, and the app uses its extraction cascade. The launcher README describes the cases.

## Building in GitHub Actions

`.github/workflows/macos-app.yml` builds, signs, smoke tests, and attaches the DMG on a hosted macOS arm64 runner.

| Trigger | Result |
|---|---|
| A release is published | Builds the release tag and attaches the DMG to the release. |
| Every 6 hours | Builds the latest non-draft release if it has no DMG and its tag contains the Mac packaging scripts. The release must have been published between 3 and 48 hours ago. |
| Manual run | Builds the tag in the optional `tag` input. With no tag, it builds the latest release if that release has no DMG and its tag contains the Mac packaging scripts. Otherwise, it builds the selected ref without attaching anything. |
| Manual run with `sign` enabled | Rehearses signing: builds the selected ref, signs and notarizes it, and attaches nothing. |
| Pull request that changes `packaging/macos/**` or the workflow file | Builds the pull request and attaches nothing. |

A pull request build does not use the signing secrets, so it signs ad hoc (`SIGN_IDENTITY=-`) and skips notarization. Its DMG is uploaded as the workflow artifact `Audicle-macos-arm64-dmg` and is retained for 14 days. Download it from the run summary page, or run `gh run download <run-id> --name Audicle-macos-arm64-dmg`. Gatekeeper rejects an ad-hoc build on other Macs.

To rehearse Developer ID signing and notarization before a release exists, open Actions, select macOS app, choose Run workflow, select the branch, and enable `sign`. The run builds that branch with `tag` empty, signs and notarizes it with the repository secrets, verifies the result, and uploads the DMG as the workflow artifact `Audicle-macos-arm64-dmg`. It attaches nothing to a release. Only people with write access to the repository can start a manual run. A release is a backfill candidate only if its tag contains the Mac packaging scripts.

A release build fails rather than producing an unsigned DMG. If the certificate secret or any of the three notary secrets is not set for a tag build or a rehearsal, the job fails within seconds, before it signs anything. The error names the missing type (certificate or notary credentials). Only those two use the signing secrets, and a pull request run never does. The certificate is imported into a temporary keychain that only `codesign` and Apple tools can use. The keychain is deleted immediately after signing, before the smoke test, and at the end of the job.

| Repository secret | Meaning |
|---|---|
| `MACOS_CERT_P12_BASE64` | Base64 of the Developer ID Application certificate and its private key, exported as a `.p12` file. |
| `MACOS_CERT_PASSWORD` | Password of that `.p12` file. |
| `MACOS_NOTARY_KEY_ID` | App Store Connect API key ID. The workflow passes it to `sign_and_package.sh` as `NOTARY_KEY_ID`. |
| `MACOS_NOTARY_ISSUER_ID` | App Store Connect issuer ID, passed as `NOTARY_ISSUER_ID`. |
| `MACOS_NOTARY_KEY_P8_BASE64` | Base64 of the API key `.p8` file, passed as `NOTARY_KEY_P8_BASE64`. |

If any of the three notary secrets is missing, the workflow fails immediately. Run alone, `sign_and_package.sh` signs the release but prints a warning and skips notarization.

Hosted runners are virtual machines without a usable Apple GPU, and the TTS wrapper would download a multi-gigabyte model. The workflow therefore runs the smoke test with `SMOKE_NO_GPU=1` and `SMOKE_SKIP_TTS=1`. It still checks the bundle, ffmpeg, the web process, the worker, and the render service, but not the MPS and MLX checks, the wrapper, or `/generate`. Run the full smoke test on a Mac before a release.

The DMG is attached to the release as `Audicle-<version>-arm64.dmg`, the exact name that the update check looks for.

## Entitlements

| Entitlement | Applied to | Why |
|---|---|---|
| `disable-library-validation` | everything | Python extension modules and wheel-vendored dylibs do not share a single signing team. |
| `allow-jit`, `allow-unsigned-executable-memory` | `python3.14`, `playwright/driver/node` | numba (via librosa, which Chatterbox imports) and cffi generate machine code at run time. The Node runtime in the Playwright wheel runs V8, which does the same. |

The MinusPod `allow-dyld-environment-variables` entitlement is omitted because nothing here requires `DYLD_*` variables. If the launcher requires them, restore the entitlement.

## Known gaps

The launcher, `build_ffmpeg.sh`, `build_app.sh`, `sign_and_package.sh`, and `smoke_test.sh` ran on an Apple M4 Mac with 32 GB, macOS 26.7.1, Xcode 27.3, and Swift 6.4.4, on December 28, 2026, with uv 0.14.0.

| Result | Measured |
|---|---|
| Launcher | `swift build -c release` finished with 0 errors and 0 warnings, and `swift test` passed 125 tests, at commit 004ffcf. |
| `build_ffmpeg.sh` | Built ffmpeg 9.1 and LAME 3.100 with clang in about 75 s. Neither nasm nor yasm was required. The license and feature checks passed. |
| `build_app.sh` | Built `dist/Audicle.app` in about 67 s with downloads cached. The minimum-OS check reported 637 Mach-O files, none above macOS 15.0. |
| `sign_and_package.sh` | With `SIGN_IDENTITY=-`, produced a valid ad-hoc signature. The bundle is 2,378,352 KB on disk, and the DMG is 837,939,666 bytes. |
| `smoke_test.sh` | Passed with a reference WAV in about 30 to 45 s once the model was cached. The wrapper reported device `mlx`, and one `/generate` call returned 2.24 s of audio at 24000 Hz. The PerTh watermark detector scored 1.0 on that audio. The ffmpeg commands (MP3 encode, loudnorm, M4B with chapters and cover, upload decode) worked. |
| Smoke test, bash | Passed 20 of 20 runs under the system bash 3.2.57, with the render process included. |
| Render | With an empty browser cache, a render returned status `error` in 1.48 s. With the browser downloaded, 4 of 4 renders returned `ok` in 7.22 to 13.62 s from the bundle. These were measured at commits 7055b46 and bc031b0. |
| Child exit check | The final smoke test check (every child exits within 10 s after its stdin pipe closes) passed in 30 of 30 runs under bash 3.2.57. Each child has an anonymous pipe, as the launcher provides. With a named FIFO and the same guard, all three children exited in only 93 of 100 standalone runs. macOS did not always report the end of file to a reader that was already waiting. A child whose parent was killed exited after about 1 s in 10 of 10 runs. |

Still missing or unproven:

| Gap | State |
|---|---|
| Render failure paths | The render timings and the browser download in this README were measured at commits 7055b46 and bc031b0. The permanent-failure path of `render/fetch_browser.py` and the `failedBrowser` setting were written on Linux and have not been run on a Mac. |
| MLX Whisper | Not installed. Verification uses faster-whisper on CPU, and only when enabled. |
| Local LLM | None, by decision. Cleanup uses the LLM provider and the API key that are set in Settings. Five 4-bit models of 3B to 7B parameters were measured via `mlx-lm` 0.32.2, and none preserved the article text reliably. The closest, Qwen3-4B, ran at about 20 tokens per second and omitted 3 of 55 sentences from a 1,500-word article and 34 of 417 from a 12,000-word article. With `--prompt-cache-size 1`, the memory footprint of the server peaked between 6,244 and 7,755 MB. Apple's on-device model ran at about 60 tokens per second. Its 4,096-token context limit requires windows of 4,000 characters or fewer. It left 7 to 18 of 22 page furniture markers in the text, and its default guardrails rejected one article. |
| Multilingual on MLX | `chatterbox-multilingual` generates more slowly than real time. A 60-chunk run on the M4 produced 0.684 s of audio per second, with 60 of 60 chunks succeeding and a peak of 4,886.6 MB of MLX memory. Turbo, the default, measured 2.81 s of audio per second. |
| CI app build | `.github/workflows/macos-app.yml` has run once, on a pull request, on a hosted macOS arm64 runner. The run signed ad hoc, passed the smoke test with speech generation skipped, and took 18 min 28 s. The release path (Developer ID signing, notarization, attaching the DMG) has not yet run. `.github/workflows/macos-tests.yml` builds and tests only the launcher. |
| Dependency licenses | The bundle includes Audicle, ffmpeg, LAME, Python, and `THIRD_PARTY_NOTICES.md`. It has no inventory of every Python dependency license. |
| 8 GB Macs | Nothing was tested on an 8 GB machine. |
| App window | The app window has not been launched by hand, so the look-for list in step 7 is untested. |
| macOS 15 | Nothing was tested on macOS 15. The minimum-OS check covers only the Mach-O files. |
| Signing | There is no Developer ID signing or notarization. Only the ad-hoc path ran. |
| First-run downloads | Neither the model nor the browser is bundled. The launcher's Download speech model and browser action, or the first wrapper start, downloads the MLX weights to the Hugging Face cache in the home folder. The same action downloads the browser to `cache/browser` and verifies it against the pinned SHA-256. |
| Source builds | `antlr4-python3-runtime`, `feedgen`, `spacy-pkuseg`, and the Perth git pin build from source. Their build backends are fetched without hashes. |
| One environment | The three locks are installed one after the other, not resolved together. Both test suites ran on a freshly resolved combined environment, not on this exact install. `uv pip check` output is printed as information only. |
| Python build | The test suites never ran on 3.14.11 from python-build-standalone. The smoke test ran on that build. |
| Checksums | The Python archive checksum is pinned from the release `SHA256SUMS`. The ffmpeg 9.1 checksum was computed from a single download; the download's `.asc` signature was not checked. |
| Icon | A placeholder: the podcast artwork, scaled. |
