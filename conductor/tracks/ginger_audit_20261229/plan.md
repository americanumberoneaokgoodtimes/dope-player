# Implementation Plan: Ginger Audit Remediation & Frontend Modularization

## Phase 1: Wave 0 — Frontend Modularization
- [ ] Task 1.1: Extract `spectrogram_player.html` into modular `src/` files and extend `tools/build_assets.py` to bundle `spectrogram_player.html`, verifying all 123 existing tests pass.

## Phase 2: Wave 1 — Core Fixes & Field Enhancements
- [ ] Task 2.1 (W1-A): Fix `dope.py` transcode disk-space error reporting, `_wav_chunks()` zero-length guard, and processed export size estimate, with tests in `tests/test_server_failures.py` and `tests/test_dope_server.py`.
- [ ] Task 2.2 (W1-B): Fix `WsolaPitchCompensator` mono-to-stereo, L/R phase lock, offline fallback, `SpectralDenoiserProcessor` ramp-out/smoothing/high-SR `N` scaling, empty-buffer `NaN` guards, and `await initAudioWorklets()` + fallback badge, with tests in `tests/test_frontend_dsp.py`.
- [ ] Task 2.3 (W1-C): Harden `SpeechHighlightDSP` with `NaN`/length guards and dynamic noise-floor threshold, with tests in `tests/test_frontend_dsp.py`.
- [ ] Task 2.4 (W1-D): Surface `sha256_error` + toast in `saveSidecar()`, fix `scanPool` worker/Blob leaks & recovery, and fix mobile `#eqPanel` scroll, viewport pinch-zoom, and copyable forensic text, with tests in `tests/test_leaks_bottlenecks.py` and `tests/test_field_browser.py`.

## Phase 3: Wave 2 — Bundle, Full Verification & Documentation
- [ ] Task 3.1: Rebuild `spectrogram_player.html` via `tools/build_assets.py`, run full `~/.venvs/dope/bin/python -m pytest -q tests` (0 skips, 0 failures), and append summary to `CHANGELOG.md`.
