# Changelog

All notable changes to Resonance — Industrial Spectrogram Audio Player are documented here.

---

## [Unreleased] — 2026-12-01

### Bug Fixes

#### `industrial_spectrogram_audio_player.html`

- **readEntries pagination** — Dropping a folder with more than 100 audio files silently truncated
  the playlist at 100 entries. The FileSystem API's `readEntries` returns at most 100 entries per
  call; `readBatch` now loops until the API returns an empty batch, collecting every file.

- **`window.onload` overwrite** — `window.onload = () => { ... }` clobbered any handler set
  earlier. Changed to `window.addEventListener('load', ...)`.

- **Scrubber `pointercancel` listener leak** — The inner `pointermove`/`pointerup` handlers
  registered inside the scrubber's `pointerdown` callback were only removed on `pointerup`. An
  interrupted gesture (phone call, palm rejection, browser tab switch) left them permanently
  attached. A matching `pointercancel` listener now runs the same cleanup.

- **`formatAxisTime` 60-second overflow** — When the view span was under 10 seconds, axis tick
  labels used `rem.toFixed(1)`. Values near 59.95 s rounded up to `"60.0"`, producing labels like
  `"1:60.0"` instead of `"2:00.0"`. The rounded string is now checked; if it reaches 60 the
  minute is incremented and seconds reset.

- **Wasteful `OfflineAudioContext` in demo synthesis** — `synthesizeDemoTrack` created a full
  `OfflineAudioContext(2, 1, sampleRate)` solely to call `createBuffer`. Replaced with
  `new AudioBuffer({ numberOfChannels: 2, length, sampleRate })`.

#### `resonance_player_host_server.py`

- **Wrong default `--html` filename** — The argparse default was `spectrogram_player.html`; the
  actual file is `industrial_spectrogram_audio_player.html`. Running the server without `--html`
  always exited with a "file not found" error. Default and error message both corrected.

- **HTTP Range suffix-range parsing** — `bytes=-N` (last N bytes) matched the `if g_end:` branch
  before the `elif`, setting `end = N` instead of `start = file_size - N`. The `elif` was dead
  code. Logic restructured: `if g_start` handles normal and open-ended ranges; `elif g_end` handles
  suffix ranges correctly.

- **Missing `do_HEAD` handler** — Browsers and HTTP clients commonly send `HEAD` before streaming
  audio. Without a handler, the server returned `501 Not Implemented`. `do_HEAD` now covers the
  player HTML endpoint and all `/api/audio/<index>` endpoints.

- **Noisy Windows keep-alive `ConnectionResetError` spam** — On Windows, the browser drops
  persistent HTTP/1.1 keep-alive connections after a request completes, causing the server to
  print a full traceback for every tab load (`WinError 10054`). `PlayerHTTPServer.handle_error`
  now silently discards `ConnectionResetError` and `BrokenPipeError`; all other errors still
  print normally.

### Improvements

#### `industrial_spectrogram_audio_player.html`

- **Arrow-key track navigation** — `ArrowLeft` triggers *Previous*, `ArrowRight` triggers *Next*,
  both with the matching transport button flash. Keys are ignored when focus is on an input,
  textarea, or button element.

- **Large-file streaming (≥ 200 MB)** — Files at or above 200 MB now use a streaming
  playback path (`MediaElementAudioSourceNode` via a hidden `<audio>` element) instead of
  reading the entire file into RAM. A background Web Worker decodes only the visible viewport
  of the file for spectrogram display, posting results back as the user pans/zooms. WAV files
  are decoded directly from raw PCM bytes (no `decodeAudioData`); MP3, FLAC, and OGG files
  use overlapping 2 MB chunks decoded via `OfflineAudioContext`. The denoiser AudioWorklet,
  speed slider, bandpass filter, scrubber seek, and all transport controls work identically on
  both paths. The small-path gains a try/catch fallback that activates the streaming path
  automatically if `decodeAudioData` fails on any file, regardless of size.

- **Slider 3 — Playback Speed fader** — Third vertical fader added to the fader rack. Maps the
  range 0.50× (bottom) to 2.00× (top) via an exponential curve (`2^(norm×2−1)`) so each half of
  the fader doubles or halves speed with a musically natural feel. Centre position (default) snaps
  to exactly 1× normal with a 2.5% dead zone. Changes take effect in real time by re-anchoring the
  `playbackStartOffset`/`playbackStartCtxTime` reference before updating `AudioBufferSourceNode
  .playbackRate`, keeping the timecode display accurate without restarting the audio source. The
  spectral denoiser (AudioWorklet) is unaffected — it processes whatever audio frames arrive
  regardless of rate. Speed label turns green (faster) or amber (slower); double-click resets to
  1×.
