"""Startup errors, installer consent, mid-stream decode failure and playback latency."""

import http.client
import io
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import deps_installer  # noqa: E402
import dope  # noqa: E402

FLAGS = ["--no-open", "--no-deps-prompt"]


def run_server(*args):
    return subprocess.run(
        [sys.executable, "-B", str(ROOT / "dope.py"), *FLAGS, *args],
        capture_output=True, text=True, timeout=20, check=False,
    )


class TestStartupErrors(unittest.TestCase):
    def test_missing_folder_is_refused(self):
        res = run_server("--dir", "/no/such/folder", "--port", "0")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not a folder", res.stdout)

    def test_busy_port_gives_one_clear_line(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            res = run_server("--port", str(s.getsockname()[1]))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Cannot listen", res.stdout)
        self.assertNotIn("Traceback", res.stderr)


class TestInstaller(unittest.TestCase):
    def test_termux_takes_numpy_from_pkg(self):
        with patch.dict(deps_installer.os.environ, {"PREFIX": "/data/data/com.termux/files/usr"}), patch.object(
            deps_installer.shutil, "which", return_value="/usr/bin/pkg"
        ):
            commands = [cmd for _, cmd in deps_installer.build_install_commands(["numpy"])]
        self.assertEqual(commands, [["pkg", "install", "-y", "python-numpy"]])

    def test_breaking_system_packages_needs_its_own_yes(self):
        ran = []

        def runner(cmd, check=False):
            ran.append(cmd)
            return subprocess.CompletedProcess(cmd, 1)

        answers = iter(["y", "n"])
        with patch.object(
            deps_installer, "check_missing_dependencies", return_value=[{"name": "numpy", "reason": "fft"}]
        ), patch.object(deps_installer.sys.stdin, "isatty", return_value=True), patch.dict(
            deps_installer.os.environ, {"PREFIX": ""}
        ), patch.object(deps_installer, "is_externally_managed", return_value=True):
            deps_installer.prompt_and_install_dependencies(input_fn=lambda _: next(answers), runner=runner)
        self.assertFalse(any("--break-system-packages" in cmd for cmd in ran), ran)
        self.assertEqual(list(answers), [], "the override was not asked about")

    def test_other_pip_failures_do_not_offer_to_override_system_protection(self):
        asked = []

        def answer(prompt):
            asked.append(prompt)
            return "y"

        with patch.object(
            deps_installer, "check_missing_dependencies", return_value=[{"name": "numpy", "reason": "fft"}]
        ), patch.object(deps_installer.sys.stdin, "isatty", return_value=True), patch.dict(
            deps_installer.os.environ, {"PREFIX": ""}
        ), patch.object(deps_installer, "is_externally_managed", return_value=False):
            deps_installer.prompt_and_install_dependencies(
                input_fn=answer, runner=lambda cmd, check=False: subprocess.CompletedProcess(cmd, 1)
            )  # offline, for example
        self.assertEqual(len(asked), 1, asked)


class TestDecoderFailsMidStream(unittest.TestCase):
    def test_response_is_cut_short_and_not_cached(self):
        class _DiesHalfway:
            def __init__(self, cmd, stdout=None, stderr=None):
                stderr.write(b"Invalid data found\n")
                self.stdout = io.BytesIO(b"\x00" * 4 * 48000 * 20)
                self.returncode = 1

            def poll(self):
                return 1

            def wait(self, timeout=None):
                return 1

            def kill(self):
                pass

        info = {"name": "x.mp3", "size": 1, "duration": 120.0, "sample_rate": 48000,
                "channels": 2, "wav": None, "has_spectrogram": True}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.mp3"
            path.write_bytes(b"x")
            server = dope.ResonanceHTTPServer(
                ("127.0.0.1", 0), dope.PlayerRequestHandler, ROOT / "spectrogram_player.html", [path]
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.object(dope, "FFMPEG_BIN", "/usr/bin/ffmpeg"), patch.object(
                    dope.subprocess, "Popen", _DiesHalfway
                ), patch.object(server, "get_audio_info", return_value=info):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
                    conn.request("GET", "/api/spectrogram/0?t0=0&t1=120&cols=64")
                    resp = conn.getresponse()
                    expected = int(resp.headers["Content-Length"])
                    with self.assertRaises(http.client.IncompleteRead) as cut:
                        resp.read()
                    conn.close()
                self.assertLess(len(cut.exception.partial), expected)
                self.assertEqual(len(server.spec_cache), 0)
            finally:
                server.shutdown()
                server.server_close()


class TestPitchStageBypass(unittest.TestCase):
    """The 8192-sample pitch stage must be out of the path at normal speed."""

    def test_latency_follows_the_stages_in_use(self):
        harness = r"""
const fs = require('fs'), assert = require('assert');
const html = fs.readFileSync(process.argv[1], 'utf8');
const fn = (n) => html.match(new RegExp('\\n      function ' + n + '\\([\\s\\S]*?\\n      \\}'))[0];
const links = [];
const node = (name) => ({ name, port: { postMessage() {} },
  connect(to) { links.push(name + '>' + to.name); },
  disconnect() { for (let i = links.length - 1; i >= 0; i--) if (links[i].startsWith(name + '>')) links.splice(i, 1); } });
const state = { isStreamMode: false, playbackSpeed: 1, denoiseNorm: 0 };
const run = new Function('state', 'audioCtx', 'denoiseWorkletNode', 'pitchWorkletNode', 'hissShelfFilter', `
  const DENOISE_LATENCY_SAMPLES = 2047, PITCH_LATENCY_SAMPLES = 8192;
  let pitchStageActive = false;
  ${fn('routePitchStage')}
  ${fn('getPipelineLatencySec')}
  return { routePitchStage, getPipelineLatencySec };`);
const app = run(state, { sampleRate: 48000 }, node('denoise'), node('pitch'), node('hiss'));
app.routePitchStage();
assert.strictEqual(app.getPipelineLatencySec(), 0);
state.playbackSpeed = 0.5; app.routePitchStage();
assert.deepStrictEqual(links.sort(), ['denoise>pitch', 'pitch>hiss']);
assert.strictEqual(app.getPipelineLatencySec(), 8192 / 48000);
state.playbackSpeed = 1; state.denoiseNorm = 0.5; app.routePitchStage();
assert.deepStrictEqual(links, ['denoise>hiss']);
assert.strictEqual(app.getPipelineLatencySec(), 2047 / 48000);
console.log('OK');
"""
        res = subprocess.run(
            ["node", "-e", harness, str(ROOT / "spectrogram_player.html")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
