# Reference voices (slots)

The Chatterbox wrapper conditions on a short voice sample to color every synthesis
call. Voices live in five fixed slots, not a single `voice.wav`:

- On disk: `backend/app/reference/voices/slot{1..5}.wav`.
- The container bind-mounts the `reference/` directory into the wrapper, which conditions on
  its lowest filled slot at boot and switches per job via `/select-voice`.
- At least one slot must remain loaded. The API rejects (409) clearing the last one,
  and submit and upload are rejected (400) when every slot is empty (not applied with a
  remote TTS backend, which manages voices).

On upgrade from an older installation, migration 018 copies a committed `reference/voice.wav`
into slot 1 on first boot (a copy, so a rollback still finds the old file).

## Adding a voice

Use the "Voices" section under Settings > Voice (recommended): upload a clip to a slot, give it a
label, and audition it against sample text. Uploads accept WAV, MP3, M4A, FLAC, or OGG; the
backend transcodes any non-WAV file with ffmpeg.

Alternatively, upload directly (this requires the session cookie and `X-CSRF-Token` header if a
password is set):

```bash
curl -X POST "$BASE/api/v1/reference/slots/1" \
  -F "voice=@voice.wav" -F "label=Morgan"
```

## Clip spec

| Property | Recommended | Hard limits (enforced on upload) |
|---|---|---|
| Format | WAV (PCM, 16-bit) | any of WAV, MP3, M4A, FLAC, or OGG; non-WAV is transcoded to mono 24 kHz WAV |
| Channels | mono (stereo WAVs are stored as-is; only non-WAV uploads are mixed down) | n/a |
| Sample rate | 24 kHz (WAV rates are not range-checked; only non-WAV uploads are resampled) | n/a |
| Duration | 8-12 seconds | 3-60 seconds |
| Loudness | -20 to -16 LUFS | n/a |
| Content | clean speech, no background music, no silence padding | n/a |
| Size | ~250 kB - 1 MB | <= 5 MB (upload and the resulting WAV) |

## How to source one

The following are three reasonable paths:

1. Record yourself: make a phone voice memo in a quiet room, then trim it with
   `ffmpeg -i raw.m4a -ac 1 -ar 24000 -ss 3 -to 13 -acodec pcm_s16le voice.wav`.
   Read a few sentences with neutral cadence; the wrapper picks up your prosody more
   than your vocabulary.
2. Reuse a Creative Commons voice from the LibriVox, LJSpeech, or VCTK corpora.
   Verify that the license allows derivative work (LJSpeech and VCTK are CC0 or CC BY 4.0).
3. Synthesize one from a paid voice provider that you have rights to. Do not use a
   celebrity voice that you do not own; the model readily reproduces it.

## License note

Chatterbox licensing and the output watermark are covered in the
[TTS wrapper README](../../../tts-wrapper/README.md#license-notes).

## Verifying

```bash
ffprobe -hide_banner voice.wav
# Expect: pcm_s16le, mono, 24000 Hz, ~10s
```
