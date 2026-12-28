# Resonance

A spectrogram audio player for examining field recordings, including very long ones. It is one self-contained page (`spectrogram_player.html`) and an optional Python server (`dope.py`).

## Run it

```bash
python3 dope.py --dir /path/to/recordings          # opens http://localhost:8000/
```

Or open `spectrogram_player.html` directly and pick files. Nothing is fetched from the internet in either case.

| Need | For |
|------|-----|
| Python 3.10+ | the server |
| NumPy | complete zoomed-out spectrograms of long files (without it they are labelled PREVIEW) |
| FFmpeg and ffprobe | compressed formats (FLAC, MP3, ...) on the server |
| A Chromium-based browser | the tested browser |
| `openssl` | `--https` |

On Termux: `pkg install python python-numpy ffmpeg openssl-tool`.

## Use it from a phone or another computer

```bash
python3 dope.py --dir /path/to/recordings --host 0.0.0.0 --https
```

Open the address the server prints, **including `?token=...`**. Anyone with that address can read the recordings. The certificate is self-signed, so the browser will warn once. Use the IP address, not a host name such as `phone.local`.

Without `--https`, denoise is unavailable, speed changes shift pitch, and audio and token travel unencrypted.

## What you see

- Each column of the spectrogram is the peak over **all** the audio it covers, so short sounds stay visible when zoomed out. They can look faint: zoom in to examine them.
- Long views show a rough picture first, labelled **PREVIEW · SCANNING**. Until the label goes, a short sound can be missing.
- **Red hatching means no data** (not yet played, or the spectrogram failed). It is not silence.
- Badges at the top show the file's sample rate and channel count, warnings (such as a truncated file) and load failures.
- The voice/whisper mask is a heuristic aid. It is not evidence that speech is present.

## Exports

| Button | Content |
|--------|---------|
| EXP ORIG | The selected time range with no processing: source rate, bit depth and channels. Bit-exact for PCM/float WAV. The frequency band of a selection is ignored. |
| EXP WAV | What you hear: channel mode, selected band, EQ, denoise and speed, as 24-bit stereo at source rate. Monitor volume is applied only if **VOL** is ticked. |
| SNAP PNG | The current view, stamped with file, times and analysis settings. |

Each WAV export is saved with a `.json` file recording the source name and SHA-256, the time range and every processing setting. Your browser may ask to allow multiple downloads. **Keep the original recording as the evidence copy.**

## Limits

- Files over 96 MB, or over 512 MB once decoded, play as a stream.
- Without the server, large WAV, AIFF and MP3 files get a full spectrogram. Other large **compressed** files (M4A, FLAC, OGG, ...) show only a live map that fills in as it plays.
- With more than two channels, L+R is an equal mix of all of them, and the channel badge (key M) also steps through channel 3 and up.
- EXP ORIG on a compressed file needs the server, which decodes it (not the original compressed bytes).
- A very long processed selection is rendered by the server with slightly different band filters and no denoise; the `.json` file says so.
- AIFF is converted to WAV for playback, with identical samples. Compressed AIFF is not supported.
- Tested on Chrome 160 on an Android 17 phone (SM-S948U). Firefox and Safari have not been tested.
- The clock matched a click track to within 16 ms on desktop and 40 ms on that phone (normal speed and with denoise; half speed was not reliably measured on the phone). Speaker or Bluetooth delay is not included: if you hear sounds after the playhead passes them, raise **CLOCK DELAY** (in the EQ panel) until they line up. It is remembered in this browser and does not affect exports or selections.
- At high quality the phone takes a few seconds to draw a new view.

## Development

```bash
uv venv ~/.venvs/dope && uv pip install --python ~/.venvs/dope/bin/python playwright pytest numpy
~/.venvs/dope/bin/python -m playwright install chromium
~/.venvs/dope/bin/python -m pytest -q tests
```

Node is also required. Browser tests are **skipped** without Playwright, so check the summary shows no skips before relying on a run.

The page's stylesheet and fonts are embedded. After changing Tailwind classes, run `tools/build_assets.py` (instructions at the top of the file).
