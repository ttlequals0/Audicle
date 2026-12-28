# shellcheck shell=bash
# Shared helpers, sourced by the other scripts in this directory. Written for the bash 3.2 that ships with macOS.
# shellcheck disable=SC2034  # variables here are used by the scripts that source this file
MAC_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$MAC_DIR/../.." && pwd)
# shellcheck disable=SC1091
. "$MAC_DIR/versions.env"
PBS_PYTHON_MINOR=${PBS_PYTHON_VERSION%.*}
WHEEL_PLATFORM=macosx_${MACOS_MIN_VERSION//./_}_arm64
CACHE=${AUDICLE_MAC_CACHE:-$ROOT/dist/macos-cache}
DEPS_PREFIX=$CACHE/prefix
APP_VERSION=$(tr -d '[:space:]' < "$ROOT/VERSION")
APP_NAME=Audicle
APP=$ROOT/dist/$APP_NAME.app
RES=$APP/Contents/Resources
BUNDLE_ID=${BUNDLE_ID:-com.audicle.app}

# Every compile and every uv/pip install in the build targets the minimum OS.
export MACOSX_DEPLOYMENT_TARGET=$MACOS_MIN_VERSION

die() { echo "error: $*" >&2; exit 1; }

note() { echo "== $*"; }

require_mac_arm64() {
  [ "$(uname -s)-$(uname -m)" = "Darwin-arm64" ] || die "this step runs on an Apple silicon Mac (found $(uname -s)-$(uname -m))"
}

require_cmd() {
  local c
  for c in "$@"; do
    command -v "$c" >/dev/null 2>&1 || die "missing command: $c (see the prerequisites in packaging/macos/README.md)"
  done
}

# version_gt A B: true when A is a strictly newer dotted version than B.
version_gt() {
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n 1)" = "$1" ]
}

# require_uv: uv at or above UV_MIN_VERSION (older uv rewrites or rejects the lockfile revision).
require_uv() {
  require_cmd uv
  local have
  have=$(uv --version | awk '{print $2}')
  if version_gt "$UV_MIN_VERSION" "$have"; then
    die "uv $have is older than $UV_MIN_VERSION; install a newer uv (for example: brew upgrade uv)"
  fi
}

# export_locks PYTHON OUTDIR: writes backend.txt, wrapper.txt and render.txt, the hashed exports of the three repo
# lockfiles. torch and torchaudio come from requirements-macos.txt instead.
export_locks() {
  local py=$1 out=$2
  (cd "$ROOT" && uv export --locked --no-dev --no-emit-project --python "$py" \
    --no-emit-package torch --output-file "$out/backend.txt" >/dev/null)
  (cd "$ROOT/tts-wrapper" && uv export --locked --no-dev --extra chatterbox --extra whisper --no-emit-project \
    --python "$py" --no-emit-package torch --no-emit-package torchaudio --output-file "$out/wrapper.txt" >/dev/null)
  (cd "$ROOT/render" && uv export --locked --no-dev --extra render --no-emit-project --python "$py" \
    --output-file "$out/render.txt" >/dev/null)
}

require_version_file() {
  case "$APP_VERSION" in
    [0-9]*.[0-9]*.[0-9]*) ;;
    *) die "VERSION at the repo root does not hold a dotted version (read '$APP_VERSION')" ;;
  esac
}

sha256_of() { shasum -a 256 "$1" | cut -d' ' -f1; }

# fetch_verified URL SHA256 DEST LABEL: cached download that must match a non-empty checksum.
fetch_verified() {
  local url=$1 sum=$2 dest=$3 label=${4:-$3}
  [ -n "$sum" ] || die "no checksum set for $label in packaging/macos/versions.env (run packaging/macos/checksums.sh, review the output, then paste it in)"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(sha256_of "$dest")" = "$sum" ]; then return 0; fi
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o "$dest.part" "$url"
  if [ "$(sha256_of "$dest.part")" != "$sum" ]; then
    rm -f "$dest.part"
    die "checksum mismatch for $label ($url)"
  fi
  mv "$dest.part" "$dest"
}

# stamp_of FILE...: hash of the build inputs, used to skip an up-to-date build.
stamp_of() { cat "$@" | shasum -a 256 | cut -d' ' -f1; }

# stamp_is_current STAMP_FILE STAMP: true when the file holds exactly STAMP.
stamp_is_current() { [ "$(cat "$1" 2>/dev/null)" = "$2" ]; }

write_stamp() { echo "$2" > "$1"; }

# assert_system_libs_only FILE [EXTRA_ALLOWED_REGEX]: dies if FILE links anything outside the OS.
assert_system_libs_only() {
  local allowed='/usr/lib/|/System/Library/'
  [ -z "${2:-}" ] || allowed="$allowed|$2"
  if otool -L "$1" | tail -n +2 | grep -Ev "^[[:space:]]+($allowed)"; then
    die "$1 links a non-system library"
  fi
}

# macho_files DIR: NUL-separated list of Mach-O regular files under DIR.
# Candidates are libraries, bundles and anything with an execute bit; file(1) then confirms.
macho_files() {
  find "$1" -type f \( -name '*.so' -o -name '*.dylib' -o -name '*.bundle' \
      -o -perm -u=x -o -perm -g=x -o -perm -o=x \) -print0 |
    while IFS= read -r -d '' f; do
      case "$(file -b "$f")" in *Mach-O*) printf '%s\0' "$f" ;; esac
    done
}

# macho_minos FILE: highest minimum macOS version in FILE's arm64 slice, or nothing.
macho_minos() {
  otool -arch arm64 -l "$1" 2>/dev/null | awk '
    /^[[:space:]]*cmd LC_BUILD_VERSION/ {b=1; next}
    /^[[:space:]]*cmd LC_VERSION_MIN_MACOSX/ {m=1; next}
    b && $1 == "minos" {print $2; b=0}
    m && $1 == "version" {print $2; m=0}' | sort -V | tail -n 1
}

# check_macho_minos DIR: dies when any Mach-O under DIR needs a macOS newer than MACOS_MIN_VERSION.
check_macho_minos() {
  local dir=$1 f minos bad=0 count=0
  while IFS= read -r -d '' f; do
    count=$((count + 1))
    minos=$(macho_minos "$f")
    if [ -n "$minos" ] && version_gt "$minos" "$MACOS_MIN_VERSION"; then
      echo "requires macOS $minos: ${f#"$dir"/}" >&2
      bad=1
    fi
  done < <(macho_files "$dir")
  [ "$count" -gt 0 ] || die "no Mach-O files found under $dir"
  [ "$bad" = 0 ] || die "binaries above need a macOS newer than $MACOS_MIN_VERSION (see the list above); the app promises macOS $MACOS_MIN_VERSION or later"
  echo "minimum-OS check: $count Mach-O files, none above macOS $MACOS_MIN_VERSION"
}

ncpu() { sysctl -n hw.ncpu; }
