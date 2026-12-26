"""The player in a real browser: what an investigator sees and saves."""

import hashlib
import json
import math
import re
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dope  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "spectrogram_player.html"


def wav_bytes(samples, sr, bits=16, channels=1, fmt_tag=1):
    if fmt_tag == 3:
        data = b"".join(struct.pack("<d" if bits == 64 else "<f", s) for s in samples)
    elif bits == 24:
        data = b"".join(int(s * 8388607).to_bytes(3, "little", signed=True) for s in samples)
    else:
        data = struct.pack(f"<{len(samples)}h", *(int(s * 32767) for s in samples))
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", fmt_tag, channels, sr, sr * align, align, bits)
    body = b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def tone(freq, sr, seconds, amp=0.5):
    return [amp * math.sin(2 * math.pi * freq * i / sr) for i in range(int(sr * seconds))]


def aiff_bytes(samples, sr):
    data = struct.pack(f">{len(samples)}h", *(int(s * 32767) for s in samples))
    exp = 16383 + sr.bit_length() - 1
    mantissa = sr << (64 - sr.bit_length())
    comm = struct.pack(">hIh", 1, len(samples), 16) + struct.pack(">HQ", exp, mantissa)
    ssnd = struct.pack(">II", 0, 0) + data
    body = b"AIFF" + b"COMM" + struct.pack(">I", len(comm)) + comm + b"SSND" + struct.pack(">I", len(ssnd)) + ssnd
    return b"FORM" + struct.pack(">I", len(body)) + body


class TestSelfContained(unittest.TestCase):
    def test_no_external_resources(self):
        html = HTML.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"""(?:src|href)\s*=\s*["']https?://""", html), [])
        self.assertEqual(re.findall(r"url\(\s*['\"]?https?://", html), [])


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class TestPlayer(unittest.TestCase):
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
        self.page.set_default_timeout(20000)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [], "uncaught page errors")

    def open(self, init_script=None):
        if init_script:
            self.page.add_init_script(init_script)
        self.page.goto(self.url, wait_until="load")

    def file(self, name, blob):
        path = self.root / name
        path.write_bytes(blob)
        return str(path)

    def load(self, *paths):
        self.page.set_input_files("#audioFileInput", list(paths))
        first = Path(paths[0]).name.upper()
        self.page.wait_for_function(
            "n => document.getElementById('filenameDisplay').textContent.trim() === n", arg=first
        )
        self.page.wait_for_function("() => document.getElementById('badgeLoading').classList.contains('hidden')")
        self.page.wait_for_timeout(500)

    def text(self, selector):
        return self.page.locator(selector).text_content().strip()

    def brightest_column_x(self):
        """Fraction across the spectrogram of the column with the most bright pixels."""
        return self.page.evaluate(
            """() => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              let best = 0, bestX = -1;
              for (let x = 0; x < c.width; x++) {
                let n = 0;
                for (let y = 0; y < c.height; y++) {
                  const p = (y * c.width + x) * 4;
                  if (d[p] + d[p + 1] > 150) n++;
                }
                if (n > best) { best = n; bestX = x; }
              }
              return best ? bestX / c.width : -1;
            }"""
        )

    def download(self, selector):
        self.page.keyboard.press("KeyE")
        got = []
        self.page.on("download", lambda d: got.append(d))
        self.page.click(selector)
        for _ in range(600):
            if len(got) >= 2:
                break
            self.page.wait_for_timeout(100)
        self.page.keyboard.press("Escape")
        files = {d.suggested_filename: Path(d.path()).read_bytes() for d in got}
        wav = next((v for k, v in files.items() if k.endswith(".wav")), None)
        sidecar = next((json.loads(v) for k, v in files.items() if k.endswith(".json")), None)
        return wav, sidecar

    # -- startup -----------------------------------------------------------
    def test_starts_empty_without_demo_audio(self):
        self.open()
        self.page.wait_for_timeout(500)
        self.assertEqual(self.text("#filenameDisplay"), "NO FILE LOADED")

    # -- never mislabel ------------------------------------------------------
    def test_corrupt_file_clears_the_previous_audio(self):
        self.open()
        self.load(self.file("good.wav", wav_bytes(tone(1000, 8000, 2), 8000)))
        self.page.set_input_files("#audioFileInput", self.file("junk.wav", b"not audio at all" * 8))
        self.page.wait_for_selector("#badgeError:not(.hidden)")
        self.assertIn("JUNK.WAV", self.text("#badgeError"))
        self.page.wait_for_timeout(300)
        self.assertEqual(self.brightest_column_x(), -1, "old spectrogram still on screen")
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(400)
        self.assertEqual(self.text("#timeDisplay"), "(00:00:00.000)")

    # -- coverage ------------------------------------------------------------
    def test_short_burst_is_drawn_in_a_long_file(self):
        samples = [0.0] * (8000 * 600)
        burst = tone(1000, 8000, 0.05, 0.9)
        starts = [31.3, 103.71, 188.02, 260.4, 333.33, 401.05, 468.9, 555.55]
        for t in starts:
            samples[int(t * 8000) : int(t * 8000) + len(burst)] = burst
        self.open()
        self.load(self.file("long.wav", wav_bytes(samples, 8000)))
        self.page.wait_for_function(
            "() => document.getElementById('specLoadBar').style.width === '0%'", timeout=60000
        )
        self.page.wait_for_timeout(500)
        bright = self.page.evaluate(
            """fracs => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              return fracs.map(f => {
                let n = 0;
                for (let x = Math.floor(f * c.width) - 3; x <= f * c.width + 3; x++)
                  for (let y = 0; y < c.height; y++) {
                    const p = (y * c.width + x) * 4;
                    if (d[p] + d[p + 1] > 150) n++;
                  }
                return n;
              });
            }""",
            [t / 600 for t in starts],
        )
        missing = [t for t, n in zip(starts, bright) if n == 0]
        self.assertEqual(missing, [], "bursts not drawn")

    def test_long_file_shows_a_labelled_preview_until_the_scan_is_complete(self):
        self.open()
        self.page.evaluate(
            """() => {
              window.scanLabels = [];
              const badge = document.getElementById('badgeScan');
              if (!badge) return;
              new MutationObserver(() => {
                if (!badge.classList.contains('hidden')) window.scanLabels.push(badge.textContent.trim());
              }).observe(badge, { attributes: true });
            }"""
        )
        self.load(self.file("long8.wav", wav_bytes(tone(1000, 8000, 600), 8000)))
        self.page.wait_for_function(
            "() => document.getElementById('specLoadBar').style.width === '0%'", timeout=60000
        )
        self.assertTrue(any("PREVIEW" in t for t in self.page.evaluate("window.scanLabels")), "no preview label")
        self.assertTrue(self.page.locator("#badgeScan").is_hidden(), "label left on after the full scan")

    def test_workers_scan_the_spectrogram_and_draw_the_same_picture(self):
        samples = [a + b for a, b in zip(tone(700, 48000, 60, 0.3), tone(5003, 48000, 60, 0.05))]
        samples[1234567] = 0.9  # a one-sample click must survive
        path = self.file("scan.wav", wav_bytes(samples, 48000))
        picture = """() => {
          const c = document.getElementById('spectrogramCanvas');
          return Array.from(c.getContext('2d').getImageData(0, 0, c.width, c.height).data).join();
        }"""
        pictures = []
        for init in (
            "window.made = 0; window.Worker = class extends Worker {"
            " constructor(...a) { super(...a); window.made++; } };",
            "window.Worker = undefined;",
        ):
            self.page = self.context.new_page()
            self.page.on("pageerror", lambda e: self.errors.append(str(e)))
            self.open(init)
            self.load(path)
            self.page.wait_for_function(
                "() => document.getElementById('specLoadBar').style.width === '0%'", timeout=60000
            )
            self.page.wait_for_timeout(500)
            pictures.append(self.page.evaluate(picture))
            if not pictures[1:]:
                self.assertGreater(self.page.evaluate("window.made"), 0, "no worker was started")
        self.assertEqual(hashlib.sha256(pictures[0].encode()).hexdigest(), hashlib.sha256(pictures[1].encode()).hexdigest())

    # -- formats -------------------------------------------------------------
    def test_aiff_loads_and_plays(self):
        self.open()
        self.load(self.file("t.aiff", aiff_bytes(tone(1000, 8000, 3), 8000)))
        self.assertTrue(self.page.locator("#badgeError").is_hidden())
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(900)
        self.assertNotEqual(self.text("#timeDisplay"), "(00:00:00.000)")

    def test_high_sample_rate_is_reported_and_visible(self):
        self.open()
        self.load(self.file("hi.wav", wav_bytes(tone(35000, 96000, 2), 96000)))
        self.assertEqual(self.text("#badgeRate"), "96 kHz · 1 CH")
        self.assertIn("48k", self.text("#freqAxisLabels"))

    def test_64_bit_float_wav_is_read(self):
        self.open()
        self.load(self.file("d.wav", wav_bytes(tone(1000, 8000, 2), 8000, bits=64, fmt_tag=3)))
        self.assertTrue(self.page.locator("#badgeError").is_hidden())

    def test_mono_file_offers_no_difference_channel(self):
        self.open()
        self.load(self.file("m.wav", wav_bytes(tone(1000, 8000, 2), 8000)))
        seen = []
        for _ in range(3):
            self.page.keyboard.press("KeyM")
            seen.append(self.text("#badgeChannel"))
        self.assertNotIn("CH:L-R", seen)

    # -- exports -------------------------------------------------------------
    def test_original_export_is_bit_exact_with_provenance(self):
        blob = wav_bytes(tone(440, 96000, 1), 96000, bits=24)
        self.open()
        self.load(self.file("src.wav", blob))
        wav, sidecar = self.download("#btnExportOrig")
        self.assertEqual(wav[44:], blob[44:])
        self.assertEqual(wav[20:36], blob[20:36])
        self.assertEqual(sidecar["source"]["sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(sidecar["source"]["name"], "src.wav")

    def test_demo_audio_is_marked_synthetic_in_what_is_saved(self):
        self.open(
            "window.drawn = []; const draw = CanvasRenderingContext2D.prototype.fillText;"
            "CanvasRenderingContext2D.prototype.fillText = function (t, ...a) { window.drawn.push(String(t));"
            " return draw.call(this, t, ...a); };"
        )
        self.page.evaluate("document.getElementById('btnLoadDemo').click()")
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        _, sidecar = self.download("#btnExportWav")
        self.assertTrue(sidecar["source"]["synthetic"])
        self.page.evaluate("document.getElementById('btnExportPng').click()")
        self.assertIn("SYNTHETIC DEMO", self.page.evaluate("window.drawn.join('|')"))
        # a real file afterwards is not marked
        self.load(self.file("real.wav", wav_bytes(tone(440, 8000, 1), 8000)))
        _, sidecar = self.download("#btnExportOrig")
        self.assertNotIn("synthetic", sidecar["source"])

    def test_processed_export_keeps_level_rate_and_timing(self):
        samples = [0.0] * 48000
        samples[24000] = 0.5
        self.open()
        self.load(self.file("imp.wav", wav_bytes(samples, 96000)))
        wav, sidecar = self.download("#btnExportWav")
        self.assertEqual(struct.unpack_from("<I", wav, 24)[0], 96000)
        self.assertEqual(struct.unpack_from("<H", wav, 34)[0], 24)
        left = [int.from_bytes(wav[i : i + 3], "little", signed=True) / 8388608 for i in range(44, len(wav), 6)]
        peak = max(range(len(left)), key=lambda i: abs(left[i]))
        self.assertLess(abs(peak - 24000), 24)
        self.assertGreater(abs(left[peak]), 0.4, "monitor volume was applied to the export")
        self.assertEqual(sidecar["processing"]["volume_percent_applied"], 100)

    @staticmethod
    def amplitude(left, sr, hz):
        mid = left[len(left) // 5 : 4 * len(left) // 5]
        re_sum = sum(v * math.cos(2 * math.pi * hz * i / sr) for i, v in enumerate(mid))
        im_sum = sum(v * math.sin(2 * math.pi * hz * i / sr) for i, v in enumerate(mid))
        return 2 * math.hypot(re_sum, im_sum) / len(mid)

    @staticmethod
    def left_channel(wav):
        return [int.from_bytes(wav[i : i + 3], "little", signed=True) / 8388608 for i in range(44, len(wav), 6)]

    def test_processed_export_with_speed_and_denoise_has_full_length(self):
        self.open()
        self.load(self.file("v.wav", wav_bytes(tone(440, 48000, 1), 48000)))
        box = self.page.locator("#faderSpeed").bounding_box()
        self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] - 3)
        self.assertEqual(self.text("#valSpeed"), "0.25\u00d7")
        box = self.page.locator("#faderDenoise").bounding_box()
        self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.5)
        wav, sidecar = self.download("#btnExportWav")
        self.assertEqual((len(wav) - 44) // 6, 48000 * 4)
        self.assertTrue(sidecar["processing"]["pitch_preserved"])
        self.assertGreater(sidecar["processing"]["denoise"], 0.3)
        left = self.left_channel(wav)
        self.assertGreater(max(map(abs, left[-4800:])), 0.05, "the end of the clip was lost")

    def test_selection_export_contains_only_the_selected_band(self):
        samples = [a + b for a, b in zip(tone(300, 48000, 2, 0.3), tone(5000, 48000, 2, 0.3))]
        self.open()
        self.load(self.file("two.wav", wav_bytes(samples, 48000)))
        box = self.page.locator("#spectrogramCanvas").bounding_box()

        def y_of(hz):
            return box["y"] + box["height"] * (1 - math.log(hz / 20) / math.log(24000 / 20))

        self.page.mouse.move(box["x"] + box["width"] * 0.2, y_of(9000))
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] * 0.7, y_of(2000), steps=5)
        self.page.mouse.up()
        wav, sidecar = self.download("#btnExportWav")
        left = self.left_channel(wav)
        self.assertAlmostEqual(len(left) / 48000, 1.0, delta=0.05)
        self.assertGreater(self.amplitude(left, 48000, 5000), 0.15)
        self.assertLess(self.amplitude(left, 48000, 300), 0.01)
        self.assertIsNotNone(sidecar["processing"]["band_hz"])

    def test_leaving_repeat_mode_keeps_the_playhead_in_the_loop(self):
        self.open()
        self.load(self.file("one.wav", wav_bytes(tone(440, 8000, 1), 8000)))
        mode = self.page.locator("#transportBar button").nth(2)
        mode.click()  # repeat
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(2400)
        mode.click()  # shuffle: the source stops looping but keeps its position
        self.page.wait_for_timeout(60)
        self.assertNotEqual(self.text("#timeDisplay"), "(00:00:01.000)")

    def test_large_local_wav_is_fully_scanned_and_exportable(self):
        sr = 48000
        frames = sr * 600  # 115 MB of 16-bit stereo, above the streaming threshold
        data = bytearray(frames * 4)
        burst = b"".join(struct.pack("<hh", v, v) for v in (int(s * 32767) for s in tone(1000, sr, 0.05, 0.9)))
        starts = [31.3, 188.02, 401.05, 555.55]
        for t in starts:
            at = int(t * sr) * 4
            data[at : at + len(burst)] = burst
        header = wav_bytes([], sr, channels=2)
        blob = header[:4] + struct.pack("<I", 36 + len(data)) + header[8:40] + struct.pack("<I", len(data)) + bytes(data)
        self.open()
        self.page.set_default_timeout(90000)
        # Playwright will not upload over 50 MB to an attached browser, so hand it the path
        cdp = self.context.new_cdp_session(self.page)
        root = cdp.send("DOM.getDocument")["root"]["nodeId"]
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": "#audioFileInput"})["nodeId"]
        self.page.evaluate(
            """() => {
              const bar = document.getElementById('specLoadBar');
              window.__bar = [];
              new MutationObserver(() => window.__bar.push(parseFloat(bar.style.width) || 0))
                .observe(bar, { attributes: true, attributeFilter: ['style'] });
            }"""
        )
        cdp.send("DOM.setFileInputFiles", {"nodeId": node, "files": [self.file("big.wav", blob)]})
        self.page.wait_for_selector("#badgeRate:not(.hidden)")
        self.page.wait_for_function(
            "() => document.getElementById('specLoadBar').style.width === '0%'", timeout=90000
        )
        widths = self.page.evaluate("() => window.__bar")
        done = widths.index(100)
        self.assertEqual(widths[:done], sorted(widths[:done]), "the progress bar went backwards")
        self.assertEqual(set(widths[done:]) - {100, 0}, set(), "the bar said finished before the scan was")
        bright = self.page.evaluate(
            """fracs => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              return fracs.map(f => {
                let n = 0;
                for (let x = Math.floor(f * c.width) - 3; x <= f * c.width + 3; x++)
                  for (let y = 0; y < c.height; y++) {
                    const p = (y * c.width + x) * 4;
                    if (d[p] + d[p + 1] > 150) n++;
                  }
                return n;
              });
            }""",
            [t / 600 for t in starts],
        )
        self.assertNotIn(0, bright, "a burst is missing from the large-file overview")
        wav, sidecar = self.download("#btnExportOrig")
        self.assertEqual(hashlib.sha256(wav[44:]).hexdigest(), hashlib.sha256(bytes(data)).hexdigest())
        self.assertEqual(sidecar["source"]["sha256"], hashlib.sha256(blob).hexdigest())

    def test_live_map_is_labelled_and_marks_unplayed_audio(self):
        self.open()
        blob = wav_bytes(tone(1000, 8000, 6), 8000)
        self.page.route("**/fake/audio**", lambda route: route.fulfill(status=200, body=blob, content_type="audio/x-unknown"))
        self.page.evaluate(
            "() => window.PlayerAPI.loadExternalTrack('/fake/audio', 'live.mp3', true, null, null, {forceStream: true})"
        )
        self.page.wait_for_selector("#badgeData:not(.hidden)")
        self.assertIn("LIVE MAP ONLY", self.text("#badgeData"))
        self.page.wait_for_timeout(1200)
        unplayed = self.page.evaluate(
            """() => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(Math.floor(c.width * 0.9), 0, 1, c.height).data;
              for (let i = 0; i < d.length; i += 4) if (d[i] > 80 && d[i + 1] < 40) return true;
              return false;
            }"""
        )
        self.assertTrue(unplayed, "audio not yet played is drawn as silence")

    def test_displayed_time_matches_the_sound(self):
        """Read the clock at the frame the level meter first shows each click."""
        sr, clicks = 48000, [1.0, 1.7, 2.4]
        samples = [0.0] * (sr * 3)
        for t in clicks:
            for i in range(sr // 20):
                samples[int(t * sr) + i] = 0.9 * math.sin(i * i)  # broadband burst
        self.open()
        self.load(self.file("clicks.wav", wav_bytes(samples, sr)))
        self.page.keyboard.press("Space")  # a picked file starts by itself: pause it
        box = self.page.locator("#faderDenoise").bounding_box()
        self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.65)
        box = self.page.locator("#scrubber").bounding_box()
        self.page.mouse.click(box["x"] + 7, box["y"] + box["height"] / 2)
        self.page.evaluate(
            """() => {
              window.heard = [];
              let before = 0;
              const tick = () => {
                const level = parseFloat(document.getElementById('meterLFill').style.width);
                const [h, m, s] = document.getElementById('timeDisplay').textContent.replace(/[()]/g, '').split(':');
                if (level > 20 && before <= 20) window.heard.push(+h * 3600 + +m * 60 + +s);
                before = level;
                requestAnimationFrame(tick);
              };
              requestAnimationFrame(tick);
            }"""
        )
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(3600)
        heard = self.page.evaluate("window.heard")
        self.assertEqual(len(heard), len(clicks), heard)
        errors = sorted(abs(shown - actual) for shown, actual in zip(heard, clicks))
        # the uncompensated processing delay was 43 ms or more on every click, so judge the typical one:
        # a single late screen frame on a busy machine is not a clock error
        self.assertLess(errors[len(errors) // 2], 0.035, heard)
        self.assertLess(errors[-1], 0.1, heard)

    def set_clock_delay(self, ms):
        self.page.evaluate(
            """ms => {
              const input = document.getElementById('inpClockDelay');
              input.value = ms;
              input.dispatchEvent(new Event('input', { bubbles: true }));
            }""",
            ms,
        )

    def clock(self):
        h, m, s = self.text("#timeDisplay").strip("()").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)

    def test_clock_delay_holds_back_the_time_and_is_remembered(self):
        def position_after(seconds_of_play):
            self.load(self.file("long.wav", wav_bytes(tone(440, 8000, 20), 8000)))
            self.page.wait_for_timeout(seconds_of_play * 1000)
            self.page.keyboard.press("Space")  # pause
            return self.clock()

        self.open()
        self.set_clock_delay(0)
        plain = position_after(1.5)
        self.set_clock_delay(500)
        self.assertEqual(self.text("#valClockDelay"), "500 ms")
        delayed = position_after(1.5)
        self.assertAlmostEqual(plain - delayed, 0.5, delta=0.15)
        self.page.reload(wait_until="load")
        self.assertEqual(self.text("#valClockDelay"), "500 ms")
        self.assertEqual(self.page.locator("#inpClockDelay").input_value(), "500")
        self.page.evaluate("document.getElementById('inpClockDelay').dispatchEvent(new MouseEvent('dblclick'))")
        self.assertEqual(self.text("#valClockDelay"), "0 ms")

    def test_clock_delay_does_not_shift_the_live_map(self):
        self.open()
        self.set_clock_delay(500)
        blob = wav_bytes(tone(1000, 8000, 6), 8000)
        self.page.route("**/fake/audio**", lambda r: r.fulfill(status=200, body=blob, content_type="audio/x-unknown"))
        self.page.evaluate(
            "() => window.PlayerAPI.loadExternalTrack('/fake/audio', 'live.mp3', true, null, null, {forceStream: true})"
        )
        self.page.wait_for_selector("#badgeData:not(.hidden)")
        self.page.wait_for_timeout(2000)
        self.page.keyboard.press("Space")
        self.page.wait_for_timeout(300)
        drawn_to = self.page.evaluate(
            """() => {
              const c = document.getElementById('spectrogramCanvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              for (let x = c.width - 8; x >= 0; x--)
                for (let y = 0; y < c.height; y++) {
                  const p = (y * c.width + x) * 4;
                  if (d[p] + d[p + 1] > 200 && d[p + 1] > 100) return x / c.width;
                }
              return 0;
            }"""
        )
        # the columns reach the source position, half a second past the delayed clock
        self.assertAlmostEqual(drawn_to * 6 - self.clock(), 0.5, delta=0.2)
        self.set_clock_delay(0)

    # -- missing capabilities are stated ---------------------------------------
    def test_missing_audioworklet_is_shown(self):
        self.open("Object.defineProperty(BaseAudioContext.prototype,'audioWorklet',{get:()=>undefined})")
        self.assertEqual(self.text("#valDenoise"), "UNAVAILABLE")

    # -- unknown is not silence ------------------------------------------------
    def test_cut_off_spectrogram_is_marked_no_data(self):
        self.open()
        self.file("srv.wav", wav_bytes(tone(1000, 8000, 4), 8000))
        self.page.route(
            "**/fake/spec**",
            lambda route: route.fulfill(
                status=200,
                body=bytes([200]) * (512 * 50),
                headers={"X-Spec-Cols": "100", "X-Spec-Bins": "512", "X-Spec-SampleRate": "8000",
                         "X-Spec-DbMin": "-160", "X-Spec-T0": "0", "X-Spec-T1": "4"},
            ),
        )
        blob = (self.root / "srv.wav").read_bytes()
        self.page.route("**/fake/audio**", lambda route: route.fulfill(status=200, body=blob, content_type="audio/wav"))
        self.page.evaluate(
            "() => window.PlayerAPI.loadExternalTrack('/fake/audio', 'srv.wav', false, null, null,"
            " {forceStream: true, specUrl: '/fake/spec'})"
        )
        self.page.wait_for_selector("#badgeData:not(.hidden)")
        self.assertIn("NO DATA", self.text("#badgeData"))

    # -- drag and drop ---------------------------------------------------------
    def test_dropping_several_files_loads_all_of_them(self):
        self.open()
        paths = [self.file(n, wav_bytes(tone(500, 8000, 0.2), 8000)) for n in ("a.wav", "b.wav", "c.wav")]
        # A protocol-level drag behaves like a user's: the item list empties after the first await
        cdp = self.context.new_cdp_session(self.page)
        data = {"items": [], "files": paths, "dragOperationsMask": 1}
        for kind in ("dragEnter", "dragOver", "drop"):
            cdp.send("Input.dispatchDragEvent", {"type": kind, "x": 200, "y": 300, "data": data})
        self.page.wait_for_function("() => /\\/3$/.test(document.getElementById('trackIndexBadge').textContent.trim())")


if __name__ == "__main__":
    unittest.main()
