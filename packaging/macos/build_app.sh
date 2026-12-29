#!/usr/bin/env bash
# Assembles an unsigned dist/Audicle.app. Run build_ffmpeg.sh first; sign_and_package.sh comes after.
set -euo pipefail
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_mac_arm64
require_version_file
require_uv
require_cmd node npm rsync swift git curl tar sips iconutil plutil otool file

[ -x "$DEPS_PREFIX/bin/ffmpeg" ] && [ -x "$DEPS_PREFIX/bin/ffprobe" ] || die "run packaging/macos/build_ffmpeg.sh first"
[ -f "$MAC_DIR/launcher/Package.swift" ] || die "packaging/macos/launcher/Package.swift is missing"
[ -n "$PBS_SHA256" ] || die "PBS_SHA256 is empty in packaging/macos/versions.env; run packaging/macos/checksums.sh pbs and paste the line"

note "building Audicle $APP_VERSION on macOS $(sw_vers -productVersion) for macOS $MACOS_MIN_VERSION or later"

DL=$CACHE/downloads
WHEELS=$CACHE/wheels-macos15
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$DL"
export UV_CACHE_DIR=$CACHE/uv
# Copy, never hardlink: signing later rewrites files, and cached files must stay untouched.
export UV_LINK_MODE=copy
export PIP_CACHE_DIR=$CACHE/pip
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_INPUT=1
export PIP_CONFIG_FILE=/dev/null

note "frontend"
(cd "$ROOT/frontend" && npm ci --ignore-scripts --no-audit --no-fund && npm run build)
# The build rewrites this tracked file; put it back so the tree stays clean.
git -C "$ROOT" checkout -- frontend/tsconfig.tsbuildinfo 2>/dev/null || true
[ -f "$ROOT/frontend/dist/index.html" ] || die "frontend build produced no frontend/dist/index.html"

note "bundle layout"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Frameworks" "$RES/bin" "$RES/app" "$RES/tts-wrapper" "$RES/render" "$RES/licenses"

note "python runtime"
PBS_FILE=cpython-$PBS_PYTHON_VERSION+$PBS_TAG-aarch64-apple-darwin-install_only.tar.gz
fetch_verified "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/${PBS_FILE//+/%2B}" \
  "$PBS_SHA256" "$DL/$PBS_FILE" "PBS_SHA256"
tar -xzf "$DL/$PBS_FILE" -C "$RES"
PY=$RES/python/bin/python$PBS_PYTHON_MINOR
[ -x "$PY" ] || die "python$PBS_PYTHON_MINOR is missing from $PBS_FILE"
"$PY" -c "import sys; assert sys.version.startswith('$PBS_PYTHON_VERSION'), sys.version; print(sys.version)"

# Fail early when a lockfile moved past the pinned MLX stack (torch must equal the wrapper lock).
AUDICLE_UV_PYTHON=$PY "$MAC_DIR/refresh_requirements.sh" --check

note "dependencies from the lockfiles"
# Render first, backend second, wrapper last: the later lock wins where two differ (torch aside), so the backend
# and wrapper keep the combination spike 1 ran both test suites on and render takes their newer shared pins.
# torch and torchaudio come from requirements-macos.txt, the default macOS wheel on PyPI, not the Linux CPU
# index named in [tool.uv.sources].
export_locks "$PY" "$TMP"
# Only PyPI is allowed: drop any index line the export may carry.
for f in backend wrapper render; do
  grep -Ev '^(--index-url|--extra-index-url|--find-links|-i |-f )' "$TMP/$f.txt" > "$TMP/$f.clean" || true
done
# Perth is pinned to a git commit and cannot use hash mode (see tts-wrapper/install_engine.sh).
grep '^resemble-perth @ git+' "$TMP/wrapper.clean" > "$TMP/perth.txt"
[ "$(wc -l < "$TMP/perth.txt" | tr -d ' ')" = 1 ] || die "expected exactly one resemble-perth git line in the wrapper export"
grep -v '^resemble-perth @ git+' "$TMP/wrapper.clean" > "$TMP/wrapper.hashed"

# --no-config: the repo's constraint-dependencies would clash with --require-hashes (spike 1).
uvi() { uv pip install --python "$PY" --break-system-packages --no-config --no-deps "$@"; }
uvi --require-hashes -r "$TMP/render.clean"
uvi --require-hashes -r "$TMP/backend.clean"
uvi --require-hashes -r "$TMP/wrapper.hashed"
uvi -r "$TMP/perth.txt"

note "macOS-only packages (MLX stack and torch), wheels for $WHEEL_PLATFORM"
rm -rf "$WHEELS"
mkdir -p "$WHEELS"
# Download for the minimum OS even when this Mac runs a newer one; a newer host would pick the macosx_26 MLX wheels.
"$PY" -m pip download --no-deps --only-binary=:all: --require-hashes \
  --platform "$WHEEL_PLATFORM" --python-version "$PBS_PYTHON_MINOR" --implementation cp --abi "cp${PBS_PYTHON_MINOR/./}" \
  --dest "$WHEELS" -r "$MAC_DIR/requirements-macos.txt"
for pkg in mlx mlx-metal; do
  ver=$(sed -n "s/^$pkg==\([^ ]*\) .*/\1/p" "$MAC_DIR/requirements-macos.txt")
  [ -n "$ver" ] || die "$pkg is not pinned in requirements-macos.txt"
  base=${pkg//-/_}
  compgen -G "$WHEELS/$base-$ver-*-$WHEEL_PLATFORM.whl" >/dev/null \
    || die "no $WHEEL_PLATFORM wheel for $pkg $ver in $WHEELS (found: $(cd "$WHEELS" && echo "$base"-*))"
done
uvi --no-index --find-links "$WHEELS" --require-hashes -r "$MAC_DIR/requirements-macos.txt"

# Informational: resemble-perth and chatterbox declare extras the app never uses, so this is not a gate.
uv pip check --python "$PY" > "$TMP/pip-check.txt" 2>&1 || true
echo "uv pip check reported $(grep -c . "$TMP/pip-check.txt" || true) lines (set AUDICLE_SHOW_PIP_CHECK=1 to print them)"
[ "${AUDICLE_SHOW_PIP_CHECK:-0}" != 1 ] || cat "$TMP/pip-check.txt"

# pip was only needed for the download above; the runtime installs nothing.
uv pip uninstall --python "$PY" --break-system-packages pip >/dev/null 2>&1 || true
rm -rf "$RES/python/lib/python$PBS_PYTHON_MINOR/ensurepip"

note "application files"
# Mirrors the COPY lines in Dockerfile and tts-wrapper/Dockerfile.cpu.
rsync -a --exclude __pycache__ --exclude '*.pyc' "$ROOT/backend/app/" "$RES/app/app/"
mkdir -p "$RES/app/scripts" "$RES/app/static"
cp "$ROOT/VERSION" "$RES/app/VERSION"
cp "$ROOT/scripts/rotate_master_passphrase.py" "$RES/app/scripts/"
rsync -a --delete "$ROOT/frontend/dist/" "$RES/app/static/ui/"
cp "$ROOT"/tts-wrapper/*.py "$RES/tts-wrapper/"
for f in main.py listen.py config.py engine.py chatterbox_engine.py mlx_engine.py; do
  [ -f "$RES/tts-wrapper/$f" ] || die "tts-wrapper/$f was not copied"
done
# Mirrors the COPY line in render/Dockerfile; VERSION is where render/main.py looks for its version outside an install.
cp "$ROOT"/render/*.py "$RES/render/"
cp "$ROOT/VERSION" "$RES/render/VERSION"
for f in main.py listen.py renderer.py camoufox_renderer.py egress_filter.py log_config.py fetch_browser.py; do
  [ -f "$RES/render/$f" ] || die "render/$f was not copied"
done
cp "$MAC_DIR/server.env" "$RES/server.env"
# The launcher starts every child through this stub (BundleLayout.parentGuard).
cp "$MAC_DIR/launcher/Resources/parent_guard.py" "$RES/parent_guard.py"

note "helper binaries and licenses"
cp "$DEPS_PREFIX/bin/ffmpeg" "$DEPS_PREFIX/bin/ffprobe" "$RES/bin/"
strip -x "$RES/bin/ffmpeg" "$RES/bin/ffprobe"
cp "$DEPS_PREFIX"/LICENSES/* "$RES/licenses/"
cp "$ROOT/LICENSE" "$RES/licenses/Audicle-LICENSE"
cp "$ROOT/THIRD_PARTY_NOTICES.md" "$RES/licenses/"
[ ! -f "$ROOT/tts-wrapper/LICENSE" ] || cp "$ROOT/tts-wrapper/LICENSE" "$RES/licenses/tts-wrapper-LICENSE"
[ ! -f "$RES/python/lib/python$PBS_PYTHON_MINOR/LICENSE.txt" ] \
  || cp "$RES/python/lib/python$PBS_PYTHON_MINOR/LICENSE.txt" "$RES/licenses/Python-LICENSE.txt"

note "trim the python runtime"
PYLIB=$RES/python/lib/python$PBS_PYTHON_MINOR
rm -rf "$RES/python/include" "$RES/python/share" "$PYLIB/test" "$PYLIB/idlelib" "$PYLIB/turtledemo"
find "$RES/python/bin" -mindepth 1 -maxdepth 1 ! -name 'python3' ! -name "python$PBS_PYTHON_MINOR" -exec rm -rf {} +

note "import check from the bundle"
SCRATCH=$TMP/scratch
mkdir -p "$SCRATCH"
run_py() { (cd "$1" && shift && env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 HOME="$SCRATCH" DATA_DIR="$SCRATCH/data" \
  TTS_DEVICE=mlx "$PY" -B "$@"); }
run_py "$RES/app" - "$MAC_DIR/requirements-macos.txt" <<'PY'
import importlib
import importlib.metadata as md
import re
import sys

mods = [
    "fastapi", "uvicorn", "pydantic_settings", "httpx", "tenacity", "cryptography", "trafilatura", "numpy",
    "soundfile", "mutagen", "PIL", "feedgen", "defusedxml", "bcrypt", "itsdangerous", "slowapi", "yaml",
    "multipart", "pypdf", "docx", "rapidocr", "onnxruntime", "cv2", "pypdfium2", "websockets",
    "app.main", "app.worker", "app.listen",
]
for name in mods:
    importlib.import_module(name)

import torch  # noqa: E402

assert "+" not in torch.__version__, f"torch {torch.__version__} is a local-version (CPU index) build"
assert torch.backends.mps.is_built(), "this torch has no MPS support"

pins = dict(re.findall(r"^([A-Za-z0-9._-]+)==(\S+)", open(sys.argv[1]).read(), re.M))
for name, want in pins.items():
    have = md.version(name)
    assert have == want, f"{name}: installed {have}, pinned {want}"
print("backend imports ok; torch", torch.__version__, "mps built;", len(pins), "extra pins match")
PY
run_py "$RES/tts-wrapper" - <<'PY'
import importlib

for name in ("main", "listen", "chatterbox_engine", "mlx_engine", "chatterbox.tts_turbo", "chatterbox.mtl_tts", "perth",
             "librosa", "numba", "faster_whisper", "transformers", "mlx.core", "mlx_audio", "sounddevice", "miniaudio",
             "sentencepiece"):
    importlib.import_module(name)
from mlx_audio.tts.utils import load_model  # noqa: F401,E402

# The MLX engine applies the PerTh watermark by default and refuses to load when this is None.
import perth  # noqa: E402

assert perth.PerthImplicitWatermarker is not None, "perth.PerthImplicitWatermarker is None (resemble-perth deps missing)"

print("wrapper and MLX imports ok")
PY
run_py "$RES/render" - <<'PY'
import importlib
import os

for name in ("main", "listen", "camoufox_renderer", "camoucat", "camoucat.pkgman", "camoucat.async_api", "playwright", "playwright.async_api"):
    importlib.import_module(name)

import playwright  # noqa: E402

node = os.path.join(os.path.dirname(playwright.__file__), "driver", "node")
assert os.access(node, os.X_OK), f"playwright driver {node} is missing or not executable"
print("render imports ok")
PY
# fpgen's fingerprint model lives in site-packages. Install it now, before signing: the first-run browser download
# (render/fetch_browser.py) refuses to run without it, and nothing may be written into the signed bundle after this.
note "fpgen model"
run_py "$RES/render" fetch_browser.py --model-only || die "the fpgen model could not be installed"
FPGEN_DATA=$PYLIB/site-packages/fpgen/data
# fetch_browser.py --model-only checks the model files against the pin; only the stamp (the pin's SHA-256 plus a newline) is left to check.
[ -s "$FPGEN_DATA/.pinned-model" ] || die "the fpgen model stamp is missing from $FPGEN_DATA"
du -sk "$FPGEN_DATA" | awk '{print "fpgen model: " $1 " KiB"}'
find "$RES/python" "$RES/app" "$RES/tts-wrapper" "$RES/render" -type d -name __pycache__ -prune -exec rm -rf {} +

note "bytecode"
# Written now so the signed bundle never changes at run time (the launcher sets PYTHONDONTWRITEBYTECODE=1).
"$PY" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$PYLIB" "$RES/app" "$RES/tts-wrapper" "$RES/render" \
  || echo "warning: some files did not compile (type-stub packages are expected to fail)"

note "launcher and bundle metadata"
(cd "$MAC_DIR/launcher" && swift build -c release --arch arm64)
LAUNCHER=$(cd "$MAC_DIR/launcher" && swift build -c release --arch arm64 --show-bin-path)/$APP_NAME
[ -x "$LAUNCHER" ] || die "launcher binary not found at $LAUNCHER (the executable target must be named $APP_NAME)"
install -m 0755 "$LAUNCHER" "$APP/Contents/MacOS/$APP_NAME"

ICON_SRC=${AUDICLE_ICON_SOURCE:-$ROOT/branding/podcast-artwork-3000.png}
[ -f "$ICON_SRC" ] || die "icon source $ICON_SRC not found"
ICONSET=$TMP/AppIcon.iconset
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z $size $size "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$APP_VERSION</string>
  <key>CFBundleVersion</key><string>$APP_VERSION</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>$MACOS_MIN_VERSION</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>Audicle serves your podcast feeds to other devices on your network.</string>
</dict>
</plist>
PLIST
plutil -lint "$APP/Contents/Info.plist"

cat > "$RES/BUILD_INFO" <<INFO
version=$APP_VERSION
commit=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)
min_macos=$MACOS_MIN_VERSION
python=$PBS_PYTHON_VERSION
INFO

note "minimum-OS gate"
check_macho_minos "$APP"

echo "built $APP ($APP_VERSION)"
