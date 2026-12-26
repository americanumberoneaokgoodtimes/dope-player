"""The server must hear, filter and export what the player does."""

import cmath
import io
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import dope  # noqa: E402
from test_field_browser import tone, wav_bytes  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

HTML = ROOT / "spectrogram_player.html"
SR = 48000


def one_channel_of(channels: int, index: int, freq=100, seconds=1.0) -> bytes:
    """Only channel `index` carries a tone."""
    samples = []
    for value in tone(freq, SR, seconds):
        frame = [0.0] * channels
        frame[index] = value
        samples += frame
    return wav_bytes(samples, SR, channels=channels)


def served_export(path: Path, query: str):
    """(channels, frames as [[float per channel]]) of GET /api/export/ for one track."""
    server = dope.ResonanceHTTPServer(("127.0.0.1", 0), dope.PlayerRequestHandler, HTML, [path])
    server.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{base}/api/playlist", timeout=10) as resp:
            url = json.load(resp)["tracks"][0]["export_url"]
        with urllib.request.urlopen(f"{base}{url}?{query}", timeout=60) as resp:
            body = resp.read()
    finally:
        server.shutdown()
        server.server_close()
    with wave.open(io.BytesIO(body)) as w:
        channels, width, raw = w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
    assert width == 3, width
    values = [int.from_bytes(raw[i:i + 3], "little", signed=True) / 8388608 for i in range(0, len(raw), 3)]
    return channels, [values[c::channels] for c in range(channels)]


def peak(samples):
    return max(abs(v) for v in samples)


@unittest.skipIf(not dope.FFMPEG_BIN, "ffmpeg unavailable")
class TestServerMix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, blob):
        path = self.tmp / name
        path.write_bytes(blob)
        return path

    def test_processed_export_of_many_channels_is_an_equal_mix_in_stereo(self):
        path = self.write("six.wav", one_channel_of(6, 3))
        channels, (left, right) = self.stereo(path, "ch=L%2BR")
        self.assertEqual(channels, 2)
        self.assertAlmostEqual(peak(left), 0.5 / 6, delta=0.003)
        self.assertEqual(left, right)

    def test_processed_export_of_a_mono_file_is_stereo(self):
        path = self.write("mono.wav", wav_bytes(tone(100, SR, 1.0), SR))
        channels, (left, right) = self.stereo(path, "ch=L%2BR")
        self.assertEqual(channels, 2)
        self.assertAlmostEqual(peak(left), 0.5, delta=0.005)
        self.assertEqual(left, right)

    def stereo(self, path, query):
        channels, data = served_export(path, f"t0=0&t1=1&{query}")
        self.assertEqual(channels, 2)
        return channels, data

    @unittest.skipIf(np is None, "numpy unavailable")
    def test_spectrogram_of_a_compressed_5_1_file_mixes_every_channel_equally(self):
        wav = self.write("six.wav", one_channel_of(6, 3))  # channel 4 is the LFE of a 5.1 file
        flac = self.tmp / "six.flac"
        subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(wav),
                        "-af", "channelmap=channel_layout=5.1", str(flac)], check=True)
        levels = []
        for path in (wav, flac):
            prep = dope.prepare_server_spectrogram_stream(path, 0.0, 1.0, 64, dope.probe_audio_info(path))
            levels.append(max(b"".join(prep[5])) * 160 / 255 - 160)
        self.assertAlmostEqual(levels[1], levels[0], delta=1.0)


def web_audio_gain_db(kind, f0, q, gain_db, freq):
    """BiquadFilterNode response as the Web Audio specification defines it."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / SR
    cos, sin = math.cos(w0), math.sin(w0)
    if kind == "peaking":
        alpha = sin / (2 * q)
        b = (1 + alpha * a, -2 * cos, 1 - alpha * a)
        den = (1 + alpha / a, -2 * cos, 1 - alpha / a)
    else:
        k = 2 * math.sqrt(a) * sin / 2 * math.sqrt(2)  # shelf slope 1; Q is ignored
        s = 1 if kind == "lowshelf" else -1
        b = (a * ((a + 1) - s * (a - 1) * cos + k),
             s * 2 * a * ((a - 1) - s * (a + 1) * cos),
             a * ((a + 1) - s * (a - 1) * cos - k))
        den = ((a + 1) + s * (a - 1) * cos + k,
               -s * 2 * ((a - 1) + s * (a + 1) * cos),
               (a + 1) + s * (a - 1) * cos - k)
    z = cmath.exp(-2j * math.pi * freq / SR)
    return 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (den[0] + den[1] * z + den[2] * z * z)))


@unittest.skipIf(not dope.FFMPEG_BIN, "ffmpeg unavailable")
class TestServerEq(unittest.TestCase):
    def measured_gain(self, path, band, gain_db):
        eq = ["0"] * 8
        eq[band] = str(gain_db)
        level = []
        for bands in (["0"] * 8, eq):
            _, data = served_export(path, f"t0=0&t1=2&eq={','.join(bands)}")
            middle = data[0][SR // 2: SR * 3 // 2]
            level.append(math.sqrt(sum(v * v for v in middle) / len(middle)))
        return 20 * math.log10(level[1] / level[0])

    def test_server_eq_has_the_response_the_player_plays(self):
        # (band, centre, kind, Q) as the page defines them; probe where shelf and peak differ most
        cases = [(0, 60, "lowshelf", 0.7, 20), (7, 16000, "highshelf", 0.7, 22000),
                 (3, 1000, "peaking", 1.4, 1000)]
        with tempfile.TemporaryDirectory() as tmp:
            for band, centre, kind, q, freq in cases:
                path = Path(tmp) / f"{freq}.wav"
                path.write_bytes(wav_bytes(tone(freq, SR, 2.0, amp=0.1), SR))
                expected = web_audio_gain_db(kind, centre, q, 12, freq)
                self.assertAlmostEqual(self.measured_gain(path, band, 12), expected, delta=0.5, msg=kind)


@unittest.skipIf(shutil.which("node") is None, "node unavailable")
class TestSharedDefinitions(unittest.TestCase):
    """Rules written once in Python and once in the page must stay equal."""

    def page(self, script, *args):
        head = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const block = (re) => html.match(re)[0];
const fn = (name) => block(new RegExp('\\n      function ' + name + '\\([\\s\\S]*?\\n      \\}'));
"""
        proc = subprocess.run(["node", "-e", head + script, str(HTML), *args],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_eq_bands(self):
        bands = self.page(r"""
const EQ_BANDS = new Function(block(/const EQ_BANDS = \[[\s\S]*?\];/) + 'return EQ_BANDS;')();
console.log(JSON.stringify(EQ_BANDS.map((b) => [b.freq, b.type, b.type === 'peaking' ? b.Q : null])));
""")
        self.assertEqual(bands, [list(b) for b in dope.EQ_BANDS])

    def test_mono_mix_for_every_channel_mode(self):
        for channels in (1, 2, 4):
            values = [1000 * (i + 1) * (-1) ** i for i in range(channels * 3)]
            raw = struct.pack(f"<{len(values)}h", *values)
            modes = ["L+R", "L"] + (["R", "L-R"] if channels > 1 else []) + (["CH3", "CH4"] if channels > 3 else [])
            page = self.page(r"""
const [hex, channels, modes] = [process.argv[2], +process.argv[3], JSON.parse(process.argv[4])];
const wavToMono = new Function(fn('channelNumber') + fn('wavToMono') + 'return wavToMono;')();
const bytes = new Uint8Array(Buffer.from(hex, 'hex')).buffer;
const wav = { bitsPerSample: 16, bytesPerFrame: channels * 2, channels, audioFormat: 1 };
console.log(JSON.stringify(modes.map((m) => Array.from(wavToMono(bytes, wav, m)))));
""", raw.hex(), str(channels), json.dumps(modes))
            for mode, expected in zip(modes, page):
                got = dope._decode_pcm_bytes_to_mono(raw, channels, 16, 1, mode)
                for a, b in zip(got, expected):
                    self.assertAlmostEqual(float(a), b, places=5, msg=f"{channels} ch {mode}")


@unittest.skipIf(shutil.which("node") is None, "node unavailable")
class TestNaturalTrackEnd(unittest.TestCase):
    def advance(self, next_entry: str) -> str:
        script = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const src = html.match(/\n      function handleNaturalTrackEnd\([\s\S]*?\n      \}/)[0];
const called = [];
const state = { playMode: 'OFF', usingLocalPlaylist: false, playlistIndex: 0, playlist: [{ url: '/a' }, NEXT] };
const window = { AndroidBridge: { loadNextTrack: () => called.push('host') } };
new Function('state', 'window', 'loadTrack', 'startPlayback', 'pickRandomTrackIndex',
  'updateTransportVisuals', 'updateTimeUI', 'showToast', src + 'handleNaturalTrackEnd();')(
  state, window, (i) => called.push('page ' + i));
process.stdout.write(called.join());
""".replace("NEXT", next_entry)
        proc = subprocess.run(["node", "-e", script, str(HTML)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_a_track_the_page_can_load_is_loaded_by_the_page(self):
        self.assertEqual(self.advance("{ url: '/b' }"), "page 1")

    def test_a_placeholder_from_a_host_app_is_left_to_the_host(self):
        self.assertEqual(self.advance("{ name: 'TRACK_2' }"), "host")


if __name__ == "__main__":
    unittest.main()
