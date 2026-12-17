## 2026-12-16
- Restored `spectrogram_player.html` from `git HEAD` and merged hardened updates from `Dope3.html` and `Dope4.html` (2048-pt 75%-overlap `SpectralDenoiserProcessor`, `applyDenoiseParams()`, `SpeechHighlightDSP.estimateNoiseFloor`, `refNoiseFloorDb` zoomed speech masking, `trackFetchController` abort handling, playback clock re-anchoring, debounced `fftDirty` rendering, and `.blur()` UI fixes).
- Restored `dope.py` from `git HEAD` and added finite-number (`math.isfinite`) validation on `/api/spectrogram/` and `/api/export/` parameters, plus bounded `Content-Length` and thread-safe `_lock` synchronization on `POST /api/volume`.
- Added unit/integration tests in `tests/test_dope_server.py` and `tests/test_frontend_dsp.py`, and added `--disable-dev-shm-usage` / `--disable-gpu` Chromium args to `tests/test_browser_e2e.py`.
- Removed obsolete partial snippet files (`Dope3.html`, `Dope4.html`, `Dope3.py`) and old `/sdcard/dope` directory.
- Added modular `deps_installer.py` and `--install-deps` / `--no-deps-prompt` CLI flags in `dope.py` for interactive detection and installation of missing `ffmpeg` and `numpy`.
- Vectorized the WAV fast-path in `dope.py` (`prepare_server_spectrogram_stream`) with NumPy batched `rfft` and peak-hold.
- Optimized `paintSpectrogramFromCache()` in `spectrogram_player.html` by reusing scratch typed arrays and hoisting per-column base offsets out of the pixel loop.
- Added `tests/test_deps_installer.py` and `test_wav_spectrogram_numpy_and_fallback_parity` in `tests/test_dope_server.py`.
