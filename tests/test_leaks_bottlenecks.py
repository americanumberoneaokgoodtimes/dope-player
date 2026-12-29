"""Leaks and bottlenecks: temp files, threads, decoder processes and needless page work."""

import hashlib
import json
import os
import shutil
import signal
import socket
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


def wait_until(check, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


@unittest.skipIf(FFMPEG is None or os.name != "posix", "ffmpeg and POSIX needed")
class TestServerExports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        track = self.root / "a.flac"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=d=5", str(track)], check=True)
        self.server = dope.ResonanceHTTPServer(("127.0.0.1", 0), dope.PlayerRequestHandler, HTML, [track])
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        # an export that writes its file and then takes half a minute
        self.pidfile = self.root / "pid"
        slow = lambda src, t0, t1, out: [
            sys.executable, "-c",
            "import os,sys,time; open(sys.argv[1],'wb').write(bytes(999)); "
            "open(sys.argv[2],'w').write(str(os.getpid())); time.sleep(30)",
            str(out), str(self.pidfile),
        ]
        patch = mock.patch.object(dope, "_build_original_ffmpeg_cmd", slow)
        patch.start()
        self.addCleanup(patch.stop)

    def start_export(self):
        track_id = self.server.get_playlist_snapshot()[0][0]
        client = socket.create_connection(self.server.server_address[:2])
        client.sendall(f"GET /api/export/{track_id}?mode=original&t0=0&t1=1 HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
        self.assertTrue(wait_until(lambda: self.pidfile.exists() and self.pidfile.read_text()), "export did not start")
        pid = int(self.pidfile.read_text())

        def stop():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        self.addCleanup(stop)
        return client, pid

    @staticmethod
    def running(pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    def test_an_export_nobody_is_waiting_for_is_stopped(self):
        client, pid = self.start_export()
        client.close()
        self.assertTrue(wait_until(lambda: not self.running(pid)), "the render went on after the client left")

    def test_stopping_the_server_stops_exports_and_removes_their_files(self):
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            client, pid = self.start_export()
            self.addCleanup(client.close)
            self.server.shutdown()
            self.server.server_close()
            self.assertTrue(wait_until(lambda: not self.running(pid)), "ffmpeg outlived the server")
            self.assertEqual(list(self.root.glob("resonance_*")), [])

    def test_files_of_a_force_killed_server_are_removed_at_the_next_start(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        dead = self.root / f"resonance_wav_{gone.pid}_abc"
        alive = self.root / f"resonance_wav_{os.getpid()}_abc"
        other = self.root / "resonance_notes"
        for folder in (dead, alive, other):
            folder.mkdir()
            (folder / "x.wav").write_bytes(b"x")
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            dope.remove_stale_temp_dirs()
        self.assertEqual([dead.exists(), alive.exists(), other.exists()], [False, True, True])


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

    # records what reaches the speakers
    TAP = """
      window.heard = []; window.starts = 0;
      const start = AudioBufferSourceNode.prototype.start;
      AudioBufferSourceNode.prototype.start = function (...a) { window.starts++; return start.apply(this, a); };
      const connect = AudioNode.prototype.connect;
      let tapped = false;
      AudioNode.prototype.connect = function (to, ...a) {
        const result = connect.call(this, to, ...a);
        if (to instanceof AudioDestinationNode && !(this.context instanceof OfflineAudioContext) && !tapped) {
          tapped = true;
          const ctx = this.context, source = this;
          const code = "registerProcessor('tap', class extends AudioWorkletProcessor { process(i) {"
            + " this.port.postMessage(i[0][0] ? i[0][0].slice() : new Float32Array(128)); return true; } })";
          ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([code], { type: 'application/javascript' }))).then(() => {
            const node = new AudioWorkletNode(ctx, 'tap');
            node.port.onmessage = (e) => window.heard.push(e.data);
            connect.call(source, node);
            connect.call(node, ctx.destination); /* its own output is silent */
            window.rate = ctx.sampleRate;
          });
        }
        return result;
      };
    """

    # pitch from zero crossings, the largest step between samples, and how much was silent
    LISTEN = """() => {
      const x = window.heard.flatMap((b) => Array.from(b));
      let crossings = 0, step = 0, quiet = 0;
      for (let i = 1; i < x.length; i++) {
        if (x[i - 1] < 0 && x[i] >= 0) crossings++;
        step = Math.max(step, Math.abs(x[i] - x[i - 1]));
      }
      for (let s = 0; s + 480 <= x.length; s += 480) if (Math.max(...x.slice(s, s + 480).map(Math.abs)) < 0.02) quiet++;
      return { hz: crossings * window.rate / x.length, step, quiet: quiet / Math.floor(x.length / 480) };
    }"""

    def seek_bar(self):
        box = self.page.locator("#scrubber").bounding_box()
        return lambda f: (box["x"] + box["width"] * f, box["y"] + box["height"] / 2)

    def test_scrubbing_is_heard_without_chopping(self):
        self.open(self.TAP)
        # low tone in the first half, high tone in the second
        self.load("s.wav", wav_bytes(tone(440, 48000, 10) + tone(1500, 48000, 10), 48000))
        self.page.wait_for_function("() => window.heard.length > 0")
        at = self.seek_bar()
        self.page.mouse.move(*at(0.1))
        self.page.mouse.down()
        self.page.wait_for_timeout(300)
        self.page.evaluate("() => { window.heard = []; window.starts = 0; }")
        began = time.monotonic()
        for i in range(40):
            self.page.mouse.move(*at(0.1 + 0.015 * i))
            self.page.wait_for_timeout(25)
        moving = self.page.evaluate(self.LISTEN)
        starts, took = self.page.evaluate("window.starts"), time.monotonic() - began
        self.assertLess(moving["step"], 0.13, "a hard cut is a click")  # a clean 1500 Hz tone steps 0.1
        self.assertLess(moving["quiet"], 0.05, "the sound dropped out")
        self.assertGreater(starts, 3, "nothing was heard from the new positions")
        self.assertLessEqual(starts, took / 0.09 + 3, "restarted too often to hear")
        # held still in the second half: that is what plays, and it keeps playing
        self.page.wait_for_timeout(300)
        self.page.evaluate("window.heard = []")
        self.page.wait_for_timeout(600)
        held = self.page.evaluate(self.LISTEN)
        self.assertAlmostEqual(held["hz"], 1500, delta=60)
        self.assertLess(held["quiet"], 0.05)
        self.page.mouse.up()
        self.page.wait_for_timeout(300)
        self.page.evaluate("window.heard = []")
        self.page.wait_for_timeout(500)
        self.assertAlmostEqual(self.page.evaluate(self.LISTEN)["hz"], 1500, delta=60)

    def test_seeking_and_pausing_do_not_click(self):
        self.open(self.TAP)
        self.load("c.wav", wav_bytes(tone(440, 48000, 20), 48000))
        self.page.wait_for_function("() => window.heard.length > 0")
        at = self.seek_bar()
        self.page.evaluate("window.heard = []")
        for i in range(8):
            self.page.mouse.click(*at(0.1 + 0.083 * i))
            self.page.wait_for_timeout(170)
        for _ in range(8):
            self.page.keyboard.press("Space")
            self.page.wait_for_timeout(170)
        # a clean 440 Hz tone at this level steps 0.03 between samples
        self.assertLess(self.page.evaluate(self.LISTEN)["step"], 0.1)

    def test_pausing_during_a_scrub_stops_the_sound(self):
        self.open(self.TAP)
        self.load("p.wav", wav_bytes(tone(440, 48000, 20), 48000))
        at = self.seek_bar()
        self.page.mouse.move(*at(0.1))
        self.page.mouse.down()
        self.page.mouse.move(*at(0.5), steps=5)
        self.page.wait_for_timeout(200)
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(300)
        self.page.evaluate("window.heard = []")
        self.page.wait_for_timeout(400)
        self.assertGreater(self.page.evaluate(self.LISTEN)["quiet"], 0.95)
        self.page.mouse.up()

    def test_a_streamed_file_is_audible_again_after_scrubbing(self):
        self.open(self.TAP)
        blob = wav_bytes(tone(1000, 8000, 30), 8000)
        self.page.route("**/fake/audio**", lambda r: r.fulfill(status=200, body=blob, content_type="audio/x-unknown"))
        self.page.evaluate(
            "() => window.PlayerAPI.loadExternalTrack('/fake/audio', 'live.mp3', true, null, null, {forceStream: true})"
        )
        self.page.wait_for_selector("#badgeData:not(.hidden)")
        self.page.wait_for_timeout(800)
        at = self.seek_bar()
        self.page.mouse.move(*at(0.1))
        self.page.mouse.down()
        for i in range(20):
            self.page.mouse.move(*at(0.1 + 0.02 * i))
            self.page.wait_for_timeout(40)
        self.page.mouse.up()
        self.page.wait_for_timeout(500)
        self.page.evaluate("window.heard = []")
        self.page.wait_for_timeout(500)
        self.assertLess(self.page.evaluate(self.LISTEN)["quiet"], 0.05)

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

    @unittest.skipIf(FFMPEG is None, "ffmpeg not installed")
    def test_a_large_mp3_picked_in_the_page_gets_its_whole_spectrogram(self):
        audio = self.root / "quiet.mp3"
        # a minute and a half of silence with one tone at 63-66 s
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
             "aevalsrc=0.8*sin(2*PI*1000*t)*between(t\\,63\\,66):s=44100:d=90", "-ac", "2", "-b:a", "128k", str(audio)],
            check=True,
        )
        # a huge tag takes it past the size at which the page stops decoding files whole
        size = 100 << 20
        tag = b"ID3\x03\x00\x00" + bytes((size >> s) & 0x7F for s in (21, 14, 7, 0))
        big = self.root / "big.mp3"
        with big.open("wb") as out:
            out.write(tag + bytes(size) + audio.read_bytes())
        self.open()
        cdp = self.context.new_cdp_session(self.page)
        root = cdp.send("DOM.getDocument")["root"]["nodeId"]
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": "#audioFileInput"})["nodeId"]
        cdp.send("DOM.setFileInputFiles", {"nodeId": node, "files": [str(big)]})
        self.page.wait_for_selector("#badgeRate:not(.hidden)", timeout=60000)
        self.page.keyboard.press("Space")  # a picked file starts by itself: pause it
        self.page.wait_for_timeout(4000)
        self.assertNotIn("LIVE MAP", self.page.locator("#badgeData").text_content())
        # share of bright pixels in slices of the picture: only the tone's slice lights up
        lit = self.page.evaluate(
            """fracs => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              return fracs.map((f) => {
                let n = 0;
                const x = Math.floor(f * c.width);
                for (let y = 0; y < c.height; y++) {
                  const p = (y * c.width + x) * 4;
                  if (d[p] + d[p + 1] > 150) n++;
                }
                return n;
              });
            }""",
            [20 / 90, 62 / 90, 64.5 / 90, 67 / 90],
        )
        self.assertGreater(lit[2], 0, "the tone is not drawn although nothing was played there")
        self.assertEqual([lit[0], lit[1], lit[3]], [0, 0, 0], "the tone is drawn at the wrong time")

    @unittest.skipIf(FFMPEG is None, "ffmpeg not installed")
    def test_a_large_mp3_redraws_on_channel_mode_change(self):
        audio = self.root / "left_only.mp3"
        # Left has a tone at 15-18 s, Right is silent
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
             "aevalsrc=0.8*sin(2*PI*1000*t)*between(t\\,15\\,18)|0:s=44100:d=30", "-ac", "2", "-b:a", "128k", str(audio)],
            check=True,
        )
        size = 100 << 20
        tag = b"ID3\x03\x00\x00" + bytes((size >> s) & 0x7F for s in (21, 14, 7, 0))
        big = self.root / "big_lr.mp3"
        with big.open("wb") as out:
            out.write(tag + bytes(size) + audio.read_bytes())
        self.open()
        cdp = self.context.new_cdp_session(self.page)
        root = cdp.send("DOM.getDocument")["root"]["nodeId"]
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": "#audioFileInput"})["nodeId"]
        cdp.send("DOM.setFileInputFiles", {"nodeId": node, "files": [str(big)]})
        self.page.wait_for_selector("#badgeRate:not(.hidden)", timeout=60000)
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(3000)
        lit_at_16s = """() => {
          const c = document.getElementById('spectrogramCanvas');
          const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
          let n = 0;
          const x = Math.floor((16.5 / 30) * c.width);
          for (let y = 0; y < c.height; y++) {
            const p = (y * c.width + x) * 4;
            if (d[p] + d[p + 1] > 150) n++;
          }
          return n;
        }"""
        self.assertGreater(self.page.evaluate(lit_at_16s), 0)
        # Cycle L+R -> L -> R
        self.page.click("#badgeChannel")
        self.page.click("#badgeChannel")
        self.assertEqual(self.page.locator("#badgeChannel").text_content().strip(), "CH:R")
        self.page.wait_for_timeout(3000)
        self.assertEqual(self.page.evaluate(lit_at_16s), 0, "the silent right channel still shows the left tone")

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
