# Audicle TTS Wrapper

This FastAPI service wraps [Chatterbox](https://github.com/resemble-ai/chatterbox)
(Resemble AI's zero-shot voice cloning model) for narration synthesis. Audicle's
main app POSTs cleaned text chunks here and receives WAV file paths on a shared
volume.

## License notes

- **Code**: Audicle licenses this wrapper under MIT, matching the root application.
- **Model weights**: Chatterbox uses the MIT license. The wrapper downloads the
  weights from Hugging Face on first run; Audicle does not redistribute them.
- **Watermark**: every output includes Resemble's inaudible PerTh watermark.
  The library has no flag to disable it.

Personal self-hosted use is fine. Verify the model license before redistributing
generated audio commercially.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| POST | /generate | Synthesize a chunk. Body: `text` (1-4000 characters), `episode_id`, `chunk_index`, plus optional `slot` (1-5), `language`, `verify`, and the generation knobs below. Returns `{wav_path, duration_secs, sample_rate, transcript, inference_ms, verify_ms, rss_mb}`. |
| GET | /health/live | Liveness: `{ok, model_loaded}`. 503 until the model loads; ignores the reference voice. The compose healthcheck uses this. |
| GET | /health | Readiness: `ok`, `model_loaded`, `reference_loaded`, version, device, engine, Whisper state, `rss_mb`, and `restart_recommended`. 503 until a model and a voice are loaded. |
| POST | /select-voice | Switch the active voice to a slot. Body: `{slot}` (1-5). 404 if the slot is empty. |
| POST | /reload | Re-encode the resting voice (the lowest filled slot) into the speaker conditionals. |
| GET | /models | List the available TTS models and their languages. |
| POST | /select-model | Swap the loaded model. Body: `{model}` (`chatterbox` or `chatterbox-multilingual`). |
| POST | /transcribe | Transcribe a WAV under `{data_dir}/media` with faster-whisper. Body: `{wav_path}`. 503 when Whisper is disabled. |
| GET, PUT | /runtime-config | Read or replace the runtime overrides for the memory, Whisper, timeout, and logging settings. The app syncs these from Settings. |
| POST | /maintenance/restart | Restart the process between jobs. 503 while an inference is running. |

## Reference voices

Voices live in five slots; there is no separate `voice.wav`. The wrapper
conditions on `reference/voices/slot{1..5}.wav`, mounted from the host. It boots on its
lowest filled slot and switches per job via `/select-voice`. Manage slots via the
app's Settings UI or `POST /api/v1/reference/slots/{n}`; see
`backend/app/reference/README.md` for the clip spec and the authoritative version.

The wrapper starts without a voice: the model loads, `/health` returns
`reference_loaded=false`, and `/generate` returns 503 until a slot is uploaded. The
first job's `/select-voice` (or a `/reload`) then encodes it without a restart. Only a
model-load failure exits the process.

## Network

The wrapper listens on port 8000 by default (set `TTS_PORT` to change it). It is dual-stack (IPv6 plus IPv4) when the container
can bind `::`, and IPv4 only (`0.0.0.0`) otherwise. `listen.py` opens the socket
at startup, logs the address, and serves uvicorn on it.

## Local dev

On CUDA hosts, build the image directly, because compose pulls the published image and has no `build:` stanza:

```
docker build -t audicle-tts:dev -f tts-wrapper/Dockerfile tts-wrapper/
```

Then pin that tag in `docker-compose.yml` and run `docker compose up tts-wrapper`.
The GPU image is amd64-only and uses CUDA 12.6 wheels with Python 3.14. The host
driver must expose CUDA 12.6 or newer, or the container does not start. Use the
CPU image when that requirement cannot be met.

On CPU-only hosts (5-10x slower), build the CPU image:

```
docker build -t audicle-tts:cpu -f tts-wrapper/Dockerfile.cpu tts-wrapper/
```

Alternatively, skip the build and add `docker-compose.cpu.yml` to the compose command; it uses
the published `-cpu` image, sets `TTS_DEVICE=cpu`, and drops the GPU reservation.
For a local build, set `TTS_DEVICE=cpu` in `.env` and pin the image name.

## Model cache

The Chatterbox weights download on first run. `HF_HOME` and `TTS_HOME` default
to `/data/hf_cache` and `/data/tts_home`, so the weights persist on the mounted
`/data` volume and subsequent restarts load from disk instantly. These paths are
writable by the non-root container user (UID 1000). Throwaway compile caches (`NUMBA_CACHE_DIR`, `MPLCONFIGDIR`,
`XDG_CACHE_HOME`, `HOME`) point to `/tmp`.

## Tunable generation params

The generation knobs are not environment variables. The backend sends them on every
`/generate` request, so they are tuned live in the app's Settings page (or
`PUT /api/v1/settings`) without a wrapper restart. A request that omits a field
falls back to these defaults; out-of-range values return 422.

| Request field | Default | Allowed | Effect |
|---|---|---|---|
| `temperature` | 0.5 | >0 to 2.0 | Sampling temperature (lowered from Turbo's 0.8 to stabilize pronunciation). |
| `repetition_penalty` | 1.2 | 1.0-2.0 | Increase if words repeat or loop. |
| `top_p` | 0.95 | >0 to 1.0 | Nucleus sampling cap; a lower value is safer and less varied. |
| `top_k` | 1000 | 1-10000 | Top-k sampling cap; a lower value is safer and less varied. |
| `seed` | 1234 | 0 or more | Makes a chunk reproducible. 0 disables seeding. |
| `max_chars` | 300 | 100-2000 | Per-piece character cap; the wrapper splits each chunk into pieces below this and concatenates the audio. |

Exaggeration and CFG weight are not exposed: the Turbo model ignores both.
Exaggeration is pinned to 0.0 (neutral read) when the reference voice is encoded.

Structural environment variables are listed with defaults in
[TTS wrapper settings](../docs/environment-variables.md#tts-wrapper-settings). They are
`TTS_DEVICE`, `TTS_LANGUAGE`, `TTS_SAMPLE_RATE`, the `WHISPER_*` verification settings,
`TTS_MEMORY_SOFT_LIMIT_MB` and `TTS_MEMORY_HARD_LIMIT_MB`, `TTS_VRAM_LIMIT_PERCENT`, and
`TTS_IDLE_UNLOAD_SECONDS`. The memory limits are explained in
[the memory ladder](../docs/how-it-works.md#the-wrappers-memory-ladder).

`TTS_BIND_HOST` binds the wrapper to a single IP address rather than every interface; an empty value retains the default. `TTS_PORT` sets the listening port (1 to 65535, default 8000). Set `TTS_URL` on the app to match this port. `TTS_SERVICE_SECRET` requires the `X-Audicle-Service-Secret` header on every route except `/health/live`; an empty value disables the check.

## GPU pinning

For multi-GPU hosts, edit `docker-compose.yml`'s `tts-wrapper` service:

```yaml
deploy:
  resources:
    reservations:
      devices:
        - driver: nvidia
          device_ids: ['0']      # pin to GPU 0
          capabilities: [gpu]
```

If PCIe enumeration is unstable across reboots, pin by GPU UUID (`nvidia-smi -L`)
rather than index.
