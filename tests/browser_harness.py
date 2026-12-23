"""Start a headless Chromium for the browser tests.

Playwright's own launcher dies under Android proot (GPU process crashes), so the
fallback starts the browser binary directly and attaches over the debug port.
--disable-audio-output gives a real-time audio clock without a sound device.
"""

import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

FLAGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-audio-output",
    "--in-process-gpu",
    "--disable-gpu",
    "--no-zygote",
]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch(playwright):
    """Return (browser, close_callable)."""
    port = _free_port()
    profile = tempfile.mkdtemp(prefix="dope_chromium_")
    proc = subprocess.Popen(
        [playwright.chromium.executable_path, "--headless=new", *FLAGS,
         f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "about:blank"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def stop() -> None:
        proc.kill()
        proc.wait()
        shutil.rmtree(profile, ignore_errors=True)

    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).close()
                break
            except OSError:
                time.sleep(0.25)
        browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    except BaseException:
        stop()
        raise

    def close() -> None:
        try:
            browser.close()
        finally:
            stop()

    return browser, close
