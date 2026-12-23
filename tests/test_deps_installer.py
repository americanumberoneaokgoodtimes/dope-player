import subprocess
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import deps_installer  # noqa: E402


class TestDepsInstaller(unittest.TestCase):
    def test_check_missing_dependencies(self):
        with patch("deps_installer.shutil.which", return_value=None), \
             patch("deps_installer.importlib.util.find_spec", return_value=None):
            missing = deps_installer.check_missing_dependencies()
            self.assertEqual([m["name"] for m in missing], ["ffmpeg", "numpy"])

        with patch("deps_installer.shutil.which", return_value="/usr/bin/ffmpeg"), \
             patch("deps_installer.importlib.util.find_spec", return_value=object()):
            self.assertEqual(deps_installer.check_missing_dependencies(), [])

    def test_build_install_commands_termux_and_numpy(self):
        with patch.dict("os.environ", {"PREFIX": "/data/data/com.termux/files/usr"}), \
             patch("deps_installer.shutil.which", side_effect=lambda x: "/usr/bin/pkg" if x == "pkg" else None):
            cmds = deps_installer.build_install_commands(["ffmpeg", "numpy"])
            self.assertEqual(cmds[0][1], ["pkg", "install", "-y", "ffmpeg"])
            self.assertEqual(cmds[1][1], ["pkg", "install", "-y", "python-numpy"])

    def test_prompt_skips_when_user_declines(self):
        ran = []
        with patch("deps_installer.check_missing_dependencies", return_value=[{"name": "numpy", "reason": "fast"}]), \
             patch("deps_installer.build_install_commands", return_value=[("Install numpy", ["pip", "install", "numpy"])]), \
             patch("deps_installer.sys.stdin.isatty", return_value=True):
            res = deps_installer.prompt_and_install_dependencies(
                input_fn=lambda _: "n",
                runner=lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0),
            )
        self.assertFalse(res["installed_any"])
        self.assertEqual(ran, [])

    def test_auto_yes_never_overrides_system_protection(self):
        calls = []

        def fake_runner(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1)  # pip refuses (PEP 668)

        with patch("deps_installer.check_missing_dependencies", return_value=[{"name": "numpy", "reason": "fast"}]), \
             patch("deps_installer.build_install_commands", return_value=[("Install numpy", [sys.executable, "-m", "pip", "install", "numpy"])]):
            res = deps_installer.prompt_and_install_dependencies(auto_yes=True, runner=fake_runner)

        self.assertFalse(res["installed_any"])
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
