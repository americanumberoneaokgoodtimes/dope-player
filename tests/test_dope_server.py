import http.client
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dope  # noqa: E402


def _make_wav_bytes(
    frames: bytes,
    channels: int = 2,
    sample_rate: int = 48000,
    bits_per_sample: int = 16,
    audio_format: int = 1,
    extra_chunks: list[tuple[bytes, bytes]] | None = None,
    fmt_after_data: bool = False,
) -> bytes:
    byte_rate = sample_rate * channels * (bits_per_sample >> 3)
    block_align = channels * (bits_per_sample >> 3)
    fmt_body = struct.pack(
        "<HHIIHH",
        audio_format,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
    )
    fmt_chunk = b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
    data_chunk = b"data" + struct.pack("<I", len(frames)) + frames
    if len(frames) & 1:
        data_chunk += b"\x00"

    body = bytearray()
    if extra_chunks:
        for cid, payload in extra_chunks:
            body.extend(cid + struct.pack("<I", len(payload)) + payload)
            if len(payload) & 1:
                body.append(0)

    if fmt_after_data:
        body.extend(data_chunk)
        body.extend(fmt_chunk)
    else:
        body.extend(fmt_chunk)
        body.extend(data_chunk)

    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + bytes(body)


class TestWavAndFft(unittest.TestCase):
    def test_parse_wav_variants(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 1. Odd-padded JUNK chunk + fmt after data + 16-bit PCM
            pcm16 = struct.pack("<hh", 1000, -1000) * 100
            p1 = td_path / "odd_fmt_after.wav"
            p1.write_bytes(
                _make_wav_bytes(
                    pcm16,
                    channels=2,
                    sample_rate=44100,
                    bits_per_sample=16,
                    extra_chunks=[(b"JUNK", b"abc")],
                    fmt_after_data=True,
                )
            )
            info1 = dope.parse_wav_header(p1)
            self.assertIsNotNone(info1)
            self.assertTrue(info1["is_pcm_wav"])
            self.assertEqual(info1["sample_rate"], 44100)
            self.assertEqual(info1["channels"], 2)
            self.assertEqual(info1["data_size"], len(pcm16))

            # 2. RF64 with ds64 chunk
            rf64 = bytearray()
            rf64.extend(b"RF64" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE")
            ds64_body = struct.pack("<QQQ", 1000, len(pcm16), 100)
            rf64.extend(b"ds64" + struct.pack("<I", len(ds64_body)) + ds64_body)
            fmt_body = struct.pack("<HHIIHH", 1, 2, 48000, 192000, 4, 16)
            rf64.extend(b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body)
            rf64.extend(b"data" + struct.pack("<I", 0xFFFFFFFF) + pcm16)
            p2 = td_path / "rf64.wav"
            p2.write_bytes(bytes(rf64))
            info2 = dope.parse_wav_header(p2)
            self.assertIsNotNone(info2)
            self.assertEqual(info2["data_size"], len(pcm16))
            self.assertEqual(info2["sample_rate"], 48000)

            # 3. 64-bit IEEE float WAV
            f64_frames = struct.pack("<d", 0.5) * 64
            p3 = td_path / "f64.wav"
            p3.write_bytes(_make_wav_bytes(f64_frames, channels=1, sample_rate=48000, bits_per_sample=64, audio_format=3))
            info3 = dope.parse_wav_header(p3)
            self.assertIsNotNone(info3)
            self.assertTrue(info3["is_pcm_wav"])
            self.assertEqual(info3["bits_per_sample"], 64)

    def test_decode_pcm_channel_modes_and_24bit(self):
        # 24-bit stereo: L=+0.5 (~4194304), R=-0.5 (~-4194304)
        def _pack24(v: int) -> bytes:
            u = v & 0xFFFFFF
            return bytes((u & 0xFF, (u >> 8) & 0xFF, (u >> 16) & 0xFF))

        raw = (_pack24(4194304) + _pack24(-4194304)) * 16
        lr = dope._decode_pcm_bytes_to_mono(raw, 2, 24, 1, channel_mode="L+R")
        l_only = dope._decode_pcm_bytes_to_mono(raw, 2, 24, 1, channel_mode="L")
        r_only = dope._decode_pcm_bytes_to_mono(raw, 2, 24, 1, channel_mode="R")
        diff = dope._decode_pcm_bytes_to_mono(raw, 2, 24, 1, channel_mode="L-R")
        self.assertAlmostEqual(float(lr[0]), 0.0, places=4)
        self.assertAlmostEqual(float(l_only[0]), 0.5, places=4)
        self.assertAlmostEqual(float(r_only[0]), -0.5, places=4)
        self.assertAlmostEqual(float(diff[0]), 0.7, places=4)

        empty = dope._decode_pcm_bytes_to_mono(b"", 2, 16, 1, fft_size=4096)
        self.assertEqual(len(empty), 4096)

    def test_fft_0dbfs_calibration_and_dc_rejection(self):
        for fft_size in (1024, 2048, 4096):
            k_bin = 64
            # Full-scale sine + large DC offset
            samples = [0.45 + math.sin(2.0 * math.pi * k_bin * i / fft_size) for i in range(fft_size)]
            row = dope._fft_db_u8_single(samples, fft_size=fft_size)
            self.assertEqual(len(row), fft_size >> 1)
            self.assertGreaterEqual(row[k_bin], 253)
            self.assertLessEqual(row[0], 40)


class TestHttpServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmpdir.name)
        cls.html_path = Path(__file__).resolve().parent.parent / "spectrogram_player.html"

        # 2-second stereo 16-bit WAV: identical 1kHz sine in L and R (so L-R cancels)
        sr = 48000
        n_frames = sr * 2
        frames = bytearray()
        for i in range(n_frames):
            s = int(16000 * math.sin(2.0 * math.pi * 1000.0 * i / sr))
            frames.extend(struct.pack("<hh", s, s))
        cls.wav_path = cls.root / "01_test_sine.wav"
        cls.wav_path.write_bytes(_make_wav_bytes(bytes(frames), channels=2, sample_rate=sr, bits_per_sample=16))

        playlist = dope.scan_audio_directory(cls.root)
        cls.server = dope.ResonanceHTTPServer(
            ("127.0.0.1", 0),
            dope.PlayerRequestHandler,
            cls.html_path,
            playlist,
            audio_dir=cls.root,
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmpdir.cleanup()

    def _req(self, method: str, path: str, headers: dict | None = None, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, hdrs, data

    def test_html_and_head(self):
        st, hdrs, data = self._req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"window.AndroidBridge", data)
        self.assertEqual(int(hdrs["content-length"]), len(data))

        st_h, hdrs_h, data_h = self._req("HEAD", "/")
        self.assertEqual(st_h, 200)
        self.assertEqual(int(hdrs_h["content-length"]), len(data))
        self.assertEqual(data_h, b"")

    def test_playlist_and_range_streaming(self):
        st, _, data = self._req("GET", "/api/playlist")
        self.assertEqual(st, 200)
        pl = json.loads(data)
        self.assertEqual(len(pl["tracks"]), 1)
        track = pl["tracks"][0]
        self.assertIn("id", track)
        self.assertIn("export_url", track)

        # Case-insensitive Range header
        st_r, hdrs_r, data_r = self._req("GET", track["url"], headers={"Range": "Bytes=0-15"})
        self.assertEqual(st_r, 206)
        self.assertEqual(len(data_r), 16)
        self.assertTrue(data_r.startswith(b"RIFF"))
        self.assertIn("bytes 0-15/", hdrs_r["content-range"])

        # Out-of-range -> 416
        st_416, _, _ = self._req("GET", track["url"], headers={"Range": "bytes=99999999-"})
        self.assertEqual(st_416, 416)

    def test_spectrogram_channel_modes_and_export(self):
        pl = json.loads(self._req("GET", "/api/playlist")[2])
        track = pl["tracks"][0]

        st_l, hdrs_l, raw_l = self._req(
            "GET", f"{track['spec_url']}?t0=0.0000&t1=0.2000&cols=32&fft=2048&ch=L"
        )
        self.assertEqual(st_l, 200)
        self.assertEqual(int(hdrs_l["x-spec-cols"]), 32)
        self.assertEqual(int(hdrs_l["x-spec-bins"]), 1024)
        self.assertEqual(len(raw_l), 32 * 1024)

        st_diff, _, raw_diff = self._req(
            "GET", f"{track['spec_url']}?t0=0.0000&t1=0.2000&cols=32&fft=2048&ch=L-R"
        )
        self.assertEqual(st_diff, 200)
        # Identical L and R channels cancel in L-R mode
        self.assertLess(max(raw_diff), 10)
        self.assertGreater(max(raw_l), 200)

        if dope.FFMPEG_BIN:
            st_exp, hdrs_exp, wav_exp = self._req(
                "GET", f"{track['export_url']}?t0=0&t1=0.5&f0=200&f1=4000&ch=L&vol=120"
            )
            self.assertEqual(st_exp, 200)
            self.assertEqual(hdrs_exp["content-type"], "audio/wav")
            self.assertTrue(wav_exp.startswith(b"RIFF"))

    def test_volume_and_rescan(self):
        st, _, data = self._req(
            "POST", "/api/volume", headers={"Content-Type": "application/json"}, body=b'{"volume": 245}'
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data)["volume"], 245)

        st2, _, data2 = self._req("POST", "/api/rescan")
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(data2)["count"], 1)

    def test_spectrogram_and_export_reject_non_finite_params(self):
        pl = json.loads(self._req("GET", "/api/playlist")[2])
        track = pl["tracks"][0]

        for bad_q in ("t0=nan&t1=0.2", "t0=0&t1=inf", "t0=notanumber&t1=0.2"):
            st, _, _ = self._req("GET", f"{track['spec_url']}?{bad_q}")
            self.assertEqual(st, 400)

        if dope.FFMPEG_BIN:
            for bad_exp in ("t0=nan&t1=0.5", "t0=0&t1=inf", "speed=nan", "eq=nan,0"):
                st_e, _, _ = self._req("GET", f"{track['export_url']}?{bad_exp}")
                self.assertEqual(st_e, 400)

    def test_spectrogram_cache_hit_and_not_found_routes(self):
        pl = json.loads(self._req("GET", "/api/playlist")[2])
        track = pl["tracks"][0]
        url = f"{track['spec_url']}?t0=0.0000&t1=0.2000&cols=32&fft=1024&ch=R"

        st1, hdrs1, raw1 = self._req("GET", url)
        st2, hdrs2, raw2 = self._req("GET", url)
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(raw1, raw2)
        self.assertEqual(hdrs1["x-spec-bins"], "512")
        self.assertEqual(hdrs2["x-spec-bins"], "512")

        for missing_path in ("/api/audio/nonexistent", "/api/info/nonexistent", "/api/spectrogram/nonexistent"):
            st_nf, _, _ = self._req("GET", missing_path)
            self.assertEqual(st_nf, 404)
        st_hnf, _, _ = self._req("HEAD", "/api/audio/nonexistent")
        self.assertEqual(st_hnf, 404)

    def test_volume_validation_and_clamping(self):
        st_hi, _, data_hi = self._req(
            "POST", "/api/volume", headers={"Content-Type": "application/json"}, body=b'{"volume": 999}'
        )
        self.assertEqual(st_hi, 200)
        self.assertEqual(json.loads(data_hi)["volume"], 300)

        st_lo, _, data_lo = self._req(
            "POST", "/api/volume", headers={"Content-Type": "application/json"}, body=b'{"volume": -25}'
        )
        self.assertEqual(st_lo, 200)
        self.assertEqual(json.loads(data_lo)["volume"], 0)

        st_bad, _, _ = self._req(
            "POST", "/api/volume", headers={"Content-Type": "application/json"}, body=b"{not-json"
        )
        self.assertEqual(st_bad, 400)

    def test_wav_spectrogram_numpy_and_fallback_parity(self):
        if dope.np is None:
            self.skipTest("numpy not installed")
        wav_path = next(self.root.glob("*.wav"))
        info = dope.probe_audio_info(wav_path)
        prep_np = dope.prepare_server_spectrogram_stream(wav_path, 0.0, 0.5, 32, info, fft_size=1024, channel_mode="L+R")
        self.assertIsNotNone(prep_np)
        raw_np = b"".join(prep_np[5])

        orig_np = dope.np
        try:
            dope.np = None
            prep_py = dope.prepare_server_spectrogram_stream(wav_path, 0.0, 0.5, 32, info, fft_size=1024, channel_mode="L+R")
            self.assertIsNotNone(prep_py)
            raw_py = b"".join(prep_py[5])
        finally:
            dope.np = orig_np

        self.assertEqual(len(raw_np), len(raw_py))
        max_diff = max(abs(a - b) for a, b in zip(raw_np, raw_py))
        self.assertLessEqual(max_diff, 1)


if __name__ == "__main__":
    unittest.main()
