"""Server behaviour an investigator depends on: coverage, exact exports, access control."""

import io
import json
import socket
import ssl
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dope  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

HTML = Path(__file__).resolve().parent.parent / "spectrogram_player.html"


def write_wav(path, frames: bytes, sr: int, width: int = 2, channels: int = 1) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(sr)
        w.writeframes(frames)


def wav_data(blob: bytes) -> tuple[bytes, bytes]:
    """Return (fmt chunk body, data chunk body) of a RIFF/WAVE blob."""
    off, fmt, data = 12, b"", b""
    while off + 8 <= len(blob):
        cid, size = blob[off : off + 4], struct.unpack_from("<I", blob, off + 4)[0]
        body = blob[off + 8 : off + 8 + size]
        fmt = body if cid == b"fmt " else fmt
        data = body if cid == b"data" else data
        off += 8 + size + (size & 1)
    return fmt, data


class ServerCase(unittest.TestCase):
    token = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.make_files()
        self.server = dope.ResonanceHTTPServer(
            ("127.0.0.1", 0),
            dope.PlayerRequestHandler,
            HTML,
            dope.scan_audio_directory(self.root),
            audio_dir=self.root,
            token=self.token,
        )
        self.configure_server()
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def make_files(self):
        # 2 s of 24-bit 96 kHz stereo with a ramp so every frame is distinct
        frames = b"".join(
            ((i * 37) % 8_000_000).to_bytes(3, "little") + ((i * 91) % 8_000_000).to_bytes(3, "little")
            for i in range(192_000)
        )
        write_wav(self.root / "a.wav", frames, 96000, width=3, channels=2)

    def configure_server(self):
        pass

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, headers=None, method="GET", context=None, scheme="http"):
        req = urllib.request.Request(f"{scheme}://127.0.0.1:{self.port}{path}", headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30, context=context) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def track(self, name="a.wav"):
        _, _, body = self.get("/api/playlist")
        return next(t for t in json.loads(body)["tracks"] if t["name"] == name)


class TestAccessControl(ServerCase):
    def test_foreign_host_is_refused_and_no_cors_is_sent(self):
        status, _, _ = self.get("/api/playlist", headers={"Host": "attacker.example"})
        self.assertEqual(status, 403)
        status, headers, _ = self.get("/api/playlist", headers={"Origin": "https://attacker.example"})
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_preflight_is_checked_and_grants_nothing(self):
        self.assertEqual(self.get("/api/volume", headers={"Host": "attacker.example"}, method="OPTIONS")[0], 403)
        _, headers, _ = self.get("/api/volume", method="OPTIONS")
        self.assertFalse([h for h in headers.keys() if h.lower().startswith("access-control-")])

    def test_cross_site_post_is_refused(self):
        status, _, _ = self.get("/api/rescan", headers={"Origin": "https://attacker.example"}, method="POST")
        self.assertEqual(status, 403)


class TestToken(ServerCase):
    token = "s3cret"

    def test_token_is_required_and_becomes_a_cookie(self):
        self.assertEqual(self.get("/api/playlist")[0], 401)
        self.assertEqual(self.get("/api/playlist", headers={"Cookie": "resonance_token=wrong"})[0], 401)
        self.assertEqual(self.get("/api/playlist", headers={"Cookie": "resonance_token=s3cret"})[0], 200)
        status, headers, _ = self.get("/?token=s3cret")
        self.assertEqual(status, 200)
        self.assertIn("resonance_token=s3cret", headers.get("Set-Cookie", ""))
        self.assertIn("HttpOnly", headers.get("Set-Cookie", ""))


class TestTlsDoesNotBlock(ServerCase):
    def configure_server(self):
        self.server.ssl_ctx = dope.create_temp_ssl_context()
        if self.server.ssl_ctx is None:
            self.skipTest("openssl unavailable")

    def test_idle_client_does_not_block_others(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", self.port)):
            time.sleep(0.2)
            started = time.monotonic()
            status, _, _ = self.get("/api/volume", context=ctx, scheme="https")
            self.assertEqual(status, 200)
            self.assertLess(time.monotonic() - started, 5)


class TestExports(ServerCase):
    def test_original_export_is_bit_exact(self):
        source = (self.root / "a.wav").read_bytes()
        src_fmt, src_data = wav_data(source)
        status, headers, body = self.get(self.track()["export_url"] + "?mode=original&t0=0.5&t1=1.25")
        self.assertEqual(status, 200)
        fmt, data = wav_data(body)
        self.assertEqual(fmt, src_fmt)
        self.assertEqual(data, src_data[48000 * 6 : 120000 * 6])
        self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_processed_export_has_a_valid_header(self):
        if not dope.FFMPEG_BIN:
            self.skipTest("ffmpeg unavailable")
        status, headers, body = self.get(self.track()["export_url"] + "?t0=0&t1=1&f0=200&f1=4000")
        self.assertEqual(status, 200)
        self.assertEqual(struct.unpack_from("<I", body, 4)[0], len(body) - 8)
        fmt, data = wav_data(body)
        self.assertEqual(struct.unpack_from("<H", fmt, 14)[0], 24)
        self.assertGreater(len(data), 0)
        self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_processed_export_refuses_settings_it_cannot_apply(self):
        status, _, body = self.get(self.track()["export_url"] + "?t0=0&t1=1&denoise=0.5")
        self.assertEqual(status, 400)
        self.assertIn(b"denoise", body.lower())

    def test_hash_matches_the_file(self):
        import hashlib

        status, _, body = self.get(f"/api/hash/{self.track()['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["sha256"], hashlib.sha256((self.root / "a.wav").read_bytes()).hexdigest())


class TestCacheIdentity(ServerCase):
    def test_spectrograms_are_never_cached_by_the_browser(self):
        _, headers, _ = self.get(self.track()["spec_url"] + "?t0=0&t1=1&cols=32")
        self.assertEqual(headers["Cache-Control"], "no-store")


class TestDamagedFiles(ServerCase):
    def make_files(self):
        write_wav(self.root / "cut.wav", b"\x01\x02" * 8000, 8000)
        blob = (self.root / "cut.wav").read_bytes()
        (self.root / "cut.wav").write_bytes(blob[:-4000])

    def test_truncation_is_reported(self):
        _, _, body = self.get(f"/api/info/{self.track('cut.wav')['id']}")
        self.assertTrue(any("truncated" in w for w in json.loads(body)["warnings"]))


@unittest.skipUnless(dope.FFMPEG_BIN, "ffmpeg unavailable")
class TestTranscode(ServerCase):
    def make_files(self):
        write_wav(self.root / "src.wav", b"\x00\x10" * 8000, 8000)
        subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(self.root / "src.wav"), str(self.root / "b.aiff")], check=True)

    def test_unplayable_format_is_served_as_seekable_wav(self):
        url = self.track("b.aiff")["url"]
        status, headers, body = self.get(url + "?as=wav", headers={"Range": "bytes=0-11"})
        self.assertEqual(status, 206)
        self.assertEqual(body[:4] + body[8:12], b"RIFFWAVE")


@unittest.skipIf(np is None, "numpy unavailable")
class TestOverviewCoverage(unittest.TestCase):
    """Every sample must influence the zoomed-out spectrogram."""

    SR = 8000
    DUR = 600

    def _overview(self, path, channel_mode="L+R"):
        info = dope.probe_audio_info(path)
        cols, bins, _, _, _, chunks = dope.prepare_server_spectrogram_stream(
            path, 0.0, float(self.DUR), 420, info, channel_mode=channel_mode
        )
        data = np.frombuffer(b"".join(chunks), dtype=np.uint8).reshape(cols, bins)
        return data.astype(np.float32) * 160.0 / 255.0 - 160.0

    def test_every_short_burst_is_visible(self):
        tone = (np.sin(2 * np.pi * 1000 * np.arange(self.SR // 20) / self.SR) * 29000).astype("<i2")
        starts = [3.01, 57.77, 130.4, 201.9, 288.88, 344.2, 401.05, 477.7, 533.3, 598.9]
        signal = np.zeros(self.SR * self.DUR, dtype="<i2")
        for t in starts:
            signal[int(t * self.SR) : int(t * self.SR) + tone.size] = tone
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "long.wav"]
            write_wav(paths[0], signal.tobytes(), self.SR)
            if dope.FFMPEG_BIN:
                paths.append(Path(tmp) / "long.flac")
                subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(paths[0]), str(paths[1])], check=True)
            for path in paths:
                db = self._overview(path)
                for t in starts:
                    col = int(t / self.DUR * db.shape[0])
                    near = db[max(0, col - 1) : col + 2]
                    self.assertGreater(near.max(), -20.0, f"{path.name}: burst at {t}s is invisible")

    def test_right_channel_of_a_mono_file_is_the_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.wav"
            tone = (np.sin(2 * np.pi * 1000 * np.arange(self.SR * self.DUR) / self.SR) * 29000).astype("<i2")
            write_wav(path, tone.tobytes(), self.SR)
            paths = [path]
            if dope.FFMPEG_BIN:
                paths.append(Path(tmp) / "m.flac")
                subprocess.run([dope.FFMPEG_BIN, "-v", "error", "-i", str(path), str(paths[1])], check=True)
            for p in paths:
                self.assertGreater(self._overview(p, "R").max(), -20.0, p.name)


if __name__ == "__main__":
    unittest.main()
