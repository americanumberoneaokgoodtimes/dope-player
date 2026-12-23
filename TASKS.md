# Resonance Coding Tasks & Audit Tracker

Audit baseline for [dope.py](file:///home/kali/home/dope/dope.py) and [spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html).  
Check off items (`- [x]`) as fixes, integrations, and additions are implemented and verified.

> Superseded by [2026-12-22-GINGER_AUDIT-Claude.md](2026-12-22-GINGER_AUDIT-Claude.md). Two items below were checked off but were not complete until 2026-12-23: the offline CSS bundle and not synthesizing the demo track at startup.

---

## Phase 1: Critical Bugs & Logic Errors

- [x] **Fix speed fader playhead timestamp jump** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2529-L2534), [L4730-L4732](file:///home/kali/home/dope/spectrogram_player.html#L4730-L4732), [L4828-L4833](file:///home/kali/home/dope/spectrogram_player.html#L4828-L4833))
  - Snapshot `state.playbackStartOffset = getLiveCurrentTime()` and `state.playbackStartCtxTime = audioCtx.currentTime` using the **previous** `state.playbackSpeed` *before* updating `state.playbackSpeed` inside `updateSpeedFaderUI()` / `applySpeedParams()`.
  - Verify dragging the SPEED fader during in-memory playback keeps the playhead aligned with `AudioBufferSourceNode`.

- [x] **Fix mono audio playing only in Left channel** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2609-L2622), [L5040-L5049](file:///home/kali/home/dope/spectrogram_player.html#L5040-L5049))
  - Insert a stereo-upmixing `GainNode` (`channelCount = 2`, `channelCountMode = 'explicit'`, `channelInterpretation = 'speakers'`) before `chSplitter` in `ensureAudioGraph()` and before `sp` in `exportFilteredAudioWav()`.
  - Verify mono tracks play equally out of L and R in `L+R` mode and register on both `analyserL` and `analyserR` meters.

- [x] **Fix `SpectralDenoiserProcessor` Worklet toggle glitches & noise tracking** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2254-L2351))
  - Keep `inRing`, `outRing`, `outRead`, and `hopCount` synchronized (or flush `outRing` and crossfade/compensate latency) when `amount <= 0.001` so toggling DENOISE off/on does not replay stale buffer audio or drop 256 samples.
  - Gate upward `noisePSD` adaptation (`0.996 * noisePSD + 0.004 * psd`) so sustained speech/tones are not learned as noise and ducked.
  - Add a message/reset path (or reset state on track load) to clear `inRing`/`outRing`/`noisePSD` between tracks.

- [x] **Fix `WsolaPitchCompensator` Worklet delay clamping & latency discontinuity** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2404-L2488))
  - Increase `BUF_SIZE` / `BASE_DELAY` and scale `resetTarget` dynamically with `delayInc` so slow playback down to `0.25x` (`pitchRatio = 4.0`, `delayInc = -3.0`) never hits the `256`-sample delay floor mid-grain.
  - Replace the unnormalized 96-sample correlation in `_findPhaseLockedDelay` with a normalized cross-correlation over a wider search/correlation window (~384–512 samples) to handle low-frequency fundamentals cleanly.
  - Eliminate the 64 ms (`BASE_DELAY = 3072`) latency jump when crossing `speed = 1.00x`.

- [x] **Fix stream-mode selection loop infinite seek on compressed audio** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L5924-L5930))
  - Remove `|| cur < state.selection.t0 - 0.12` (or guard against coarse keyframe seeks landing slightly before `t0`) in `animate()` so MP3/AAC/OGG/M4A keyframe seeks don't re-trigger an endless seek loop.

- [x] **Fix `startPlayback` stream-mode initial `t=0` blip** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2774-L2786))
  - When `els.streamAudio.readyState < 1` and `startPos > 0`, seek on `loadedmetadata` *before* calling `els.streamAudio.play()`.

- [x] **Fix zoomed-in server spectrogram cache key rounding** ([dope.py](file:///home/kali/home/dope/dope.py#L1068-L1071))
  - Change `round(t0, 2), round(t1, 2)` to `round(t0, 4), round(t1, 4)` in `cache_key` to match the `.toFixed(4)` request parameters and prevent 10 ms cache collisions when zoomed in.

- [x] **Fix folder drag-and-drop truncation at 100 entries** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L6063-L6068))
  - Loop `reader.readEntries(...)` repeatedly until it returns an empty array `[]` so dropped folders with >100 files are read completely.

---

## Phase 2: Incomplete Integrations

- [x] **Unify server & local playlist playback, auto-advance, Shuffle (`SHF`), and history** ([dope.py](file:///home/kali/home/dope/dope.py#L710-L717), [spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2875-L2898), [L5342-L5415](file:///home/kali/home/dope/spectrogram_player.html#L5342-L5415), [L5427-L5464](file:///home/kali/home/dope/spectrogram_player.html#L5427-L5464))
  - Teach `loadTrack(index, autoplay, pushHistory)` to handle server entries (`entry.url` via `window.AndroidBridge?.loadTrackAt` or `loadExternalTrack`) instead of throwing `Track file unavailable`.
  - Ensure `handleNaturalTrackEnd()`, `loadNext()`, and `loadPrev()` respect `state.playMode` (`OFF`, `RPT`, `SHF`) and `state.playHistory` for server playlists rather than delegating blindly to `AndroidBridge.loadNextTrack`/`loadPrevTrack` (`serverIndex ± 1`).
  - Keep `serverIndex` in `BRIDGE_SCRIPT` synchronized with `state.playlistIndex`.

- [x] **Fix `btnReloadServerDir` resetting `usingLocalPlaylist` on failed reload** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L6016-L6022))
  - Only set `state.usingLocalPlaylist = false` if `await window.AndroidBridge.reloadServerPlaylist(true)` returns `true`.

- [x] **Add channel-mode (`L+R`, `L`, `R`, `L-R`) support to streaming spectrograms** ([dope.py](file:///home/kali/home/dope/dope.py#L293-L339), [L457](file:///home/kali/home/dope/dope.py#L457), [spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L3179-L3198), [L3479-L3496](file:///home/kali/home/dope/spectrogram_player.html#L3479-L3496))
  - Pass `ch=<mode>` in `fetchServerViewportSpectrogram`, handle it in `dope.py` (`_decode_pcm_bytes_to_mono`, FFmpeg pan filter, and `cache_key`), and apply `state.channelModeIdx` in `computeLocalWavViewportFFTs()`.
  - Trigger spectrogram re-render on `cycleChannelMode()` even when `state.isStreamMode` is active.

- [x] **Add multi-pass peak-hold to zoomed-out WAV spectrogram paths** ([dope.py](file:///home/kali/home/dope/dope.py#L507-L516), [spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L3461-L3466))
  - Sample 2–3 passes per column across the column's time span when `samples_per_col > fftSize * 2` in both `dope.py`'s WAV fast path and `computeLocalWavViewportFFTs()`.

- [x] **Align `EXP WAV` & `SNAP PNG` with active DSP and axes** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L4983-L5125))
  - Include `windHpFilter` and `hissShelfFilter` (and optionally offline `AudioWorklet` / speed or warn clearly when active) in `exportFilteredAudioWav()`, and add soft-limiting or peak-normalization warning when `volumePercent > 100%` clips.
  - Render frequency/time axis tick marks and labels onto the exported canvas in `exportSpectrogramSnapshotPng()`.

- [x] **Fix `captureLivePlayheadColumn` gaps & 60 fps Voice HUD stalls** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L3672-L3705), [L5948-L5952](file:///home/kali/home/dope/spectrogram_player.html#L5948-L5952))
  - Fill intermediate columns between `prevCol` and `col` when zoomed in (`col - prevCol > 1`) so live mode does not draw vertical black stripes.
  - Throttle `SpeechHighlightDSP.computeSpeechMask` updates during live capture (e.g., every ~250 ms instead of every frame).

---

## Phase 3: Design Flaws & Hardening

- [x] **Eliminate progressive Voice HUD recomputation overhead** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L3517-L3519), [L3595-L3597](file:///home/kali/home/dope/spectrogram_player.html#L3595-L3597), [L3800-L3802](file:///home/kali/home/dope/spectrogram_player.html#L3800-L3802))
  - Avoid recomputing the full `SpeechHighlightDSP` matrix on every partial streaming batch; compute once upon stream completion (or throttle to a coarse interval).

- [x] **Escape filenames in `renderPlaylistDrawer()`** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L2996-L2999))
  - Build playlist row elements via DOM nodes and `.textContent` instead of `innerHTML` string interpolation so filenames containing `<`, `>`, or `&` cannot break HTML or inject markup.

- [x] **Fix transport button pointer capture & keyboard accessibility** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L5664-L5681))
  - Only trigger `handleTransportAction(idx)` if `pointerdown` started on that button (or use `click` + `setPointerCapture`), so pressing outside and releasing inside does not trigger actions and keyboard `Enter` works on focused buttons.

- [x] **Unify minimum frequency floor (`20 Hz` vs `100 Hz`)** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L3211), [L4469-L4480](file:///home/kali/home/dope/spectrogram_player.html#L4469-L4480), [L5828](file:///home/kali/home/dope/spectrogram_player.html#L5828))
  - Align `state.minFreq` and selection handle `s`/`move` bounds (consider lowering default `minFreq` to `20 Hz` or adding a `20Hz/100Hz` toggle), and align edge frequency label positioning with `freqToY`.

- [x] **Harden `dope.py` HTTP Range parsing, WAV edge cases, & HTML injection** ([dope.py](file:///home/kali/home/dope/dope.py#L164-L205), [L300-L339](file:///home/kali/home/dope/dope.py#L300-L339), [L881](file:///home/kali/home/dope/dope.py#L881), [L966-L988](file:///home/kali/home/dope/dope.py#L966-L988))
  - Make `Range: bytes=` check case-insensitive (`range_header.lower().startswith("bytes=")`).
  - Use `rsplit("</body>", 1)` when injecting `BRIDGE_SCRIPT`.
  - Send `Content-Length` in `do_HEAD` for `/` and handle `n_frames == 0` with `[0.0] * fft_size` in `_decode_pcm_bytes_to_mono`.
  - Vectorize 24-bit PCM decoding in NumPy when `np is not None`.
  - Handle WAV files where `fmt ` appears after `data` or `audio_format == 3` with 64-bit float (`f8`).

- [x] **Improve `ResonanceHTTPServer` track stability & TLS SANs** ([dope.py](file:///home/kali/home/dope/dope.py#L1010-L1017), [L1186](file:///home/kali/home/dope/dope.py#L1186))
  - Add stable track IDs (e.g., relative-path hash) alongside indices so `/api/rescan` does not shift playing tracks.
  - Detect local LAN IP when `--host 0.0.0.0 --https` is passed and include it in `subjectAltName`.
  - Avoid synthesizing Demo Track 0 on startup when `BRIDGE_SCRIPT` is about to load a server playlist (or lazily synthesize on demand).

- [x] **Upgrade L/R level meters to `getFloatTimeDomainData`** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L5887-L5898))
  - Use `Float32Array` + `getFloatTimeDomainData` instead of 8-bit `getByteTimeDomainData` for accurate metering below `-42 dB`.

---

## Phase 4: Recommended Additions

- [x] **Add automated test suite (`tests/`)**
  - Python `unittest`/`pytest` tests for `parse_wav_header` (RIFF, RF64/`ds64`, `WAVEFORMATEXTENSIBLE`, odd padding), `_fft_db_u8_single` (0 dBFS calibration across 1024/2048/4096), HTTP `Range` (suffix, open-ended, out-of-range 416), and `/api/spectrogram` headers/cache.
  - JS/headless tests for `SpeechHighlightDSP`, coordinate transforms (`timeToX`/`xToTime`, `freqToY`/`yToFreq`), and playlist transitions.

- [x] **Bundle offline CSS fallback for Tailwind utilities** ([spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html#L7-L10))
  - Inline the used Tailwind utility classes (or generate a minimal stylesheet) so `spectrogram_player.html` renders cleanly without internet access.

- [x] **Add server-side filtered WAV export endpoint (`/api/export/<id>`)** ([dope.py](file:///home/kali/home/dope/dope.py))
  - When `ffmpeg` is available, allow `EXP WAV` on >96 MB server tracks by applying bandpass, EQ, and speed filters server-side.

- [x] **Initialize git history cleanly**
  - Stage and commit [dope.py](file:///home/kali/home/dope/dope.py), [spectrogram_player.html](file:///home/kali/home/dope/spectrogram_player.html), and [TASKS.md](file:///home/kali/home/dope/TASKS.md) once ready to track implementation branches.
