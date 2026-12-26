"""A mounted server folder in a real browser."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import dope  # noqa: E402
from test_field_browser import sync_playwright, tone, wav_bytes  # noqa: E402


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class TestServerPlaylist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import browser_harness

        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        tracks = []
        for name, freq in (("a.wav", 300), ("b.wav", 600), ("c.wav", 900)):
            tracks.append(cls.root / name)
            tracks[-1].write_bytes(wav_bytes(tone(freq, 8000, 3.0), 8000))
        (cls.root / "local.wav").write_bytes(wav_bytes(tone(500, 8000, 0.6), 8000))
        cls.server = dope.ResonanceHTTPServer(
            ("127.0.0.1", 0), dope.PlayerRequestHandler, ROOT / "spectrogram_player.html", tracks
        )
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
        self.context = self.browser.new_context(viewport={"width": 460, "height": 860})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.set_default_timeout(20000)
        self.page.goto(self.url, wait_until="load")
        self.shows("A.WAV")

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [], "uncaught page errors")

    def shows(self, name):
        self.page.wait_for_function(
            "n => document.getElementById('filenameDisplay').textContent.trim() === n"
            " && document.getElementById('badgeLoading').classList.contains('hidden')",
            arg=name,
        )

    def transport(self, index):
        self.page.locator("#transportBar button").nth(index).click()

    def pick(self, row):
        self.page.click("#trackIndexBadge")
        self.page.locator("#playlistItems button").nth(row).click()

    def test_previous_in_shuffle_returns_to_the_track_left_from_the_list(self):
        self.transport(2)
        self.transport(2)  # OFF -> RPT -> SHF
        self.pick(2)
        self.shows("C.WAV")
        self.page.evaluate("() => window.PlayerAPI.loadPrev()")
        self.page.wait_for_function("() => document.getElementById('filenameDisplay').textContent.trim() !== 'C.WAV'")
        self.assertEqual(self.page.locator("#filenameDisplay").text_content().strip(), "A.WAV")

    def test_the_folder_plays_through_to_the_last_track(self):
        self.transport(1)
        self.shows("C.WAV")
        self.assertEqual(self.page.locator("#trackIndexBadge").text_content().strip(), "3/3")

    def test_server_folder_takes_over_again_after_local_files(self):
        self.page.set_input_files("#audioFileInput", [str(self.root / "local.wav")])
        self.shows("LOCAL.WAV")
        self.page.click("#trackIndexBadge")
        self.page.click("#btnReloadServerDir")
        self.shows("A.WAV")
        self.assertEqual(self.page.locator("#trackIndexBadge").text_content().strip(), "1/3")


if __name__ == "__main__":
    unittest.main()
