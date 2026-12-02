#!/usr/bin/env python3
"""
Resonance — Industrial Spectrogram Audio Player Host Server
===========================================================
A zero-dependency Python 3 HTTP/HTTPS server designed to host
`spectrogram_player.html` with full functionality:

  1. Secure Context (`http://localhost` or optional `--https`):
     Unlocks Web Audio `AudioWorklet` (real-time STFT Wiener denoiser)
     and modern browser file/folder APIs.
  2. Local Audio Directory Streaming (`--dir`):
     Scans a folder on disk for supported audio files, sorts them
     naturally, and streams them with HTTP Range (206 Partial Content)
     support via `/api/playlist` and `/api/audio/<index>`.
  3. Automatic Player Bridge:
     Injects a lightweight bridge when serving `spectrogram_player.html`
     so Next/Prev buttons, the Yellow DIR depth bar, and the Red VOL bar
     work directly against your hosted folder—while still allowing you
     to open or drag-and-drop local files in the browser at any time.

Usage Examples:
  python3 host_player.py
  python3 host_player.py --dir ~/Music --port 8000
  python3 host_player.py --dir /sdcard/Music --host 0.0.0.0 --no-browser
  python3 host_player.py --dir ~/Music --https
"""

import argparse
import json
import mimetypes
import os
import re
import socket
import ssl
import subprocess
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


# Supported audio file extensions matching spectrogram_player.html
AUDIO_EXTENSIONS = {
    ".wav", ".ogg", ".flac", ".mp3", ".mp4",
    ".m4a", ".aiff", ".aif", ".aac", ".opus", ".webm"
}

# Explicit MIME fallbacks for platforms with minimal system mime.types
EXTRA_MIMES = {
    ".flac": "audio/flac",
    ".ogg":  "audio/ogg",
    ".opus": "audio/opus",
    ".m4a":  "audio/mp4",
    ".aac":  "audio/aac",
    ".aif":  "audio/aiff",
    ".aiff": "audio/aiff",
    ".wav":  "audio/wav",
    ".mp3":  "audio/mpeg",
    ".webm": "audio/webm",
}


def natural_sort_key(text: str):
    """Sort strings naturally (e.g., track_2.wav before track_10.wav)."""
    return [
        int(chunk) if chunk.isdigit() else chunk.lower()
        for chunk in re.split(r"(\d+)", text)
    ]


def scan_audio_directory(directory: Path, recursive: bool = False) -> list[Path]:
    """Return a naturally sorted list of supported audio files in `directory`."""
    if not directory or not directory.exists() or not directory.is_dir():
        return []

    files = []
    try:
        iterator = directory.rglob("*") if recursive else directory.iterdir()
        for entry in iterator:
            if entry.is_file() and entry.suffix.lower() in AUDIO_EXTENSIONS:
                files.append(entry.resolve())
    except PermissionError as exc:
        print(f"[WARN] Permission denied while scanning {directory}: {exc}")

    files.sort(key=lambda p: natural_sort_key(p.name))
    return files


def get_lan_ip() -> str:
    """Best-effort detection of this machine's local Wi-Fi/LAN IP address."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def ensure_self_signed_cert(cert_path: Path, key_path: Path) -> bool:
    """Generate a local self-signed TLS certificate using openssl if needed."""
    if cert_path.exists() and key_path.exists():
        return True
    print("[HTTPS] Generating self-signed certificate via openssl...")
    try:
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048",
                "-keyout", str(key_path),
                "-out", str(cert_path),
                "-days", "365", "-nodes",
                "-subj", "/CN=resonance-player.local"
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"[ERROR] Could not generate TLS cert with openssl: {exc}")
        return False


def build_bridge_script() -> str:
    """
    Lightweight client-side bridge injected into `spectrogram_player.html`
    when hosted by this server. Connects the player's AndroidBridge / PlayerAPI
    hooks to `/api/playlist`, `/api/audio/<index>`, and `/api/volume`.
    """
    return """
  <!-- Injected by host_player.py: Local Server Playlist & Volume Bridge -->
  <script>
    (() => {
      let serverTracks = [];
      let serverIndex = 0;
      let serverModeActive = false;
      let serverVolume = 80;

      // Disable server playlist override if the user manually picks/drops local files
      function disengageServerMode() {
        serverModeActive = false;
        if (window.AndroidBridge) {
          window.AndroidBridge.loadNextTrack = null;
          window.AndroidBridge.loadPrevTrack = null;
        }
      }

      function attachServerControls() {
        window.AndroidBridge = {
          getVolumePercent: () => serverVolume,
          setVolumePercent: (pct) => {
            serverVolume = Math.max(0, Math.min(100, Math.round(pct)));
            fetch('/api/volume', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ volume: serverVolume })
            }).catch(() => {});
          },
          loadNextTrack: () => {
            if (!serverModeActive || !serverTracks.length) return;
            serverIndex = (serverIndex + 1) % serverTracks.length;
            const tr = serverTracks[serverIndex];
            window.PlayerAPI.loadExternalTrack(tr.url, tr.name, true, serverIndex, serverTracks.length);
          },
          loadPrevTrack: () => {
            if (!serverModeActive || !serverTracks.length) return;
            serverIndex = (serverIndex - 1 + serverTracks.length) % serverTracks.length;
            const tr = serverTracks[serverIndex];
            window.PlayerAPI.loadExternalTrack(tr.url, tr.name, true, serverIndex, serverTracks.length);
          }
        };
      }

      window.addEventListener('load', async () => {
        const fileIn = document.getElementById('audioFileInput');
        const dirIn = document.getElementById('folderInput');
        if (fileIn) fileIn.addEventListener('change', disengageServerMode);
        if (dirIn) dirIn.addEventListener('change', disengageServerMode);
        window.addEventListener('drop', disengageServerMode);

        try {
          const volResp = await fetch('/api/volume');
          if (volResp.ok) {
            const vd = await volResp.json();
            if (typeof vd.volume === 'number' && window.PlayerAPI) {
              serverVolume = vd.volume;
              window.PlayerAPI.setSystemVolume(serverVolume);
            }
          }
        } catch (_) {}

        try {
          const resp = await fetch('/api/playlist');
          if (!resp.ok) return;
          const data = await resp.json();
          if (Array.isArray(data.tracks) && data.tracks.length > 0 && window.PlayerAPI) {
            serverTracks = data.tracks;
            serverIndex = 0;
            serverModeActive = true;
            attachServerControls();
            const first = serverTracks[0];
            window.PlayerAPI.loadExternalTrack(first.url, first.name, false, 0, serverTracks.length);
          }
        } catch (err) {
          console.warn('Server playlist bridge unavailable:', err);
        }
      });
    })();
  </script>
"""


class PlayerHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying shared player configuration & state."""

    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """Suppress noisy but harmless Windows keep-alive connection resets."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)

    def __init__(self, server_address, handler_class, html_path: Path, audio_dir: Path | None, recursive: bool):
        super().__init__(server_address, handler_class)
        self.html_path = html_path.resolve()
        self.audio_dir = audio_dir.resolve() if audio_dir else None
        self.recursive = recursive
        self.volume_percent = 80
        self.tracks: list[Path] = []
        self.refresh_playlist()

    def refresh_playlist(self) -> list[Path]:
        """Re-scan the mounted audio directory on demand."""
        if self.audio_dir:
            self.tracks = scan_audio_directory(self.audio_dir, self.recursive)
        else:
            self.tracks = []
        return self.tracks


class PlayerRequestHandler(BaseHTTPRequestHandler):
    """Serves the HTML player, REST playlist/volume APIs, and Range-capable audio streams."""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args):
        """Compact, readable request logging."""
        sys.stdout.write(f"[HTTP] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html_player(self):
        html_path: Path = self.server.html_path
        if not html_path.exists():
            self.send_error(
                HTTPStatus.NOT_FOUND,
                f"Player HTML not found at: {html_path}"
            )
            return

        try:
            html_text = html_path.read_text(encoding="utf-8")
        except OSError as exc:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Failed to read HTML: {exc}")
            return

        # Inject the server playlist & volume bridge right before </body>
        bridge = build_bridge_script()
        if "</body>" in html_text:
            html_text = html_text.replace("</body>", f"{bridge}\n</body>", 1)
        else:
            html_text += bridge

        body = html_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _stream_audio_file(self, file_path: Path):
        """Stream an audio file with HTTP Range (206 Partial Content) support."""
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Audio file not found")
            return

        file_size = file_path.stat().st_size
        ext = file_path.suffix.lower()
        mime = EXTRA_MIMES.get(ext) or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"

        range_header = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

        if range_header and range_header.startswith("bytes="):
            match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match:
                g_start, g_end = match.groups()
                if g_start:
                    # Normal range: bytes=START- or bytes=START-END
                    start = int(g_start)
                    if g_end:
                        end = min(int(g_end), file_size - 1)
                    # else: open-ended — end stays at file_size - 1
                elif g_end:
                    # Suffix range: bytes=-N means last N bytes
                    start = max(0, file_size - int(g_end))
                    end = file_size - 1
                if start > end or start >= file_size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        content_length = (end - start) + 1
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()

        # Stream in 64KB chunks to handle very large WAV/FLAC files with minimal RAM
        chunk_size = 65536
        try:
            with file_path.open("rb") as f:
                f.seek(start)
                remaining = content_length
                while remaining > 0:
                    chunk = f.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            # Client aborted or seeked away mid-stream
            pass

    def do_HEAD(self):
        """Respond to HEAD requests (browsers probe before streaming audio)."""
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html", f"/{self.server.html_path.name}"):
            if not self.server.html_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            size = len(self.server.html_path.read_bytes())
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return

        if path.startswith("/api/audio/"):
            idx_str = path[len("/api/audio/"):].strip("/")
            if not idx_str.isdigit():
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            idx = int(idx_str)
            if idx < 0 or idx >= len(self.server.tracks):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            file_path = self.server.tracks[idx]
            ext = file_path.suffix.lower()
            mime = EXTRA_MIMES.get(ext) or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(file_path.stat().st_size))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html", f"/{self.server.html_path.name}"):
            self._send_html_player()
            return

        if path == "/api/playlist":
            tracks = self.server.refresh_playlist()
            payload = {
                "directory": str(self.server.audio_dir) if self.server.audio_dir else None,
                "count": len(tracks),
                "tracks": [
                    {
                        "index": i,
                        "name": p.name,
                        "size": p.stat().st_size,
                        "url": f"/api/audio/{i}"
                    }
                    for i, p in enumerate(tracks)
                ]
            }
            self._send_json(payload)
            return

        if path.startswith("/api/audio/"):
            idx_str = path[len("/api/audio/"):].strip("/")
            if not idx_str.isdigit():
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid track index")
                return
            idx = int(idx_str)
            if idx < 0 or idx >= len(self.server.tracks):
                self.send_error(HTTPStatus.NOT_FOUND, "Track index out of range")
                return
            self._stream_audio_file(self.server.tracks[idx])
            return

        if path == "/api/volume":
            self._send_json({"volume": self.server.volume_percent})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Resource not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/volume":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 4096))
                data = json.loads(raw.decode("utf-8") or "{}")
                vol = int(data.get("volume", self.server.volume_percent))
                self.server.volume_percent = max(0, min(100, vol))
                self._send_json({"volume": self.server.volume_percent})
            except (ValueError, json.JSONDecodeError):
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid JSON payload")
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Endpoint not found")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Host the Resonance Industrial Spectrogram Audio Player with full AudioWorklet & directory streaming support."
    )
    parser.add_argument(
        "--html",
        type=Path,
        default=Path(__file__).resolve().parent / "industrial_spectrogram_audio_player.html",
        help="Path to the player HTML file (default: industrial_spectrogram_audio_player.html in the same folder)"
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Optional local audio folder to mount & stream automatically"
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Include audio files in subfolders when --dir is specified"
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Bind interface (default: 0.0.0.0 for localhost + Wi-Fi LAN access)"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port to listen on (default: 8000)"
    )
    parser.add_argument(
        "--https",
        action="store_true",
        help="Enable HTTPS using a self-signed cert (enables AudioWorklet over Wi-Fi LAN)"
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the player in your default web browser"
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if not args.html.exists():
        print(f"[ERROR] Could not find player HTML file: {args.html}")
        print("        Save your HTML file as 'industrial_spectrogram_audio_player.html' next to this script,")
        print("        or pass --html /path/to/industrial_spectrogram_audio_player.html")
        sys.exit(1)

    if args.dir and not args.dir.is_dir():
        print(f"[ERROR] Audio directory does not exist: {args.dir}")
        sys.exit(1)

    server = PlayerHTTPServer(
        (args.host, args.port),
        PlayerRequestHandler,
        html_path=args.html,
        audio_dir=args.dir,
        recursive=args.recursive,
    )

    scheme = "http"
    if args.https:
        cert_dir = Path(__file__).resolve().parent
        cert_path = cert_dir / ".resonance_cert.pem"
        key_path = cert_dir / ".resonance_key.pem"
        if not ensure_self_signed_cert(cert_path, key_path):
            sys.exit(1)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        scheme = "https"

    local_url = f"{scheme}://localhost:{args.port}/"
    lan_ip = get_lan_ip()
    lan_url = f"{scheme}://{lan_ip}:{args.port}/"

    print("=" * 64)
    print("  RESONANCE — Industrial Spectrogram Audio Player Host")
    print("=" * 64)
    print(f"  Player HTML : {server.html_path}")
    if server.audio_dir:
        print(f"  Audio Dir   : {server.audio_dir} ({len(server.tracks)} tracks found)")
    else:
        print("  Audio Dir   : None (using built-in demo tracks & browser picker)")
    print(f"  Local URL   : {local_url}  (Full AudioWorklet + Folder API)")
    if args.host == "0.0.0.0":
        print(f"  Wi-Fi LAN   : {lan_url}")
        if scheme == "http":
            print("  Android Tip : For AudioWorklet on a phone over USB, run:")
            print(f"                adb reverse tcp:{args.port} tcp:{args.port}")
            print(f"                and open {local_url} on your phone, OR pass --https")
    print("  Press Ctrl+C to stop.")
    print("=" * 64)

    if not args.no_browser:
        try:
            webbrowser.open(local_url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] Shutting down Resonance host server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()