# macOS app packaging

These scripts build a self-contained Apple silicon app (arm64, macOS 15.0 or later) and a DMG. They run on a Mac only. Nothing in this directory has been run on a Mac yet: every "expected" line below describes what the script is written to do, not something observed.

The app bundles Python from python-build-standalone, the backend, the TTS wrapper, the built web UI, a static LGPL ffmpeg, and a Swift launcher. The launcher lives in `packaging/macos/launcher` and is written on branch `mac/launcher`. `build_app.sh` stops with a message until that directory exists.

## Prerequisites

| Need | Why |
|---|---|
| Apple silicon Mac, macOS 15 or later | The build checks `uname`. A Mac on macOS 26 works: the scripts pin every compile and download to macOS 15.0. |
| Xcode command line tools (`xcode-select --install`) | clang, make, git, Swift, `codesign`, `otool`. If `swift build` requires a full Xcode, install it. |
| uv 0.13.10 or newer | `uv export --locked` reads the repo lockfiles. Older uv rewrites the lockfile revision. `brew install uv`. |
| Node 26 and npm | The frontend build, same major as the Dockerfile. |
| Network | PyPI, GitHub, ffmpeg.org, SourceForge, npm. |
| Free disk | Not measured. Expect several GB for the cache and the bundle (torch and MLX are the bulk). |

The scripts are written for the bash 3.2 that ships with macOS. `shellcheck` was run on a Linux machine; `bash -n` passes.

## Build order

Run from the repo root.

```
packaging/macos/checksums.sh pbs
```

Paste the printed `PBS_SHA256=...` line into `packaging/macos/versions.env`. Review it first: the script reads it from the `SHA256SUMS` file of the python-build-standalone release. Nothing is filled in for you, and `build_app.sh` refuses to run while it is empty.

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

Every script stops at the first problem with a line that starts with `error:`. Read that line before anything else.

The smoke test requires port 8000 free. `app/listen.py`, `tts-wrapper/listen.py`, and `render/listen.py` all bind 8000 and have no port setting yet, so the test starts the web process and worker, stops them, and only then optionally starts the wrapper.

### Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `INCLUDE_RENDER` | `build_app.sh` | `0` (default) or `1`. With `1`, the script runs `packaging/macos/render/build_render.sh`, which does not exist yet, and stops. With `0`, the bundle has no `Resources/render` and the launcher must leave `RENDER_URL` unset. |
| `AUDICLE_MAC_CACHE` | all | Cache for downloads and native builds. Default `dist/macos-cache`. |
| `BUNDLE_ID` | `build_app.sh` | Bundle identifier. The default `com.audicle.app` is a placeholder; set a real one for a release. |
| `AUDICLE_ICON_SOURCE` | `build_app.sh` | Square PNG for the icon. Default is the podcast artwork in `branding/`. |
| `AUDICLE_SHOW_PIP_CHECK` | `build_app.sh` | `1` prints the `uv pip check` output, which is informational. |
| `SIGN_IDENTITY` | `sign_and_package.sh` | Developer ID Application identity name or SHA-1. Default `-` means ad-hoc. |
| `NOTARY_PROFILE` | `sign_and_package.sh` | A `notarytool` keychain profile name. |
| `NOTARY_KEY_ID`, `NOTARY_ISSUER_ID`, `NOTARY_KEY_P8_BASE64` | `sign_and_package.sh` | App Store Connect API key, as an alternative to `NOTARY_PROFILE`. |
| `SMOKE_NO_GPU` | `smoke_test.sh` | `1` skips the MPS and MLX tensor checks (a Mac VM with no GPU). |
| `SMOKE_TTS_START` | `smoke_test.sh` | `1` also starts the TTS wrapper and waits for its model. The first run downloads gigabytes. |

## Unsigned local build, then a signed one

An unsigned build requires no Apple account. With `SIGN_IDENTITY` unset, `sign_and_package.sh` signs ad-hoc with the hardened runtime and the same entitlements as a release. The app runs on the build Mac. Other Macs will not open it.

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
| `build_ffmpeg.sh` | Builds static ffmpeg and ffprobe. Fails if the banner shows `--enable-gpl`, `--enable-nonfree`, or `--enable-version3`, if `ffmpeg -L` does not say LGPL, if any encoder, decoder, muxer, demuxer, filter, or protocol in the list below is missing, if any load command is outside `/usr/lib` and `/System/Library`, or if the binary requires a newer macOS. |
| `refresh_requirements.sh` | Regenerates `requirements-macos.txt` from `requirements-macos.in`. With `--check` it fails if the pins are stale. Requires uv and network, not a Mac. |
| `build_app.sh` | Builds the frontend, lays out the bundle, installs everything, then runs the checks listed after this table. |
| `sign_and_package.sh` | Signs every Mach-O inside-out with the hardened runtime, then the bundle. Builds the DMG. Notarizes and staples when credentials are set. |
| `smoke_test.sh` | Checks the bundle shape, `Info.plist`, the signature, load commands, and the minimum-OS rule. Runs Audicle's real ffmpeg commands, imports the stacks, runs an MPS and an MLX matrix multiply, starts the web process and worker, and fails if anything in the bundle changed while they ran. |
| `entitlements.plist`, `entitlements-jit.plist` | See Entitlements. |
| `server.env` | Static defaults for the bundled processes. |

`build_app.sh` checks, in order:

1. `requirements-macos.txt` matches the lockfiles (`refresh_requirements.sh --check`).
2. The `mlx` and `mlx-metal` wheels it downloaded are tagged `macosx_15_0_arm64`.
3. Every package imports from the bundled Python, `torch` has no `+cpu` local version and has MPS built in, and the installed versions of the Mac-only packages equal the pins.
4. After the launcher is built, no Mach-O file in the bundle has a minimum OS above 15.0. This is a hard failure with no override. It reads `LC_BUILD_VERSION` and `LC_VERSION_MIN_MACOSX` with `otool -l`.

## Bundle layout

The launcher and the scripts agree on these paths. Treat them as a contract.

| Path under `Audicle.app/Contents` | Holds |
|---|---|
| `MacOS/Audicle` | The Swift launcher. The executable target must be named `Audicle`. |
| `Resources/python` | python-build-standalone 3.14.11, with all dependencies in its `site-packages`. |
| `Resources/app` | Backend working directory: `app/`, `static/ui/` (the built UI), `VERSION`, `scripts/`. |
| `Resources/tts-wrapper` | Wrapper modules. Its working directory. |
| `Resources/bin` | `ffmpeg`, `ffprobe`. |
| `Resources/server.env` | Static defaults. |
| `Resources/licenses` | Audicle, ffmpeg, LAME, Python, and third-party notices. |
| `Resources/BUILD_INFO` | `key=value` lines: version, commit, minimum macOS, Python, `include_render`. |
| `Resources/render` | Only when built with `INCLUDE_RENDER=1`. |
| `Frameworks` | Empty. Reserved. |

Commands the launcher runs, with `Resources` as `R` and `python3.14` meaning `R/python/bin/python3.14`:

| Process | Working directory | Command |
|---|---|---|
| Web | `R/app` | `python3.14 -m app.listen` |
| Worker | `R/app` | `python3.14 -m app.worker` |
| TTS wrapper | `R/tts-wrapper` | `python3.14 listen.py` |

Run the wrapper as a script, not with `-I`: `uvicorn` imports `main` through the script directory. Set `PYTHONDONTWRITEBYTECODE=1` (it is in `server.env`); the bytecode is precompiled so the signed bundle never changes. The launcher sets the per-launch values that `server.env` leaves out: `DATA_DIR`, `REFERENCE_DIR`, `PROMPTS_DIR`, and `CORRECTIONS_DIR` under `~/Library/Application Support/Audicle`, the bind hosts, `TTS_URL`, the three secrets, the cache locations, and `PATH` starting with `R/bin`. `smoke_test.sh` sets the same list, so it is a working example.

## How the dependencies are installed

Python is CPython 3.14.11 from python-build-standalone release `20261215`, file `cpython-3.14.11+20261215-aarch64-apple-darwin-install_only.tar.gz`. Spike 1 found that the tag includes 3.14.11 and that one site-packages runs both the backend and the wrapper test suites on 3.14, though it used uv's 3.14.3, not this build. The backend requires 3.13 or newer and the wrapper requires 3.14, so 3.14 is the one version that fits both. The archive checksum is the one value you fill in (see Build order).

Install order, all with `uv pip install --no-deps --no-config` into the bundled interpreter:

1. `uv export --locked` of the backend lock, hash-checked.
2. `uv export --locked --extra chatterbox --extra whisper` of the wrapper lock, hash-checked. The wrapper goes second, so its pins win where the two locks differ, as in the spike's combined run. `resemble-perth` is a git pin and installs without hashes, as in `tts-wrapper/install_engine.sh`.
3. `requirements-macos.txt`, hash-checked, installed from wheels downloaded for `macosx_15_0_arm64`.

`--no-config` is required: the repo's unpinned `constraint-dependencies` entry conflicts with `--require-hashes`. This is the fix spike 1 found.

### torch

`[tool.uv.sources]` points `torch` and `torchaudio` at the PyTorch CPU index, so the lockfiles hold hashes for that index. The exports therefore leave both packages out (`--no-emit-package torch`, and `torchaudio` for the wrapper). They come from `requirements-macos.txt`, pinned to the same versions as the wrapper lock and resolved from PyPI. The macOS arm64 wheel on PyPI is tagged `macosx_14_0_arm64`, has MPS built in, and is the default wheel. `refresh_requirements.sh` fails if the pins in `requirements-macos.in` differ from `tts-wrapper/uv.lock`. The backend lock pins a newer torch than the wrapper lock; the bundle uses the wrapper's, which is what spike 1 ran the backend suite against.

### MLX

`mlx==0.33.0`, `mlx-metal==0.33.0`, and `mlx-audio==0.6.13` are pinned in `requirements-macos.in`. PyPI publishes `macosx_15_0`, `macosx_26_0`, and `macosx_27_0` wheels for the first two. A build Mac on macOS 26 would pick the newer wheels automatically, and those need macOS 26.2. The build therefore runs `pip download --platform macosx_15_0_arm64 --only-binary=:all:` into `dist/macos-cache/wheels-macos15`, fails unless both files have that tag, then installs from that folder with `--no-index --find-links`.

### Hashes

`requirements-macos.txt` is generated, not hand-edited. `refresh_requirements.sh` exports both locks, resolves `requirements-macos.in` against them for macOS 15 on Python 3.14 with `uv pip compile --generate-hashes`, and keeps only the packages the locks do not already install: `miniaudio`, `mlx`, `mlx-audio`, `mlx-metal`, `sentencepiece`, `sounddevice`, `torch`, and `torchaudio`. Each pin lists every PyPI file hash for that release, so the platform tag, not the hash list, selects the wheel. The platform tag is enforced by the download flags and by the filename check above.

The committed file was generated on a Linux machine because the script requires only uv and network. On the Mac, `build_app.sh` runs the `--check` form first. If it reports a diff, run `packaging/macos/refresh_requirements.sh`, read the diff, and commit it. To bump the MLX stack, edit `requirements-macos.in`, then run the script.

## ffmpeg features Audicle uses

ffmpeg is built static, LGPL 2.1 or later, with `--disable-autodetect --disable-gpl --disable-nonfree --disable-version3 --disable-network`, plus `--enable-libmp3lame --enable-zlib`. Nothing else external is linked. `build_ffmpeg.sh` checks each item below in the finished binary.

| Kind | Items | Where Audicle uses them |
|---|---|---|
| Encoders | `libmp3lame`, `aac`, `pcm_s16le` | Episode MP3 (`services/audio.py`), M4B audio (`services/m4b.py`), reference-voice and chime WAV. |
| Decoders | `mp3float`, `aac`, `flac`, `vorbis`, `opus`, `alac`, `pcm_s16le`, `pcm_s24le`, `pcm_f32le`, `mjpeg`, `png` | Uploaded audio (mp3, m4a, flac, ogg, opus, wav) and the cover image probed for M4B. |
| Muxers | `mp3`, `wav`, `ipod`, `mov`, `null` | Episode MP3, WAV transcode, M4B (`-f ipod`), loudnorm measurement (`-f null`). |
| Demuxers | `wav`, `mp3`, `aac`, `flac`, `ogg`, `matroska`, `mov`, `concat`, `ffmetadata`, `image2`, `jpeg_pipe`, `png_pipe` | Uploads, the M4B concat list, the chapter metadata file, the cover. |
| Filters | `agate`, `afftdn`, `acompressor`, `loudnorm`, `volume`, `equalizer`, `highpass`, `alimiter`, `aresample`, `aformat`, `anull` | The normalize chain in `services/audio.py`; `aresample` and `aformat` are inserted by ffmpeg for `-ar` and `-ac`. |
| Protocols | `file`, `pipe` | Every call passes `-protocol_whitelist file,pipe`. |
| Tools | `ffprobe` | `services/audio.py` `probe_duration`, used by the M4B build. |

The configure flags and the checks were exercised on x86-64 Linux with ffmpeg 9.1 and LAME 3.100 (flags minus the Apple ones, plus `--disable-x86asm`). Audicle's normalize chain, the MP3 encode, and an M4B with chapters and a cover ran correctly on that build. The macOS build itself is untested.

## Entitlements

| Entitlement | Applied to | Why |
|---|---|---|
| `disable-library-validation` | everything | Python extension modules and wheel-vendored dylibs do not share one signing team. |
| `allow-jit`, `allow-unsigned-executable-memory` | `python3.14` | numba (through librosa, which Chatterbox imports) and cffi generate machine code at run time. |

The MinusPod `allow-dyld-environment-variables` entitlement is left out because nothing here requires `DYLD_*` variables. Add it back if the launcher does.

## Known gaps

The first build lacks the following.

| Gap | State |
|---|---|
| Launcher | Not on this branch. `build_app.sh` stops until `packaging/macos/launcher` exists. |
| Ports | All three Python servers bind port 8000 and read no port variable, so the launcher cannot run the web process and the TTS wrapper side by side yet. The smoke test runs them one after the other. |
| Render sidecar | Not bundled. `INCLUDE_RENDER=1` calls a hook that does not exist. The sandbox profile, the egress proxy, and the Camoufox packaging are designed separately. The app runs with `RENDER_URL` unset, which the backend supports. |
| MLX TTS engine | The MLX packages are installed and import, but the wrapper has no MLX engine. It runs Chatterbox on torch MPS (`TTS_DEVICE=mps`). |
| MLX Whisper | Not installed. Verification uses faster-whisper on CPU, and only when enabled. |
| Local LLM | None. Cleanup requires a remote or user-run provider. |
| Model prefetch | Nothing is bundled or prefetched. The first TTS start downloads the Chatterbox weights to the Hugging Face cache under Application Support. |
| CI | No workflow builds or checks this directory. |
| Source builds | `antlr4-python3-runtime`, `feedgen`, `spacy-pkuseg`, and the Perth git pin build from source. Their build backends are fetched without hashes. |
| One environment | The two locks are installed one after the other, not resolved together. Spike 1 ran both test suites on a freshly resolved combined environment, not this exact install. `uv pip check` output is printed as information only. |
| Python build | Spike 1 never ran 3.14.11 from python-build-standalone; this is its first run. |
| Checksums | The Python archive checksum is yours to fill. The ffmpeg 9.1 checksum was computed from one download; its `.asc` signature was not checked. |
| Licenses | The bundle includes Audicle, ffmpeg, LAME, Python, and `THIRD_PARTY_NOTICES.md`. It has no inventory of every Python dependency license. |
| Icon | A placeholder: the podcast artwork, scaled. |
| Memory floor | The spike Mac had 32 GB. Nothing here shows the app runs on 8 GB. |
