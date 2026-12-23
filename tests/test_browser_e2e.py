from pathlib import Path
import math
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_harness  # noqa: E402
import dope  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def _write_sine_wav(path: Path, freq_hz: float, dur_sec: float = 1.5, sr: int = 48000) -> None:
    n_frames = int(sr * dur_sec)
    frames = bytearray()
    for i in range(n_frames):
        s = int(14000 * math.sin(2.0 * math.pi * freq_hz * i / sr))
        frames.extend(struct.pack("<hh", s, s))
    byte_rate = sr * 4
    fmt_body = struct.pack("<HHIIHH", 1, 2, sr, byte_rate, 4, 16)
    body = b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body + b"data" + struct.pack("<I", len(frames)) + bytes(frames)
    path.write_bytes(b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body)


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class TestBrowserE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmpdir.name)
        _write_sine_wav(cls.root / "01_tone.wav", 440.0)
        _write_sine_wav(cls.root / "02_second.wav", 880.0)

        html_path = Path(__file__).resolve().parent.parent / "spectrogram_player.html"
        playlist = dope.scan_audio_directory(cls.root)
        cls.server = dope.ResonanceHTTPServer(
            ("127.0.0.1", 0),
            dope.PlayerRequestHandler,
            html_path,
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

    def test_live_player_ui_and_playback(self):
        page_errors = []
        with sync_playwright() as p:
            browser, close_browser = browser_harness.launch(p)
            page = browser.new_page(viewport={"width": 460, "height": 860})
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => document.getElementById('filenameDisplay')?.textContent?.includes('01_TONE.WAV')",
                timeout=10000,
            )

            self.assertEqual(page.locator("#trackIndexBadge").inner_text().strip(), "1/2")
            # The name appears as soon as loading starts; the rate badge appears once audio is ready
            page.wait_for_selector("#badgeRate:not(.hidden)", timeout=10000)
            page.wait_for_timeout(500)

            # Verify spectrogram canvas has non-zero dimensions and rendered pixels
            has_pixels = page.evaluate("""() => {
                const c = document.getElementById('spectrogramCanvas');
                if (!c || c.width < 10 || c.height < 10) return false;
                const ctx = c.getContext('2d');
                const d = ctx.getImageData(0, 0, c.width, c.height).data;
                for (let i = 0; i < d.length; i += 64) {
                    if (d[i] > 10 || d[i + 1] > 10 || d[i + 2] > 20) return true;
                }
                return false;
            }""")
            self.assertTrue(has_pixels, "Expected rendered spectrogram pixels on canvas")

            # Toggle Play via Spacebar and verify time advances
            page.keyboard.press("Space")
            page.wait_for_timeout(350)
            time_txt = page.locator("#timeDisplay").inner_text().strip()
            self.assertNotEqual(time_txt, "(00:00:00.000)")

            # Test shortcuts: Channel (M), Quality (Q), Voice HUD (S), EQ (E), Playlist (L)
            page.keyboard.press("KeyM")
            self.assertEqual(page.locator("#badgeChannel").inner_text().strip(), "CH:L")

            page.keyboard.press("KeyQ")
            self.assertEqual(page.locator("#badgeQuality").inner_text().strip(), "Q:HI")

            page.keyboard.press("KeyS")
            self.assertFalse(page.locator("#badgeSpeechActive").is_hidden())

            page.keyboard.press("KeyE")
            self.assertFalse(page.locator("#eqPanel").is_hidden())
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#eqPanel").is_hidden())

            # Open playlist drawer and switch to second track
            page.keyboard.press("KeyL")
            self.assertFalse(page.locator("#playlistPanel").is_hidden())
            page.locator("#playlistItems button").nth(1).click()
            page.wait_for_function(
                "() => document.getElementById('filenameDisplay')?.textContent?.includes('02_SECOND.WAV')",
                timeout=10000,
            )
            self.assertEqual(page.locator("#trackIndexBadge").inner_text().strip(), "2/2")

            close_browser()

        self.assertEqual(page_errors, [], msg=f"Uncaught page errors: {page_errors}")


if __name__ == "__main__":
    unittest.main()
