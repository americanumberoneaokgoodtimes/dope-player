"""Leaks and bottlenecks: temp files, threads, decoder processes and needless page work."""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dope  # noqa: E402
from test_field_browser import HTML, ROOT, sync_playwright, tone, wav_bytes  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


@unittest.skipIf(FFMPEG is None, "ffmpeg not installed")
class TestServerLeaks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wav(self, name, seconds=1):
        path = self.root / name
        path.write_bytes(wav_bytes(tone(440, 8000, seconds), 8000))
        return path

    @unittest.skipIf(os.name != "posix", "POSIX signals")
    def test_converted_files_are_removed_when_the_server_is_killed_or_the_terminal_closes(self):
        self.wav("a.wav")
        for sig in (signal.SIGTERM, signal.SIGHUP):
            scratch = self.root / f"tmp{int(sig)}"
            scratch.mkdir()
            env = dict(os.environ, TMPDIR=str(scratch), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "dope.py"), "--dir", str(self.root), "--port", "0",
                 "--no-open", "--no-deps-prompt"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
            )
            try:
                for line in iter(proc.stdout.readline, ""):
                    if "running at" in line:
                        base = line.split("at: ")[1].strip()
                        break
                else:
                    self.fail("server did not start")
                threading.Thread(target=proc.stdout.read, daemon=True).start()
                track = json.load(urllib.request.urlopen(base + "api/playlist"))["tracks"][0]
                urllib.request.urlopen(base + track["url"].lstrip("/") + "?as=wav").read()
                self.assertTrue(list(scratch.glob("resonance_wav_*/*.wav")), "nothing was converted")
                proc.send_signal(sig)
                proc.wait(timeout=20)
                self.assertEqual(list(scratch.glob("resonance_*")), [], f"left behind after {sig.name}")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_converted_files_do_not_pile_up_without_limit(self):
        files = [self.wav(f"{n}.wav") for n in range(5)]
        server = dope.ResonanceHTTPServer(("127.0.0.1", 0), dope.PlayerRequestHandler, HTML, files)
        self.addCleanup(server.server_close)
        with mock.patch.object(dope, "TRANSCODE_CACHE_BYTES", 1, create=True):
            made = [server.transcoded_wav(f) for f in files]
        kept = sorted(made[0].parent.glob("*.wav"))
        self.assertEqual(kept, sorted(made[-2:]), "only the two newest may stay over the limit")

    def test_one_decoder_uses_one_watchdog_thread(self):
        started = []
        real = threading.Thread.start

        def counting(thread):
            started.append(thread)
            real(thread)

        source = dope._FfmpegSampleSource(
            [FFMPEG, "-v", "error", "-f", "lavfi", "-i", "anoisesrc=r=48000:d=20", "-f", "f32le", "pipe:1"]
        )
        self.addCleanup(source.close)
        with mock.patch.object(threading.Thread, "start", counting):
            for at in range(0, 960000, 48000):
                source.get(at, at + 48000)
        self.assertLessEqual(len(started), 1, f"{len(started)} threads for one decode")

    def test_a_stalled_decoder_is_still_stopped(self):
        with mock.patch.object(dope, "SPEC_STALL_TIMEOUT", 0.5):
            source = dope._FfmpegSampleSource([sys.executable, "-c", "import time; time.sleep(30)"])
            self.addCleanup(source.close)
            began = time.monotonic()
            source.get(0, 10)
        self.assertLess(time.monotonic() - began, 5)
        self.assertTrue(source.failed)

    def test_a_stream_dropped_before_it_starts_stops_its_decoder(self):
        flac = self.root / "n.flac"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "anoisesrc=r=48000:d=120", str(flac)], check=True)
        made = []
        real = dope._FfmpegSampleSource.__init__

        def remember(source, cmd):
            real(source, cmd)
            made.append(source)

        with mock.patch.object(dope._FfmpegSampleSource, "__init__", remember):
            info = dope.probe_audio_info(flac)
            prepared = dope.prepare_server_spectrogram_stream(flac, 0, 100, 280, info)
        prepared[5].close()
        self.assertIsNotNone(made[0].proc.poll(), "ffmpeg is still running")
        self.assertTrue(made[0].errors.closed)


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class TestPageWork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import browser_harness

        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.server = dope.ResonanceHTTPServer(("127.0.0.1", 0), dope.PlayerRequestHandler, HTML, [])
        cls.server.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/"
        cls.pw = sync_playwright().start()
        cls.browser, cls.close_browser = browser_harness.launch(cls.pw)

    @classmethod
    def tearDownClass(cls):
        cls.close_browser()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        self.context = self.browser.new_context(accept_downloads=True, viewport={"width": 460, "height": 860})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.set_default_timeout(30000)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [], "uncaught page errors")

    def open(self, init_script=None):
        if init_script:
            self.page.add_init_script(init_script)
        self.page.goto(self.url, wait_until="load")

    def load(self, name, blob):
        path = self.root / name
        path.write_bytes(blob)
        self.page.set_input_files("#audioFileInput", [str(path)])
        self.page.wait_for_function(
            "n => document.getElementById('filenameDisplay').textContent.trim() === n", arg=name.upper()
        )
        self.page.wait_for_function("() => document.getElementById('badgeLoading').classList.contains('hidden')")
        self.page.wait_for_timeout(500)

    def test_dragging_the_seek_bar_does_not_restart_the_sound_on_every_movement(self):
        self.open(
            "window.starts = 0; const s = AudioBufferSourceNode.prototype.start;"
            "AudioBufferSourceNode.prototype.start = function (...a) { window.starts++; return s.apply(this, a); };"
        )
        self.load("t.wav", wav_bytes(tone(440, 8000, 20), 8000))
        box = self.page.locator("#scrubber").bounding_box()
        y = box["y"] + box["height"] / 2
        before = self.page.evaluate("window.starts")
        self.page.mouse.move(box["x"] + box["width"] * 0.1, y)
        self.page.mouse.down()
        for i in range(30):
            self.page.mouse.move(box["x"] + box["width"] * (0.1 + 0.02 * i), y)
            self.page.wait_for_timeout(16)
        during = self.page.locator("#timeDisplay").text_content().strip("() \n")
        self.page.mouse.up()
        self.page.wait_for_timeout(400)
        self.assertLessEqual(self.page.evaluate("window.starts") - before, 2)
        self.assertGreater(float(during.split(":")[2]), 12, "the clock did not follow the finger")
        after = float(self.page.locator("#timeDisplay").text_content().strip("() \n").split(":")[2])
        self.assertAlmostEqual(after, 0.68 * 20 + 0.4, delta=0.7)

    def count_calls(self, method):
        return self.page.evaluate(
            """method => new Promise(done => {
              let n = 0;
              const real = CanvasRenderingContext2D.prototype[method];
              CanvasRenderingContext2D.prototype[method] = function (...a) { n++; return real.apply(this, a); };
              setTimeout(() => { CanvasRenderingContext2D.prototype[method] = real; done(n); }, 1000);
            })""",
            method,
        )

    def test_a_paused_player_stops_redrawing_every_frame(self):
        self.open()
        self.load("t.wav", wav_bytes(tone(440, 8000, 5), 8000))
        self.page.keyboard.press("Space")  # a picked file starts by itself: pause it
        self.page.mouse.move(1, 1)
        self.page.wait_for_timeout(500)
        self.assertLessEqual(self.count_calls("clearRect"), 12)
        self.page.keyboard.press("Space")
        self.assertGreater(self.count_calls("clearRect"), 25, "the playhead must still move smoothly")

    def test_live_map_is_not_repainted_on_every_frame(self):
        self.open()
        blob = wav_bytes(tone(1000, 8000, 8), 8000)
        self.page.route("**/fake/audio**", lambda r: r.fulfill(status=200, body=blob, content_type="audio/x-unknown"))
        self.page.evaluate(
            "() => window.PlayerAPI.loadExternalTrack('/fake/audio', 'live.mp3', true, null, null, {forceStream: true})"
        )
        self.page.wait_for_selector("#badgeData:not(.hidden)")
        self.page.wait_for_timeout(800)
        paints = self.count_calls("putImageData")
        self.assertGreater(paints, 4)
        self.assertLessEqual(paints, 16)

    def test_hashing_for_an_export_happens_off_the_page_thread(self):
        self.open(
            "window.workers = 0; const W = window.Worker;"
            "window.Worker = function (...a) { window.workers++; return new W(...a); };"
        )
        blob = wav_bytes(tone(440, 8000, 2), 8000)
        self.load("h.wav", blob)
        self.page.wait_for_function("() => document.getElementById('specLoadBar').style.width === '0%'")
        before = self.page.evaluate("window.workers")
        downloads = []
        self.page.on("download", downloads.append)
        self.page.evaluate("document.getElementById('btnExportOrig').click()")
        deadline = time.monotonic() + 20
        while len(downloads) < 2 and time.monotonic() < deadline:
            self.page.wait_for_timeout(100)
        sidecar = next(d for d in downloads if d.suggested_filename.endswith(".json"))
        record = json.loads(Path(sidecar.path()).read_text())
        self.assertEqual(record["source"]["sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(self.page.evaluate("window.workers") - before, 1)

    def test_a_slow_failing_load_does_not_replace_the_newer_track(self):
        # the first track's two decoders wait for the second track, then both fail
        self.open(
            "window.release = []; const real = BaseAudioContext.prototype.decodeAudioData;"
            "BaseAudioContext.prototype.decodeAudioData = function (buf, ...a) {"
            "  if (buf.byteLength > 100000) return new Promise((_, no) => window.release.push(no));"
            "  return real.call(this, buf, ...a); };"
        )
        slow = self.root / "slow.wav"
        slow.write_bytes(wav_bytes(tone(440, 48000, 2), 48000))
        self.page.set_input_files("#audioFileInput", [str(slow)])
        self.page.wait_for_function("() => window.release.length === 1")
        self.load("new.wav", wav_bytes(tone(440, 8000, 2), 8000))
        self.page.evaluate("window.release[0](new Error('no'))")
        self.page.wait_for_function("() => window.release.length === 2")
        self.page.evaluate("window.release[1](new Error('no'))")
        self.page.wait_for_timeout(800)
        self.assertEqual(self.page.locator("#filenameDisplay").text_content().strip(), "NEW.WAV")


if __name__ == "__main__":
    unittest.main()
