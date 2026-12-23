# Ginger Audit: Resonance Remediation Tracker

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development or superpowers:executing-plans, one task at a time. Steps use checkbox (`- [ ]`) syntax.

**Goal:** make Resonance safe to rely on in field investigation work. It must not hide events, mislabel audio, alter exports silently or expose recordings.

**Architecture:** unchanged: a Python stdlib server (`dope.py`) and one self-contained page (`spectrogram_player.html`). Fixes stay inside those two files, `deps_installer.py`, `tests/` and a new `README.md`.

**Tech stack:** Python 3 stdlib, optional NumPy, FFmpeg, Web Audio and AudioWorklet, `unittest`, Node, Playwright.

**Spec:** the audit request of 2026-12-22: "a fully functional and complete tool to use in the field for important investigation work".

## Global constraints

- The server stays zero-dependency. NumPy and FFmpeg stay optional, and a missing one is reported in the UI.
- The page works with no internet connection.
- Source audio is opened read-only.
- What is shown, heard and exported agrees, or the difference is stated on screen.
- Tests: `python3 -m unittest discover -s tests`.

## Audit scope and baseline

- Read in full: `dope.py`, `deps_installer.py`, the player's script and markup, `TASKS.md`, `CHANGELOG.md`, the browser test. CSS was checked only for offline class coverage. The other test files were run, not reviewed.
- Audited the **working tree**, which has uncommitted changes in three files. Commit them before starting.
- Baseline: 27 tests ran, all passed, 1 skipped (the browser test: Playwright is not installed). **Nothing here was checked in a real browser.**
- Evidence tags: **[RUN]** reproduced with synthetic audio or by running the code in Node. **[CODE]** established by reading the code.
- Line numbers are from the audited tree.

## Review focus

1. A short sound in a long recording: visible at every zoom level.
2. A damaged, truncated or unsupported file: a clear error, never another file's audio or a blank that looks like silence.
3. 96 kHz, 24-bit or multi-channel recorder files: nothing lost without saying so.
4. A phone on field Wi-Fi with no internet: every control works or says why not.
5. A stranger on the same network, or a web page open in the same browser: no access to recordings.

---

## Remediation status (2026-12-23)

Implemented and passing 77 automated tests, including a real headless Chromium. The task checkboxes below are left as written; this table is the current state.

| Tasks | State |
|-------|-------|
| 1-8, 10-16, 18-20 | Done. Task 1 on 3 h of 48 kHz stereo: first columns under 1 s, full overview 14 s (WAV), 42 s (FLAC). |
| 9 | Done, including channel 3 and above (channel badge / key M). |
| 17 | Done; its test was written after the fix and was not seen to fail. |
| 21 | README, TASKS correction, browser tests, and a driven pass on an SM-S948U (Chrome 160) with synthetic files including two of 5 GB. **Open:** a pass with real recorder files, and listening to the output. |

**Decisions that differ from the plan**

- Browser spectrograms run in time slices on the main thread, not a Worker.
- Server processed export renders to a temporary file; closing the page does not stop the render.
- Spectrogram responses are `no-store` instead of versioned URLs.
- `--install-deps` no longer retries pip with `--break-system-packages`.

**Playhead accuracy (click track):** 0-16 ms in headless Chromium, 6-40 ms on the phone at 1.00x and with denoise, so the 20 ms target is met on desktop only. Half speed on the phone was not reliably measured.

**Not verified:** listening quality, speaker or Bluetooth delay, Firefox (crashes in the development environment), Safari.

## Findings at a glance

| # | Pri | Finding | Evidence |
|---|-----|---------|----------|
| 1 | P0 | Zoomed-out spectrogram misses short events | RUN |
| 2 | P0 | Failed or unfinished spectrogram regions look like silence | CODE |
| 3 | P0 | A failed load shows the new file name over the old file's audio | CODE |
| 4 | P0 | Exports silently change level, bit depth, rate and processing | RUN + CODE |
| 5 | P0 | Server WAV export has an invalid length header | RUN |
| 6 | P0 | Playhead runs ahead of the sound by about 170 ms | RUN |
| 7 | P1 | Recordings readable by any web page or LAN host | RUN + CODE |
| 8 | P1 | One idle connection freezes the HTTPS server | RUN |
| 9 | P1 | Mono file in R channel mode is silent | RUN |
| 10 | P1 | AIFF and other undecodable files fail without an error | CODE |
| 11 | P1 | Large compressed files can exhaust browser memory | CODE |
| 12 | P1 | Offline, most meters and bars are invisible | RUN |
| 13 | P1 | Dropping several files loads only the first | CODE |
| 14 | P1 | Denoise and pitch-preserving speed do nothing over LAN HTTP | CODE |
| 15 | P1 | Sample rate misreported; nothing above 24 kHz visible | CODE |
| 16 | P2 | Cached spectrogram of a different recording can be shown | CODE |
| 17 | P2 | Loop-mode change breaks the playhead | CODE |
| 18 | P2 | Truncated and 64-bit WAV files handled silently or inconsistently | CODE |
| 19 | P2 | PNG and WAV exports carry no provenance | CODE |
| 20 | P2 | Startup, installer and demo-audio hazards | CODE |
| 21 | P2 | No user documentation; browser test not running; tracker overstated | CODE |

---

## P0: results that can mislead an investigation

### Task 1: Full-coverage spectrogram overview

**Finding [RUN]:** each overview column looks at one to three short FFT windows and skips everything between them. In a 1 h, 8 kHz WAV, a full-scale 0.5 s tone burst appeared in the overview in **13 of 60** random positions (22%). A continuous tone control showed correctly. Compressed files use one slice per column (`dope.py:892`), so coverage is lower still. The browser engines use the same sampling.

**Files:** `dope.py:721`, `:811-1031`; `spectrogram_player.html:4374`, `:4702`; `tests/test_dope_server.py`

**Interfaces:** produces `_column_peak_spectrum(samples, start: int, end: int, fft_size: int) -> bytes`, which takes the per-bin maximum over overlapping frames (hop `fft_size // 2`) covering all of `[start, end)`. Tasks 2 and 15 use the same column semantics.

- [ ] Test `test_overview_shows_every_burst`: 1 h WAV and FLAC, 0.5 s bursts at 20 fixed random offsets; assert each column containing a burst peaks above -20 dB. Run it and see it fail.
- [ ] Server: compute columns from every sample. Decode compressed files in one sequential FFmpeg pipe, reduce as it streams, and cache the result per file, keeping progressive output and cancellation.
- [ ] Browser: apply the same rule to the in-memory and local-WAV engines, in a Worker so playback stays smooth.
- [ ] Run the test and the suite. Record the time to first column and to full overview for a 3 h FLAC on the field device.
- [ ] If full coverage is too slow there, show a permanent "PREVIEW: not all audio scanned" badge until the full pass finishes. Never show a sampled view unmarked.

### Task 2: Unknown is not silence

**Finding [CODE]:**
- A compressed overview slice that times out or errors returns zeros (`dope.py:945-1007`). A timeout records no error, so the blank column is cached.
- The page sets `specFilledCols = actualCols` even when the response was cut short (`html:4595`), so missing data paints at the -160 dB floor.
- One failed request sets `serverSpecUrl = null` (`html:4523`), dropping the track to live mode until reload.
- Live mode draws unplayed regions at -160 dB and copies one spectrum across up to 24 skipped columns (`html:4656`).

**Files:** `dope.py`, `spectrogram_player.html`, `tests/`

- [ ] Test `test_failed_slice_is_reported_and_not_cached`: force one slice to time out; assert the response marks it and a second request recomputes it.
- [ ] Test (Node) `test_short_response_leaves_columns_unfilled`: feed half the bytes; assert `specFilledCols` is half.
- [ ] Paint unavailable columns with a hatched "NO DATA" pattern, distinct from every colormap colour. Do not copy live columns across gaps.
- [ ] Keep `serverSpecUrl` after a failure, retry on the next view change, and show a persistent error badge.

### Task 3: Never show one file's name over another's audio

**Finding [CODE]:** `loadTrack` writes the new name before loading (`html:6787`). On failure it only shows a 2 s toast: the old buffer, spectrogram and `state.filename` remain, the display shows the new name, and `isPlaying` stays true although the source was stopped.

**Files:** `spectrogram_player.html:6775-6880`, `loadExternalTrack`, `activateStreamTrack`; `tests/test_browser_e2e.py`

**Interfaces:** produces `clearLoadedAudio(reason: string): void`, which resets buffer, stream, spectrogram, selection and transport and shows a persistent "LOAD FAILED: name" state.

- [ ] Test `test_corrupt_second_file_clears_view`: load a good WAV, then a 100-byte junk `.wav`; assert the canvas is cleared, the error state is shown and Play does nothing.
- [ ] Call `clearLoadedAudio` at the start of every load and on every failure path, including the stream fallback when the media element raises `error`.

### Task 4: Exports say what they are

**Finding:**
- **[RUN]** Volume defaults to 80% (`html:2060`) and is applied to exports (`html:6281`): a 0.5 peak source exported at 0.4.
- **[RUN]** A 24-bit 96 kHz source exported as 16-bit (`dope.py:671`).
- **[CODE]** Server export sends no denoise setting, so files over 96 MB export without the denoising you hear.
- **[CODE]** Server and browser filters differ: the server cascades four high-pass and four low-pass stages and uses peaking EQ for the shelf bands; the browser applies an FFT mask plus biquads, or the mask alone at speeds other than 1x.
- **[CODE]** Browser export is resampled to the audio device rate and forced to stereo. Its compressor adds automatic make-up gain.
- **[RUN]** The denoiser delays audio by 2047 samples (42.6 ms), and browser export does not trim it (`html:6494`), so the clip starts late and loses its end.
- **[CODE]** `-map_metadata -1` (`dope.py:666`) removes recorder timestamps.

**Files:** `dope.py:599-680`, export handler; `spectrogram_player.html:6262-6560`; `tests/`

**Interfaces:** two explicit actions. **EXPORT ORIGINAL**: `/api/export/<id>?mode=original&t0&t1`, source rate, bit depth and channels, no DSP, gain 1.0, metadata kept. **EXPORT PROCESSED**: what is heard, with volume excluded unless the user ticks "apply volume".

- [ ] Test `test_original_export_is_bit_exact`: 24-bit 96 kHz WAV; exported PCM equals the source frames from `t0` to `t1`.
- [ ] Test `test_processed_export_ignores_monitor_volume`.
- [ ] Test (Node) `test_export_latency_is_trimmed`: an impulse stays at its sample index within 1 sample with denoise on.
- [ ] Add original export for server files and for local WAV (slice the file directly, no decoding).
- [ ] Processed export: match the browser chain on the server, or refuse with a message naming each setting it cannot apply.

### Task 5: Valid WAV files from the server

**Finding [RUN]:** FFmpeg writes to a pipe, so the RIFF and data sizes are both `0xFFFFFFFF`. Strict forensic and editing tools may reject the file or misread its length. Outputs over 4 GB have no RF64 form.

**Files:** `dope.py:1650-1790`

- [ ] Test `test_export_header_sizes_match_length`: RIFF size is `len - 8` and data size matches the payload.
- [ ] Render to a temporary file with `-rf64 auto`, send it with `Content-Length`, delete it afterwards. Check free space first.
- [ ] In the page, download through a link instead of `resp.blob()`, so a long export is not held in memory.

### Task 6: Playhead and sound agree

**Finding [RUN]:** once the worklets load, the pitch stage is always in the path and delays audio by 8192 samples (170.7 ms at 48 kHz) even at 1.00x. Denoise adds 42.6 ms. The playhead, timecode and meters are not compensated, so a time noted from the display is wrong. `TASKS.md` records this as a fix for a latency jump.

**Files:** `spectrogram_player.html:3187`, `:3419`, `:3742`

- [ ] Test (Node): pitch ratio 1.0 gives 0 samples of latency.
- [ ] Bypass the pitch node at 1.00x, and in stream mode always.
- [ ] Add `getPipelineLatencySec(): number` and subtract it in `getLiveCurrentTime` during playback.
- [ ] Verify with a click track in a real browser: displayed time within 20 ms.

---

## P1: security, failures and missing function

### Task 7: Protect the recordings

**Finding:** **[RUN]** a request with `Host` and `Origin` of another site got the playlist, with `Access-Control-Allow-Origin: *` (`dope.py:1255`). So any web page open on the same machine can list and download the audio. **[CODE]** There is no authentication, so `--host 0.0.0.0` exposes everything to the network; `POST /api/rescan` and `/api/volume` are open too.

- [ ] Tests: foreign `Host` gets 403; no CORS headers are sent; a LAN bind without a token gets 401.
- [ ] Remove CORS (the page is same-origin) and allow only expected `Host` values.
- [ ] For non-loopback binds, generate a token, print it in the URL, and set it as an HttpOnly cookie. Warn when the bind is not HTTPS.

### Task 8: HTTPS must not block

**Finding [RUN]:** the listening socket is wrapped (`dope.py:1945`), so the TLS handshake runs in the accept loop. One silent client stopped all other requests until it left.

- [ ] Test `test_idle_tls_client_does_not_block`.
- [ ] Wrap each connection in its handler thread with a handshake timeout; give the handler a socket timeout.

### Task 9: Channel modes on mono files

**Finding [RUN]:** mono FLAC with `ch=R` gives a -160 dB spectrogram and a silent export (`dope.py:365`, `:631`). Live playback upmixes first, so you hear audio while the display and export are blank.

- [ ] Test L, R and L+R on mono WAV and FLAC: identical and non-silent.
- [ ] Use the channel count: map R to the only channel when it is 1. Disable L-R for mono with a message.
- [ ] For more than 2 channels, show the count and let the user pick a channel; today only the first two are used in the browser while the server averages all.

### Task 10: Unsupported formats fail loudly

**Finding [CODE]:** AIFF is advertised, but Chromium can decode it in neither Web Audio nor `<audio>`. The player falls back to stream mode, never checks for a media error, and says "Click Play to start stream" (`html:3661`).

- [ ] Test: an AIFF load shows "cannot play this format in this browser".
- [ ] With the server, transcode to WAV on the fly (`/api/audio/<id>?as=wav`, seekable). Without it, show the error through `clearLoadedAudio`.

### Task 11: Memory limits by decoded size

**Finding [CODE]:** the 96 MB stream threshold is file size (`html:1994`). A 96 MB, 128 kbps MP3 is about 100 minutes, which decodes to about 2.3 GB of float samples.

- [ ] Test: a track whose duration × rate × channels × 4 exceeds 512 MB uses stream mode.
- [ ] Decide from probed duration (server info, WAV header or media metadata); keep the byte threshold as a backstop.
- [ ] Without a server, large compressed files show only a live map. Say so on screen.

### Task 12: Real offline support

**Finding [RUN]:** the page loads Tailwind and fonts from the internet (`html:206`, `:209`). The local fallback has no rule for about 90 class names, including the fills for the volume bar, both level meters, load bars, scrubber progress and EQ. Offline they are invisible. The CDN script also runs with access to the loaded audio.

- [ ] Test `test_no_external_urls`: no `http(s)://` in `src` or `href`.
- [ ] Test: every Tailwind class in the markup and script has a local rule.
- [ ] Generate the full CSS once, inline it, remove the CDN tags, embed the fonts or use system fonts.

### Task 13: Multi-file drag and drop

**Finding [CODE]:** the drop handler awaits inside `for (const it of items)` (`html:7585`). The browser empties `DataTransferItemList` after the first await, so only the first item is read.

- [ ] Test: drop three files; the playlist has three.
- [ ] Call `webkitGetAsEntry()` for every item before the first `await`.
- [ ] Make the folder picker recurse like drag and drop does (`html:7082`).

### Task 14: Say when processing is unavailable

**Finding [CODE]:** AudioWorklet needs HTTPS or localhost. Over LAN HTTP the denoise fader still shows a percentage but only a gentle high-pass and shelf act, and speed changes shift pitch despite the "Pitch-Preserving" label.

- [ ] Test: with `audioWorklet` undefined, the denoise fader shows "UNAVAILABLE".
- [ ] Label both faders accordingly, and have the server print the HTTPS instruction on a LAN bind.

### Task 15: True sample rate and high frequencies

**Finding [CODE]:** `decodeAudioData` resamples to the device rate, so the displayed rate and exports are not the file's. The view is capped at 24 kHz (`html:4131`, `:6742`) and the server resamples compressed files to 48 kHz at most (`dope.py:703`). Ultrasonic content in 96/192 kHz recordings cannot be seen.

- [ ] Test: a 96 kHz file with a 35 kHz tone shows it, and the header reads 96 kHz.
- [ ] Take rate and channels from the file header; analyse at source rate; raise the view limit to source Nyquist.

---

## P2: reliability, provenance and upkeep

### Task 16: No stale cache across recordings

**Finding [CODE]:** track IDs hash the relative path (`dope.py:1176`) and spectrograms are sent `max-age=300`. A replaced file, or the same file name in another case folder after a restart, can reuse the browser's cached image.

- [ ] Test: replacing a file changes its spectrogram URL.
- [ ] Put size and mtime in the URL or an `ETag`, and send `Cache-Control: no-cache`.

### Task 17: Loop-mode changes during playback

**Finding [CODE]:** toggling repeat does not re-anchor the clock (`html:3742`). Leaving RPT after several loops pins the playhead at the end while audio continues.

- [ ] Test (Node): after 3 loops, switching mode keeps the playhead within 50 ms.
- [ ] Re-anchor `playbackStartOffset` and `playbackStartCtxTime` whenever loop state or the selection changes.

### Task 18: Damaged and unusual WAV files

**Finding [CODE]:** a `data` size larger than the file is clipped with no warning (`dope.py:197`). A size wrapped past 4 GB without RF64 would show only part of the file. The browser parser rejects 64-bit float (`html:4361`) although both decoders handle it.

- [ ] Tests: truncated file reports `warnings`; wrapped size is detected; 64-bit float parses in both.
- [ ] Return `warnings: list[str]` from `/api/info` and show them persistently.
- [ ] Return JSON errors, not a dropped connection, when a file vanishes or is unreadable.

### Task 19: Provenance on exports

**Finding [CODE]:** the PNG stamp has only name, time and frequency range, in a box capped at 340 px. WAV exports record nothing, and repeat exports get the same name.

- [ ] Test: each export has a sidecar with source name, SHA-256, size, start and end time, every DSP setting, app version and export time.
- [ ] Add `/api/hash/<id>` (cached) and Web Crypto hashing for local files. Put the range in the file name. Stamp channel mode, dB range and FFT size on the PNG.
- [ ] Label the voice mask on screen and in exports as a heuristic aid, not evidence of speech.

### Task 20: Startup, installer and demo hazards

**Finding [CODE]:**
- A wrong `--dir` gives an empty playlist with no error; a busy port gives a traceback; the printed URL says `localhost` even for LAN binds.
- The installer can run `sudo apt-get` and retries pip with `--break-system-packages` after one "y". On Termux, NumPy should come from `pkg`.
- Synthetic demo audio is always generated and loaded at startup (`html:7682`), even with a mounted folder, and can be taken for real material.

- [ ] Tests: bad `--dir` and busy port exit non-zero with one clear line; the Termux command uses `pkg install -y python-numpy`.
- [ ] Ask separately before `--break-system-packages`; print the LAN URL.
- [ ] Load demos only on request, with a "DEMO" badge.

### Task 21: Documentation and verification

**Finding [CODE]:** there is no README or dependency list. The only browser test is skipped here, so no real-browser behaviour is verified. `TASKS.md` marks items done that are not: the offline CSS bundle (Task 12) and not synthesizing the demo at startup (Task 20).

- [ ] Write `README.md`: install, field and offline setup, LAN and HTTPS, formats, limits, what each export preserves.
- [ ] Install Playwright and Chromium; extend the browser test to cover Tasks 3, 6, 10, 12 and 13; fail the release if it is skipped.
- [ ] Do a manual pass on the target phone with real recorder files, including one over 4 GB and one multi-hour compressed file.
- [ ] Correct `TASKS.md`.

---

## Order of work

1. Commit the current changes.
2. Tasks 3, 4, 5, 6 (small, high impact).
3. Tasks 1 and 2 together (largest change).
4. Tasks 7 and 8 before any use on a shared network.
5. Tasks 9 to 15, then 16 to 21.

**Until Tasks 1 to 6 are done:** do not rely on the zoomed-out view to rule out a sound (zoom in and step through), keep the original file as the evidence copy, and treat displayed times as approximate.

## Not covered

Bookmarks, annotations and saved sessions do not exist. An investigation tool would likely benefit from them, but they are new features, not flaws, and need a decision first.
