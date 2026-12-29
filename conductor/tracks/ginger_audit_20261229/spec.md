# Specification: Ginger Audit Remediation & Frontend Modularization

## Summary
Remediate all P0, P1, and approved P2 findings from the 2026-12-29 Ginger Audit of Resonance (`dope.py`, `spectrogram_player.html`, `tools/build_assets.py`), while modularizing the 8,542-line frontend into focused `src/` modules bundled back into the single-file offline `spectrogram_player.html`.

## Functional Requirements
1. **Frontend Modularization (Wave 0):** Split `spectrogram_player.html` into modular `src/` JS/CSS/HTML files and extend `tools/build_assets.py` so `spectrogram_player.html` builds cleanly offline with zero new runtime dependencies and passes all 123 existing tests.
2. **Server Reliability (Wave 1-A, `dope.py`):**
   - Propagate disk-space transcode failures (`Not enough free disk space`) instead of reporting `ffmpeg needed`.
   - Guard `_wav_chunks()` against `length == 0` malformed non-data chunks.
   - Fix processed export disk-space estimate to `6` bytes/frame (24-bit stereo).
3. **Worklets & Web Audio Graph (Wave 1-B):**
   - `WsolaPitchCompensator`: mirror mono input to stereo output; lock L/R phase search together; add `runWorkletProcessorOffline` fallback in `renderProcessedSegment()`.
   - `SpectralDenoiserProcessor`: smooth `denoise` parameter, add clean disengage ramp-out and `outRing` clearing, and scale `N` for >96 kHz sample rates.
   - Guard empty/short input buffers against `NaN` poisoning in both worklets.
   - `await initAudioWorklets()` in `ensureAudioGraph()` and surface a UI badge when `AudioWorklet` falls back to filter-only.
4. **Speech Highlight DSP (Wave 1-C):**
   - Guard `computeSpeechMask()` against short `dbMatrix` and `NaN`/`Infinity` values.
   - Replace the hardcoded `-115.0 dB` active-column threshold with a dynamic/relative threshold so quiet field recordings keep stationary noise subtraction.
5. **Exports, Scan Workers & Mobile Ergonomics (Wave 1-D):**
   - `saveSidecar()`: record `sha256_error` and show a UI toast when source hashing fails.
   - `getScanPool()`: revoke Blob URLs, terminate workers on `worker.onerror`, and allow recovery instead of permanently locking to `scanPool = false`.
   - Mobile/accessibility: add `overflow-y-auto` to `#eqPanel`, remove `user-scalable=no`, and scope `user-select: none` away from forensic text (`#filenameDisplay`, `#timeDisplay`, `#badgeError`, `#badgeData`).
6. **Bundle & Full Verification (Wave 2):** Rebuild `spectrogram_player.html`, pass `~/.venvs/dope/bin/python -m pytest -q tests` with 0 skips and 0 failures, and update `CHANGELOG.md`.
