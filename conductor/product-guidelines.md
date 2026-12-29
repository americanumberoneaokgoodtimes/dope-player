# Product Guidelines: Resonance

## Engineering & Design Principles
- **Zero-Dependency Server & Self-Contained Distribution:** Keep `dope.py` on Python 3.10+ stdlib (with `numpy`, `ffmpeg`/`ffprobe`, and `openssl` strictly optional and gracefully degraded). The final `spectrogram_player.html` artifact must run completely offline with zero external network or CDN requests.
- **Modular Source Architecture:** Maintain clean separation of concerns in modular source files (e.g., `src/` modules bundled into `spectrogram_player.html` via `tools/build_assets.py`) rather than growing monolithic inline scripts.
- **Honest UI & Forensic Clarity:**
  - Never mask missing, truncated, or failed audio as silence—always render `NO DATA` hatching and explicit status badges.
  - Never silently degrade exports or provenance; surface hash errors, resampling, or fallback processing in both UI toasts/badges and `.json` sidecars.
  - Keep source recordings strictly read-only.
- **Parity Across Playback & Export:** What the investigator sees on the spectrogram, hears in real time, and exports via `EXP WAV` (or server `ffmpeg`) must match—or any difference must be explicitly documented in the `.json` sidecar.
- **Accessible & Mobile-Ready:** Support desktop and mobile Chromium (including touch gestures, scrollable panels on small screens, copyable forensic metadata, and keyboard/ARIA controls).
