# Tech Stack: Resonance

## Backend (`dope.py`, `deps_installer.py`)
- **Runtime:** Python 3.10+ standard library (`http.server`, `socketserver.ThreadingMixIn`, `ssl`, `subprocess`, `threading`, `hashlib`, `struct`, `tempfile`).
- **Optional Acceleration & Media:** `numpy` (vectorized batched `rfft`), `ffmpeg` / `ffprobe` (compressed audio decoding, spectrograms, and long server-side exports), `openssl` (temporary self-signed SAN TLS certificates).

## Frontend (`spectrogram_player.html` / modular `src/` + `tools/build_assets.py`)
- **Language & APIs:** Vanilla ES2020+ JavaScript, Web Audio API (`AudioContext`, `OfflineAudioContext`, `AudioWorkletNode`, `BiquadFilterNode`, `AnalyserNode`), HTML5 Canvas 2D, Web Workers, File/Blob slicing, and `showDirectoryPicker()`.
- **Styling & Assets:** Tailwind CSS v3 + embedded local WOFF2 fonts (`Inter`, `Share Tech Mono`), compiled offline via `tools/build_assets.py`.

## Testing & Verification
- **Test Runner:** `pytest` / `unittest` (`~/.venvs/dope/bin/python -m pytest -q tests`).
- **JS DSP Harness:** Node.js (`tests/test_frontend_dsp.py`).
- **Browser E2E:** Playwright + headless Chromium (`tests/browser_harness.py` with debug-port fallback).
