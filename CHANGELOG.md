## 2026-12-16
- Restored `spectrogram_player.html` from `git HEAD` and merged hardened updates from `Dope3.html` and `Dope4.html` (2048-pt 75%-overlap `SpectralDenoiserProcessor`, `applyDenoiseParams()`, `SpeechHighlightDSP.estimateNoiseFloor`, `refNoiseFloorDb` zoomed speech masking, `trackFetchController` abort handling, playback clock re-anchoring, debounced `fftDirty` rendering, and `.blur()` UI fixes).
- Restored `dope.py` from `git HEAD` and added finite-number (`math.isfinite`) validation on `/api/spectrogram/` and `/api/export/` parameters, plus bounded `Content-Length` and thread-safe `_lock` synchronization on `POST /api/volume`.
- Added unit/integration tests in `tests/test_dope_server.py` and `tests/test_frontend_dsp.py`, and added `--disable-dev-shm-usage` / `--disable-gpu` Chromium args to `tests/test_browser_e2e.py`.
- Removed obsolete partial snippet files (`Dope3.html`, `Dope4.html`, `Dope3.py`) and old `/sdcard/dope` directory.
