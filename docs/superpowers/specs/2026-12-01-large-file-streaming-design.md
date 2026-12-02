# Large-File Streaming — Design Spec

**Project:** Resonance — Industrial Spectrogram Audio Player  
**Date:** 2026-12-01  
**Status:** Approved for implementation planning

---

## Goal

Enable efficient loading and playback of audio files larger than 200 MB (including files over 2 GB) without crashing the browser tab, without loading the entire file into RAM, and without breaking any existing features (denoiser, speed slider, bandpass filter, spectrogram, transport controls, playlist navigation).

---

## Problem Statement

The current pipeline:

1. `fileObj.arrayBuffer()` — reads the entire encoded file into RAM
2. `audioCtx.decodeAudioData(arrayBuf)` — decodes the entire file into a `Float32Array`-backed `AudioBuffer`
3. `state.monoSamples` — stores a second full mono copy for FFT computation

For a 2 GB WAV file this causes a ~4 GB RAM peak. For a 2 GB MP3 at 128 kbps (~35 hours), the decoded PCM alone is ~48 GB — the tab crashes immediately. Files at or above ~200 MB regularly produce visible hangs, out-of-memory errors, or V8 2 GB TypedArray limit failures.

---

## Two-Path Architecture

A 200 MB size threshold gates which path is used. Both paths produce the same user experience; the implementation details differ.

### Small path (< 200 MB) — unchanged

Existing pipeline: `arrayBuffer()` → `decodeAudioData()` → `AudioBufferSourceNode`. No code changes to this path except adding a try/catch fallback (see below).

### Large path (≥ 200 MB)

`URL.createObjectURL(file)` → hidden `<audio>` element → `createMediaElementSource()` → existing signal chain (denoiser AudioWorklet → HP filter → analyser → gain → output). Spectrogram computed by a background Web Worker.

### Fallback

If the small path throws at any point (OOM, V8 limit, `decodeAudioData` failure), it catches the error, logs a warning, shows a toast `"Large file mode (decode fallback)"`, and re-enters via the large path with the same `File` object. This handles memory-constrained environments where even a sub-200 MB file cannot be fully decoded.

---

## State Additions

```js
largeFileMode: false,   // true when the large path is active
largeBlobUrl: null,     // current blob URL; revoked on each track change
audioEl: null,          // ref to the hidden <audio> element (created once at init)
mediaSource: null,      // MediaElementAudioSourceNode (recreated per large-path load)
workerSeq: 0,           // monotonic counter for stale worker-result rejection
```

`state.largeFileMode` is the single branch point that all transport code checks. Everything else — faders, bandpass, keyboard shortcuts, playlist navigation — is unaware of which path is active.

---

## Large-Path Playback Engine

### Setup (per track load)

1. Revoke `state.largeBlobUrl` if present (`URL.revokeObjectURL`)
2. Create new blob URL: `URL.createObjectURL(file)` → store in `state.largeBlobUrl`
3. Assign to `audioEl.src`
4. Wait for `loadedmetadata` event → read `audioEl.duration`
5. Disconnect and discard previous `state.mediaSource` if present
6. `state.mediaSource = audioCtx.createMediaElementSource(audioEl)`
7. Connect `state.mediaSource` into the signal chain at the same point `AudioBufferSourceNode` currently connects

### Transport mapping

| Small-path operation | Large-path equivalent |
|---|---|
| `src.start(0, offset)` | `audioEl.currentTime = offset; audioEl.play()` |
| `src.stop()` | `audioEl.pause()` |
| `src.playbackRate.value = r` | `audioEl.playbackRate = r` |
| `playbackStartOffset + elapsed * rate` | `audioEl.currentTime` (read directly) |
| `src.onended` | `audioEl.addEventListener('ended', ...)` |
| `src.disconnect(); src = null` | `audioEl.pause(); audioEl.src = ''` |

### Speed slider

`applySpeedParam()` gets a one-line branch:
```js
if (state.largeFileMode) {
  state.audioEl.playbackRate = speedNormToRate(state.speedNorm);
} else {
  // existing AudioBufferSourceNode logic
}
```

### Seek (scrubber)

`audioEl.currentTime = t` triggers a local range request against the blob URL — effectively instant for local files. Listen for `seeking`/`seeked` events to briefly grey the scrubber while the browser repositions.

### Duration edge case (`Infinity`)

Some VBR MP3s without a Xing header report `duration = Infinity` on `loadedmetadata`. Display `--:--` in the time readout and listen for `durationchange` to update it once the browser resolves the true duration (typically after a few seconds of buffering). Store duration in `state.duration` as usual once known.

---

## Spectrogram Worker

A single Web Worker is created once at startup using an inline blob URL (same pattern as the denoiser AudioWorklet). It is reused across all large-path tracks.

### Message protocol

**Main → Worker** (compute request):
```js
{ type: 'compute', file, t0, t1, cols, seq }
```

**Worker → Main** (result):
```js
{ type: 'result', seq, data: Float32Array }  // length = cols × 512 (FFT_BINS)
```

**Main → Worker** (cancel inflight work):
```js
{ type: 'cancel' }
```

The `seq` counter is incremented every time the viewport changes (pan, zoom, resize). When a `result` arrives with a `seq` lower than `state.workerSeq`, it is discarded — the viewport has moved on.

### Per-format decode strategy

**WAV / AIFF (uncompressed PCM):**
- Parse the `fmt ` chunk: sample rate, bit depth, channel count, data chunk offset
- For the requested time window `[t0, t1]`: compute byte range directly from sample rate × bit depth × channels
- `File.slice(byteStart, byteEnd)` → `arrayBuffer()` → convert raw integers to float32 → downmix to mono
- No `decodeAudioData` required; exact sample-level seeking

**MP3 / FLAC / OGG (compressed):**
- Divide the time window into overlapping ~2 MB encoded chunks with 128 KB overlap on each side
- Per chunk: `File.slice()` → `arrayBuffer()` → `OfflineAudioContext.decodeAudioData()` → downmix to mono → trim the 128 KB overlap seam from each end → run FFTs on the clean centre region
- The overlap absorbs codec restart artifacts (MP3 frame sync loss, FLAC stream header requirements)
- Chunks are decoded sequentially; results are posted back incrementally as each chunk completes

### Main-thread integration

`computeViewportFFTs(cols)` gains a large-file branch:
```js
if (state.largeFileMode) {
  state.workerSeq++;
  spectrogramWorker.postMessage({
    type: 'compute',
    file: state.currentFile,
    t0: state.viewT0, t1: state.viewT1,
    cols,
    seq: state.workerSeq
  });
  // show "computing…" overlay; return without blocking
  return;
}
// existing synchronous FFT path for small files
```

On `message` from the worker:
```js
if (msg.seq !== state.workerSeq) return; // stale
state.specDbCache = msg.data;
state.specCols = cols;
state.fftDirty = false;
state.colorDirty = true;
paintSpectrogramFromCache();
```

While the worker is computing, the spectrogram canvas displays a subtle animated "COMPUTING…" text overlay. Playback is unaffected — the two are entirely independent.

### Memory

The worker never holds decoded PCM across jobs — it decodes a window, posts the FFT result, and discards the PCM. The main thread stores only `state.specDbCache` (cols × 512 × 4 bytes ≈ 1–2 MB per viewport). Full decoded audio never exists on the main thread for large-path files.

---

## Blob URL lifecycle

| Event | Action |
|---|---|
| New large-path track loaded | Revoke previous `largeBlobUrl`; create and store new one |
| Small-path track loaded | Revoke `largeBlobUrl` if present; set to `null` |
| Tab unload (`beforeunload`) | Revoke `largeBlobUrl` |

---

## Worker failure handling

If the worker posts an error or crashes:
- The spectrogram shows the "COMPUTING…" overlay indefinitely for that viewport
- Playback is completely unaffected
- A console error is logged
- The worker is not automatically restarted (a track reload will create a fresh worker message)

---

## Files changed

| File | Changes |
|---|---|
| `industrial_spectrogram_audio_player.html` | All changes — threshold check, large-path loader, `<audio>` element, `MediaElementAudioSourceNode` wiring, transport branching, worker script, `computeViewportFFTs` branch, "COMPUTING…" overlay, state additions |
| `CHANGELOG.md` | New entry under Improvements |

No new files are created. The worker code lives as an inline blob string inside the HTML, identical to the existing denoiser worklet pattern.

---

## Success criteria

- Files ≥ 200 MB load and begin playing within ~1 second (time to first audio ≤ metadata parse time)
- Files > 2 GB load without crashing or OOM errors
- Spectrogram for large files renders progressively; "COMPUTING…" overlay disappears once the worker posts results
- All existing features work on the large path: denoiser, speed slider (0.5×–2×), bandpass filter, scrubber seek, arrow-key navigation, playlist auto-advance, shuffle, loop
- Small-path files (< 200 MB) are unaffected in behaviour and performance
- Fallback activates correctly when a small-path decode fails
