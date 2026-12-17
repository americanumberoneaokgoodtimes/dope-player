from contextlib import redirect_stdout
import http.client
import io
import json
import math
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dope  # noqa: E402


def _parse_streamed_wav_pcm16(wav_bytes: bytes) -> tuple[dict, bytes]:
    """Parse streamed WAV (including piped 0xFFFFFFFF chunk sizes) using dope.parse_wav_header."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_path = Path(tf.name)
        tf.write(wav_bytes)
    try:
        info = dope.parse_wav_header(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    if not info:
        raise AssertionError("Failed to parse streamed WAV header")
    off = info["data_offset"]
    sz = info["data_size"]
    return info, wav_bytes[off : off + sz]


def _goertzel_power(samples: list[float], sample_rate: int, target_hz: float) -> float:
    """Compute normalized DFT bin power at target_hz."""
    n = len(samples)
    if n == 0:
        return 0.0
    omega = 2.0 * math.pi * target_hz / float(sample_rate)
    coeff = 2.0 * math.cos(omega)
    s_prev = 0.0
    s_prev2 = 0.0
    for x in samples:
        s = x + coeff * s_prev - s_prev2
        s_prev2 = s_prev
        s_prev = s
    power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
    return max(0.0, power) / float(n * n)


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

    def test_export_streaming_chunked_and_client_disconnect_kill(self):
        if not dope.FFMPEG_BIN:
            self.skipTest("ffmpeg not installed")
        pl = json.loads(self._req("GET", "/api/playlist")[2])
        track = pl["tracks"][0]

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request("GET", f"{track['export_url']}?t0=0&t1=0.6&ch=L")
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        wav_bytes = resp.read()
        conn.close()

        self.assertEqual(resp.status, 200)
        self.assertEqual(hdrs.get("transfer-encoding", "").lower(), "chunked")
        self.assertNotIn("content-length", hdrs)
        self.assertTrue(wav_bytes.startswith(b"RIFF"))
        wav_info, pcm = _parse_streamed_wav_pcm16(wav_bytes)
        self.assertGreater(len(pcm), 0)
        self.assertAlmostEqual(wav_info["duration"], 0.6, delta=0.15)

        # Simulated slow Popen: early client disconnect must immediately kill ffmpeg
        kill_event = threading.Event()
        first_chunk_sent = threading.Event()

        class _SlowPipe:
            def __init__(self):
                self._calls = 0

            def read(self, n=65536):
                if kill_event.is_set():
                    return b""
                self._calls += 1
                if self._calls == 1:
                    first_chunk_sent.set()
                    return b"RIFF\xff\xff\xff\xffWAVE" + b"\x00" * 4084
                time.sleep(0.03)
                if kill_event.is_set() or self._calls > 100:
                    return b""
                return b"\x00" * 4096

            def close(self):
                pass

        class _SlowStderr:
            def read(self, n=4096):
                return b""

            def close(self):
                pass

        class _FakeSlowProc:
            def __init__(self, *args, **kwargs):
                self.stdout = _SlowPipe()
                self.stderr = _SlowStderr()
                self.returncode = None

            def poll(self):
                return None if not kill_event.is_set() else -9

            def kill(self):
                self.returncode = -9
                kill_event.set()

            def wait(self, timeout=None):
                kill_event.wait(timeout=timeout or 2.0)
                return self.returncode if self.returncode is not None else -9

        with patch.object(dope.subprocess, "Popen", side_effect=_FakeSlowProc):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            try:
                req = f"GET {track['export_url']}?t0=0&t1=1.0 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii")
                sock.sendall(req)
                self.assertTrue(first_chunk_sent.wait(timeout=3.0))
                buf = b""
                while b"RIFF" not in buf:
                    part = sock.recv(4096)
                    if not part:
                        break
                    buf += part
                self.assertIn(b"Transfer-Encoding: chunked", buf)
            finally:
                sock.close()

        self.assertTrue(kill_event.wait(timeout=3.0), "Expected proc.kill() on client disconnect")

    def test_export_streaming_large_sdcard_file(self):
        if not dope.FFMPEG_BIN:
            self.skipTest("ffmpeg not installed")
        candidates = [
            Path("/sdcard/Music/out_4dd51aed-f522-4d99-8e24-ca671df8299c_69.wav"),
            Path("/sdcard/0010542893A39.mp3"),
        ]
        large_file = next((p for p in candidates if p.exists() and p.stat().st_size > 96 * 1024 * 1024), None)
        if large_file is None:
            for base in (Path("/sdcard/Music"), Path("/sdcard")):
                if base.is_dir():
                    for p in base.iterdir():
                        if p.is_file() and p.suffix.lower() in (".wav", ".mp3", ".flac") and p.stat().st_size > 96 * 1024 * 1024:
                            large_file = p
                            break
                if large_file is not None:
                    break
        if large_file is None:
            self.skipTest("No >96MB read-only audio file found in /sdcard")

        srv = dope.ResonanceHTTPServer(
            ("127.0.0.1", 0),
            dope.PlayerRequestHandler,
            self.html_path,
            [large_file],
        )
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            conn.request("GET", "/api/export/0?t0=5.0&t1=6.2")
            resp = conn.getresponse()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            wav_bytes = resp.read()
            conn.close()

            self.assertEqual(resp.status, 200)
            self.assertEqual(hdrs.get("transfer-encoding", "").lower(), "chunked")
            wav_info, pcm = _parse_streamed_wav_pcm16(wav_bytes)
            self.assertAlmostEqual(wav_info["duration"], 1.2, delta=0.25)
            self.assertGreater(len(pcm), 0)

            # Abort mid-stream on a long export without hanging
            sock = socket.create_connection(("127.0.0.1", port), timeout=10)
            sock.sendall(b"GET /api/export/0?t0=0&t1=60 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            head_chunk = sock.recv(4096)
            sock.close()
            self.assertIn(b"200 OK", head_chunk)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_export_two_stage_seeking_and_speed_parity(self):
        if not dope.FFMPEG_BIN:
            self.skipTest("ffmpeg not installed")

        # Unit checks for _build_accurate_ffmpeg_export_cmd
        cmd_seek = dope._build_accurate_ffmpeg_export_cmd(
            Path("/tmp/sample.mp3"), t0=3.1, t1=4.1, f0=0.0, f1=0.0, speed=1.0, vol_pct=100.0, eq_gains=[0.0] * 8
        )
        idx_i = cmd_seek.index("-i")
        self.assertEqual(cmd_seek[idx_i - 2 : idx_i], ["-ss", "1.1000"])
        af_seek = cmd_seek[cmd_seek.index("-af") + 1]
        self.assertIn("atrim=start=2.0000:duration=1.0000,asetpts=PTS-STARTPTS", af_seek)
        self.assertNotIn("atempo", af_seek)
        self.assertNotIn("alimiter=limit=0.99", af_seek)

        cmd_slow = dope._build_accurate_ffmpeg_export_cmd(
            Path("/tmp/sample.mp3"), t0=3.1, t1=4.1, f0=0.0, f1=0.0, speed=0.5, vol_pct=100.0, eq_gains=[0.0, 2.5] + [0.0] * 6
        )
        af_slow = cmd_slow[cmd_slow.index("-af") + 1]
        self.assertLess(af_slow.index("atrim=start=2.0000:duration=1.0000"), af_slow.index("atempo=0.5000"))
        self.assertIn("alimiter=limit=0.99", af_slow)
        self.assertEqual(cmd_slow[cmd_slow.index("-t") + 1], "2.1000")

        cmd_early = dope._build_accurate_ffmpeg_export_cmd(
            Path("/tmp/sample.mp3"), t0=0.5, t1=1.5, f0=0.0, f1=0.0
        )
        self.assertNotIn("-ss", cmd_early[: cmd_early.index("-i")])
        self.assertIn("atrim=start=0.5000:duration=1.0000", cmd_early[cmd_early.index("-af") + 1])

        # Synthesize 5s MP3: 0..3.0s @ 300 Hz, 3.0..5.0s @ 1500 Hz
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            mp3_path = td_path / "two_tone.mp3"
            gen = subprocess.run(
                [
                    dope.FFMPEG_BIN, "-y", "-v", "error",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=3:sample_rate=48000",
                    "-f", "lavfi", "-i", "sine=frequency=1500:duration=2:sample_rate=48000",
                    "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1,aformat=channel_layouts=stereo[a]",
                    "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if gen.returncode != 0:
                self.skipTest(f"MP3 synthesis unavailable: {gen.stderr}")

            srv = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0),
                dope.PlayerRequestHandler,
                self.html_path,
                [mp3_path],
                audio_dir=td_path,
            )
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def _fetch_export(q: str):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                    conn.request("GET", f"/api/export/0?{q}")
                    resp = conn.getresponse()
                    body = resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    info, pcm = _parse_streamed_wav_pcm16(body)
                    n_samples = len(pcm) // 4
                    samples = [struct.unpack_from("<h", pcm, i * 4)[0] / 32768.0 for i in range(n_samples)]
                    return info, samples

                # 1.0x seek into 1500 Hz segment (t0=3.1..4.1)
                info_1x, s_1x = _fetch_export("t0=3.1&t1=4.1")
                self.assertAlmostEqual(info_1x["duration"], 1.0, delta=0.15)
                mid_1x = s_1x[len(s_1x) // 4 : (3 * len(s_1x)) // 4]
                p300_1x = _goertzel_power(mid_1x, info_1x["sample_rate"], 300.0)
                p1500_1x = _goertzel_power(mid_1x, info_1x["sample_rate"], 1500.0)
                self.assertGreater(p1500_1x, p300_1x * 50.0)

                # 0.5x slow export: must output ~2.0s (not 1.0s) and preserve 1500 Hz isolation
                info_half, s_half = _fetch_export("t0=3.1&t1=4.1&speed=0.5")
                self.assertAlmostEqual(info_half["duration"], 2.0, delta=0.25)
                mid_half = s_half[len(s_half) // 4 : (3 * len(s_half)) // 4]
                p300_half = _goertzel_power(mid_half, info_half["sample_rate"], 300.0)
                p1500_half = _goertzel_power(mid_half, info_half["sample_rate"], 1500.0)
                self.assertGreater(p1500_half, p300_half * 50.0)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_overview_ffmpeg_cancellation_and_no_cache_poison(self):
        spawned = threading.Event()
        kill_lock = threading.Lock()
        kill_count = 0

        class _SlowOverviewProc:
            def __init__(self, *args, **kwargs):
                self._killed = threading.Event()
                self.returncode = None
                spawned.set()

            def poll(self):
                return -9 if self._killed.is_set() else None

            def kill(self):
                nonlocal kill_count
                with kill_lock:
                    kill_count += 1
                self.returncode = -9
                self._killed.set()

            def communicate(self, timeout=None):
                if self._killed.wait(timeout=timeout or 0.05):
                    return b"", b""
                raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0.05)

        ev = threading.Event()
        info = {"duration": 180.0, "sample_rate": 48000, "channels": 2, "wav": None, "has_spectrogram": True}
        with patch.object(dope, "FFMPEG_BIN", "/usr/bin/ffmpeg"), patch.object(
            dope.subprocess, "Popen", side_effect=_SlowOverviewProc
        ):
            prep = dope.prepare_server_spectrogram_stream(
                Path("/tmp/fake_long.mp3"), 0.0, 120.0, 64, info, cancel_event=ev
            )
            self.assertIsNotNone(prep)
            chunk_iter = prep[5]
            consumer = threading.Thread(target=lambda: list(chunk_iter), daemon=True)
            consumer.start()
            self.assertTrue(spawned.wait(timeout=2.0), "Overview Popen never started")
            ev.set()
            consumer.join(timeout=2.0)
            self.assertFalse(consumer.is_alive(), "Overview generator did not exit on cancel_event")
            chunk_iter.close()
            self.assertGreaterEqual(kill_count, 1)

        # Verify HTTP failure on overview does not poison spec_cache
        with tempfile.TemporaryDirectory() as td:
            fake_mp3 = Path(td) / "bad.mp3"
            fake_mp3.write_bytes(b"not-a-valid-mp3")
            srv = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0),
                dope.PlayerRequestHandler,
                self.html_path,
                [fake_mp3],
                audio_dir=Path(td),
            )
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                class _FailOverviewProc:
                    def __init__(self, *args, **kwargs):
                        self.returncode = 1

                    def poll(self):
                        return 1

                    def kill(self):
                        pass

                    def communicate(self, timeout=None):
                        return b"", b"Invalid data found when processing input"

                with patch.object(dope, "FFMPEG_BIN", "/usr/bin/ffmpeg"), patch.object(
                    dope.subprocess, "Popen", side_effect=_FailOverviewProc
                ):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    conn.request("GET", "/api/spectrogram/0?t0=0&t1=120&cols=64")
                    resp = conn.getresponse()
                    _ = resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 200)
                self.assertEqual(len(srv.spec_cache), 0)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_head_endpoints_and_threadsafe_volume_get(self):
        pl = json.loads(self._req("GET", "/api/playlist")[2])
        tid = pl["tracks"][0]["id"]

        for route in ("/api/playlist", f"/api/info/{tid}", "/api/volume"):
            st_g, _, body_g = self._req("GET", route)
            st_h, hdrs_h, body_h = self._req("HEAD", route)
            self.assertEqual(st_g, 200)
            self.assertEqual(st_h, 200)
            self.assertEqual(int(hdrs_h["content-length"]), len(body_g))
            self.assertEqual(body_h, b"")

        st_nf, _, body_nf = self._req("HEAD", "/api/info/nonexistent")
        self.assertEqual(st_nf, 404)
        self.assertEqual(body_nf, b"")

        with self.server._lock:
            self.server.volume_percent = 173
        st_v, _, data_v = self._req("GET", "/api/volume")
        self.assertEqual(st_v, 200)
        self.assertEqual(json.loads(data_v)["volume"], 173)

    def test_sanitize_ffmpeg_stderr_tail_and_500_errors_and_rescan(self):
        raw_err = (
            "\x1b[31mError line 1\x1b[0m /data/data/com.termux/files/home/secret/a.mp3\r\n"
            "Line 2\x07 C:\\Users\\alice\\music\\b.wav\n"
            "Line 3\n"
            "Line 4\n"
            "Line 5 final failure detail"
        )
        sanitized = dope._sanitize_ffmpeg_stderr_tail(raw_err, max_lines=4, max_chars=280)
        self.assertNotIn("\x1b", sanitized)
        self.assertNotIn("\x07", sanitized)
        self.assertNotIn("/data/data/com.termux", sanitized)
        self.assertNotIn("C:\\Users\\alice", sanitized)
        self.assertNotIn("Error line 1", sanitized)
        self.assertIn("b.wav", sanitized)
        self.assertIn("Line 5 final failure detail", sanitized)

        truncated = dope._sanitize_ffmpeg_stderr_tail("X" * 400, max_lines=4, max_chars=50)
        self.assertEqual(len(truncated), 50)
        self.assertTrue(truncated.startswith("..."))

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            mp3_path = td_path / "broken.mp3"
            mp3_path.write_bytes(b"corrupt")
            srv = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0),
                dope.PlayerRequestHandler,
                self.html_path,
                [mp3_path],
                audio_dir=td_path,
            )
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def _req_srv(method: str, path: str):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    conn.request(method, path)
                    resp = conn.getresponse()
                    data = resp.read()
                    conn.close()
                    return resp.status, data

                class _FailProc:
                    def __init__(self, *args, **kwargs):
                        self.stdout = io.BytesIO(b"")
                        self.stderr = io.BytesIO(b"\x1b[31m/private/path/broken.mp3: Invalid audio\x1b[0m\n")
                        self.returncode = 1

                    def poll(self):
                        return 1

                    def wait(self, timeout=None):
                        return 1

                log_buf = io.StringIO()
                with redirect_stdout(log_buf), patch.object(dope, "FFMPEG_BIN", "/usr/bin/ffmpeg"), patch.object(
                    dope.subprocess, "Popen", side_effect=_FailProc
                ):
                    st_e, body_e = _req_srv("GET", "/api/export/0?t0=0&t1=1")
                self.assertEqual(st_e, 500)
                payload_e = json.loads(body_e)
                self.assertEqual(payload_e["error"], "Server export failed")
                self.assertIn("broken.mp3: Invalid audio", payload_e["detail"])
                self.assertNotIn("/private/path/", payload_e["detail"])
                self.assertIn("[WARN]", log_buf.getvalue())

                fake_run_res = subprocess.CompletedProcess(
                    args=["ffmpeg"],
                    returncode=1,
                    stdout=b"",
                    stderr=b"/secret/dir/broken.mp3: Decoder failed\n",
                )
                log_buf2 = io.StringIO()
                with redirect_stdout(log_buf2), patch.object(dope, "FFMPEG_BIN", "/usr/bin/ffmpeg"), patch.object(
                    dope.subprocess, "run", return_value=fake_run_res
                ):
                    st_s, body_s = _req_srv("GET", "/api/spectrogram/0?t0=0&t1=5&cols=32")
                self.assertEqual(st_s, 500)
                payload_s = json.loads(body_s)
                self.assertEqual(payload_s["error"], "Server spectrogram ffmpeg decode failed")
                self.assertIn("broken.mp3: Decoder failed", payload_s["detail"])
                self.assertNotIn("/secret/dir/", payload_s["detail"])
                self.assertIn("[WARN]", log_buf2.getvalue())

                # Dependency rescan refreshes FFMPEG_BIN / FFPROBE_BIN and clears info_cache
                orig_ffmpeg, orig_ffprobe = dope.FFMPEG_BIN, dope.FFPROBE_BIN
                try:
                    with patch.object(dope.shutil, "which", return_value=None):
                        st_r1, data_r1 = _req_srv("POST", "/api/rescan")
                        self.assertEqual(st_r1, 200)
                        j_r1 = json.loads(data_r1)
                        self.assertFalse(j_r1["ffmpeg"])
                        self.assertFalse(j_r1["ffprobe"])
                        info_no_ff = json.loads(_req_srv("GET", "/api/info/0")[1])
                        self.assertFalse(info_no_ff["has_spectrogram"])

                    with patch.object(
                        dope.shutil,
                        "which",
                        side_effect=lambda name: f"/usr/bin/{name}" if name in ("ffmpeg", "ffprobe") else None,
                    ):
                        st_pl, data_pl = _req_srv("GET", "/api/playlist")
                        self.assertEqual(st_pl, 200)
                        j_pl = json.loads(data_pl)
                        self.assertTrue(j_pl["ffmpeg"])
                        self.assertTrue(j_pl["ffprobe"])
                        self.assertIn("numpy", j_pl)

                        st_r2, data_r2 = _req_srv("POST", "/api/rescan")
                        self.assertEqual(st_r2, 200)
                        self.assertTrue(json.loads(data_r2)["ffmpeg"])
                        info_with_ff = json.loads(_req_srv("GET", "/api/info/0")[1])
                        self.assertTrue(info_with_ff["has_spectrogram"])
                finally:
                    dope.FFMPEG_BIN = orig_ffmpeg
                    dope.FFPROBE_BIN = orig_ffprobe
            finally:
                srv.shutdown()
                srv.server_close()

    def test_bridge_script_empty_to_nonempty_rescan_in_node(self):
        script = dope.BRIDGE_SCRIPT.replace("<script>", "").replace("</script>", "").strip()
        node_harness = r"""
const assert = require('assert');
const fs = require('fs');
const bridgeJs = fs.readFileSync(0, 'utf8');

let phase = 0;
const loadedCalls = [];
const playlistUpdates = [];
const listeners = {};

global.window = {
  addEventListener: (ev, fn) => { listeners[ev] = fn; },
  PlayerAPI: {
    setSystemVolume: () => {},
    isUsingLocalPlaylist: () => false,
    setServerPlaylist: (tracks) => { playlistUpdates.push(tracks.length); },
    loadExternalTrack: async (url, name, autoplay, idx, total, meta) => {
      loadedCalls.push({ url, name, autoplay, idx, total, meta });
    }
  }
};

global.fetch = async (url, opts) => {
  if (url === '/api/volume') {
    return { ok: true, json: async () => ({ volume: 110 }) };
  }
  if (url === '/api/rescan') {
    phase = 1;
    return { ok: true, json: async () => ({ count: 2 }) };
  }
  if (url === '/api/playlist') {
    const tracks = phase === 0 ? [] : [
      { id: 't0', name: 'track0.wav', size: 1024, url: '/api/audio/t0', info_url: '/api/info/t0', spec_url: '/api/spectrogram/t0', export_url: '/api/export/t0' },
      { id: 't1', name: 'track1.wav', size: 2048, url: '/api/audio/t1', info_url: '/api/info/t1', spec_url: '/api/spectrogram/t1', export_url: '/api/export/t1' }
    ];
    return { ok: true, json: async () => ({ tracks }) };
  }
  throw new Error('Unexpected fetch: ' + url);
};

new Function(bridgeJs)();

(async () => {
  assert(typeof listeners.load === 'function', 'load listener missing');
  await listeners.load();
  assert.strictEqual(typeof window.AndroidBridge.loadNextTrack, 'function');
  assert.strictEqual(typeof window.AndroidBridge.loadPrevTrack, 'function');
  assert.strictEqual(loadedCalls.length, 0);

  const ok = await window.AndroidBridge.reloadServerPlaylist(true);
  assert.strictEqual(ok, true);
  assert.strictEqual(typeof window.AndroidBridge.loadNextTrack, 'function');
  assert.strictEqual(typeof window.AndroidBridge.loadPrevTrack, 'function');
  assert.strictEqual(loadedCalls.length, 1);
  assert.strictEqual(loadedCalls[0].idx, 0);

  window.AndroidBridge.loadNextTrack();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(loadedCalls.length, 2);
  assert.strictEqual(loadedCalls[1].idx, 1);
  assert.strictEqual(loadedCalls[1].name, 'track1.wav');
  assert.strictEqual(loadedCalls[1].autoplay, true);

  window.AndroidBridge.loadPrevTrack();
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(loadedCalls.length, 3);
  assert.strictEqual(loadedCalls[2].idx, 0);
  console.log('BRIDGE_RESCAN_OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        proc = subprocess.run(
            ["node", "-e", node_harness],
            input=script,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertIn("BRIDGE_RESCAN_OK", proc.stdout)

    def test_export_eq_boost_limiter_prevents_s16_hard_clipping(self):
        if not dope.FFMPEG_BIN:
            self.skipTest("ffmpeg not installed")
        sr = 48000
        n_frames = sr // 2
        frames = bytearray()
        for i in range(n_frames):
            # 0.305 amplitude 1kHz sine -> +12 dB EQ boost exceeds 0 dBFS (~1.21 peak)
            s = int(10000 * math.sin(2.0 * math.pi * 1000.0 * i / sr))
            frames.extend(struct.pack("<hh", s, s))
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            wav_path = td_path / "eq_headroom.wav"
            wav_path.write_bytes(_make_wav_bytes(bytes(frames), channels=2, sample_rate=sr, bits_per_sample=16))
            srv = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0),
                dope.PlayerRequestHandler,
                self.html_path,
                [wav_path],
                audio_dir=td_path,
            )
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                conn.request("GET", "/api/export/0?t0=0&t1=0.5&vol=100&eq=0,0,0,12,0,0,0,0")
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                self.assertEqual(resp.status, 200)
                info, pcm = _parse_streamed_wav_pcm16(body)
                n_out = len(pcm) // 4
                samples = [struct.unpack_from("<h", pcm, i * 4)[0] / 32768.0 for i in range(n_out)]
                steady = samples[len(samples) // 5 : (4 * len(samples)) // 5]
                peak = max(abs(x) for x in steady)
                p1k = _goertzel_power(steady, info["sample_rate"], 1000.0)
                p3k = _goertzel_power(steady, info["sample_rate"], 3000.0)
                thd3_ratio = math.sqrt(p3k / max(1e-12, p1k))
                self.assertLessEqual(peak, 0.995, f"alimiter failed to cap peak <= 0.995: {peak:.4f}")
                self.assertLess(thd3_ratio, 0.01, f"s16 hard-clipping before alimiter (3rd harmonic ratio={thd3_ratio:.4f})")
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
