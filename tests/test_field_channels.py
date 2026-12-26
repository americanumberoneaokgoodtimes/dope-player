"""Multi-channel recorders: any channel can be isolated. Also files over 4 GB."""

import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import dope  # noqa: E402
from test_field_browser import TestPlayer, sync_playwright, tone, wav_bytes  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


def four_channel_wav(sr=8000, seconds=2) -> bytes:
    """Only channel 3 carries a tone."""
    samples = []
    for value in tone(1000, sr, seconds):
        samples += [0.0, 0.0, value, 0.0]
    return wav_bytes(samples, sr, channels=4)


@unittest.skipIf(np is None, "numpy unavailable")
class TestServerChannels(unittest.TestCase):
    def peak(self, path, mode):
        info = dope.probe_audio_info(path)
        prep = dope.prepare_server_spectrogram_stream(path, 0.0, 2.0, 64, info, channel_mode=mode)
        return max(b"".join(prep[5])) * 160 / 255 - 160

    def test_each_channel_of_wav_and_flac_can_be_viewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "q.wav"]
            paths[0].write_bytes(four_channel_wav())
            if dope.FFMPEG_BIN:
                paths.append(Path(tmp) / "q.flac")
                subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(paths[0]), str(paths[1])], check=True)
            for path in paths:
                self.assertGreater(self.peak(path, "CH3"), -20, path.name)
                self.assertLess(self.peak(path, "CH4"), -100, path.name)

    @unittest.skipIf(not dope.FFMPEG_BIN, "ffmpeg unavailable")
    def test_audio_that_ends_early_is_not_sent_as_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            wav.write_bytes(wav_bytes(tone(1000, 8000, 2), 8000))
            flac = Path(tmp) / "a.flac"
            subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(wav), str(flac)], check=True)
            info = dict(dope.probe_audio_info(flac), duration=4.0)  # an overestimate, as VBR headers give
            cols, bins, _, _, _, chunks = dope.prepare_server_spectrogram_stream(flac, 0.0, 4.0, 64, info)
            sent = len(b"".join(chunks)) // bins
            self.assertGreaterEqual(sent, cols // 2 - 1)
            self.assertLessEqual(sent, cols // 2 + 3)  # the analysis window reaches just past the end

    def test_a_channel_the_file_does_not_have_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.wav"
            path.write_bytes(four_channel_wav())
            server = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0), dope.PlayerRequestHandler, ROOT / "spectrogram_player.html", [path]
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/spectrogram/0?ch=CH7&t0=0&t1=1"
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(url, timeout=10)
                self.assertEqual(err.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()


class TestFilesOver4GB(unittest.TestCase):
    """Sparse files: real sizes and offsets without using the disk space."""

    FRAMES = (5 << 30) // 4  # 5 GiB of 16-bit stereo

    def make(self, path, rf64: bool):
        data_size = self.FRAMES * 4
        fmt = struct.pack("<HHIIHH", 1, 2, 48000, 192000, 4, 16)
        with path.open("wb") as f:
            if rf64:
                f.write(b"RF64\xff\xff\xff\xffWAVE")
                f.write(b"ds64" + struct.pack("<IQQQI", 28, data_size + 72, data_size, self.FRAMES, 0))
                size_field = 0xFFFFFFFF
            else:
                f.write(b"RIFF" + struct.pack("<I", (data_size + 36) & 0xFFFFFFFF) + b"WAVE")
                size_field = data_size & 0xFFFFFFFF
            f.write(b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", size_field))
            start = f.tell()
            f.truncate(start + data_size)
            f.seek(start + data_size - 400)
            f.write(struct.pack("<hh", 1234, 1234) * 100)

    def test_rf64_is_read_to_its_last_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.wav"
            self.make(path, rf64=True)
            info = dope.probe_audio_info(path)
            self.assertAlmostEqual(info["duration"], self.FRAMES / 48000, places=2)
            self.assertEqual(info["wav"]["warnings"], [])
            end = info["duration"]
            header, offset, count = dope._original_wav_slice(path, info["wav"], end - 100 / 48000, end)
            with path.open("rb") as f:
                f.seek(offset)
                self.assertEqual(f.read(count), struct.pack("<hh", 1234, 1234) * 100)
            if np is not None:
                prep = dope.prepare_server_spectrogram_stream(path, end - 1, end, 32, info)
                self.assertGreater(max(b"".join(prep[5])), 40)

    def test_oversized_riff_is_not_silently_shortened(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrapped.wav"
            self.make(path, rf64=False)
            info = dope.probe_audio_info(path)
            self.assertAlmostEqual(info["duration"], self.FRAMES / 48000, places=2)
            self.assertTrue(any("RF64" in w for w in info["wav"]["warnings"]))


class TestWrappedPlayback(unittest.TestCase):
    def test_server_presents_a_header_the_browser_can_follow(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrapped.wav"
            TestFilesOver4GB().make(path, rf64=False)
            server = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0), dope.PlayerRequestHandler, ROOT / "spectrogram_player.html", [path]
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/audio/0"
                head = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-3"}), timeout=10)
                self.assertEqual(head.read(), b"RF64")
                total = int(head.headers["Content-Range"].rsplit("/", 1)[1])
                self.assertGreater(total, 5 << 30)
                tail = urllib.request.urlopen(
                    urllib.request.Request(url, headers={"Range": f"bytes={total - 400}-"}), timeout=10
                ).read()
                self.assertEqual(tail, struct.pack("<hh", 1234, 1234) * 100)
            finally:
                server.shutdown()
                server.server_close()


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class TestBrowserChannels(TestPlayer):
    def test_third_channel_can_be_isolated_and_exported(self):
        self.open()
        self.load(self.file("quad.wav", four_channel_wav(48000)))
        self.assertEqual(self.text("#badgeRate"), "48 kHz \u00b7 4 CH")
        for _ in range(8):
            if self.text("#badgeChannel") == "CH:3":
                break
            self.page.keyboard.press("KeyM")
        self.assertEqual(self.text("#badgeChannel"), "CH:3")
        wav, sidecar = self.download("#btnExportWav")
        left = self.left_channel(wav)
        self.assertGreater(self.amplitude(left, 48000, 1000), 0.4)
        self.assertEqual(sidecar["processing"]["channel_mode"], "CH3")
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(500)
        self.assertNotEqual(self.text("#meterLLabel"), "-60dB", "isolated channel is not audible")

    def test_streamed_file_mixes_all_channels_from_the_first_play(self):
        self.open()
        # over the 96 MB streaming threshold, only channel 3 has sound
        second = four_channel_wav(48000, 1)[44:]
        path = self.root / "quad_large.wav"
        head = bytearray(four_channel_wav(48000, 1)[:44])
        head[4:8] = struct.pack("<I", 36 + len(second) * 280)
        head[40:44] = struct.pack("<I", len(second) * 280)
        with path.open("wb") as f:
            f.write(head)
            for _ in range(280):
                f.write(second)
        self.page.set_default_timeout(60000)
        _pick(self, path)
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        self.assertIn("4 CH", self.text("#badgeRate"))
        self.page.wait_for_timeout(1500)
        # the browser's own downmix would put channel 3 on the left only
        width = self.page.evaluate("parseFloat(document.getElementById('meterRFill').style.width)")
        self.assertGreater(width, 10, "channel 3 is missing from the L+R mix")

    def test_streamed_file_is_drawn_with_the_channel_that_is_heard(self):
        self.open()
        self.load(self.file("quad.wav", four_channel_wav(48000)))
        for _ in range(8):
            if self.text("#badgeChannel") == "CH:4":
                break
            self.page.keyboard.press("KeyM")
        self.assertEqual(self.text("#badgeChannel"), "CH:4")
        # over the streaming threshold; channel 4 is silent, channel 3 carries a tone
        second = four_channel_wav(48000, 1)[44:]
        path = self.root / "quad_next.wav"
        head = bytearray(four_channel_wav(48000, 1)[:44])
        head[4:8] = struct.pack("<I", 36 + len(second) * 280)
        head[40:44] = struct.pack("<I", len(second) * 280)
        with path.open("wb") as f:
            f.write(head)
            for _ in range(280):
                f.write(second)
        self.page.set_default_timeout(90000)
        _pick(self, path)
        self.page.wait_for_function(
            "() => document.getElementById('filenameDisplay').textContent.trim() === 'QUAD_NEXT.WAV'"
        )
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        self.page.wait_for_function(
            "() => document.getElementById('specLoadBar').style.width === '0%'", timeout=90000
        )
        self.page.wait_for_timeout(1000)
        self.assertEqual(self.text("#badgeChannel"), "CH:4")
        self.assertEqual(self.brightest_column_x(), -1, "another channel is drawn under the CH:4 label")

    def test_switching_track_during_an_export_keeps_the_record_of_the_exported_file(self):
        first, second = wav_bytes(tone(1000, 8000, 3), 8000), wav_bytes(tone(400, 8000, 2), 8000)
        for button, kind in (("btnExportOrig", "original"), ("btnExportWav", "processed")):
            self.open()
            self.load(self.file("first.wav", first))
            got = []
            self.page.on("download", got.append)
            self.page.keyboard.press("KeyE")
            self.page.evaluate(
                """([button, other]) => {
                  document.getElementById(button).click();
                  window.PlayerAPI.loadExternalTrack(new Blob([new Uint8Array(other)]), 'second.wav', false);
                }""",
                [button, list(second)],
            )
            for _ in range(300):
                if len(got) >= 2:
                    break
                self.page.wait_for_timeout(100)
            names = sorted(d.suggested_filename for d in got)
            self.assertEqual(len(names), 2, names)
            self.assertTrue(all(n.startswith(f"first_{kind}_0.000-3.000s") for n in names), names)
            sidecar = json.loads(Path(next(d for d in got if d.suggested_filename.endswith(".json")).path()).read_text())
            self.assertEqual(sidecar["source"]["name"], "first.wav", kind)
            self.assertEqual(sidecar["source"]["sha256"], hashlib.sha256(first).hexdigest(), kind)

    def test_a_read_failure_during_a_scan_is_reported_not_left_scanning(self):
        # a card pulled or a file rewritten while the player is looking at it
        second = four_channel_wav(48000, 1)[44:]  # four channels: large enough to stream, quick to scan
        path = self.root / "gone.wav"
        head = bytearray(four_channel_wav(48000, 1)[:44])
        head[4:8] = struct.pack("<I", 36 + len(second) * 280)
        head[40:44] = struct.pack("<I", len(second) * 280)
        with path.open("wb") as f:
            f.write(head)
            for _ in range(280):
                f.write(second)
        self.open()
        self.page.set_default_timeout(120000)
        _pick(self, path)
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        self.page.wait_for_function("() => document.getElementById('specLoadBar').style.width === '0%'")
        self.page.wait_for_timeout(500)
        path.unlink()
        self.page.evaluate("document.getElementById('badgeZoomReset').click()")
        self.page.wait_for_function(
            "() => document.getElementById('badgeData').textContent.includes('NO DATA')", timeout=20000
        )
        self.assertTrue(self.page.locator("#badgeScan").is_hidden(), "still says it is scanning")
        self.page.wait_for_function("() => document.getElementById('specLoadBar').style.width === '0%'")

    def test_truncated_local_file_is_flagged(self):
        self.open()
        blob = wav_bytes(tone(440, 8000, 2), 8000)
        self.load(self.file("cut.wav", blob[:-6000]))
        self.assertIn("truncated", self.text("#badgeData"))

    def test_wrapped_local_file_over_4gb_plays_to_its_real_length(self):
        path = self.root / "wrapped.wav"
        TestFilesOver4GB().make(path, rf64=False)
        self.open()
        self.page.set_default_timeout(90000)
        _pick(self, path)
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        self.assertTrue(self.page.locator("#badgeError").is_hidden(), self.text("#badgeError"))
        self.assertIn("RF64", self.text("#badgeData"))
        box = self.page.locator("#scrubber").bounding_box()
        self.page.mouse.click(box["x"] + box["width"] - 9, box["y"] + box["height"] / 2)
        self.page.wait_for_timeout(1500)
        self.assertGreater(self.text("#timeDisplay"), "(07:00:00.000)")
        path.unlink()


def _pick(case, path):
    """Choose a file of any size: Playwright will not upload over 50 MB to an attached browser."""
    cdp = case.context.new_cdp_session(case.page)
    root = cdp.send("DOM.getDocument")["root"]["nodeId"]
    node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": "#audioFileInput"})["nodeId"]
    cdp.send("DOM.setFileInputFiles", {"nodeId": node, "files": [str(path)]})


# Only the tests defined here belong to this module; do not repeat the inherited ones
if "TestBrowserChannels" in globals():
    for name in [n for n in dir(TestPlayer) if n.startswith("test_") and n not in vars(TestBrowserChannels)]:
        setattr(TestBrowserChannels, name, None)
del TestPlayer

if __name__ == "__main__":
    unittest.main()
