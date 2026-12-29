#!/usr/bin/env bash
# Checks a built bundle the way the launcher runs it. Usage: smoke_test.sh [path/to/Audicle.app]
#   SMOKE_NO_GPU=1       skip the MPS and MLX tensor checks (a Mac VM with no GPU)
#   SMOKE_SKIP_TTS=1     do not start the TTS wrapper (it loads the MLX model; the first run downloads gigabytes)
#   The render service starts with its browser cache in the temp folder; the browser is never downloaded.
#   SMOKE_REFERENCE_WAV  path to a reference voice (WAV, a few seconds of clean speech); enables the /generate call
#   SMOKE_HF_HOME        Hugging Face cache to use; default is the real ~/.cache/huggingface, so the model is kept
set -euo pipefail
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_mac_arm64
require_cmd curl otool codesign openssl lsof
REAL_HOME=$HOME

APP_PATH=${1:-$APP}
R=$APP_PATH/Contents/Resources
PY=$R/python/bin/python$PBS_PYTHON_MINOR
[ -x "$PY" ] || die "no bundle at $APP_PATH"

TMP=$(mktemp -d)
PIDS=
HOLDERS=$TMP/holders.pids
stop_holders() {
  local p
  [ -f "$HOLDERS" ] || return 0
  while read -r p; do kill "$p" 2>/dev/null || true; done < "$HOLDERS"
  : > "$HOLDERS"  # a second call must not signal a reused pid
}
cleanup() {
  local p
  stop_holders
  for p in $PIDS; do
    if kill -0 "$p" 2>/dev/null; then kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; fi
  done
  rm -rf "$TMP"
}
trap cleanup EXIT
trap 'exit 130' INT TERM  # so the EXIT trap also runs on Ctrl-C
touch "$TMP/marker"
# The fpgen model files are dated in 2038 on purpose, so they are always newer than the marker.
find "$APP_PATH" -type f -newer "$TMP/marker" -print | sort > "$TMP/future"
while IFS= read -r f; do cksum "$f"; done < "$TMP/future" > "$TMP/future.sums"
sleep 1

note "bundle shape"
for p in Info.plist MacOS/$APP_NAME Frameworks Resources/server.env Resources/bin/ffmpeg Resources/bin/ffprobe \
         Resources/app/app/main.py Resources/app/static/ui/index.html Resources/app/VERSION \
         Resources/tts-wrapper/main.py Resources/tts-wrapper/listen.py Resources/tts-wrapper/mlx_engine.py \
         Resources/render/main.py Resources/render/listen.py Resources/render/camoufox_renderer.py \
         Resources/python/lib/python$PBS_PYTHON_MINOR/site-packages/playwright/driver/node \
         Resources/parent_guard.py Resources/python/bin/python$PBS_PYTHON_MINOR Resources/licenses/FFMPEG-NOTICE.txt; do
  [ -e "$APP_PATH/Contents/$p" ] || die "bundle lacks Contents/$p"
done
PLIST=$APP_PATH/Contents/Info.plist
[ "$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$PLIST")" = "$MACOS_MIN_VERSION" ] \
  || die "LSMinimumSystemVersion is not $MACOS_MIN_VERSION"
[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$PLIST")" = "$APP_VERSION" ] \
  || die "CFBundleShortVersionString does not match VERSION ($APP_VERSION)"
[ "$(tr -d '[:space:]' < "$R/app/VERSION")" = "$APP_VERSION" ] || die "bundled VERSION does not match the repo VERSION"
PREFIX=$("$PY" -I -c 'import sys; print(sys.prefix)')
case "$PREFIX" in "$R"/python*) ;; *) die "python resolved its prefix outside the bundle: $PREFIX" ;; esac
echo "version $APP_VERSION, minimum macOS $MACOS_MIN_VERSION, python prefix inside the bundle"

note "signature"
if codesign --verify --deep --strict "$APP_PATH" 2>"$TMP/codesign.err"; then
  echo "codesign verify ok"
else
  cat "$TMP/codesign.err" >&2
  die "the bundle is not validly signed (run sign_and_package.sh first, ad-hoc is enough)"
fi

note "load commands and minimum OS"
bad=0
while IFS= read -r -d '' f; do
  # Load commands are indented; the per-architecture file headers are not.
  if otool -L "$f" 2>/dev/null | grep -E '^[[:space:]]+(/opt/homebrew|/usr/local|/Users/|/Library/Frameworks)'; then
    echo "  in ${f#"$APP_PATH"/}" >&2
    bad=1
  fi
done < <(macho_files "$APP_PATH")
[ "$bad" = 0 ] || die "bundled binaries reference paths outside the bundle and the system"
echo "no load command points at Homebrew, /usr/local or a user directory"
check_macho_minos "$APP_PATH"

# The environment the launcher builds: static defaults, then per-launch values.
SUPPORT=$TMP/support
mkdir -p "$SUPPORT" "$TMP/home"
set -a
# shellcheck disable=SC1091
. "$R/server.env"
set +a
export HOME=$TMP/home
export PATH=$R/bin:/usr/bin:/bin:/usr/sbin:/sbin
export DATA_DIR=$SUPPORT/data REFERENCE_DIR=$SUPPORT/reference PROMPTS_DIR=$SUPPORT/prompts CORRECTIONS_DIR=$SUPPORT/corrections
[ "${TTS_DEVICE:-}" = mlx ] || die "server.env sets TTS_DEVICE=${TTS_DEVICE:-<unset>}, expected mlx"
# Three free loopback ports, picked together so they differ; the listen modules read APP_PORT, TTS_PORT and RENDER_PORT.
read -r APP_PORT TTS_PORT RENDER_PORT < <("$PY" -I -c '
import socket
socks = [socket.socket() for _ in range(3)]
for s in socks:
    s.bind(("127.0.0.1", 0))
print(*(s.getsockname()[1] for s in socks))')
export APP_PORT TTS_PORT RENDER_PORT
export APP_BIND_HOST=127.0.0.1 TTS_BIND_HOST=127.0.0.1 RENDER_BIND_HOST=127.0.0.1 BASE_URL="http://127.0.0.1:$APP_PORT"
AUDICLE_APP_LAUNCHER_SECRET=$(openssl rand -hex 16)
TTS_SERVICE_SECRET=$(openssl rand -hex 16)
RENDER_SERVICE_SECRET=$(openssl rand -hex 16)
export AUDICLE_APP_LAUNCHER_SECRET TTS_SERVICE_SECRET RENDER_SERVICE_SECRET
export RENDER_URL="http://127.0.0.1:$RENDER_PORT" RENDER_HEADLESS=true RENDER_EGRESS_FILTER=true
export TTS_URL="http://127.0.0.1:$TTS_PORT" TTS_REFERENCE_PATH=$SUPPORT/reference/voice.wav
# The launcher passes the real HOME, so the model lands in the real Hugging Face cache; keep that here.
export HF_HOME=${SMOKE_HF_HOME:-$REAL_HOME/.cache/huggingface}
export XDG_CACHE_HOME=$SUPPORT/cache NUMBA_CACHE_DIR=$SUPPORT/numba MPLCONFIGDIR=$SUPPORT/mpl
mkdir -p "$SUPPORT/reference"
if [ -n "${SMOKE_REFERENCE_WAV:-}" ]; then
  [ -f "$SMOKE_REFERENCE_WAV" ] || die "SMOKE_REFERENCE_WAV=$SMOKE_REFERENCE_WAV does not exist"
  cp "$SMOKE_REFERENCE_WAV" "$TTS_REFERENCE_PATH"
  # The wrapper reads only voice slots at boot. The web process migrates voice.wav into slot 1 at startup, and a
  # wrapper that finished loading first answered /generate with 503.
  mkdir -p "$SUPPORT/reference/voices"
  cp "$SMOKE_REFERENCE_WAV" "$SUPPORT/reference/voices/slot1.wav"
fi

note "ffmpeg: license and Audicle's own commands"
"$R/bin/ffmpeg" -hide_banner -version | sed -n 1,2p
"$R/bin/ffprobe" -hide_banner -version | sed -n 1p
FF_LICENSE=$("$R/bin/ffmpeg" -hide_banner -L | tr '\n' ' ')
grep -q 'GNU Lesser General Public License' <<<"$FF_LICENSE" || die "bundled ffmpeg is not LGPL"
FF_VERSION=$("$R/bin/ffmpeg" -hide_banner -version)
if grep -Eq -- '--enable-(gpl|nonfree|version3)' <<<"$FF_VERSION"; then die "bundled ffmpeg was built with a GPL flag"; fi
"$PY" -I - "$TMP/tone.wav" "$TMP/cover.jpg" <<'PY'
import math, struct, sys, wave
from PIL import Image
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * (200 + (i // 2000) % 7 * 40) * i / 24000))) for i in range(24000 * 8)))
Image.new("RGB", (64, 64), (200, 30, 30)).save(sys.argv[2])
PY
# The filter chain from backend/app/services/audio.py (_PRE_LOUDNORM_FILTERS, the two-pass gain form, _POST_LOUDNORM_FILTERS).
PRE="agate=threshold=-25dB:ratio=1.4:attack=10:release=250,afftdn=nf=-70,acompressor=threshold=-20dB:ratio=2:attack=80:release=200:makeup=1dB"
POST="equalizer=f=150:t=q:w=2:g=1,equalizer=f=250:t=q:w=2:g=-3,equalizer=f=3000:t=q:w=2:g=2,equalizer=f=5500:t=q:w=2:g=-4,equalizer=f=9000:t=q:w=2:g=-2,highpass=f=63"
"$R/bin/ffmpeg" -hide_banner -nostdin -i "$TMP/tone.wav" -af "$PRE,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json" -f null - 2>"$TMP/loudnorm.txt" \
  || { tail -n 20 "$TMP/loudnorm.txt" >&2; die "loudnorm measurement pass failed"; }
grep -q '"input_i"' "$TMP/loudnorm.txt" || die "loudnorm printed no measurement"
"$R/bin/ffmpeg" -hide_banner -loglevel error -nostdin -y -i "$TMP/tone.wav" \
  -af "$PRE,volume=1.50dB,$POST,alimiter=limit=0.841395:attack=2:release=25:level=false" \
  -c:a libmp3lame -b:a 96k -ar 44100 -ac 2 "$TMP/ep.mp3"
printf ";FFMETADATA1\ntitle=Test\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=4000\ntitle=One\n" > "$TMP/meta.txt"
printf "file '%s'\nfile '%s'\n" "$TMP/ep.mp3" "$TMP/ep.mp3" > "$TMP/list.txt"
"$R/bin/ffmpeg" -hide_banner -loglevel error -nostdin -y -f concat -safe 0 -i "$TMP/list.txt" -i "$TMP/meta.txt" -i "$TMP/cover.jpg" \
  -map 0:a -map_metadata 1 -map_chapters 1 -map 2:v -c:v copy -disposition:v:0 attached_pic \
  -c:a aac -ac 1 -b:a 64k -movflags +faststart -f ipod "$TMP/book.m4b"
DUR=$("$R/bin/ffprobe" -v error -show_entries format=duration -of default=nw=1:nk=1 "$TMP/book.m4b")
awk -v d="$DUR" 'BEGIN { exit !(d > 15 && d < 17) }' || die "the m4b duration is $DUR s, expected about 16 s"
"$R/bin/ffmpeg" -hide_banner -loglevel error -nostdin -y -protocol_whitelist file,pipe -i "$TMP/book.m4b" -t 3 -ac 1 -ar 24000 \
  -c:a pcm_s16le -f wav "$TMP/decoded.wav"
echo "mp3 encode, loudnorm, m4b with chapters and cover, and upload decode all worked (m4b $DUR s)"

note "python stack"
(cd "$R/app" && "$PY" -B -c "import app.main, app.worker, soundfile, torch; print('backend imports ok')")
(cd "$R/tts-wrapper" && "$PY" -B -c "import main, chatterbox_engine, mlx_engine, mlx.core, mlx_audio, perth; assert perth.PerthImplicitWatermarker is not None; print('wrapper imports ok')")
if [ "${SMOKE_NO_GPU:-0}" = 1 ]; then
  echo "SMOKE_NO_GPU=1: skipping the MPS and MLX tensor checks"
else
  "$PY" -B -I - <<'PY' || die "the GPU checks failed (set SMOKE_NO_GPU=1 only on a Mac without a GPU)"
import mlx.core as mx
import torch

assert torch.backends.mps.is_available(), "torch MPS is not available"
x = torch.ones(512, 512, device="mps")
want = 512.0 * 512 * 512
assert abs(float((x @ x).sum().cpu()) - want) < 1e-3 * want, "MPS matmul gave a wrong result"
assert mx.default_device().type == mx.DeviceType.gpu, "MLX has no GPU device"
y = mx.ones((512, 512))
assert abs(float((y @ y).sum().item()) - want) < 1e-3 * want, "MLX matmul gave a wrong result"
print("torch MPS and MLX Metal ok")
PY
fi

for port in "$APP_PORT" "$TTS_PORT" "$RENDER_PORT"; do
  # lsof exits 0 and prints when something already listens.
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then die "port $port is in use; rerun to pick other ports"; fi
done

# assert_alive PID LOG MESSAGE: dies with the log tail when PID is gone.
assert_alive() {
  kill -0 "$1" 2>/dev/null || { tail -n 40 "$2" >&2; die "$3"; }
}

wait_healthy() {
  local url=$1 pid=$2 log=$3 limit=$4 deadline=$((SECONDS + $4))
  until curl -fsS -o /dev/null "$url"; do
    assert_alive "$pid" "$log" "process exited before $url answered"
    if [ "$SECONDS" -ge "$deadline" ]; then tail -n 40 "$log" >&2; die "$url did not answer within $limit s"; fi
    sleep 2
  done
}

# Same order as the launcher: wrapper, render, then web, then worker, all running together. Each child runs through
# parent_guard.py with its own anonymous stdin pipe, as in ProcessPlan. A sleeping holder has the write end, so
# stop_holders gives every child end of file. No named FIFO: macOS missed its end of file for a waiting reader.
GUARD=$R/parent_guard.py
: > "$HOLDERS"
start() { # start NAME DIR ARGS...
  local name=$1 dir=$2 want
  shift 2
  want=$(($(wc -l < "$HOLDERS") + 1))
  # shellcheck disable=SC2016  # $$ and $0 belong to the holder's shell
  (cd "$dir" && exec "$PY" "$GUARD" "$@") < <(sh -c 'echo $$ >> "$0"; exec sleep 86400' "$HOLDERS") \
    > "$TMP/$name.log" 2>&1 &
  STARTED_PID=$!
  # The holder writes its pid itself; wait for it so stop_holders cannot miss it.
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ "$(wc -l < "$HOLDERS")" -ge "$want" ] && break
    sleep 0.5
  done
  PIDS="$PIDS $STARTED_PID"
}

if [ "${SMOKE_SKIP_TTS:-0}" = 1 ]; then
  echo "SMOKE_SKIP_TTS=1: TTS wrapper not started"
else
  note "tts wrapper on 127.0.0.1:$TTS_PORT (loads the MLX model; the first run downloads it)"
  start tts "$R/tts-wrapper" listen.py
  TTS_PID=$STARTED_PID
fi

note "render service on 127.0.0.1:$RENDER_PORT (starts no browser until a render is requested)"
start render "$R/render" listen.py
RENDER_PID=$STARTED_PID

note "web process and worker on 127.0.0.1:$APP_PORT"
start web "$R/app" app.listen
WEB_PID=$STARTED_PID
start worker "$R/app" app.worker
WORKER_PID=$STARTED_PID
wait_healthy "http://127.0.0.1:$APP_PORT/health/live" "$WEB_PID" "$TMP/web.log" 120
curl -fsS "http://127.0.0.1:$APP_PORT/health/ready" >/dev/null || die "/health/ready failed"
INDEX=$(curl -fsS "http://127.0.0.1:$APP_PORT/")
grep -qi '<div id="root"' <<<"$INDEX" || die "the web UI is not served at /"
sleep 3
assert_alive "$WORKER_PID" "$TMP/worker.log" "the worker exited"
echo "web /health/live, /health/ready and the UI answered; worker still running"

wait_healthy "http://127.0.0.1:$RENDER_PORT/health/live" "$RENDER_PID" "$TMP/render.log" 120
# Without the secret every route but /health/live answers 401; POST /render never reaches the browser.
RENDER_CODE=$(curl -sS -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/"}' "http://127.0.0.1:$RENDER_PORT/render")
[ "$RENDER_CODE" = 401 ] || { tail -n 40 "$TMP/render.log" >&2; die "POST /render without the secret answered $RENDER_CODE, expected 401"; }
assert_alive "$RENDER_PID" "$TMP/render.log" "the render service exited"
echo "render /health/live answered; POST /render without the secret returned 401"

if [ "${SMOKE_SKIP_TTS:-0}" != 1 ]; then
  wait_healthy "http://127.0.0.1:$TTS_PORT/health/live" "$TTS_PID" "$TMP/tts.log" 3600
  echo "wrapper /health/live answered"
  # /health needs the secret and answers 503 until a reference voice is loaded, so read the body without -f.
  curl -sS -H "X-Audicle-Service-Secret: $TTS_SERVICE_SECRET" "http://127.0.0.1:$TTS_PORT/health" > "$TMP/tts-health.json"
  "$PY" -I -c 'import json, sys; d = json.load(open(sys.argv[1])); assert d.get("device") == "mlx", d; print("wrapper /health device:", d["device"], "engine:", d.get("engine"))' \
    "$TMP/tts-health.json" || { cat "$TMP/tts-health.json" >&2; die "wrapper /health does not report device mlx"; }
  if [ -f "$TTS_REFERENCE_PATH" ]; then
    curl -fsS -H "X-Audicle-Service-Secret: $TTS_SERVICE_SECRET" -H 'Content-Type: application/json' \
      -d '{"text":"This is a short test of the speech engine.","episode_id":"smoke","chunk_index":0}' \
      "http://127.0.0.1:$TTS_PORT/generate" > "$TMP/generate.json" || { tail -n 40 "$TMP/tts.log" >&2; die "/generate failed"; }
    "$PY" -I -c 'import json, sys; d = json.load(open(sys.argv[1])); assert d["duration_secs"] > 0.5 and d["sample_rate"] > 0, d; print("generate ok: %.2f s at %d Hz" % (d["duration_secs"], d["sample_rate"]))' \
      "$TMP/generate.json" || { cat "$TMP/generate.json" >&2; die "/generate returned an unusable result"; }
  else
    echo "no reference voice: /generate skipped (set SMOKE_REFERENCE_WAV to a WAV of a few seconds of clean speech to run it)"
  fi
fi

# Closing the write ends must stop every child through the guard, as the launcher's exit does.
stop_holders
for _ in 1 2 3 4 5 6 7 8 9 10; do
  STILL=
  for pid in $PIDS; do
    if kill -0 "$pid" 2>/dev/null; then STILL="$STILL $pid"; fi
  done
  [ -z "$STILL" ] && break
  sleep 1
done
if [ -n "$STILL" ]; then
  # Evidence first: what survived and what its stdin is.
  for pid in $STILL; do
    ps -o pid=,stat=,etime=,command= -p "$pid" >&2 || true
    lsof -a -p "$pid" -d 0 >&2 || true
  done
  # The web log has the temporary setup token (setup_token.announce_generated_token) and the host name
  # (app_starting); leave both out of shared output.
  tail -n 20 "$TMP"/*.log | grep -viE 'token|app_starting' >&2 || true
  die "the guard did not stop the children within 10 s of the stdin pipe closing (still running:$STILL)"
fi
# shellcheck disable=SC2086  # PIDS is a space-separated list
wait $PIDS 2>/dev/null || true
PIDS=

note "bundle left untouched"
find "$APP_PATH" -newer "$TMP/marker" -print | sort > "$TMP/newer"
CHANGED=$(comm -13 "$TMP/future" "$TMP/newer" | head -n 10)
while IFS= read -r f; do cksum "$f"; done < "$TMP/future" > "$TMP/future.after"
cmp -s "$TMP/future.sums" "$TMP/future.after" || CHANGED="$CHANGED
$(diff "$TMP/future.sums" "$TMP/future.after" | head -n 10)"
[ -z "$CHANGED" ] || { echo "$CHANGED" >&2; die "files inside the bundle changed while the processes ran (bytecode or caches written into the bundle?)"; }
echo "smoke test passed"
