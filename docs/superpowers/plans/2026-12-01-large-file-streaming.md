# Large-File Streaming Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable efficient streaming playback and progressive spectrogram display for audio files ≥ 200 MB (including > 2 GB), without crashing the tab or loading the full file into RAM.

**Architecture:** Files < 200 MB keep the existing `arrayBuffer() → decodeAudioData() → AudioBufferSourceNode` pipeline unchanged. Files ≥ 200 MB use a `URL.createObjectURL()` → hidden `<audio>` element → `MediaElementAudioSourceNode` playback path, with a reusable Web Worker that decodes file slices on demand to compute the spectrogram. The small-path gains a try/catch fallback that re-routes to the large path on decode failure.

**Tech Stack:** Web Audio API (`MediaElementAudioSourceNode`, `OfflineAudioContext`), Web Workers (inline blob URL), File API (`File.slice()`), HTML5 `<audio>` element, existing 1024-pt Cooley-Tukey FFT engine (copied into the worker verbatim).

**Spec:** `docs/superpowers/specs/2026-12-01-large-file-streaming-design.md`

## Global Constraints

- 200 MB threshold: `200 * 1024 * 1024` bytes exactly — use this constant everywhere
- Single HTML file — no new files; no build step; worker script is an inline blob-URL string
- Do not modify the small-file path's logic beyond adding the try/catch fallback
- `state.largeFileMode` is the sole branch flag; all transport functions branch on it
- `MediaElementAudioSourceNode` can be created only once per `<audio>` element per `AudioContext` — create lazily, reuse across tracks, reconnect when re-entering large-file mode
- Worker is created once at startup and reused across tracks; it is never recreated
- Worker carries its own copy of `FFT_SIZE`, `FFT_BINS`, `HANN_WIN`, `BIT_REV`, `COS_TBL`, `SIN_TBL`, `fftRe`, `fftIm`, `initFFTTables()`, `runFFT()` — copied verbatim from the main-thread FFT section
- WAV PCM decoder must handle bit depths 8, 16, 24, and 32-bit float (audioFormat 1 and 3)
- CHANGELOG.md must be updated in the final task

## Review Focus

- **VBR MP3 `duration = Infinity`:** `audioEl.duration` is `Infinity` on `loadedmetadata` for VBR MP3 without a Xing header. Time display must show `--:--` and update when `durationchange` fires. — Exercised in Task 2 step 1 (test: load a known VBR MP3 ≥ 200 MB, assert `state.duration` updates on `durationchange`).
- **Blob URL leak on fast track-switching:** Clicking Next three times quickly must leave exactly one live blob URL (not three). `loadLargeTrack()` must revoke the previous `state.largeBlobUrl` before creating a new one. — Exercised in Task 8 step 1.
- **Stale worker `seq` on rapid viewport pan:** Panning the spectrogram viewport five times in quick succession must result in exactly one final paint, not five. — Exercised in Task 7 step 1.
- **24-bit WAV files:** A 24-bit PCM WAV ≥ 200 MB must display a correct spectrogram (not noise/silence). The 3-byte sign-extension must be correct. — Exercised in Task 5 step 2.
- **Small-path fallback:** A corrupt or oversized file that throws in `decodeAudioData` must activate the large-file path and show the fallback toast. — Exercised in Task 3 step 1.

---

### Task 1: DOM scaffold + state additions

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — DOM section (hidden `<audio>`) and state/els initialisation

**Interfaces:**
- Produces: `state.largeFileMode`, `state.largeBlobUrl`, `state.currentFile`, `state.mediaSource`, `state.workerSeq`, `state.specWorkerPending`; `els.audioEl`; `#largeFileAudio` DOM element; `#spectrogramComputing` overlay div

- [ ] **Step 1: Add hidden `<audio>` element and "COMPUTING" overlay to DOM**

  Add `<audio id="largeFileAudio" preload="metadata"></audio>` immediately before `</body>` (or alongside other hidden elements).

  Add `<div id="spectrogramComputing">` overlay inside `#spectrogramShell`, positioned absolute full-cover, z-index above the spectrogram canvas, initially hidden via `class="hidden"`. Content: centred `COMPUTING…` text in the existing monospace / slate aesthetic.

- [ ] **Step 2: Add state properties**

  In the `state = { ... }` object add:
  ```js
  largeFileMode: false,
  largeBlobUrl: null,
  currentFile: null,
  mediaSource: null,
  workerSeq: 0,
  specWorkerPending: false,
  ```

- [ ] **Step 3: Add `els` references**

  In the `els = { ... }` object add:
  ```js
  audioEl: document.getElementById('largeFileAudio'),
  spectrogramComputing: document.getElementById('spectrogramComputing'),
  ```

- [ ] **Step 4: Verify in browser console**

  Open the player. In the console:
  ```js
  console.assert(!!document.getElementById('largeFileAudio'), 'audio el missing');
  console.assert(!!document.getElementById('spectrogramComputing'), 'overlay missing');
  console.assert('largeFileMode' in state, 'state missing');
  console.assert(!!els.audioEl, 'els.audioEl missing');
  ```
  Expected: no assertion failures.

- [ ] **Step 5: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): DOM scaffold, state fields, els refs"
  ```

---

### Task 2: `loadLargeTrack()` — blob URL, metadata, signal chain

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — new `loadLargeTrack()` function; `stopSourceNode()` large-file branch

**Interfaces:**
- Consumes: `state.largeFileMode`, `state.largeBlobUrl`, `state.mediaSource`, `els.audioEl`; `ensureAudioGraph()`, `stopSourceNode()`, `applyLoadedMeta()` (new helper defined here), `applyBandpassFilters()`, `showToast()`; `hp1` (the existing first node in the signal chain)
- Produces: `loadLargeTrack(file, displayName, autoplay)` async function; `applyLoadedMeta(displayName, duration)` helper; updated `stopSourceNode()`

- [ ] **Step 1: Write `applyLoadedMeta(displayName, duration)` helper**

  Extracts the non-buffer parts of the existing `applyLoadedBuffer()` that apply to both paths:
  - Sets `state.filename`, `state.sampleRate` (use `audioCtx.sampleRate` as the output rate for display), `state.nyquist`, `state.duration`, `state.currentTime = 0`
  - Resets `state.viewT0 = 0`, `state.viewT1 = Math.max(0.1, duration)`, `state.viewF0`, `state.viewF1`, `state.selection = null`, `state.draftRect = null`
  - Calls `updateDirectoryDepthBar()`, `updateSelectionBadge()`, `updateZoomBadge()`, `updateFreqAxisLabels()`, `updateTimeAxisTicks()`, `updateTimeUI()`
  - Sets `state.fftDirty = true`, `state.colorDirty = true`

  When `duration` is `Infinity` or `NaN`: set `state.duration = 0` and display `--:--` in the time readout. Wire `audioEl.addEventListener('durationchange', ...)` once per load to update `state.duration` and re-call `updateTimeUI()` when a valid value arrives.

- [ ] **Step 2: Write `loadLargeTrack(file, displayName, autoplay)`**

  Signature: `async function loadLargeTrack(file, displayName, autoplay)`

  Steps inside the function:
  1. `stopSourceNode()` — clears any existing source
  2. `state.largeFileMode = true`
  3. `state.currentFile = file`
  4. Revoke existing blob URL: if `state.largeBlobUrl` → `URL.revokeObjectURL(state.largeBlobUrl)`
  5. `state.largeBlobUrl = URL.createObjectURL(file)`
  6. `els.audioEl.src = state.largeBlobUrl`
  7. Show loading badge
  8. `ensureAudioGraph()`
  9. Await `loadedmetadata` on `audioEl` (wrap in a Promise, reject on `error` event)
  10. Create `mediaSource` lazily: if `!state.mediaSource` → `state.mediaSource = audioCtx.createMediaElementSource(els.audioEl); state.mediaSource.connect(hp1)`; else if `state.mediaSource` is disconnected (track: via a `state.mediaSourceConnected` flag) → reconnect
  11. `applyLoadedMeta(displayName, els.audioEl.duration)`
  12. `applyBandpassFilters()`
  13. Hide loading badge
  14. If `autoplay` → `startPlayback(0)`; else `updateTransportVisuals()`

  On any error: show toast `Failed to load: <displayName>`, hide loading badge.

- [ ] **Step 3: Add large-file branch to `stopSourceNode()`**

  At the top of `stopSourceNode()`, before the `bufferSource` block:
  ```js
  if (state.largeFileMode) {
    els.audioEl.pause();
    // do not revoke blob URL here — that happens in loadLargeTrack / task 8
    return;
  }
  ```
  Also add `state.largeFileMode = false` at the top of the existing small-path branch, so switching back to small files clears the flag and disconnects `mediaSource` if connected.

  When `state.largeFileMode` was true and we're now entering small-file: `state.mediaSource?.disconnect()`.

- [ ] **Step 4: Smoke-test in browser**

  Temporarily call `loadLargeTrack(file, 'test.wav', true)` from the console with any audio file. Verify: `state.largeFileMode === true`, `els.audioEl.src` starts with `blob:`, audio plays through the denoiser chain.

- [ ] **Step 5: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): loadLargeTrack, applyLoadedMeta, stopSourceNode branch"
  ```

---

### Task 3: Threshold branching in `loadTrack()` and `loadExternalTrack()`

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — `loadTrack()`, `loadExternalTrack()`

**Interfaces:**
- Consumes: `loadLargeTrack()` from Task 2; `LARGE_FILE_THRESHOLD = 200 * 1024 * 1024`
- Produces: updated `loadTrack()`, updated `loadExternalTrack()`

- [ ] **Step 1: Define threshold constant**

  Near the top of the script section (with other constants):
  ```js
  const LARGE_FILE_THRESHOLD = 200 * 1024 * 1024; // 200 MB
  ```

- [ ] **Step 2: Update `loadTrack()`**

  After obtaining `fileObj` (line ~2713), add:
  ```js
  if (fileObj.size >= LARGE_FILE_THRESHOLD) {
    els.badgeLoading.classList.add('hidden');
    loadLargeTrack(fileObj, entry.name, autoplay);
    return;
  }
  ```

  Wrap the existing `arrayBuf = await fileObj.arrayBuffer()` through `applyLoadedBuffer(decoded, ...)` block in try/catch. On catch, if not already in large-file mode:
  ```js
  console.warn('Small-path decode failed, falling back to large-file mode:', err);
  showToast('Large file mode (decode fallback)');
  loadLargeTrack(fileObj, entry.name, autoplay);
  ```

- [ ] **Step 3: Update `loadExternalTrack()`**

  For `Blob/File` sources: add size check before `arrayBuffer()` — if `source.size >= LARGE_FILE_THRESHOLD` → `loadLargeTrack(source, displayName, autoplay); return`.

  For string URL sources: `audioEl.src = source` path (no blob URL creation needed; the browser streams directly). Call `applyLoadedMeta()` on `loadedmetadata`.

  For `ArrayBuffer` sources: no threshold applies (already in memory); keep existing path.

- [ ] **Step 4: Verify threshold routing**

  Console test with a file object:
  ```js
  // Create a mock large file object
  const mockLarge = { size: 300 * 1024 * 1024, arrayBuffer: () => { throw new Error('too big'); } };
  // Expect: loadLargeTrack called, toast NOT showing "Failed to decode"
  ```
  Also verify small-file fallback: a corrupt small file must show `"Large file mode (decode fallback)"` toast and then play via the large path.

- [ ] **Step 5: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): threshold routing in loadTrack + loadExternalTrack, fallback"
  ```

---

### Task 4: Transport controls for large-file path

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — `startPlayback()`, `getLiveCurrentTime()`, `applySpeedParam()`, scrubber `jump()`, `renderSpectrogramIfNeeded()`

**Interfaces:**
- Consumes: `state.largeFileMode`, `state.audioEl`, `speedNormToRate()`
- Produces: all transport functions updated to branch on `largeFileMode`

- [ ] **Step 1: Update `startPlayback(offsetSec)`**

  Add large-file branch at the top (after the `if (!state.audioBuffer)` guard — replace that guard with):
  ```js
  if (!state.largeFileMode && !state.audioBuffer) return;
  ```

  Large-file branch (before the existing `createBufferSource` block):
  ```js
  if (state.largeFileMode) {
    ensureAudioGraph();
    applyBandpassFilters();
    const myToken = ++state.playbackToken;
    const startPos = Math.max(0, Math.min(offsetSec, Math.max(0, state.duration - 0.005)));
    els.audioEl.currentTime = startPos;
    els.audioEl.playbackRate = speedNormToRate(state.speedNorm);
    els.audioEl.loop = (state.playMode === 'RPT' && !state.selection);
    els.audioEl.play();
    state.isPlaying = true;
    state.currentTime = startPos;
    // ended handler (non-loop, non-selection)
    const onEnded = () => {
      if (myToken !== state.playbackToken) return;
      if (!state.isPlaying || els.audioEl.loop || state.selection) return;
      handleNaturalTrackEnd();
    };
    els.audioEl.addEventListener('ended', onEnded, { once: true });
    updateTransportVisuals();
    return;
  }
  ```

  For selection loop in large-file mode: use `timeupdate` polling — when `audioEl.currentTime >= selection.t1`, set `audioEl.currentTime = selection.t0`. Add this inside the large-file branch when `state.selection` is set.

- [ ] **Step 2: Update `getLiveCurrentTime()`**

  Add at the top of the function:
  ```js
  if (state.largeFileMode) return els.audioEl.currentTime;
  ```

- [ ] **Step 3: Update `applySpeedParam()`**

  Add after the existing condition check:
  ```js
  if (state.largeFileMode) {
    els.audioEl.playbackRate = speedNormToRate(state.speedNorm);
    return;
  }
  ```

- [ ] **Step 4: Update scrubber `jump()` for large-file seeking**

  In the scrubber's `jump` inner function, after computing `targetT`, add:
  ```js
  if (state.largeFileMode) {
    els.audioEl.currentTime = targetT;
    state.currentTime = targetT;
    // viewport pan logic stays unchanged (already in jump)
    if (state.isPlaying) { /* audioEl is already playing, no need to call startPlayback */ }
    else updateTransportVisuals();
    return;
  }
  ```
  Replace the existing `startPlayback(targetT)` call in `jump` with this branch + fallthrough to `startPlayback(targetT)` for small-file mode.

- [ ] **Step 5: Update `renderSpectrogramIfNeeded()`**

  Replace the guard:
  ```js
  if (!w || !state.monoSamples) return;
  ```
  with:
  ```js
  if (!w) return;
  if (!state.largeFileMode && !state.monoSamples) return;
  ```

- [ ] **Step 6: Verify transport operations on a large file**

  Load a file ≥ 200 MB. Verify: play/pause, scrubber seek, speed slider, RPT mode, arrow-key navigation, auto-advance all work. Check `getLiveCurrentTime()` in the console returns `audioEl.currentTime`.

- [ ] **Step 7: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): transport controls branch on largeFileMode"
  ```

---

### Task 5: Spectrogram Worker — scaffold + WAV decode path

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — inline worker script string; worker creation at init

**Interfaces:**
- Consumes: `File.slice()`, `OfflineAudioContext`, FFT engine (copied)
- Produces: `spectrogramWorker` (module-level variable); worker handles `{type:'compute', file, t0, t1, cols, seq}` for WAV files; posts `{type:'result', seq, sampleRate, data: Float32Array(cols * 512)}`

- [ ] **Step 1: Create the worker script string and `spectrogramWorker`**

  Near the top of the script (after the FFT engine block), define:
  ```js
  const SPECTROGRAM_WORKER_CODE = `
    // FFT engine — copy verbatim from main thread:
    // FFT_SIZE, FFT_BINS, HANN_WIN, BIT_REV, COS_TBL, SIN_TBL, fftRe, fftIm,
    // initFFTTables(), runFFT()
    // ... (exact copy)

    // WAV header parser, PCM decoder, onmessage handler
    // (implemented in steps 2–4 below)
  `;
  ```

  At init (bottom of the script):
  ```js
  const workerBlob = new Blob([SPECTROGRAM_WORKER_CODE], { type: 'application/javascript' });
  const workerUrl = URL.createObjectURL(workerBlob);
  const spectrogramWorker = new Worker(workerUrl);
  URL.revokeObjectURL(workerUrl);
  ```

- [ ] **Step 2: Implement WAV header parser inside the worker**

  Function: `parseWavHeader(arrayBuffer)` → `{ sampleRate, numChannels, bitsPerSample, audioFormat, dataOffset, dataSize, blockAlign }`

  Parse rules (all values little-endian):
  - Bytes 0–3: must be `RIFF`; bytes 8–11: must be `WAVE`
  - Scan chunks starting at byte 12: each chunk has a 4-byte ASCII ID and 4-byte LE `chunkSize`
  - `fmt ` chunk: `audioFormat` at +0 (2B), `numChannels` at +2 (2B), `sampleRate` at +4 (4B), `blockAlign` at +12 (2B), `bitsPerSample` at +14 (2B)
  - `data` chunk: `dataOffset = chunkStart + 8`, `dataSize = chunkSize`
  - Throw if no `data` chunk found or format unrecognised

  Supported `audioFormat` values: `1` (PCM integer), `3` (IEEE float 32-bit)

- [ ] **Step 3: Implement PCM-to-float32 mono decoder inside the worker**

  Function: `decodePCMMono(sliceBuffer, header)` → `Float32Array`

  Conversion by `bitsPerSample`:
  - 8-bit unsigned (`bitsPerSample=8`): `(view.getUint8(offset) - 128) / 128`
  - 16-bit signed (`bitsPerSample=16`): `view.getInt16(offset, true) / 32768`
  - 24-bit signed (`bitsPerSample=24`): read 3 bytes LE, sign-extend (if bit 23 set, OR `0xFF000000`), divide by 8388608
  - 32-bit float (`audioFormat=3`): `view.getFloat32(offset, true)` directly
  - Multi-channel: sum all channels and divide by `numChannels` (mono downmix)
  - `blockAlign` = `numChannels * (bitsPerSample / 8)` bytes per frame

- [ ] **Step 4: Implement WAV `onmessage` handler**

  ```
  onmessage({ type:'compute', file, t0, t1, cols, seq }):
    if type === 'cancel': set a cancellation flag and return
    
    1. Read WAV header: file.slice(0, 512).arrayBuffer() → parseWavHeader()
    2. Compute byte range:
       byteStart = dataOffset + floor(t0 * sampleRate) * blockAlign
       byteEnd   = dataOffset + ceil(t1 * sampleRate) * blockAlign
       clamp both to [dataOffset, dataOffset + dataSize]
    3. file.slice(byteStart, byteEnd).arrayBuffer() → decodePCMMono()
    4. For each col c in [0, cols):
       frac = (c + 0.5) / cols
       centerSample = floor(frac * samples.length)
       start = centerSample - (FFT_SIZE >> 1)
       fill fftRe[] with windowed samples (handle boundary), fftIm[] with 0
       runFFT(fftRe, fftIm)
       write 512 dB values into result Float32Array at offset c * FFT_BINS
       (same magnitude→dB formula as main-thread computeViewportFFTs)
    5. postMessage({ type: 'result', seq, sampleRate, data: resultFloat32 }, [resultFloat32.buffer])
  ```

- [ ] **Step 5: Verify WAV spectrogram in browser**

  Load a WAV file ≥ 200 MB. Open DevTools → verify worker message exchange in console (add temporary `console.log` on `spectrogramWorker.onmessage`). Spectrogram should render (may show "COMPUTING…" until Task 7 wires up display — that's fine; verify the `result` message arrives with correct data length `cols * 512`).

  For 24-bit WAV verification: load a known 24-bit WAV ≥ 200 MB, verify the returned `data` array contains non-trivial values (not all −120 dB).

- [ ] **Step 6: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): spectrogram worker scaffold + WAV PCM decode path"
  ```

---

### Task 6: Spectrogram Worker — compressed format path (MP3 / FLAC / OGG)

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — worker script string only

**Interfaces:**
- Consumes: `OfflineAudioContext.decodeAudioData()`, `File.slice()`, `parseWavHeader()` (for format detection)
- Produces: worker handles compressed files in `onmessage`; same result message format as Task 5

- [ ] **Step 1: Add format detection**

  In the worker's `onmessage` handler, before the WAV path: read the first 12 bytes of the file, check for the `RIFF`/`WAVE` signature. If present → WAV path (Task 5). Otherwise → compressed path.

- [ ] **Step 2: Implement compressed decode helper**

  Constants inside the worker:
  ```js
  const CHUNK_BYTES = 2 * 1024 * 1024;   // 2 MB per chunk
  const OVERLAP_BYTES = 128 * 1024;        // 128 KB overlap each side
  ```

  Function: `async function decodeCompressedMono(file, t0, t1, fileDuration)` → `Float32Array`

  Steps:
  1. Estimate byte range: `approxStart = max(0, floor(t0 / fileDuration * file.size) - OVERLAP_BYTES)`, `approxEnd = min(file.size, ceil(t1 / fileDuration * file.size) + OVERLAP_BYTES)`
  2. If the range ≤ CHUNK_BYTES: single slice → `decodeAudioData` via `new OfflineAudioContext(1, 1, 44100)`
  3. If larger: split into overlapping 2 MB sub-chunks; decode each; concatenate centre regions (trim OVERLAP_BYTES from each decoded sub-chunk's start and end)
  4. Mono downmix if multichannel: `(ch0[i] + ch1[i] + ...) / numChannels`
  5. Return concatenated mono `Float32Array`

  On `decodeAudioData` error for a chunk: fill the region with zeros (silent FFT columns are preferable to crashing).

- [ ] **Step 3: Wire compressed path into `onmessage` handler**

  After format detection: `const samples = await decodeCompressedMono(file, t0, t1, fileDuration)` where `fileDuration` is passed in the message (add `duration` to the `{type:'compute'}` message in Task 7).

  Then run the same column-FFT loop from Task 5 step 4 on the decoded `samples`.

  Post the same `{type:'result', seq, sampleRate: decodedBuffer.sampleRate, data}` message.

- [ ] **Step 4: Verify compressed spectrogram**

  Load an MP3 ≥ 200 MB. Verify in console that a `result` message arrives and the `data` array has non-trivial values. Repeat with a FLAC file if available.

- [ ] **Step 5: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): spectrogram worker compressed format path"
  ```

---

### Task 7: `computeViewportFFTs` branch + main-thread worker handler + "COMPUTING…" overlay

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — `computeViewportFFTs()`, `renderSpectrogramIfNeeded()`, main-thread `spectrogramWorker.onmessage`, overlay CSS

**Interfaces:**
- Consumes: `spectrogramWorker`, `state.workerSeq`, `state.specWorkerPending`, `state.largeFileMode`, `state.currentFile`, `state.duration`; `paintSpectrogramFromCache()`
- Produces: fully wired spectrogram for large-file mode; "COMPUTING…" overlay shown/hidden correctly

- [ ] **Step 1: Write a stale-rejection test (console-verifiable)**

  Open the player with a large file loaded. In the console:
  ```js
  // Simulate 5 rapid viewport changes
  state.workerSeq += 5;
  // A result with seq < state.workerSeq must be dropped
  const fakeResult = { data: new Float32Array(640 * 512), seq: state.workerSeq - 3, sampleRate: 44100 };
  // After wiring onmessage: dispatch fakeResult → assert state.specDbCache unchanged
  ```
  Write the assertion before wiring, verify it fails, then wire, verify it passes.

- [ ] **Step 2: Add large-file branch to `computeViewportFFTs(cols)`**

  At the top of the function, replace the early-return guard:
  ```js
  if (state.largeFileMode) {
    if (!state.currentFile || cols < 2) return;
    state.workerSeq++;
    state.specWorkerPending = true;
    spectrogramWorker.postMessage({
      type: 'compute',
      file: state.currentFile,
      t0: state.viewT0,
      t1: state.viewT1,
      cols,
      duration: state.duration,
      seq: state.workerSeq
    });
    return;
  }
  if (!state.monoSamples || cols < 2) return;
  ```

  When viewport changes (all places that set `state.fftDirty = true` for large-file mode), also post `{type:'cancel'}` before the new `compute` to abort inflight work: add a helper `cancelWorker()` that posts cancel and sets `state.specWorkerPending = false`.

- [ ] **Step 3: Wire `spectrogramWorker.onmessage`**

  ```js
  spectrogramWorker.onmessage = (e) => {
    const msg = e.data;
    if (msg.type !== 'result') return;
    if (msg.seq !== state.workerSeq) return; // stale
    state.specDbCache = msg.data;
    state.specCols = /* the cols value used in the request */ ...;
    state.sampleRate = msg.sampleRate;
    state.nyquist = Math.min(24000, msg.sampleRate * 0.5);
    state.fftDirty = false;
    state.colorDirty = true;
    state.specWorkerPending = false;
    els.spectrogramComputing.classList.add('hidden');
    paintSpectrogramFromCache();
  };
  spectrogramWorker.onerror = (e) => {
    console.error('Spectrogram worker error:', e);
    state.specWorkerPending = false;
  };
  ```

  Store `cols` from the compute request in a module-level `let lastWorkerCols = 0` and update it in the `compute` branch; use `lastWorkerCols` in `onmessage`.

- [ ] **Step 4: Show/hide the "COMPUTING…" overlay**

  In `renderSpectrogramIfNeeded()`, after the existing guard:
  ```js
  if (state.largeFileMode && state.specWorkerPending) {
    els.spectrogramComputing.classList.remove('hidden');
  } else {
    els.spectrogramComputing.classList.add('hidden');
  }
  ```

- [ ] **Step 5: Add overlay CSS**

  In the `<style>` block, style `#spectrogramComputing`:
  - `position: absolute; inset: 0; z-index: 15; display: flex; align-items: center; justify-content: center`
  - Semi-transparent dark background (`bg-black/60` or inline equivalent)
  - Text: monospace, `COMPUTING…`, slate/cyan colour, small size (matches existing spectrogram UI aesthetic)

- [ ] **Step 6: End-to-end verify**

  Load a WAV ≥ 200 MB. Verify: "COMPUTING…" appears briefly then disappears and the spectrogram renders. Pan/zoom: overlay reappears while recomputing, disappears on completion. Rapid pan: only one final result renders.

- [ ] **Step 7: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html
  git commit -m "feat(large-file): computeViewportFFTs worker branch, COMPUTING overlay"
  ```

---

### Task 8: Blob URL lifecycle + CHANGELOG

**Files:**
- Modify: `industrial_spectrogram_audio_player.html` — `beforeunload`, small-path cleanup; `CHANGELOG.md`

**Interfaces:**
- Consumes: `state.largeBlobUrl`
- Produces: no blob URL leaks; CHANGELOG updated

- [ ] **Step 1: Verify no leak on fast track-switching (console test)**

  Before adding the fix: load a large file, switch tracks 3 times, check DevTools Memory → Detached HTMLAudioElement count or manually track object URLs. After fix: same test produces exactly 1 live blob URL.

- [ ] **Step 2: Confirm `loadLargeTrack()` revokes before creating**

  Verify the revocation in `loadLargeTrack()` added in Task 2 step 2 is correct — this is already done there, but double-check the ordering: revoke → create → assign.

  When switching from large-file to small-file mode (entering `loadTrack()` on a < 200 MB file): add blob URL revocation at the start of the small-path branch:
  ```js
  if (state.largeBlobUrl) {
    URL.revokeObjectURL(state.largeBlobUrl);
    state.largeBlobUrl = null;
  }
  ```

- [ ] **Step 3: Add `beforeunload` cleanup**

  ```js
  window.addEventListener('beforeunload', () => {
    if (state.largeBlobUrl) URL.revokeObjectURL(state.largeBlobUrl);
  });
  ```

- [ ] **Step 4: Update CHANGELOG.md**

  Add a new entry under `### Improvements` → `#### industrial_spectrogram_audio_player.html`:

  ```
  - **Large-file streaming (≥ 200 MB)** — Files at or above 200 MB now use a streaming
    playback path (`MediaElementAudioSourceNode` via a hidden `<audio>` element) instead of
    reading the entire file into RAM. A background Web Worker decodes only the visible
    viewport of the file for spectrogram display, posting results back as the user
    pans/zooms. WAV files are decoded directly from raw PCM bytes (no `decodeAudioData`);
    MP3, FLAC, and OGG files use overlapping 2 MB chunks decoded via `OfflineAudioContext`.
    The denoiser AudioWorklet, speed slider, bandpass filter, scrubber seek, and all
    transport controls work identically on both paths. The small-path gains a try/catch
    fallback that activates the streaming path automatically if `decodeAudioData` fails on
    any file, regardless of size.
  ```

- [ ] **Step 5: Final smoke test**

  Load a WAV ≥ 200 MB: plays immediately, spectrogram renders, denoiser active, speed slider works, seek works, auto-advance works.
  Load an MP3 ≥ 200 MB: same checks.
  Load a small file (< 200 MB): all existing behaviour unchanged.
  Trigger fallback: open a corrupt small file → toast `"Large file mode (decode fallback)"` appears, file loads via streaming path.

- [ ] **Step 6: Commit**

  ```bash
  git add industrial_spectrogram_audio_player.html CHANGELOG.md
  git commit -m "feat(large-file): blob URL lifecycle, beforeunload cleanup, CHANGELOG"
  ```
