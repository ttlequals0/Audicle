#!/usr/bin/env bash
# Builds a static LGPL ffmpeg + ffprobe (with libmp3lame) into $CACHE/prefix and checks what Audicle needs.
set -euo pipefail
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_mac_arm64
require_cmd clang make curl tar shasum otool

STAMP_FILE=$DEPS_PREFIX/.ffmpeg-stamp
STAMP=$(stamp_of "$MAC_DIR/build_ffmpeg.sh" "$MAC_DIR/versions.env")
if [ -x "$DEPS_PREFIX/bin/ffmpeg" ] && [ -x "$DEPS_PREFIX/bin/ffprobe" ] && stamp_is_current "$STAMP_FILE" "$STAMP"; then
  echo "ffmpeg up to date"; exit 0
fi

SRC=$CACHE/src
BUILD=$CACHE/build-ffmpeg
rm -rf "$BUILD" "$DEPS_PREFIX"
mkdir -p "$SRC" "$BUILD" "$DEPS_PREFIX/LICENSES"

fetch_verified "https://downloads.sourceforge.net/project/lame/lame/$LAME_VERSION/lame-$LAME_VERSION.tar.gz" \
  "$LAME_SHA256" "$SRC/lame-$LAME_VERSION.tar.gz" "LAME_SHA256"
fetch_verified "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" \
  "$FFMPEG_SHA256" "$SRC/ffmpeg-$FFMPEG_VERSION.tar.xz" "FFMPEG_SHA256"

tar -xzf "$SRC/lame-$LAME_VERSION.tar.gz" -C "$BUILD"
tar -xJf "$SRC/ffmpeg-$FFMPEG_VERSION.tar.xz" -C "$BUILD"

ARCH_FLAGS="-arch arm64 -mmacosx-version-min=$MACOS_MIN_VERSION"

cd "$BUILD/lame-$LAME_VERSION"
# The stale export list names a symbol the macOS linker cannot export.
sed '/lame_init_old/d' include/libmp3lame.sym > include/libmp3lame.sym.new
mv include/libmp3lame.sym.new include/libmp3lame.sym
./configure --prefix="$DEPS_PREFIX" --host=aarch64-apple-darwin --build=aarch64-apple-darwin \
  --disable-shared --enable-static --disable-frontend --disable-decoder --disable-gtktest --with-pic \
  CFLAGS="-O2 $ARCH_FLAGS" LDFLAGS="$ARCH_FLAGS"
make -j"$(ncpu)"
make install
cp COPYING "$DEPS_PREFIX/LICENSES/lame-COPYING"

# Audicle only reads and writes local files and pipes, so there is no network stack and no external
# library besides LAME. Native encoders and decoders (aac, flac, vorbis, opus, mp3) stay on by default.
cd "$BUILD/ffmpeg-$FFMPEG_VERSION"
./configure --prefix="$DEPS_PREFIX" --arch=arm64 --cc=clang \
  --disable-autodetect --disable-gpl --disable-nonfree --disable-version3 \
  --disable-shared --enable-static --enable-pic \
  --disable-doc --disable-debug --disable-ffplay --disable-avdevice --disable-network \
  --enable-libmp3lame --enable-zlib \
  --extra-cflags="-I$DEPS_PREFIX/include $ARCH_FLAGS" \
  --extra-ldflags="-L$DEPS_PREFIX/lib $ARCH_FLAGS"
make -j"$(ncpu)"
make install
cp COPYING.LGPLv2.1 "$DEPS_PREFIX/LICENSES/ffmpeg-COPYING.LGPLv2.1"

FF=$DEPS_PREFIX/bin/ffmpeg
FP=$DEPS_PREFIX/bin/ffprobe
[ -x "$FF" ] && [ -x "$FP" ] || die "ffmpeg or ffprobe was not built"

note "license"
VERSION_OUT=$("$FF" -hide_banner -version)
if grep -Eq -- '--enable-(gpl|nonfree|version3)' <<<"$VERSION_OUT"; then
  die "ffmpeg was configured with a GPL, version3 or nonfree flag"
fi
# The license text wraps across lines, so flatten it before matching.
LICENSE_OUT=$("$FF" -hide_banner -L | tr '\n' ' ')
grep -q 'GNU Lesser General Public License' <<<"$LICENSE_OUT" || die "ffmpeg -L does not report the LGPL"
if grep -Eq 'GNU General Public +License' <<<"$LICENSE_OUT"; then die "ffmpeg -L reports the GPL"; fi
echo "ffmpeg reports the LGPL"

# list_has LIST NAME: true when column 2 of LIST (comma-separated aliases allowed) names NAME.
list_has() {
  awk -v n="$2" '{ k = split($2, a, ","); for (i = 1; i <= k; i++) if (a[i] == n) f = 1 } END { exit !f }' <<<"$1"
}

# protocol_has LIST NAME: protocol listings hold one name per line.
protocol_has() {
  awk -v n="$2" '$1 == n { f = 1 } END { exit !f }' <<<"$1"
}

missing=0
require_all() {
  local kind=$1 list=$2 fn=$3 name
  shift 3
  for name in "$@"; do
    if ! "$fn" "$list" "$name"; then
      echo "ffmpeg lacks $kind $name" >&2
      missing=1
    fi
  done
}

note "features Audicle uses"
ENCODERS=$("$FF" -hide_banner -encoders)
DECODERS=$("$FF" -hide_banner -decoders)
MUXERS=$("$FF" -hide_banner -muxers)
DEMUXERS=$("$FF" -hide_banner -demuxers)
FILTERS=$("$FF" -hide_banner -filters)
PROTOCOLS=$("$FF" -hide_banner -protocols)
# backend/app/services/audio.py: MP3 encode (libmp3lame), WAV PCM, loudness chain.
# backend/app/services/m4b.py: AAC in an ipod (m4b) muxer, concat and ffmetadata inputs, copied cover art.
# Reference-voice and chime uploads (audio.py transcode_to_wav): mp3, m4a, flac, ogg, opus decoders.
require_all encoder "$ENCODERS" list_has libmp3lame aac pcm_s16le
require_all decoder "$DECODERS" list_has mp3float aac flac vorbis opus alac pcm_s16le pcm_s24le pcm_f32le mjpeg png
require_all muxer "$MUXERS" list_has mp3 wav ipod mov null
require_all demuxer "$DEMUXERS" list_has wav mp3 aac flac ogg matroska mov concat ffmetadata image2 jpeg_pipe png_pipe
require_all filter "$FILTERS" list_has agate afftdn acompressor loudnorm volume equalizer highpass alimiter aresample aformat anull
require_all protocol "$PROTOCOLS" protocol_has file pipe
[ "$missing" = 0 ] || die "the ffmpeg build lacks features Audicle uses (listed above)"
echo "all required encoders, decoders, muxers, demuxers, filters and protocols are present"

note "linkage"
for bin in ffmpeg ffprobe; do
  assert_system_libs_only "$DEPS_PREFIX/bin/$bin"
  if otool -L "$DEPS_PREFIX/bin/$bin" | tail -n +2 | grep -E '/opt/homebrew|/usr/local|/Users/'; then
    die "$bin has a load command into Homebrew or a user directory"
  fi
done
if [ -n "$(macho_minos "$FF")" ] && version_gt "$(macho_minos "$FF")" "$MACOS_MIN_VERSION"; then
  die "ffmpeg needs macOS $(macho_minos "$FF"), above $MACOS_MIN_VERSION"
fi

cat > "$DEPS_PREFIX/LICENSES/FFMPEG-NOTICE.txt" <<NOTICE
This bundle contains ffmpeg $FFMPEG_VERSION and ffprobe, built statically as LGPL version 2.1 or later,
with LAME $LAME_VERSION (libmp3lame, LGPL) linked in. Neither GPL nor nonfree components are enabled.
Source: https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz and
https://downloads.sourceforge.net/project/lame/lame/$LAME_VERSION/lame-$LAME_VERSION.tar.gz
The exact build recipe is packaging/macos/build_ffmpeg.sh in the Audicle repository. To replace the
binaries, substitute Contents/Resources/bin/ffmpeg and ffprobe and sign the app again.
NOTICE

write_stamp "$STAMP_FILE" "$STAMP"
echo "built ffmpeg $FFMPEG_VERSION into $DEPS_PREFIX"
