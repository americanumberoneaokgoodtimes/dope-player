"""When a tool fails or a file is damaged, the server says so instead of guessing."""

import contextlib
import io
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import dope  # noqa: E402
from test_field_browser import tone, wav_bytes  # noqa: E402
from test_server_page_parity import one_channel_of  # noqa: E402

HTML = ROOT / "spectrogram_player.html"


class Served(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        # /api/playlist looks for the tools again, which would undo a test's stand-ins
        self.patch(dope, "refresh_runtime_dependencies", lambda: None)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, *paths):
        server = dope.ResonanceHTTPServer(("127.0.0.1", 0), dope.PlayerRequestHandler, HTML, list(paths))
        server.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        return server

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=30) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    def track(self):
        return json.loads(self.get("/api/playlist")[1])["tracks"][0]


@unittest.skipIf(not (dope.FFMPEG_BIN and dope.FFPROBE_BIN), "ffmpeg unavailable")
class TestUnknownChannelCount(Served):
    def six_channel_flac(self):
        wav, flac = self.tmp / "six.wav", self.tmp / "six.flac"
        wav.write_bytes(one_channel_of(6, 3))
        subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(wav),
                        "-af", "channelmap=channel_layout=5.1", str(flac)], check=True)
        return flac

    def test_nothing_is_guessed_or_mixed_when_the_probe_is_unavailable(self):
        path = self.six_channel_flac()
        self.patch(dope, "FFPROBE_BIN", None)
        self.serve(path)
        track = self.track()

        info = json.loads(self.get(track["info_url"])[1])
        self.assertIsNone(info["channels"])
        self.assertIsNone(info["sample_rate"])
        self.assertFalse(info["has_spectrogram"])
        self.assertIn("channel count", " ".join(info["warnings"]))

        status, body = self.get(track["spec_url"] + "?t0=0&t1=1&cols=64")
        self.assertEqual(status, 500)
        self.assertIn("channel count", json.loads(body)["detail"])
        status, body = self.get(track["export_url"] + "?t0=0&t1=1")
        self.assertEqual(status, 503)
        self.assertIn("channel count", json.loads(body)["error"])

        status, body = self.get(track["export_url"] + "?t0=0&t1=1&mode=original")
        self.assertEqual(status, 200)
        with wave.open(io.BytesIO(body)) as w:
            self.assertEqual(w.getnchannels(), 6)  # untouched, so nothing to guess

    def test_an_unreadable_file_is_not_probed_on_every_request(self):
        path = self.tmp / "broken.flac"
        path.write_bytes(b"not audio")
        server = self.serve(path)
        probed, probe, now = [], dope.probe_audio_info, [1000.0]
        self.patch(dope, "probe_audio_info", lambda p: probed.append(p) or probe(p))
        self.patch(dope.time, "monotonic", lambda: now[0])

        for _ in range(3):
            self.assertIsNone(server.get_audio_info(path)["channels"])
        self.assertEqual(len(probed), 1)

        now[0] += dope.FAILED_PROBE_TTL + 1  # it may have been a passing fault
        server.get_audio_info(path)
        self.assertEqual(len(probed), 2)

        path.write_bytes(b"still not audio")  # a changed file is looked at straight away
        server.get_audio_info(path)
        self.assertEqual(len(probed), 3)

        server.rescan_playlist()  # asking for a rescan asks again
        server.get_audio_info(path)
        self.assertEqual(len(probed), 4)

    def test_a_failed_probe_is_tried_again(self):
        path = self.six_channel_flac()
        server = self.serve(path)
        with patch.object(dope, "FFPROBE_BIN", None):
            self.assertIsNone(server.get_audio_info(path)["channels"])
        self.assertEqual(server.get_audio_info(path)["channels"], 6)


class TestDamagedHeader(Served):
    def test_a_wav_header_that_cannot_be_read_is_a_warning(self):
        path = self.tmp / "nodata.wav"
        fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
        path.write_bytes(b"RIFF" + struct.pack("<I", 28) + b"WAVEfmt " + struct.pack("<I", 16) + fmt)
        self.serve(path)
        info = json.loads(self.get(self.track()["info_url"])[1])
        self.assertIn("WAV header", " ".join(info["warnings"]))

    def test_a_parser_failure_is_logged(self):
        path = self.tmp / "a.wav"
        path.write_bytes(wav_bytes(tone(100, 8000, 0.1), 8000))
        log = io.StringIO()
        with patch.object(dope.struct, "unpack_from", side_effect=struct.error("boom")), \
                contextlib.redirect_stdout(log):
            self.assertIsNone(dope.parse_wav_header(path))
        self.assertIn("a.wav", log.getvalue())
        self.assertIn("boom", log.getvalue())


class TestStuckDecoder(Served):
    """A stand-in ffmpeg that hangs on any input whose name contains 'stuck'."""

    def setUp(self):
        super().setUp()
        fake = self.tmp / "ffmpeg"
        fake.write_text(
            f"#!{sys.executable}\nimport sys, time\n"
            "if any('stuck' in a for a in sys.argv[1:-1]):\n    time.sleep(20)\n"
            "open(sys.argv[-1], 'wb').write(b'x' * 100)\n"
        )
        fake.chmod(0o755)
        self.patch(dope, "FFMPEG_BIN", str(fake))
        self.wav = wav_bytes(tone(100, 8000, 0.5), 8000)

    def file(self, name):
        path = self.tmp / name
        path.write_bytes(self.wav)
        return path

    def test_a_stuck_export_ends_with_an_error(self):
        self.patch(dope, "FFMPEG_TIMEOUT_BASE", 1)
        self.serve(self.file("stuck.wav"))
        url = self.track()["export_url"]
        started = time.monotonic()
        status, body = self.get(url + "?t0=0&t1=0.5")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(status, 500)
        self.assertIn("did not finish", json.loads(body)["detail"])

    def test_a_stuck_transcode_gives_up(self):
        self.patch(dope, "FFMPEG_TIMEOUT_BASE", 1)
        path = self.file("stuck.wav")
        server = self.serve(path)
        started = time.monotonic()
        self.assertIsNone(server.transcoded_wav(path))
        self.assertLess(time.monotonic() - started, 10)

    def test_a_stuck_transcode_does_not_hold_up_other_files(self):
        self.patch(dope, "FFMPEG_TIMEOUT_BASE", 8)
        stuck, fine = self.file("stuck.wav"), self.file("fine.wav")
        server = self.serve(stuck, fine)
        waiting = threading.Thread(target=server.transcoded_wav, args=(stuck,))
        waiting.start()
        self.addCleanup(waiting.join)
        time.sleep(0.5)
        started = time.monotonic()
        self.assertIsNotNone(server.transcoded_wav(fine))
        self.assertLess(time.monotonic() - started, 4)


@unittest.skipIf(shutil.which("node") is None, "node unavailable")
class TestUnknownFormatBadge(unittest.TestCase):
    def test_the_page_shows_no_rate_badge_for_an_unknown_format(self):
        script = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const src = html.match(/\n      function setSource\([\s\S]*?\n      \}/)[0];
const shown = (info) => {
  const classes = new Set(['hidden']);
  const els = { badgeRate: { classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c),
    toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } } };
  new Function('state', 'els', 'availableChannelModes', 'cycleChannelMode', 'routeSources', 'formatRate',
    'setDataNotice', 'info', src + 'setSource(info);')(
    { sampleRate: 48000, channelModeIdx: 0 }, els, () => [1, 2], () => {}, () => {}, () => '', () => {}, info);
  return !classes.has('hidden');
};
process.stdout.write(JSON.stringify([shown({ sr: null, channels: null }), shown({ sr: 8000, channels: 1 })]));
"""
        proc = subprocess.run(["node", "-e", script, str(HTML)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [False, True])


if __name__ == "__main__":
    unittest.main()
