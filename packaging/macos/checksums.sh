#!/usr/bin/env bash
# Prints checksum lines for versions.env. It never edits the file: read the output, then paste it.
# Usage: checksums.sh pbs      the python-build-standalone archive, from the release's own SHA256SUMS
#        checksums.sh ffmpeg   the ffmpeg and LAME tarballs, hashed after download
set -euo pipefail
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd curl shasum awk

PBS_FILE=cpython-$PBS_PYTHON_VERSION+$PBS_TAG-aarch64-apple-darwin-install_only.tar.gz

case "${1:-}" in
  pbs)
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    curl -fsSL --retry 5 -o "$TMP/SHA256SUMS" \
      "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/SHA256SUMS"
    SUM=$(awk -v f="$PBS_FILE" '$2 == f { print $1 }' "$TMP/SHA256SUMS")
    [ -n "$SUM" ] || die "$PBS_FILE is not listed in the SHA256SUMS of release $PBS_TAG"
    echo "# $PBS_FILE, from the release SHA256SUMS"
    echo "PBS_SHA256=$SUM"
    ;;
  ffmpeg)
    TMP=$(mktemp -d)
    trap 'rm -rf "$TMP"' EXIT
    curl -fsSL --retry 5 -o "$TMP/ffmpeg.tar.xz" "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz"
    curl -fsSL --retry 5 -L -o "$TMP/lame.tar.gz" \
      "https://downloads.sourceforge.net/project/lame/lame/$LAME_VERSION/lame-$LAME_VERSION.tar.gz"
    echo "# hashed after download; for ffmpeg also check the .asc signature if you have the release key"
    echo "FFMPEG_SHA256=$(sha256_of "$TMP/ffmpeg.tar.xz")"
    echo "LAME_SHA256=$(sha256_of "$TMP/lame.tar.gz")"
    ;;
  *)
    die "usage: checksums.sh pbs|ffmpeg"
    ;;
esac
