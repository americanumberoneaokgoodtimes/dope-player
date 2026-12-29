## 2026-12-29 (MP3 channel-mode spectrogram redraw)
- Player: cycling the channel mode (`L+R`, `L`, `R`, `L-R`) on a large local MP3 now redraws the spectrogram for the selected channel instead of keeping the previous channel's picture.
- Added `test_a_large_mp3_redraws_on_channel_mode_change` in `tests/test_leaks_bottlenecks.py`.

## 2026-12-28 (large MP3 without the server)
- Player: a large MP3 picked in the page now gets its full spectrogram (it showed only the live map). Its frames are indexed once and decoded about 30 s at a time, and its length comes from the frame count.

## 2026-12-27 (leaks and bottlenecks)
- Server: stopping with SIGTERM or closing the terminal now removes temporary files, as Ctrl+C does.
- Server: converted WAV copies are limited to 4 GB (the two newest are always kept), and a conversion that would not fit on disk is refused.
- Server: one stall watchdog per decode instead of a new thread for every 64 KB.
- Server: a spectrogram stream dropped before its first byte now stops ffmpeg at once.
- Player: dragging the seek bar is heard as before, but smoothly: each jump is a 25 ms crossfade, at most about every 90 ms, and holding still plays on from that spot.
- Player: a track that fails to decode slowly no longer replaces a newer one.
- Player: source hashing runs in a worker; processed export frees its copies sooner (output is byte-identical).
- Player: an idle player redraws 10 times a second, and the live map about 13, instead of every frame.
- Player: play, pause and seek fade over 25 ms instead of cutting, so they no longer click.
- Player: a processed export from memory no longer copies the selection first or builds the file as one array.
- Server: a processed or original export is stopped when its client leaves, and when the server stops.
- Server: temporary files of a force-killed server are removed at the next start.
- Selection by dragging on the spectrogram is unchanged.
- Added `tests/test_leaks_bottlenecks.py`.

## 2026-12-26 (scan progress and probe retries)
- Player: on long views the progress bar no longer reaches 100% and hides when only the preview is done; one bar now covers the preview and the full scan.
- Server: a file that could not be probed is tried again after 30 s, when it changes, or on rescan, instead of on every request.

## 2026-12-26 (quality audit fixes)
- Server: when `ffprobe` cannot report a file's channel count, it is no longer assumed to be 2. The server says so, refuses the spectrogram and processed export (original export still works), and probes again next time. The player hides the rate badge.
- Server: an unreadable WAV header is logged and shown as a file warning.
- Server: export and transcode `ffmpeg` runs are stopped after 300 s plus the audio length, and one file's transcode no longer blocks another's.
- Removed the unused `SPEC_BINS` constant and the `setServerIndex` call.
- Added `tests/test_server_failures.py`.

## 2026-12-26 (architecture review fixes)
- Server: L+R of more than two channels is now an equal mix, as in the player, in compressed spectrograms (ffmpeg's downmix dropped the LFE channel of 5.1 files) and in processed exports (which kept every channel). Processed exports of mono files are now stereo, as the sidecar says.
- Server: the 60 Hz and 16 kHz EQ bands of processed exports are shelf filters, as heard in the player (were peaking filters). Long exports made earlier with those bands raised or cut differ from what was heard.
- Player: server tracks load through the same code as local ones, so Previous in shuffle returns to the track you left. The injected bridge now only supplies the playlist, volume and folder reload.
- Split `drawOverlay`, `computeSpeechMask` and `_handle_export` into smaller functions; outputs unchanged.
- Added `tests/test_server_page_parity.py` and `tests/test_server_playlist_browser.py`.

## 2026-12-16
- Restored `spectrogram_player.html` from `git HEAD` and merged hardened updates from `Dope3.html` and `Dope4.html` (2048-pt 75%-overlap `SpectralDenoiserProcessor`, `applyDenoiseParams()`, `SpeechHighlightDSP.estimateNoiseFloor`, `refNoiseFloorDb` zoomed speech masking, `trackFetchController` abort handling, playback clock re-anchoring, debounced `fftDirty` rendering, and `.blur()` UI fixes).
- Restored `dope.py` from `git HEAD` and added finite-number (`math.isfinite`) validation on `/api/spectrogram/` and `/api/export/` parameters, plus bounded `Content-Length` and thread-safe `_lock` synchronization on `POST /api/volume`.
- Added unit/integration tests in `tests/test_dope_server.py` and `tests/test_frontend_dsp.py`, and added `--disable-dev-shm-usage` / `--disable-gpu` Chromium args to `tests/test_browser_e2e.py`.
- Removed obsolete partial snippet files (`Dope3.html`, `Dope4.html`, `Dope3.py`) and old `/sdcard/dope` directory.
- Added modular `deps_installer.py` and `--install-deps` / `--no-deps-prompt` CLI flags in `dope.py` for interactive detection and installation of missing `ffmpeg` and `numpy`.
- Vectorized the WAV fast-path in `dope.py` (`prepare_server_spectrogram_stream`) with NumPy batched `rfft` and peak-hold.
- Optimized `paintSpectrogramFromCache()` in `spectrogram_player.html` by reusing scratch typed arrays and hoisting per-column base offsets out of the pixel loop.
- Added `tests/test_deps_installer.py` and `test_wav_spectrogram_numpy_and_fallback_parity` in `tests/test_dope_server.py`.

- Hardened `dope.py` backend (Milestone 1): added chunked `/api/export/` streaming via `subprocess.Popen` with immediate disconnect `kill()`, two-stage seeking via `_build_accurate_ffmpeg_export_cmd()`, cancellable overview `ffmpeg` workers in `prepare_server_spectrogram_stream()`, preserved `AndroidBridge.loadNextTrack`/`loadPrevTrack` across rescans, lock-protected `GET /api/volume` + `HEAD` routes, and `_sanitize_ffmpeg_stderr_tail()` with dependency/cache refresh on rescan.
- Hardened `spectrogram_player.html` frontend DSP & playback reliability (Milestone 2): added shared `computeDenoiseFilterParams()` and `shouldEngageExportLimiter()`, offline `playbackSpeed` + `SpectralDenoiserProcessor` + `WsolaPitchCompensator` parity with `runWorkletProcessorOffline()` fallback in `exportFilteredAudioWav()`, 2048-pt 75%-overlap COLA `applySpectralRoiMaskToChannels()` + `getActiveSpectralSelection()` ROI export isolation, demo vs server bridge guard in `setServerPlaylist()` / `handleNaturalTrackEnd()`, async `ensureAudioGraph()` / `startPlayback()` awaiting `audioCtx.resume()` before capturing `playbackStartCtxTime`, and safe `readSafeHttpErrorDetail()` UI error toasts.
- Expanded automated tests (Milestone 3) in `tests/test_dope_server.py` and `tests/test_frontend_dsp.py` covering chunked `/api/export/` streaming + client-disconnect `kill()`, read-only `/sdcard` large-file streaming, two-stage seeking + `speed=0.5` + `alimiter` parity, overview `ffmpeg` cancellation & cache isolation, `HEAD` routes & lock-protected `/api/volume`, sanitized `ffmpeg` stderr tails + dependency rescan, `BRIDGE_SCRIPT` empty-to-non-empty rescan, and Node.js tests for `computeDenoiseFilterParams`, `shouldEngageExportLimiter`, `applySpectralRoiMaskToChannels`, `exportFilteredAudioWav`, and `ensureAudioGraph()` `resume()` await.
- Repaired `dope.py` export headroom & cancellation log guard: prepended `aformat=sample_fmts=fltp` and set `alimiter=limit=0.99:level=disabled` in `_build_accurate_ffmpeg_export_cmd()`, and guarded `_extract_col` non-zero exit logging with `not cancel_event.is_set()`.
- Fixed `state.spectral_selection` clearing in `spectrogram_player.html` (`clearSelection()`, `applyLoadedBuffer()`, `activateStreamTrack()`, `handlePointerEnd()`, and `bindScrubber()`, plus initial `state.spectral_selection: null`).
- Added Gate 2 regression tests in `tests/test_dope_server.py` (`test_export_eq_boost_limiter_prevents_s16_hard_clipping`) and `tests/test_frontend_dsp.py` (`test_short_roi_dc_zeroing_and_spectral_selection_clearing_in_node`).

- Fixed 5 bugs in `spectrogram_player.html`: resolved `ReferenceError` (`bins` and `c0` out of scope) in `paintSpectrogramFromCache()` formant glow rendering, removed duplicate unclosed `.fader-track-plate` `<div>` in `#faderDenoise`, fixed `handleNaturalTrackEnd()` so `SHF` mode picks a random track on server playlists instead of advancing sequentially, cleared `state.serverExportUrl` in `clearStreamResources()` so local >96 MB streams do not export a previous server track, and handled active `state.selection` looping in `els.streamAudio.onended` when a selection ends at EOF.
- Improved spectrogram and voice highlighting performance/quality in `spectrogram_player.html` and `dope.py`: replaced O(N log N) `.sort()` percentile calls in `SpeechHighlightDSP` with O(N) `quickselect()`, added sub-harmonic octave-doubling guard for fundamental F0 tracking and 2-column multi-tap temporal coherence smoothing, precomputed `SPEECH_ALPHA_LUT` and cached Y-axis/per-layer bin mappings (`cachedYKey` & `_yMapCache`) in `paintSpectrogramFromCache()` with fast-path halo skipping, and clamped WAV byte reads in `dope.py` (`prepare_server_spectrogram_stream`) to the `data` chunk boundary.

## 2026-12-23 (Ginger Audit remediation, `2026-12-22-GINGER_AUDIT-Claude.md`)
- Spectrograms (server, in-memory, local WAV) now cover every sample; failed or unplayed regions are hatched NO DATA.
- A failed load clears the view instead of showing the previous audio under the new name.
- New EXP ORIG (bit-exact) export; EXP WAV is 24-bit at source rate, excludes monitor volume, trims processor latency; both write a `.json` provenance file with SHA-256.
- Server exports are complete WAV files with valid headers.
- Playhead compensates processing latency; the pitch stage is bypassed at 1.00x.
- Server: same-origin only (CORS removed), `Host` check, access token on network binds, per-connection TLS handshake.
- AIFF and 64-bit float WAV playback; source sample rate kept and shown; view extends to source Nyquist.
- Offline: stylesheet and fonts embedded, CDN removed. Multi-file drag and drop and recursive folder mount fixed.
- No demo audio at startup (DEMO button in the track list). Installer no longer overrides system Python protection without a separate yes.
- Added `README.md`, `tools/build_assets.py`, browser tests on a real Chromium.
- Channels 3 and up of multi-channel files can be isolated; L+R is an equal mix of all channels.
- WAV files past 4 GB without RF64 are now read and played to their full length (server and local); truncated local files are flagged.
- An export records and reads the file that was loaded when the button was pressed, even if another track is loaded while it runs.
- Audio that ends before its estimated duration is shown as NO DATA, not silence.
- CLOCK DELAY control in the EQ panel lines the clock and playhead up with speaker or Bluetooth output.
- Large streamed files are drawn with the isolated channel from the first view; before, the picture could show the L+R mix (or nothing, for L-R on a mono file) under another channel's label.
- Faster spectrograms: a labelled preview of long views first, and the analysis runs on several cores in background workers. On the development phone, a full hour of 48 kHz stereo WAV finished in about 7 s instead of 22 s, with an identical picture.
- A file that becomes unreadable mid-scan (card removed, file rewritten) is now hatched as NO DATA with a message, instead of staying on PREVIEW · SCANNING.
- The dependency installer offers `--break-system-packages` only when this Python is system-managed, not after any pip failure.
- Exports made from the built-in demo audio say so: `"synthetic": true` in the JSON record and SYNTHETIC DEMO on the PNG.
- Spectrogram recompute repaints a few times a second instead of after every work slice (15 s to 5 s or less on the test phone).
