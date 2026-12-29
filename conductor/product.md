# Product Guide: Resonance

## Overview
Resonance is an offline-first spectrogram audio player and optional local HTTP/HTTPS host server (`dope.py` + `spectrogram_player.html`) built for examining field recordings, including very long multi-gigabyte (4+ GB) files, in desktop and mobile Chromium browsers.

## Target Users
- Field investigators, audio analysts, and researchers reviewing long-duration recordings where short acoustic events must remain visible at every zoom level and provenance matters.

## Core Goals & Principles
1. **Zero-network, offline-first operation:** All CSS and WOFF2 fonts (`Inter`, `Share Tech Mono`) are embedded; nothing is fetched from the internet.
2. **Evidence integrity:** Peak-hold spectrograms ensure brief transients are not skipped when zoomed out; unreadable or unplayed regions are hatched red (**NO DATA**), never drawn as silence.
3. **Verifiable exports:** `EXP ORIG` (bit-exact PCM/float WAV slice), `EXP WAV` (24-bit stereo processed audio), and `SNAP PNG` (stamped screenshot) automatically include `.json` sidecars recording source name, SHA-256 hash, time range, and all processing settings.
4. **Field DSP & multi-channel support:** Channel isolation (`L+R` equal mix, `L`, `R`, `L-R`, and channels 3+), 8-band EQ, bandpass ROI selection, 2048-pt 75%-overlap spectral denoiser, WSOLA pitch-preserving speed control, and heuristic speech/whisper highlighting.
5. **Safe local/LAN hosting:** Same-origin only (no CORS), `Host` header validation, `?token=` + `HttpOnly; SameSite=Strict` cookie auth on non-loopback binds, and `--https` self-signed SAN certificates for LAN `AudioWorklet` support.
