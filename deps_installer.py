"""
Interactive dependency detection and installation helper for Resonance (dope.py).

Detects missing optional/recommended runtime dependencies (ffmpeg/ffprobe for
compressed audio & server-side export, numpy for vectorized FFTs) and offers to
download and install them using the host platform's package manager or pip.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from typing import Callable


def check_missing_dependencies() -> list[dict[str, str]]:
    """Return a list of missing dependency descriptors."""
    missing: list[dict[str, str]] = []
    if not shutil.which("ffmpeg"):
        missing.append({
            "name": "ffmpeg",
            "reason": "Compressed audio (FLAC/MP3/OGG/M4A) spectrograms & >96MB WAV export",
        })
    if importlib.util.find_spec("numpy") is None:
        missing.append({
            "name": "numpy",
            "reason": "Vectorized multi-pass FFTs (~10x faster server spectrogram generation)",
        })
    return missing


def _with_sudo(cmd: list[str]) -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0 and shutil.which("sudo"):
        return ["sudo", *cmd]
    return cmd


def is_externally_managed() -> bool:
    """True when this Python refuses pip installs to protect the system (PEP 668)."""
    in_venv = sys.prefix != sys.base_prefix
    return not in_venv and os.path.exists(os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED"))


def build_install_commands(missing_names: list[str]) -> list[tuple[str, list[str]]]:
    """Build platform-appropriate install commands for the requested dependency names."""
    commands: list[tuple[str, list[str]]] = []
    need_ffmpeg = "ffmpeg" in missing_names
    need_numpy = "numpy" in missing_names

    if need_ffmpeg:
        sys_name = platform.system().lower()
        is_termux = "com.termux" in os.environ.get("PREFIX", "")
        if is_termux and shutil.which("pkg"):
            commands.append(("Install ffmpeg via Termux pkg", ["pkg", "install", "-y", "ffmpeg"]))
        elif sys_name == "darwin" and shutil.which("brew"):
            commands.append(("Install ffmpeg via Homebrew", ["brew", "install", "ffmpeg"]))
        elif sys_name == "windows" and shutil.which("winget"):
            commands.append(("Install ffmpeg via winget", ["winget", "install", "--id", "Gyan.FFmpeg", "-e"]))
        elif shutil.which("apt-get"):
            commands.append(("Update apt package index", _with_sudo(["apt-get", "update"])))
            commands.append(("Install ffmpeg via apt-get", _with_sudo(["apt-get", "install", "-y", "ffmpeg"])))
        elif shutil.which("dnf"):
            commands.append(("Install ffmpeg via dnf", _with_sudo(["dnf", "install", "-y", "ffmpeg"])))
        elif shutil.which("pacman"):
            commands.append(("Install ffmpeg via pacman", _with_sudo(["pacman", "-S", "--noconfirm", "ffmpeg"])))
        elif shutil.which("brew"):
            commands.append(("Install ffmpeg via Homebrew", ["brew", "install", "ffmpeg"]))

    if need_numpy:
        # Termux cannot reliably build NumPy from source; its package is prebuilt
        if "com.termux" in os.environ.get("PREFIX", "") and shutil.which("pkg"):
            commands.append(("Install numpy via Termux pkg", ["pkg", "install", "-y", "python-numpy"]))
        else:
            commands.append(("Install numpy via pip", [sys.executable, "-m", "pip", "install", "numpy"]))

    return commands


def prompt_and_install_dependencies(
    *,
    auto_yes: bool = False,
    skip_prompt: bool = False,
    input_fn: Callable[[str], str] = input,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict[str, bool]:
    """
    Check for missing dependencies and interactively offer to install them.
    Returns a summary dict: {"ffmpeg_available": bool, "numpy_available": bool, "installed_any": bool}.
    """
    missing = check_missing_dependencies()
    if not missing:
        return {"ffmpeg_available": True, "numpy_available": True, "installed_any": False}

    names = [m["name"] for m in missing]
    print("\n[DEPS] Optional/recommended dependencies not found:")
    for item in missing:
        print(f"  - {item['name']}: {item['reason']}")

    commands = build_install_commands(names)
    if not commands:
        print("[DEPS] No supported package manager detected for automatic installation.")
        return {
            "ffmpeg_available": bool(shutil.which("ffmpeg")),
            "numpy_available": importlib.util.find_spec("numpy") is not None,
            "installed_any": False,
        }

    if skip_prompt or (not auto_yes and not sys.stdin.isatty()):
        print("[DEPS] Non-interactive session detected; run with --install-deps to install automatically.")
        return {
            "ffmpeg_available": bool(shutil.which("ffmpeg")),
            "numpy_available": importlib.util.find_spec("numpy") is not None,
            "installed_any": False,
        }

    if not auto_yes:
        try:
            ans = input_fn(f"[DEPS] Download and install {', '.join(names)} now? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            ans = "n"
        if ans not in ("y", "yes"):
            print("[DEPS] Skipping installation; continuing with available features.")
            return {
                "ffmpeg_available": bool(shutil.which("ffmpeg")),
                "numpy_available": importlib.util.find_spec("numpy") is not None,
                "installed_any": False,
            }

    installed_any = False
    for label, cmd in commands:
        print(f"[DEPS] {label}: {' '.join(cmd)}")
        try:
            res = runner(cmd, check=False)
            if res.returncode != 0 and cmd[1:4] == ["-m", "pip", "install"] and is_externally_managed():
                # A PEP 668 managed Python: overriding it can damage system tools, so ask separately
                print("[DEPS] pip refused. A virtual environment is the safe choice:")
                print("[DEPS]   python3 -m venv .venv && .venv/bin/pip install numpy")
                try:
                    override = "" if auto_yes else input_fn(
                        "[DEPS] Or install into the system Python with --break-system-packages? [y/N]: "
                    ).strip().lower()
                except (EOFError, KeyboardInterrupt):
                    override = ""
                if override in ("y", "yes"):
                    res = runner([*cmd, "--break-system-packages"], check=False)
            if res.returncode == 0:
                installed_any = True
            else:
                print(f"[WARN] Command exited with code {res.returncode}: {' '.join(cmd)}")
        except Exception as exc:
            print(f"[WARN] Failed to run '{' '.join(cmd)}': {exc}")

    return {
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "numpy_available": importlib.util.find_spec("numpy") is not None,
        "installed_any": installed_any,
    }
