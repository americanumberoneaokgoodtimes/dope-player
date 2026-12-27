#!/usr/bin/env python3
"""
Resonance Player Host Server (dope_server.py)
---------------------------------------------
Zero-dependency Python 3 local server for `spectrogram_player.html`.
Unlocks:
  - Secure localhost / HTTPS context with SAN (enables real-time AudioWorklet STFT denoiser)
  - RFC 9110 compliant 4+ GB audio file HTTP Range streaming (FLAC, MP3, WAV, OGG, M4A, AIFF, OPUS)
  - Sample-accurate server-side multi-resolution (1024/2048/4096-pt) viewport FFT spectrogram streaming:
      * Fast iterative RIFF/RF64 chunk walker & direct byte-seeking for 4+ GB WAV files (zero ffmpeg)
      * Hybrid two-stage FFmpeg seeking for 4+ GB compressed FLAC/MP3 files with instant abort cleanup
      * Optional NumPy vectorization for instant FFT computation
  - Thread-safe LRU caching, live directory rescanning, and Red VOL bar persistence
"""

from __future__ import annotations

import argparse
import atexit
from collections import OrderedDict
import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import signal
import socket
from socketserver import ThreadingMixIn
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser

try:
    import numpy as np
except ImportError:
    np = None

try:
    import deps_installer
except ImportError:
    deps_installer = None

# Supported audio extensions
AUDIO_EXTENSIONS = {
    ".wav", ".ogg", ".flac", ".mp3", ".mp4",
    ".m4a", ".aiff", ".aif", ".aac", ".opus", ".webm",
}

# Standard Microsoft WAVEFORMATEXTENSIBLE trailing 14-byte GUID signature
_WAVE_EXT_GUID_TAIL = b"\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"

# Server-side large-file spectrogram & probing configuration
SPEC_FFT_SIZE = 2048
FFMPEG_TIMEOUT_BASE = 300       # Seconds, plus the length of the audio, before ffmpeg is stopped
FAILED_PROBE_TTL = 30           # Seconds before a file that could not be probed is tried again
TRANSCODE_CACHE_BYTES = 4 << 30  # Converted copies past this are removed, oldest first
UNKNOWN_CHANNELS = (
    "channel count unknown: ffprobe is missing or could not read this file, so the server will not mix it"
)
SPEC_DB_MIN = -160.0            # Deep -160dB floor to support high-power contrast/depth control
FFMPEG_BIN = shutil.which("ffmpeg")
FFPROBE_BIN = shutil.which("ffprobe")


def refresh_runtime_dependencies() -> None:
    """Refresh ffmpeg/ffprobe paths and optional numpy import after interactive install."""
    global FFMPEG_BIN, FFPROBE_BIN, np
    FFMPEG_BIN = shutil.which("ffmpeg")
    FFPROBE_BIN = shutil.which("ffprobe")
    if np is None:
        try:
            import numpy as _np
            np = _np
            with _FFT_TABLE_LOCK:
                _FFT_TABLES.clear()
        except ImportError:
            pass

# Multi-resolution FFT table cache (1024 / 2048 / 4096) with 4-term Blackman-Harris
# windowing (-92 dB sidelobe rejection) and exact coherent gain normalization.
_FFT_TABLES: dict[int, dict] = {}
_FFT_TABLE_LOCK = threading.Lock()
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_PATH_PREFIX_RE = re.compile(r"(?:[A-Za-z]:[\\/]|/)(?:[^\s:'\",;<>|/\\]+[\\/])*([^\s:'\",;<>|/\\]+)")


def _sanitize_ffmpeg_stderr_tail(
    stderr: bytes | str | None,
    max_lines: int = 4,
    max_chars: int = 280,
) -> str:
    """Strip ANSI/control chars and directory prefixes from ffmpeg stderr, keeping tail context."""
    if not stderr:
        return ""
    if isinstance(stderr, (bytes, bytearray)):
        text = bytes(stderr).decode("utf-8", errors="replace")
    else:
        text = str(stderr)
    text = _ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned_lines: list[str] = []
    for raw_line in text.split("\n"):
        line = _CTRL_RE.sub("", raw_line).strip()
        if not line:
            continue
        line = _PATH_PREFIX_RE.sub(r"\1", line)
        cleaned_lines.append(line)
    if not cleaned_lines:
        return ""
    tail_lines = cleaned_lines[-max(1, max_lines) :]
    joined = " | ".join(tail_lines)
    if max_chars > 0 and len(joined) > max_chars:
        if max_chars > 3:
            return "..." + joined[-(max_chars - 3) :]
        return joined[-max_chars:]
    return joined


def remove_stale_temp_dirs() -> None:
    """Delete what a force-killed server could not: folders named for a process that is gone."""
    if os.name != "posix":
        return
    for folder in Path(tempfile.gettempdir()).glob("resonance_*"):
        match = re.match(r"resonance_(?:wav|tls)_(\d+)_", folder.name)
        if not match:
            continue
        try:
            if folder.lstat().st_uid != os.getuid():
                continue
            os.kill(int(match.group(1)), 0)
        except ProcessLookupError:
            shutil.rmtree(folder, ignore_errors=True)
        except (OSError, OverflowError):
            pass


def _natural_sort_key(text: str) -> list:
    """Sort filenames naturally so track2.wav precedes track10.wav."""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def _get_fft_tables(fft_size: int) -> dict:
    """Return cached Blackman-Harris (or Hann for 1024) window, gain, and bit-rev table."""
    if fft_size not in (1024, 2048, 4096):
        fft_size = 2048
    tbl = _FFT_TABLES.get(fft_size)
    if tbl is not None:
        return tbl

    with _FFT_TABLE_LOCK:
        tbl = _FFT_TABLES.get(fft_size)
        if tbl is not None:
            return tbl

        log_n = int(round(math.log2(fft_size)))
        denom = float(fft_size - 1)
        if fft_size >= 2048:
            # 4-term Blackman-Harris window: suppresses vertical sidelobe leakage down to -92 dB
            win = [
                0.35875
                - 0.48829 * math.cos(2.0 * math.pi * i / denom)
                + 0.14128 * math.cos(4.0 * math.pi * i / denom)
                - 0.01168 * math.cos(6.0 * math.pi * i / denom)
                for i in range(fft_size)
            ]
        else:
            win = [0.5 * (1.0 - math.cos((2.0 * math.pi * i) / denom)) for i in range(fft_size)]

        # Exact coherent amplitude gain so a 0 dBFS sine wave peaks at 0 dB across all FFT sizes
        inv_scale = 2.0 / max(1e-9, sum(win))
        bit_rev = [0] * fft_size
        for i in range(fft_size):
            r, x = 0, i
            for _ in range(log_n):
                r = (r << 1) | (x & 1)
                x >>= 1
            bit_rev[i] = r

        tbl = {
            "size": fft_size,
            "bins": fft_size >> 1,
            "win": win,
            "win_np": np.array(win, dtype=np.float32) if np is not None else None,
            "inv_scale": inv_scale,
            "bit_rev": bit_rev,
        }
        _FFT_TABLES[fft_size] = tbl
        return tbl


_get_fft_tables(2048)


# =============================================================================
# 1. AUDIO DIRECTORY SCANNING & ITERATIVE HEADER PROBING (WAV / RF64 / FFPROBE)
# =============================================================================

def scan_audio_directory(root_dir: Path, recursive: bool = False) -> list[Path]:
    """Scan a local directory for supported audio files sorted naturally."""
    if not root_dir.exists() or not root_dir.is_dir():
        return []
    iterator = root_dir.rglob("*") if recursive else root_dir.iterdir()
    files = [p for p in iterator if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS]
    files.sort(key=lambda p: _natural_sort_key(p.name))
    return files


def parse_wav_header(file_path: Path) -> dict | None:
    """
    Iterative RIFF/RF64 WAV header parser (supports 4+ GB files and arbitrarily large
    bext/iXML/ID3/LIST metadata chunks prior to the `data` chunk).
    """
    try:
        file_size = file_path.stat().st_size
        if file_size < 12:
            return None

        with file_path.open("rb") as f:
            riff_hdr = f.read(12)
            if len(riff_hdr) < 12 or riff_hdr[0:4] not in (b"RIFF", b"RF64") or riff_hdr[8:12] != b"WAVE":
                return None

            off = 12
            audio_format = 1
            channels = 1
            sample_rate = 48000
            bits_per_sample = 16
            data_offset = -1
            data_size = 0
            declared_size = 0
            wrapped = False
            ds64_data_size = 0
            seen_fmt = False
            chunks_visited = 0

            while off + 8 <= file_size and chunks_visited < 256:
                chunks_visited += 1
                f.seek(off)
                ch_hdr = f.read(8)
                if len(ch_hdr) < 8:
                    break
                chunk_id = ch_hdr[0:4]
                chunk_sz = struct.unpack_from("<I", ch_hdr, 4)[0]
                body = off + 8

                if chunk_id == b"ds64" and body + 24 <= file_size:
                    ds64_body = f.read(24)
                    if len(ds64_body) >= 16:
                        ds64_data_size = struct.unpack_from("<Q", ds64_body, 8)[0]
                elif chunk_id == b"fmt " and body + 16 <= file_size:
                    seen_fmt = True
                    read_len = min(40, chunk_sz, file_size - body)
                    fmt_body = f.read(read_len)
                    if len(fmt_body) >= 16:
                        audio_format, channels, sample_rate = struct.unpack_from("<HHI", fmt_body, 0)
                        bits_per_sample = struct.unpack_from("<H", fmt_body, 14)[0]
                        if audio_format == 0xFFFE and len(fmt_body) >= 40:
                            sub_fmt = struct.unpack_from("<H", fmt_body, 24)[0]
                            guid_tail = fmt_body[28:40]
                            if guid_tail == _WAVE_EXT_GUID_TAIL:
                                audio_format = sub_fmt
                            else:
                                audio_format = 0xFFFE
                    if data_offset >= 0:
                        break
                elif chunk_id == b"data":
                    data_offset = body
                    data_size = (
                        ds64_data_size
                        if (chunk_sz == 0xFFFFFFFF and ds64_data_size > 0)
                        else chunk_sz
                    )
                    declared_size = data_size
                    # A recorder that passes 4 GB without RF64 stores the size modulo 2^32
                    actual = file_size - data_offset
                    if riff_hdr[0:4] == b"RIFF" and actual > 0xFFFFFFFF and (actual - data_size) % (1 << 32) == 0:
                        wrapped = True
                        data_size = declared_size = actual
                    if data_size <= 0 or data_offset + data_size > file_size:
                        data_size = max(0, file_size - data_offset)
                    if seen_fmt:
                        break
                elif chunk_sz == 0:
                    # Guard against malformed zero-size non-data chunks
                    break

                step_sz = data_size if (chunk_id == b"data" and chunk_sz == 0xFFFFFFFF and data_size > 0) else chunk_sz
                off = body + step_sz + (step_sz & 1)

        bps = bits_per_sample >> 3
        bytes_per_frame = channels * bps
        if data_offset < 0 or bytes_per_frame <= 0 or sample_rate <= 0:
            return None

        is_pcm = (
            (audio_format == 1 and bits_per_sample in (8, 16, 24, 32))
            or (audio_format == 3 and bits_per_sample in (32, 64))
        )
        total_frames = data_size // bytes_per_frame
        warnings = []
        if declared_size > data_size:
            warnings.append(
                f"truncated: header declares {declared_size} audio bytes, file holds {data_size}"
            )
        if wrapped:
            warnings.append("over 4 GB without RF64: size field wrapped, read to the end of the file")
        elif riff_hdr[0:4] == b"RIFF" and file_size > 0xFFFFFFFF:
            warnings.append(
                "over 4 GB without RF64: size fields may have wrapped, so only part may be shown"
            )
        return {
            "wrapped": wrapped,
            "warnings": warnings,
            "is_pcm_wav": is_pcm,
            "audio_format": audio_format,
            "channels": channels,
            "sample_rate": sample_rate,
            "bits_per_sample": bits_per_sample,
            "bytes_per_frame": bytes_per_frame,
            "data_offset": data_offset,
            "data_size": data_size,
            "duration": total_frames / float(sample_rate),
        }
    except Exception as exc:
        print(f"[WARN] WAV header parse failed ({file_path.name}): {exc}")
        return None


def probe_audio_info(file_path: Path) -> dict:
    """Probe duration, sample rate, channels, and WAV geometry for any audio file."""
    size = file_path.stat().st_size
    info = {
        "name": file_path.name,
        "size": size,
        "duration": 0.0,
        "sample_rate": None,  # None until read from the file: never a guess
        "channels": None,
        "wav": None,
        "has_spectrogram": False,
        "warnings": [],
    }

    if file_path.suffix.lower() == ".wav":
        wav = parse_wav_header(file_path)
        if wav:
            info["wav"] = wav
            info["duration"] = wav["duration"]
            info["sample_rate"] = wav["sample_rate"]
            info["channels"] = wav["channels"]
            info["has_spectrogram"] = bool(wav["is_pcm_wav"] or FFMPEG_BIN)
            return info
        info["warnings"].append("WAV header could not be read: the file may be damaged")

    if FFPROBE_BIN:
        try:
            proc = subprocess.run(
                [
                    FFPROBE_BIN,
                    "-v", "error",
                    "-select_streams", "a:0",
                    "-show_entries", "stream=sample_rate,channels,duration:format=duration",
                    "-of", "json",
                    str(file_path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                data = json.loads(proc.stdout)
                streams = data.get("streams") or []
                fmt = data.get("format") or {}
                if streams:
                    s0 = streams[0]
                    if s0.get("sample_rate"):
                        info["sample_rate"] = int(s0["sample_rate"])
                    if s0.get("channels"):
                        info["channels"] = int(s0["channels"])
                    if s0.get("duration"):
                        info["duration"] = float(s0["duration"])
                if info["duration"] <= 0.0 and fmt.get("duration"):
                    info["duration"] = float(fmt["duration"])
        except Exception as exc:
            print(f"[WARN] ffprobe failed for {file_path.name}: {exc}")

    if info["channels"] is None:
        info["warnings"].append(UNKNOWN_CHANNELS)
    info["has_spectrogram"] = bool(FFMPEG_BIN) and info["channels"] is not None
    return info


# =============================================================================
# 2. SERVER-SIDE MULTI-RESOLUTION FFT ENGINE (NUMPY VECTORIZED + PYTHON FALLBACK)
# =============================================================================

def _normalize_channel_mode(ch_mode: str | None) -> str:
    m = (ch_mode or "L+R").upper().strip()
    return m if m in ("L+R", "L", "R", "L-R") or _channel_number(m) else "L+R"


def _channel_number(mode: str) -> int:
    """3 for "CH3" (isolate the third channel), 0 for the other modes."""
    match = re.fullmatch(r"CH([3-9]|[1-5][0-9]|6[0-4])", mode)
    return int(match.group(1)) if match else 0


# The player's EQ, as (centre Hz, Web Audio filter type, Q). Web Audio ignores Q on shelves.
EQ_BANDS = [
    (60, "lowshelf", None),
    (170, "peaking", 1.4),
    (350, "peaking", 1.4),
    (1000, "peaking", 1.4),
    (2500, "peaking", 1.4),
    (5000, "peaking", 1.4),
    (10000, "peaking", 1.4),
    (16000, "highshelf", None),
]


def _equal_mix(channels: int) -> str:
    """pan expression giving every channel the same weight, as the player does."""
    return "+".join(f"{1 / channels:.8f}*c{i}" for i in range(channels))


def _ffmpeg_channel_args(channel_mode: str, channels: int = 2) -> list[str]:
    if channel_mode == "L":
        return ["-af", "pan=mono|c0=c0", "-ac", "1"]
    if channel_mode == "R":
        return ["-af", "pan=mono|c0=c1", "-ac", "1"]
    if channel_mode == "L-R":
        return ["-af", "pan=mono|c0=0.7*c0-0.7*c1", "-ac", "1"]
    number = _channel_number(channel_mode)
    if number:
        return ["-af", f"pan=mono|c0=c{number - 1}", "-ac", "1"]
    if channels > 2:
        # ffmpeg's own downmix weights a surround layout unevenly and drops the LFE channel
        return ["-af", f"pan=mono|c0={_equal_mix(channels)}", "-ac", "1"]
    return ["-ac", "1"]


def _decode_pcm_bytes_to_mono(
    raw: bytes,
    channels: int,
    bits_per_sample: int,
    audio_format: int,
    channel_mode: str = "L+R",
    fft_size: int = SPEC_FFT_SIZE,
):
    """Decode raw interleaved PCM/float WAV bytes to mono float samples [-1..1] with channel routing."""
    bps = bits_per_sample >> 3
    bpf = channels * bps
    n_frames = len(raw) // bpf if bpf > 0 else 0
    if n_frames == 0:
        return [0.0] * fft_size

    ch_mode = _normalize_channel_mode(channel_mode)

    if np is not None:
        arr = None
        if audio_format == 3 and bits_per_sample == 32:
            arr = np.frombuffer(raw[: n_frames * bpf], dtype="<f4").reshape(n_frames, channels)
        elif audio_format == 3 and bits_per_sample == 64:
            arr = np.frombuffer(raw[: n_frames * bpf], dtype="<f8").reshape(n_frames, channels).astype(np.float32)
        elif bits_per_sample == 16:
            arr = np.frombuffer(raw[: n_frames * bpf], dtype="<i2").reshape(n_frames, channels) / 32768.0
        elif bits_per_sample == 24:
            b = np.frombuffer(raw[: n_frames * bpf], dtype=np.uint8).reshape(n_frames, channels, 3)
            vals = (
                b[:, :, 0].astype(np.int32)
                | (b[:, :, 1].astype(np.int32) << 8)
                | (b[:, :, 2].astype(np.int32) << 16)
            )
            vals = np.where(vals & 0x800000, vals - 0x1000000, vals)
            arr = vals / 8388608.0
        elif bits_per_sample == 32:
            arr = np.frombuffer(raw[: n_frames * bpf], dtype="<i4").reshape(n_frames, channels) / 2147483648.0
        elif bits_per_sample == 8:
            arr = (np.frombuffer(raw[: n_frames * bpf], dtype=np.uint8).reshape(n_frames, channels) - 128.0) / 128.0

        if arr is not None:
            if channels == 1:
                if ch_mode == "L-R":
                    return np.zeros(n_frames, dtype=np.float32)
                return arr[:, 0]
            if ch_mode == "L":
                return arr[:, 0]
            if ch_mode == "R":
                return arr[:, 1]
            if _channel_number(ch_mode):
                return arr[:, _channel_number(ch_mode) - 1]
            if ch_mode == "L-R":
                return (arr[:, 0] - arr[:, 1]) * 0.7
            return arr.mean(axis=1)

    out = [0.0] * n_frames
    inv_ch = 1.0 / max(1, channels)

    def _read_sample(off: int) -> float:
        if audio_format == 3 and bits_per_sample == 32:
            return struct.unpack_from("<f", raw, off)[0]
        if audio_format == 3 and bits_per_sample == 64:
            return struct.unpack_from("<d", raw, off)[0]
        if bits_per_sample == 16:
            return struct.unpack_from("<h", raw, off)[0] / 32768.0
        if bits_per_sample == 24:
            b0, b1, b2 = raw[off], raw[off + 1], raw[off + 2]
            val = b0 | (b1 << 8) | (b2 << 16)
            if val & 0x800000:
                val -= 0x1000000
            return val / 8388608.0
        if bits_per_sample == 32:
            return struct.unpack_from("<i", raw, off)[0] / 2147483648.0
        if bits_per_sample == 8:
            return (raw[off] - 128) / 128.0
        return 0.0

    for i in range(n_frames):
        f_off = i * bpf
        if channels == 1:
            out[i] = 0.0 if ch_mode == "L-R" else _read_sample(f_off)
        elif ch_mode == "L":
            out[i] = _read_sample(f_off)
        elif ch_mode == "R":
            out[i] = _read_sample(f_off + bps)
        elif _channel_number(ch_mode):
            out[i] = _read_sample(f_off + (_channel_number(ch_mode) - 1) * bps)
        elif ch_mode == "L-R":
            out[i] = (_read_sample(f_off) - _read_sample(f_off + bps)) * 0.7
        else:
            acc = 0.0
            for ch in range(channels):
                acc += _read_sample(f_off + ch * bps)
            out[i] = acc * inv_ch
    return out


def _fft_db_u8_single(frame_floats, fft_size: int = SPEC_FFT_SIZE) -> bytes:
    """Compute DC-removed, Blackman-Harris FFT and quantize bins from [SPEC_DB_MIN..0dB] to uint8."""
    tbl = _get_fft_tables(fft_size)
    n = tbl["size"]
    bins = tbl["bins"]
    inv_scale = tbl["inv_scale"]
    db_span = -SPEC_DB_MIN
    inv_db_scale = 255.0 / db_span

    if np is not None:
        arr = np.asarray(frame_floats, dtype=np.float32)
        if arr.size < n:
            arr = np.pad(arr, (0, n - arr.size))
        else:
            arr = arr[:n]
        # Remove DC offset so sub-audible bias never smears into low-frequency bins
        arr = arr - float(arr.mean())
        spec = np.fft.rfft(arr * tbl["win_np"])[:bins]
        mags = np.abs(spec) * inv_scale
        db = 20.0 * np.log10(mags + 1e-8)
        q = np.clip(np.rint((db + db_span) * inv_db_scale), 0, 255).astype(np.uint8)
        return q.tobytes()

    # Pure-Python Radix-2 Cooley-Tukey FFT fallback
    win = tbl["win"]
    bit_rev = tbl["bit_rev"]
    buf = [0j] * n
    limit = min(n, len(frame_floats))
    mean_dc = (sum(frame_floats[:limit]) / limit) if limit > 0 else 0.0
    for i in range(limit):
        buf[bit_rev[i]] = complex((frame_floats[i] - mean_dc) * win[i], 0.0)

    size = 2
    while size <= n:
        half = size >> 1
        step_angle = -2.0 * math.pi / size
        w_step = complex(math.cos(step_angle), math.sin(step_angle))
        for i in range(0, n, size):
            w = 1.0 + 0.0j
            for j in range(i, i + half):
                k = j + half
                t = buf[k] * w
                buf[k] = buf[j] - t
                buf[j] += t
                w *= w_step
        size <<= 1

    out = bytearray(bins)
    for k in range(bins):
        mag = abs(buf[k]) * inv_scale
        db = 20.0 * math.log10(mag + 1e-8)
        val = int(round((db + db_span) * inv_db_scale))
        out[k] = 0 if val < 0 else (255 if val > 255 else val)
    return bytes(out)



def _build_accurate_ffmpeg_seek_cmd(
    file_path: Path, t0: float, dur: float, analysis_sr: int, channel_mode: str = "L+R", channels: int = 2
) -> list[str]:
    """
    Hybrid two-stage FFmpeg seek:
      - Fast coarse input seek (-ss before -i) jumps 2.0s before `t0` in <5ms even in 4+ GB files.
      - Exact output trim (-ss after -i) decodes just the 2.0s lead-in for 100% sample-accurate alignment.
    """
    ch_args = _ffmpeg_channel_args(_normalize_channel_mode(channel_mode), channels)
    lead_in = 2.0
    if t0 > lead_in:
        coarse = t0 - lead_in
        fine = lead_in
        return [
            FFMPEG_BIN, "-v", "error",
            "-probesize", "32768", "-analyzeduration", "0",
            "-ss", f"{coarse:.4f}",
            "-i", str(file_path),
            "-ss", f"{fine:.4f}",
            "-t", f"{dur:.4f}",
            "-vn", *ch_args,
            "-ar", str(analysis_sr),
            "-f", "f32le", "pipe:1",
        ]
    return [
        FFMPEG_BIN, "-v", "error",
        "-probesize", "32768", "-analyzeduration", "0",
        "-i", str(file_path),
        "-ss", f"{t0:.4f}",
        "-t", f"{dur:.4f}",
        "-vn", *ch_args,
        "-ar", str(analysis_sr),
        "-f", "f32le", "pipe:1",
    ]


def _build_accurate_ffmpeg_export_cmd(
    file_path: Path,
    t0: float,
    t1: float,
    f0: float,
    f1: float,
    ch_mode: str = "L+R",
    speed: float = 1.0,
    vol_pct: float = 100.0,
    eq_gains: list[float] | None = None,
    out_path: str = "pipe:1",
    src_sr: int = 48000,
    channels: int = 2,
) -> list[str]:
    """
    Build sample-accurate FFmpeg export command with two-stage coarse-plus-fine seeking:
      - Pre-input `-ss` (t0 - 2.0s) when t0 > 2.0s for fast keyframe jump.
      - In-graph `atrim` + `asetpts=PTS-STARTPTS` after EQ/filters and before `atempo`
        so 2.0s lead-in settles IIR transients and `atempo` PTS scaling never shifts seek.
    """
    ch_mode = _normalize_channel_mode(ch_mode)
    eq_list = list(eq_gains or [])
    export_dur = max(0.05, t1 - t0)
    lead_in = 2.0
    if t0 > lead_in:
        coarse: float | None = t0 - lead_in
        fine = lead_in
    else:
        coarse = None
        fine = t0

    filters: list[str] = ["aformat=sample_fmts=fltp"]
    if ch_mode == "L":
        filters.append("pan=stereo|c0=c0|c1=c0")
    elif ch_mode == "R":
        filters.append("pan=stereo|c0=c1|c1=c1")
    elif ch_mode == "L-R":
        filters.append("pan=stereo|c0=0.7*c0-0.7*c1|c1=0.7*c0-0.7*c1")
    elif _channel_number(ch_mode):
        source = f"c{_channel_number(ch_mode) - 1}"
        filters.append(f"pan=stereo|c0={source}|c1={source}")
    elif channels == 1:
        filters.append("pan=stereo|c0=c0|c1=c0")
    elif channels > 2:
        mix = _equal_mix(channels)
        filters.append(f"pan=stereo|c0={mix}|c1={mix}")

    if f0 > 20.0:
        for _ in range(4):
            filters.append(f"highpass=f={f0:.1f}")
    if f1 > f0 + 40.0 and f1 < src_sr / 2.0 - 100.0:
        for _ in range(4):
            filters.append(f"lowpass=f={f1:.1f}")

    for (freq, kind, q), g in zip(EQ_BANDS, eq_list):
        if abs(g) < 0.25:
            continue
        if kind == "peaking":
            filters.append(f"equalizer=f={freq}:t=q:w={q}:g={g:.2f}")
        else:  # shelf slope 1, as Web Audio defines it
            filters.append(f"{kind}=f={freq}:t=s:w=1:g={g:.2f}")

    filters.append(f"atrim=start={fine:.4f}:duration={export_dur:.4f}")
    filters.append("asetpts=PTS-STARTPTS")

    if abs(speed - 1.0) >= 0.01:
        if speed < 0.5:
            filters.append("atempo=0.5")
            filters.append(f"atempo={speed / 0.5:.4f}")
        else:
            filters.append(f"atempo={speed:.4f}")

    if abs(vol_pct - 100.0) >= 0.5:
        filters.append(f"volume={vol_pct / 100.0:.4f}")

    if vol_pct > 100.0 or any(g > 0.0 for g in eq_list):
        filters.append("alimiter=limit=0.99:level=disabled")

    cmd = [FFMPEG_BIN, "-v", "error"]
    if coarse is not None:
        cmd.extend(["-ss", f"{coarse:.4f}"])
    cmd.extend(["-i", str(file_path), "-vn", "-map_metadata", "0"])
    if filters:
        cmd.extend(["-af", ",".join(filters)])
    cmd.extend([
        "-t", f"{(export_dur / speed) + 0.1:.4f}",
        "-c:a", "pcm_s24le",
        "-f", "wav",
    ])
    if out_path != "pipe:1":
        cmd.extend(["-y", "-rf64", "auto"])
    cmd.append(out_path)
    return cmd



# =============================================================================
# 2B. FULL-COVERAGE VIEWPORT SPECTROGRAM
#
# Every column takes the per-bin maximum over overlapping frames that cover all
# of its samples, so a short event is visible at every zoom level. A column that
# cannot be computed is never sent: the response ends early and the player marks
# the remainder NO DATA instead of drawing it as silence.
# =============================================================================

SPEC_MAX_ANALYSIS_SR = 384000
SPEC_STALL_TIMEOUT = 60.0
# Without NumPy a full pass over long audio takes hours, so only short views are complete.
SPEC_PURE_PYTHON_FRAME_LIMIT = 4000


def _effective_channel_mode(ch_mode: str, channels: int) -> str:
    """A mono file has no right channel; R means its only channel."""
    mode = _normalize_channel_mode(ch_mode)
    if _channel_number(mode) > channels:
        raise ValueError(f"This file has {channels} channel(s)")
    if channels == 1 and mode == "R":
        return "L+R"
    return mode


class _WavSampleSource:
    """Random access to mono-routed samples of a PCM/float WAV file."""

    def __init__(self, file_path: Path, wav: dict, channel_mode: str, offset_frames: int):
        self.f = file_path.open("rb")
        self.wav = wav
        self.channel_mode = channel_mode
        self.offset = offset_frames
        self.total = wav["data_size"] // wav["bytes_per_frame"]
        self.failed = ""

    def get(self, a: int, b: int):
        wav = self.wav
        start = max(0, min(self.total, self.offset + a))
        stop = max(start, min(self.total, self.offset + b))
        if stop <= start:
            return []
        bpf = wav["bytes_per_frame"]
        self.f.seek(wav["data_offset"] + start * bpf)
        raw = self.f.read((stop - start) * bpf)
        if len(raw) < (stop - start) * bpf:
            self.failed = "file ended early while reading"
        if len(raw) < bpf:
            return []
        return _decode_pcm_bytes_to_mono(
            raw,
            wav["channels"],
            wav["bits_per_sample"],
            wav["audio_format"],
            channel_mode=self.channel_mode,
        )

    def close(self) -> None:
        self.f.close()


class _FfmpegSampleSource:
    """Forward-only access to samples decoded by one sequential FFmpeg process."""

    def __init__(self, cmd: list[str]):
        self.errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=self.errors)
        self.buf = bytearray()
        self.buf_start = 0
        self.eof = False
        self.failed = ""
        # One watchdog for the whole decode: a long file is thousands of reads
        self._reading_since: float | None = None
        self._closed = threading.Event()
        self._watchdog: threading.Thread | None = None

    def _watch(self) -> None:
        limit = SPEC_STALL_TIMEOUT
        while not self._closed.wait(min(1.0, limit / 4)):
            since = self._reading_since
            if since is not None and time.monotonic() - since > limit:
                self.proc.kill()
                return

    def _read_to(self, b: int) -> None:
        while not self.eof and self.buf_start + len(self.buf) // 4 < b:
            if self._watchdog is None:
                self._watchdog = threading.Thread(target=self._watch, daemon=True)
                self._watchdog.start()
            self._reading_since = time.monotonic()
            try:
                chunk = self.proc.stdout.read(65536)
            finally:
                self._reading_since = None
            if chunk:
                self.buf.extend(chunk)
                continue
            self.eof = True
            returncode = self.proc.wait()
            self.errors.seek(0)
            detail = _sanitize_ffmpeg_stderr_tail(self.errors.read())
            if returncode != 0 or detail:
                self.failed = detail or f"ffmpeg exited with code {returncode}"

    def get(self, a: int, b: int):
        drop = min(max(0, a - self.buf_start), len(self.buf) // 4)
        if drop:
            del self.buf[: drop * 4]
            self.buf_start += drop
        self._read_to(b)
        lo = max(0, a - self.buf_start) * 4
        hi = max(0, min(len(self.buf) // 4, b - self.buf_start)) * 4
        raw = bytes(self.buf[lo:hi])
        if np is not None:
            return np.frombuffer(raw, dtype="<f4")
        return struct.unpack(f"<{len(raw) // 4}f", raw)

    def close(self) -> None:
        self._closed.set()
        if self.proc.poll() is None:
            self.proc.kill()
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        self.proc.wait()
        self.errors.close()


def _frame_magnitudes(segment, tbl: dict):
    """Per-bin peak magnitude over frames (hop n/2) covering the whole segment."""
    n, bins = tbl["size"], tbl["bins"]
    seg = np.asarray(segment, dtype=np.float32)
    if seg.size < n:
        seg = np.pad(seg, (0, n - seg.size))
    starts = list(range(0, seg.size - n + 1, n >> 1))
    if starts[-1] != seg.size - n:
        starts.append(seg.size - n)
    peak = np.zeros(bins, dtype=np.float32)
    for i in range(0, len(starts), 256):
        frames = np.stack([seg[s : s + n] for s in starts[i : i + 256]])
        frames = frames - frames.mean(axis=1, keepdims=True)
        spec = np.fft.rfft(frames * tbl["win_np"], axis=1)[:, :bins]
        np.maximum(peak, np.abs(spec).max(axis=0) * tbl["inv_scale"], out=peak)
    return peak


def _column_u8(source, start: int, stop: int, tbl: dict, full: bool, cancel_event) -> bytes | None:
    """Quantized spectrum for samples [start, stop). None when nothing could be read."""
    n, bins = tbl["size"], tbl["bins"]
    block = n * 128
    if np is not None:
        peak = np.zeros(bins, dtype=np.float32)
        got = 0
        pos = start
        while pos < stop and not cancel_event.is_set():
            seg = source.get(pos, min(stop, pos + block + (n >> 1)))
            if len(seg) == 0:
                break
            got += len(seg)
            np.maximum(peak, _frame_magnitudes(seg, tbl), out=peak)
            pos += block
        if got == 0:
            return None
        db_span = -SPEC_DB_MIN
        db = 20.0 * np.log10(peak + 1e-8)
        return np.clip(np.rint((db + db_span) * (255.0 / db_span)), 0, 255).astype(np.uint8).tobytes()

    if full:
        firsts = list(range(start, max(start + 1, stop - n + 1), n >> 1))
        if firsts[-1] < stop - n:
            firsts.append(stop - n)
    else:
        firsts = [start + int((p + 0.5) / 3 * max(0, stop - start - n)) for p in range(3)]
    best = None
    for first in firsts:
        if cancel_event.is_set():
            break
        seg = source.get(first, first + n)
        if len(seg) == 0:
            break
        row = _fft_db_u8_single(seg, fft_size=n)
        best = bytearray(row) if best is None else bytearray(map(max, best, row))
    return None if best is None else bytes(best)


def prepare_server_spectrogram_stream(
    file_path: Path,
    t0: float,
    t1: float,
    cols: int,
    info: dict,
    fft_size: int = SPEC_FFT_SIZE,
    channel_mode: str = "L+R",
    cancel_event: threading.Event | None = None,
    error_out: dict | None = None,
    meta: dict | None = None,
):
    """
    Prepare a viewport spectrogram stream for arbitrarily large files.
    Returns (cols, bins, analysis_sr, t0, t1, chunk_iterator) or None.
    meta["coverage"] is "full", or "sampled" when NumPy is missing on a long view.
    """
    if cancel_event is None:
        cancel_event = threading.Event()
    if error_out is None:
        error_out = {}

    if info.get("channels", 2) is None:
        error_out["stderr"] = UNKNOWN_CHANNELS
        return None

    tbl = _get_fft_tables(fft_size)
    n, bins = tbl["size"], tbl["bins"]
    cols = max(32, min(420, int(cols)))
    dur = float(info.get("duration") or 0.0)
    sr = int(info.get("sample_rate") or 48000)
    ch_mode = _effective_channel_mode(channel_mode, int(info.get("channels") or 2))

    t0 = max(0.0, t0)
    if dur > 0:
        t1 = min(dur, max(t0 + 0.05, t1))
    else:
        t1 = max(t0 + 0.05, t1)
    t_span = max(0.05, t1 - t0)

    wav = info.get("wav")
    if wav and wav.get("is_pcm_wav"):
        analysis_sr = sr
        source = _WavSampleSource(file_path, wav, ch_mode, int(t0 * sr))
    else:
        if not FFMPEG_BIN:
            return None
        analysis_sr = min(SPEC_MAX_ANALYSIS_SR, max(8000, sr))
        source = _FfmpegSampleSource(
            _build_accurate_ffmpeg_seek_cmd(
                file_path, t0, t_span, analysis_sr, channel_mode=ch_mode, channels=int(info.get("channels") or 2)
            )
        )
        # Fail before any header is sent if the decoder cannot produce audio at all
        source._read_to(1)
        if not source.buf:
            error_out["stderr"] = source.failed or "decoder produced no audio"
            print(f"[WARN] spectrogram decode failed ({file_path.name}): {error_out['stderr']}")
            source.close()
            return None

    total = max(1, int(t_span * analysis_sr))
    full = np is not None or total / (n >> 1) <= SPEC_PURE_PYTHON_FRAME_LIMIT
    if meta is not None:
        meta["coverage"] = "full" if full else "sampled"

    def _generate():
        batch = bytearray()
        try:
            yield b""  # primed below, so close() reaches the finally even if nothing is read
            for c in range(cols):
                if cancel_event.is_set():
                    return
                first = c * total // cols
                last = max(first + 1, (c + 1) * total // cols)
                width = max(n, last - first + n)
                start = max(0, (first + last - width) // 2)
                row = _column_u8(source, start, start + width, tbl, full, cancel_event)
                if source.failed:
                    error_out["stderr"] = source.failed
                    print(f"[WARN] spectrogram stopped early ({file_path.name}): {source.failed}")
                    break
                if row is None:
                    break  # the audio ended before the estimated duration: no data, not silence
                batch.extend(row)
                if len(batch) >= 4 * bins:
                    yield bytes(batch)
                    batch.clear()
            if batch and not cancel_event.is_set():
                yield bytes(batch)
        finally:
            source.close()

    chunks = _generate()
    next(chunks)
    return cols, bins, analysis_sr, t0, t1, chunks


# =============================================================================
# 2C. EXPORTS
# =============================================================================

def _wav_chunks(file_path: Path, wanted: tuple = (b"fmt ", b"bext", b"iXML")) -> list[tuple[bytes, bytes]]:
    """Return (id, body) for the requested metadata chunks of a RIFF/RF64 file."""
    found: list[tuple[bytes, bytes]] = []
    size = file_path.stat().st_size
    with file_path.open("rb") as f:
        off = 12
        for _ in range(256):
            f.seek(off)
            head = f.read(8)
            if len(head) < 8:
                break
            cid, length = head[:4], struct.unpack("<I", head[4:])[0]
            if cid == b"data" and length == 0xFFFFFFFF:
                break
            if cid in wanted and off + 8 + length <= size and length <= 1 << 24:
                found.append((cid, f.read(length)))
            off += 8 + length + (length & 1)
    return found


def _original_wav_slice(file_path: Path, wav: dict, t0: float, t1: float) -> tuple[bytes, int, int]:
    """
    Bit-exact excerpt of a PCM WAV: returns (header, source_offset, byte_count).
    The fmt, bext and iXML chunks are copied unchanged. RF64 is used past 4 GB.
    """
    bpf = wav["bytes_per_frame"]
    total = wav["data_size"] // bpf
    first = max(0, min(total, int(round(t0 * wav["sample_rate"]))))
    last = max(first, min(total, int(round(t1 * wav["sample_rate"]))))
    count = (last - first) * bpf
    chunks = b"".join(
        cid + struct.pack("<I", len(body)) + body + b"\x00" * (len(body) & 1)
        for cid, body in _wav_chunks(file_path)
    )
    riff_size = 4 + len(chunks) + 8 + count + (count & 1)
    if riff_size <= 0xFFFFFFFF:
        header = b"RIFF" + struct.pack("<I", riff_size) + b"WAVE" + chunks + b"data" + struct.pack("<I", count)
    else:
        ds64 = b"ds64" + struct.pack("<IQQQI", 28, riff_size + 36, count, last - first, 0)
        header = (
            b"RF64\xff\xff\xff\xffWAVE" + ds64 + chunks + b"data\xff\xff\xff\xff"
        )
    return header, wav["data_offset"] + first * bpf, count


def _build_original_ffmpeg_cmd(file_path: Path, t0: float, t1: float, out_path: Path) -> list[str]:
    """Decode an excerpt at source rate and channel count with no processing."""
    # s32 holds any integer source exactly; lossy codecs decode to float
    codec = "pcm_s32le" if file_path.suffix.lower() in (".flac", ".aiff", ".aif", ".wav") else "pcm_f32le"
    coarse = max(0.0, t0 - 2.0)
    cmd = [FFMPEG_BIN, "-v", "error", "-y"]
    if coarse > 0:
        cmd += ["-ss", f"{coarse:.4f}"]
    cmd += [
        "-i", str(file_path), "-vn", "-map_metadata", "0",
        "-ss", f"{t0 - coarse:.6f}", "-t", f"{max(0.0, t1 - t0):.6f}",
        "-c:a", codec, "-rf64", "auto", str(out_path),
    ]
    return cmd


def _sha256_file(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# =============================================================================
# 3. INJECTED HOST BRIDGE SCRIPT (Playlist, 4+ GB Streaming & Volume Sync)
# =============================================================================

BRIDGE_SCRIPT = r"""
<script>
(() => {
  let serverVolume = 80;

  // The player owns the playlist and loads every track itself; this only supplies it
  async function syncServerPlaylist(autoLoadFirst = false) {
    try {
      const resp = await fetch('/api/playlist');
      if (!resp.ok) return false;
      const data = await resp.json();
      const tracks = Array.isArray(data.tracks) ? data.tracks : [];
      window.PlayerAPI?.setServerPlaylist?.(tracks);
      if (!tracks.length) return false;
      if (autoLoadFirst && !window.PlayerAPI?.isUsingLocalPlaylist?.()) {
        await window.PlayerAPI?.loadTrack?.(0, false, false);
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  window.AndroidBridge = {
    getVolumePercent: () => serverVolume,
    setVolumePercent: (pct) => {
      serverVolume = Math.max(0, Math.min(300, Math.round(pct)));
      fetch('/api/volume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ volume: serverVolume })
      }).catch(() => {});
    },
    reloadServerPlaylist: async (autoLoadFirst = true) => {
      await fetch('/api/rescan', { method: 'POST' }).catch(() => {});
      return syncServerPlaylist(autoLoadFirst);
    }
  };

  window.addEventListener('load', async () => {
    try {
      const volResp = await fetch('/api/volume');
      if (volResp.ok) {
        const vData = await volResp.json();
        if (typeof vData.volume === 'number') {
          serverVolume = vData.volume;
          window.PlayerAPI?.setSystemVolume?.(serverVolume);
        }
      }
    } catch (_) {}

    await syncServerPlaylist(true);
  });
})();
</script>
"""


# =============================================================================
# 4. THREADED HTTP SERVER WITH RANGE STREAMING & PROGRESSIVE SPECTROGRAM API
# =============================================================================

class ResonanceHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        handler_cls,
        html_path: Path,
        playlist: list[Path],
        audio_dir: Path | None = None,
        recursive: bool = False,
        token: str | None = None,
        ssl_ctx: ssl.SSLContext | None = None,
    ):
        super().__init__(server_address, handler_cls)
        self.token = token
        self.ssl_ctx = ssl_ctx
        self.hash_cache: dict[tuple, str] = {}
        self._transcode_lock = threading.Lock()  # guards the folder and the per-file locks
        self._transcode_locks: dict[str, threading.Lock] = {}
        self._transcode_dir: Path | None = None
        self._renders: set[subprocess.Popen] = set()  # ffmpeg runs to stop with the server
        self._closing = False
        self.html_path = html_path
        self.audio_dir = audio_dir
        self.recursive = recursive
        self._lock = threading.Lock()
        self.playlist = list(playlist)
        self.track_map: dict[str, Path] = {}
        self._rebuild_track_map_locked()
        self.volume_percent = 80
        self.info_cache: OrderedDict[tuple[str, int, int], dict] = OrderedDict()
        self.failed_probes: dict = {}  # file key -> (when, ffprobe used, info)
        self.spec_cache: OrderedDict[tuple, tuple] = OrderedDict()

    def finish_request(self, request, client_address):
        # Runs in the per-connection thread, so a slow or silent TLS client blocks only itself
        if self.ssl_ctx is None:
            super().finish_request(request, client_address)
            return
        try:
            request.settimeout(10)
            tls = self.ssl_ctx.wrap_socket(request, server_side=True)
        except (OSError, ssl.SSLError):
            return
        try:
            super().finish_request(tls, client_address)
        finally:
            self.shutdown_request(tls)

    def server_close(self):
        super().server_close()
        # the base class calls this when binding fails, before our attributes exist
        if not hasattr(self, "_renders"):
            return
        with self._transcode_lock:
            self._closing = True
            renders = list(self._renders)
        for proc in renders:
            proc.kill()
            proc.wait()
        if self._transcode_dir is not None:
            shutil.rmtree(self._transcode_dir, ignore_errors=True)

    def work_dir(self) -> Path:
        """The folder for everything this server writes; removed when it closes."""
        with self._transcode_lock:
            if self._transcode_dir is None:
                self._transcode_dir = Path(tempfile.mkdtemp(prefix=f"resonance_wav_{os.getpid()}_"))
            return self._transcode_dir

    def run_ffmpeg(self, cmd: list[str], timeout: float, abandoned=None) -> subprocess.CompletedProcess | None:
        """
        subprocess.run that also stops the render when the server closes or when
        abandoned() says nobody is waiting for it. Returns None in those cases.
        """
        with self._transcode_lock:
            if self._closing:
                return None
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self._renders.add(proc)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    out, err = proc.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(cmd, timeout) from None
                    if abandoned is not None and abandoned():
                        return None
            return None if self._closing else subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
            with self._transcode_lock:
                self._renders.discard(proc)

    def transcoded_wav(self, file_path: Path) -> Path | None:
        """A seekable WAV copy of a file the browser cannot decode."""
        stat = file_path.stat()
        key = hashlib.sha1(f"{file_path}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()
        folder = self.work_dir()
        with self._transcode_lock:
            target = folder / f"{key}.wav"
            partial = folder / f"{key}.partial.wav"
            file_lock = self._transcode_locks.setdefault(key, threading.Lock())
        with file_lock:
            if target.exists():
                os.utime(target)  # in use: the last to be removed
            else:
                info = self.get_audio_info(file_path)
                seconds = info["duration"] or 3600
                estimate = int(seconds * (info["sample_rate"] or 48000) * (info["channels"] or 2) * 3)
                self._trim_transcodes(estimate)
                if shutil.disk_usage(self._transcode_dir).free < estimate + (64 << 20):
                    print(f"[WARN] not enough free disk space to convert {file_path.name}")
                    return None
                timeout = FFMPEG_TIMEOUT_BASE + seconds
                try:
                    # not tied to one client: the player asks again for every range it reads
                    res = self.run_ffmpeg(
                        [FFMPEG_BIN, "-v", "error", "-y", "-i", str(file_path), "-vn",
                         "-c:a", "pcm_s24le", "-rf64", "auto", str(partial)],
                        timeout,
                    )
                    if res is None:
                        return None
                    detail = _sanitize_ffmpeg_stderr_tail(res.stderr) if res.returncode != 0 else None
                except subprocess.TimeoutExpired:
                    detail = f"ffmpeg did not finish within {timeout:.0f} s"
                if detail is not None:
                    print(f"[WARN] transcode failed ({file_path.name}): {detail}")
                    partial.unlink(missing_ok=True)
                    return None
                partial.replace(target)
        return target

    def _trim_transcodes(self, incoming: int) -> None:
        """Remove the oldest converted copies so the new one fits, keeping the newest."""
        with self._transcode_lock:
            copies = []
            for path in self._transcode_dir.glob("*.wav"):
                if path.name.endswith(".partial.wav"):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                copies.append((stat.st_mtime_ns, stat.st_size, path))
            copies.sort()
            total = sum(size for _, size, _ in copies) + incoming
            free = shutil.disk_usage(self._transcode_dir).free
            # the newest may still be streaming to a player that is switching tracks
            for _, size, path in copies[:-1]:
                if total <= TRANSCODE_CACHE_BYTES and free >= incoming + (64 << 20):
                    break
                path.unlink(missing_ok=True)
                total -= size
                free += size

    def sha256_for(self, file_path: Path) -> str:
        stat = file_path.stat()
        key = (str(file_path), stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self.hash_cache.get(key)
        if cached is None:
            cached = _sha256_file(file_path)
            with self._lock:
                self.hash_cache[key] = cached
        return cached

    def track_id_for(self, fp: Path) -> str:
        rel = str(fp)
        if self.audio_dir is not None:
            try:
                rel = str(fp.relative_to(self.audio_dir))
            except ValueError:
                pass
        return hashlib.sha1(rel.encode("utf-8", errors="replace")).hexdigest()[:12]

    def _rebuild_track_map_locked(self) -> None:
        self.track_map = {self.track_id_for(fp): fp for fp in self.playlist}

    def rescan_playlist(self) -> int:
        if self.audio_dir is None:
            with self._lock:
                self.info_cache.clear()
                self.failed_probes.clear()
                return len(self.playlist)
        scanned = scan_audio_directory(self.audio_dir, recursive=self.recursive)
        with self._lock:
            self.playlist = scanned
            self._rebuild_track_map_locked()
            self.info_cache.clear()
            self.failed_probes.clear()
            return len(self.playlist)

    def get_playlist_snapshot(self) -> list[tuple[str, Path]]:
        with self._lock:
            return [(self.track_id_for(fp), fp) for fp in self.playlist]

    def get_track_by_ref(self, ref: str) -> Path | None:
        with self._lock:
            fp = self.track_map.get(ref)
            if fp is not None:
                return fp
            try:
                idx = int(ref)
            except ValueError:
                return None
            if 0 <= idx < len(self.playlist):
                return self.playlist[idx]
            return None

    def get_audio_info(self, file_path: Path) -> dict:
        stat = file_path.stat()
        key = (str(file_path), stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self.info_cache.get(key)
            if cached is not None:
                self.info_cache.move_to_end(key)
                return cached
            failed = self.failed_probes.get(key)
        if failed:
            when, tool, info = failed
            if tool == FFPROBE_BIN and time.monotonic() - when < FAILED_PROBE_TTL:
                return info
        info = probe_audio_info(file_path)
        if info["channels"] is None:
            # A fault can pass, so this is kept only briefly: probing may take seconds
            with self._lock:
                if len(self.failed_probes) >= 256:
                    self.failed_probes.clear()
                self.failed_probes[key] = (time.monotonic(), FFPROBE_BIN, info)
            return info
        with self._lock:
            self.failed_probes.pop(key, None)
            self.info_cache[key] = info
            self.info_cache.move_to_end(key)
            while len(self.info_cache) > 256:
                self.info_cache.popitem(last=False)
        return info

    def get_cached_spec(self, key: tuple) -> tuple | None:
        with self._lock:
            cached = self.spec_cache.get(key)
            if cached is not None:
                self.spec_cache.move_to_end(key)
            return cached

    def put_cached_spec(self, key: tuple, value: tuple) -> None:
        with self._lock:
            self.spec_cache[key] = value
            self.spec_cache.move_to_end(key)
            while len(self.spec_cache) > 64:
                self.spec_cache.popitem(last=False)


class PlayerRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def _host_allowed(self, host_header: str) -> bool:
        """Reject unknown DNS names so a rebinding web page cannot reach the server."""
        if not host_header:
            return True
        if host_header.startswith("["):
            name = host_header[1:].split("]", 1)[0]
        else:
            name = host_header.rsplit(":", 1)[0]
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            pass
        allowed = {"localhost", socket.gethostname().lower(), str(self.server.server_address[0]).lower()}
        return name.lower() in allowed

    def _authorize(self) -> bool:
        self._issue_cookie = False
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        cross_site_post = (
            self.command == "POST" and origin is not None and urllib.parse.urlparse(origin).netloc != host
        )
        if not self._host_allowed(host) or cross_site_post:
            self.close_connection = True
            self.send_error(HTTPStatus.FORBIDDEN, "Request from another site refused")
            return False
        if self.server.token is None:
            return True
        expected = self.server.token.encode()
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if hmac.compare_digest(query.get("token", [""])[0].encode(), expected):
            self._issue_cookie = True
            return True
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "resonance_token" and hmac.compare_digest(value.encode(), expected):
                return True
        self.close_connection = True
        self.send_error(HTTPStatus.UNAUTHORIZED, "Open the address printed by the server, including ?token=")
        return False

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"[{self.address_string()}] {fmt % args}\n")

    def _send_common_headers(self) -> None:
        # No CORS headers: only the page served from here may read responses
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "_issue_cookie", False):
            secure = "; Secure" if self.server.ssl_ctx is not None else ""
            self.send_header(
                "Set-Cookie",
                f"resonance_token={self.server.token}; Path=/; HttpOnly; SameSite=Strict{secure}",
            )

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK, head_only: bool = False) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._send_common_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if head_only:
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _handle_playlist(self, head_only: bool = False) -> None:
        refresh_runtime_dependencies()
        tracks = []
        for idx, (tid, fp) in enumerate(self.server.get_playlist_snapshot()):
            try:
                sz = fp.stat().st_size
            except OSError:
                sz = 0
            tracks.append({
                "index": idx,
                "id": tid,
                "name": fp.name,
                "size": sz,
                "url": f"/api/audio/{tid}",
                "info_url": f"/api/info/{tid}",
                "spec_url": f"/api/spectrogram/{tid}",
                "export_url": f"/api/export/{tid}",
                "hash_url": f"/api/hash/{tid}",
            })
        self._send_json(
            {
                "tracks": tracks,
                "ffmpeg": bool(FFMPEG_BIN),
                "ffprobe": bool(FFPROBE_BIN),
                "numpy": np is not None,
            },
            head_only=head_only,
        )

    def _handle_info(self, path: str, head_only: bool = False) -> None:
        file_path = self._parse_track_ref("/api/info/", path)
        if file_path is None or not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
            return
        try:
            info = self.server.get_audio_info(file_path)
        except OSError as exc:
            self._send_json({"error": f"Cannot read file: {exc.strerror}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        wav = info.get("wav") or {}
        self._send_json(
            {
                "warnings": info["warnings"] + wav.get("warnings", []),
                "bits_per_sample": wav.get("bits_per_sample"),
                "name": info["name"],
                "size": info["size"],
                "duration": info["duration"],
                "sample_rate": info["sample_rate"],
                "channels": info["channels"],
                "has_spectrogram": info["has_spectrogram"],
            },
            head_only=head_only,
        )

    def _handle_volume_get(self, head_only: bool = False) -> None:
        with self.server._lock:
            vol = self.server.volume_percent
        self._send_json({"volume": vol}, head_only=head_only)

    def _parse_track_ref(self, prefix: str, path: str) -> Path | None:
        ref = path[len(prefix) :].strip("/")
        if not ref or "/" in ref:
            return None
        return self.server.get_track_by_ref(ref)

    def _build_injected_html(self) -> bytes:
        html_text = self.server.html_path.read_text(encoding="utf-8")
        if "</body>" in html_text:
            head, tail = html_text.rsplit("</body>", 1)
            html_text = f"{head}{BRIDGE_SCRIPT}\n</body>{tail}"
        else:
            html_text += BRIDGE_SCRIPT
        return html_text.encode("utf-8")

    def _serve_audio_stream(self, file_path: Path, head_only: bool = False) -> None:
        if not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "Audio file not found")
            return

        file_size = file_path.stat().st_size
        # A browser trusts the header, so a wrapped size is served behind a corrected RF64 one
        header, data_offset = b"", 0
        if file_path.suffix.lower() == ".wav" and file_size > 0xFFFFFFFF:
            wav = self.server.get_audio_info(file_path).get("wav")
            if wav and wav.get("wrapped"):
                header, data_offset, count = _original_wav_slice(file_path, wav, 0.0, wav["duration"])
                file_size = len(header) + count
        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ext = file_path.suffix.lower()
            ctype = {
                ".flac": "audio/flac",
                ".opus": "audio/opus",
                ".m4a": "audio/mp4",
                ".ogg": "audio/ogg",
                ".wav": "audio/wav",
                ".mp3": "audio/mpeg",
                ".aiff": "audio/aiff",
                ".aif": "audio/aiff",
            }.get(ext, "application/octet-stream")

        range_header = self.headers.get("Range")
        start = 0
        end = max(0, file_size - 1)
        status = HTTPStatus.OK

        if range_header and range_header.lower().startswith("bytes="):
            if file_size <= 0:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self._send_common_headers()
                self.send_header("Content-Range", "bytes */0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            try:
                spec = range_header.split("=", 1)[1].split(",")[0].strip()
                s_part, e_part = spec.split("-", 1)
                if s_part:
                    start = int(s_part)
                    end = int(e_part) if e_part else file_size - 1
                else:
                    suffix_len = int(e_part)
                    if suffix_len <= 0:
                        raise ValueError("Invalid suffix range")
                    start = max(0, file_size - suffix_len)
                    end = file_size - 1

                if start < 0 or start >= file_size or end < start:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self._send_common_headers()
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                end = min(end, file_size - 1)
                status = HTTPStatus.PARTIAL_CONTENT
            except ValueError:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self._send_common_headers()
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        content_len = (end - start) + 1 if file_size > 0 else 0
        self.send_response(status)
        self._send_common_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_len))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        if head_only or content_len <= 0:
            return

        chunk_size = 65536
        try:
            with file_path.open("rb") as f:
                remaining = content_len
                if header:
                    part = header[start : start + remaining]
                    self.wfile.write(part)
                    remaining -= len(part)
                    f.seek(data_offset + max(0, start - len(header)))
                else:
                    f.seek(start)
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_OPTIONS(self) -> None:
        if not self._authorize():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_common_headers()
        self.send_header("Allow", "GET, POST, HEAD, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        self._route(head_only=True)

    def do_GET(self) -> None:
        self._route(head_only=False)

    def _route(self, head_only: bool) -> None:
        if not self._authorize():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html", f"/{self.server.html_path.name}"):
            self._serve_player(head_only)
        elif path == "/api/playlist":
            self._handle_playlist(head_only=head_only)
        elif path.startswith("/api/info/"):
            self._handle_info(path, head_only=head_only)
        elif path == "/api/volume":
            self._handle_volume_get(head_only=head_only)
        elif path.startswith("/api/audio/"):
            self._handle_audio(path, query, head_only)
        elif not head_only and path.startswith("/api/spectrogram/"):
            self._handle_spectrogram(path, query)
        elif not head_only and path.startswith("/api/export/"):
            self._handle_export(path, query)
        elif not head_only and path.startswith("/api/hash/"):
            file_path = self._existing_track("/api/hash/", path)
            if file_path is not None:
                self._send_json({"sha256": self.server.sha256_for(file_path), "size": file_path.stat().st_size})
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def _existing_track(self, prefix: str, path: str) -> Path | None:
        file_path = self._parse_track_ref(prefix, path)
        if file_path is None or not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
            return None
        return file_path

    def _serve_player(self, head_only: bool) -> None:
        if not self.server.html_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, f"Missing {self.server.html_path.name}")
            return
        body = self._build_injected_html()
        self.send_response(HTTPStatus.OK)
        self._send_common_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if head_only:
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _handle_audio(self, path: str, query: dict, head_only: bool) -> None:
        file_path = self._existing_track("/api/audio/", path)
        if file_path is None:
            return
        if query.get("as", [""])[0] == "wav":
            converted = self.server.transcoded_wav(file_path) if FFMPEG_BIN else None
            if converted is None:
                self._send_json(
                    {"error": "This format cannot be converted (ffmpeg needed)"},
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
                return
            file_path = converted
        self._serve_audio_stream(file_path, head_only=head_only)

    def _send_spec_headers(self, length: int, cols: int, bins: int, sr: int, t0: float, t1: float, coverage: str) -> None:
        self.send_response(HTTPStatus.OK)
        self._send_common_headers()
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("X-Spec-Cols", str(cols))
        self.send_header("X-Spec-Bins", str(bins))
        self.send_header("X-Spec-SampleRate", str(sr))
        self.send_header("X-Spec-DbMin", str(int(SPEC_DB_MIN)))
        self.send_header("X-Spec-T0", f"{t0:.4f}")
        self.send_header("X-Spec-T1", f"{t1:.4f}")
        self.send_header("X-Spec-Coverage", coverage)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _handle_spectrogram(self, path: str, query: dict) -> None:
        file_path = self._existing_track("/api/spectrogram/", path)
        if file_path is None:
            return
        info = self.server.get_audio_info(file_path)
        dur = float(info.get("duration") or 0.0)
        try:
            t0 = float(query.get("t0", ["0"])[0])
            t1 = float(query.get("t1", [str(dur if dur > 0 else 60.0)])[0])
            cols = int(query.get("cols", ["240"])[0])
            req_fft = int(query.get("fft", [str(SPEC_FFT_SIZE)])[0])
            if not (math.isfinite(t0) and math.isfinite(t1)):
                raise ValueError("Non-finite spectrogram bounds")
            if req_fft not in (1024, 2048, 4096):
                req_fft = SPEC_FFT_SIZE
            ch_mode = _effective_channel_mode(query.get("ch", ["L+R"])[0], int(info.get("channels") or 2))
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid spectrogram query parameters")
            return

        stat = file_path.stat()
        cache_key = (
            str(file_path), stat.st_mtime_ns, stat.st_size,
            round(t0, 4), round(t1, 4), cols, req_fft, ch_mode,
        )
        cached = self.server.get_cached_spec(cache_key)
        if cached is not None:
            raw_bytes, *shape = cached
            try:
                self._send_spec_headers(len(raw_bytes), *shape)
                self.wfile.write(raw_bytes)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return

        cancel_event = threading.Event()
        error_out: dict = {}
        meta: dict = {}
        prep = prepare_server_spectrogram_stream(
            file_path, t0, t1, cols, info, fft_size=req_fft, channel_mode=ch_mode,
            cancel_event=cancel_event, error_out=error_out, meta=meta,
        )
        if prep is None:
            is_pcm_wav = bool(info.get("wav") and info["wav"].get("is_pcm_wav"))
            if not FFMPEG_BIN and not is_pcm_wav:
                self._send_json(
                    {"error": "Server spectrogram requires ffmpeg for compressed formats (FLAC/MP3)"},
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
            else:
                detail = error_out.get("stderr") or "Unable to decode audio spectrogram"
                print(f"[WARN] /api/spectrogram/ failed ({file_path.name}): {detail}")
                self._send_json(
                    {"error": "Server spectrogram ffmpeg decode failed", "detail": detail},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
            return

        actual_cols, actual_bins, analysis_sr, c_t0, c_t1, chunk_iter = prep
        shape = (actual_cols, actual_bins, analysis_sr, c_t0, c_t1, meta.get("coverage", "full"))
        total_bytes = actual_cols * actual_bins
        assembled = bytearray()
        try:
            self._send_spec_headers(total_bytes, *shape)
            for chunk in chunk_iter:
                self.wfile.write(chunk)
                self.wfile.flush()
                assembled.extend(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            cancel_event.set()
        finally:
            chunk_iter.close()

        if len(assembled) != total_bytes or error_out.get("stderr"):
            # A short body is how the player learns that columns are missing
            self.close_connection = True
        elif not cancel_event.is_set():
            self.server.put_cached_spec(cache_key, (bytes(assembled), *shape))

    def _parse_export_query(self, query: dict, info: dict) -> dict | None:
        """Validated export settings, or None after answering 400."""
        dur = float(info.get("duration") or 0.0)
        try:
            raw_t0 = float(query.get("t0", ["0"])[0])
            raw_t1 = float(query.get("t1", [str(dur if dur > 0 else 60.0)])[0])
            f0 = float(query.get("f0", ["0"])[0])
            f1 = float(query.get("f1", ["0"])[0])
            raw_speed = float(query.get("speed", ["1.0"])[0])
            raw_vol = float(query.get("vol", ["100"])[0])
            denoise = float(query.get("denoise", ["0"])[0])
            eq_raw = query.get("eq", [""])[0]
            raw_eq = [float(x) for x in eq_raw.split(",") if x.strip()][:8]
            if not all(math.isfinite(v) for v in (raw_t0, raw_t1, f0, f1, raw_speed, raw_vol, denoise, *raw_eq)):
                raise ValueError("Non-finite export parameter")
            export_ch = _effective_channel_mode(query.get("ch", ["L+R"])[0], int(info.get("channels") or 2))
        except ValueError:
            self._send_json({"error": "Invalid export query parameters"}, status=HTTPStatus.BAD_REQUEST)
            return None
        t0 = max(0.0, raw_t0)
        return {
            "t0": t0,
            "t1": max(t0 + 0.001, min(dur, raw_t1) if dur > 0 else raw_t1),
            "original": query.get("mode", [""])[0] == "original",
            "f0": f0,
            "f1": f1,
            "speed": max(0.25, min(2.0, raw_speed)),
            "vol_pct": max(0.0, min(300.0, raw_vol)),
            "denoise": denoise,
            "eq_gains": [max(-12.0, min(12.0, g)) for g in raw_eq],
            "ch_mode": export_ch,
        }

    def _handle_export(self, path: str, query: dict) -> None:
        file_path = self._existing_track("/api/export/", path)
        if file_path is None:
            return
        info = self.server.get_audio_info(file_path)
        settings = self._parse_export_query(query, info)
        if settings is None:
            return
        t0, t1, original = settings["t0"], settings["t1"], settings["original"]
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", file_path.stem).lower()
        span = f"{t0:.3f}-{t1:.3f}s"

        wav = info.get("wav")
        if original and wav and wav.get("is_pcm_wav"):
            header, offset, count = _original_wav_slice(file_path, wav, t0, t1)
            self._send_wav(f"{stem}_original_{span}.wav", file_path, offset, count, header)
            return
        if not original and settings["denoise"] > 0.001:
            self._send_json(
                {"error": "The server cannot apply denoise. Export a shorter selection or turn denoise off."},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        if not FFMPEG_BIN:
            self._send_json({"error": "Server export requires ffmpeg"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
            return
        if not original and info.get("channels", 2) is None:
            self._send_json({"error": f"Cannot process: {UNKNOWN_CHANNELS}"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
            return

        estimate = int((t1 - t0) / settings["speed"] * int(info.get("sample_rate") or 48000) * int(info.get("channels") or 2) * 4)
        if shutil.disk_usage(tempfile.gettempdir()).free < estimate + (64 << 20):
            self._send_json({"error": "Not enough free disk space for this export"}, status=HTTPStatus.INSUFFICIENT_STORAGE)
            return
        self._send_ffmpeg_export(file_path, info, settings, f"{stem}_{'original' if original else 'processed'}_{span}.wav")

    def _client_left(self) -> bool:
        """True when the other end has closed. Where the system cannot tell, False."""
        if not hasattr(select, "POLLRDHUP"):
            return False
        poller = select.poll()
        poller.register(self.connection, select.POLLRDHUP)
        return any(events & (select.POLLRDHUP | select.POLLHUP | select.POLLERR) for _, events in poller.poll(0))

    def _send_ffmpeg_export(self, file_path: Path, info: dict, settings: dict, name: str) -> None:
        t0, t1 = settings["t0"], settings["t1"]
        with tempfile.TemporaryDirectory(prefix="export_", dir=self.server.work_dir()) as tmp:
            out_path = Path(tmp) / "export.wav"
            if settings["original"]:
                cmd = _build_original_ffmpeg_cmd(file_path, t0, t1, out_path)
            else:
                cmd = _build_accurate_ffmpeg_export_cmd(
                    file_path, t0, t1, settings["f0"], settings["f1"], ch_mode=settings["ch_mode"],
                    speed=settings["speed"], vol_pct=settings["vol_pct"], eq_gains=settings["eq_gains"],
                    out_path=str(out_path), src_sr=int(info.get("sample_rate") or 48000),
                    channels=int(info.get("channels") or 2),
                )
            timeout = FFMPEG_TIMEOUT_BASE + (t1 - t0)
            try:
                res = self.server.run_ffmpeg(cmd, timeout, abandoned=self._client_left)
                if res is None:
                    self.close_connection = True
                    return
                failed = res.returncode != 0 or not out_path.exists() or out_path.stat().st_size <= 44
                detail = _sanitize_ffmpeg_stderr_tail(res.stderr) or f"ffmpeg exited with code {res.returncode}"
            except subprocess.TimeoutExpired:
                failed, detail = True, f"ffmpeg did not finish within {timeout:.0f} s"
            except OSError as exc:
                failed, detail = True, _sanitize_ffmpeg_stderr_tail(str(exc))
            if failed:
                print(f"[WARN] /api/export/ failed ({file_path.name}): {detail}")
                self._send_json({"error": "Server export failed", "detail": detail}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self._send_wav(name, out_path, 0, out_path.stat().st_size)

    def _send_wav(self, name: str, source: Path, offset: int, count: int, header: bytes = b"") -> None:
        pad = b"\x00" * (count & 1) if header else b""
        try:
            self.send_response(HTTPStatus.OK)
            self._send_common_headers()
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(header) + count + len(pad)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(header)
            with source.open("rb") as f:
                f.seek(offset)
                remaining = count
                while remaining > 0:
                    data = f.read(min(65536, remaining))
                    if not data:
                        self.close_connection = True
                        return
                    self.wfile.write(data)
                    remaining -= len(data)
            self.wfile.write(pad)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True

    def do_POST(self) -> None:
        if not self._authorize():
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/volume":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 65536:
                    raise ValueError("Invalid Content-Length")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                with self.server._lock:
                    vol = int(payload.get("volume", self.server.volume_percent))
                    self.server.volume_percent = max(0, min(300, vol))
                    updated_vol = self.server.volume_percent
                self._send_json({"volume": updated_vol})
            except Exception:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid volume payload")
            return

        if parsed.path == "/api/rescan":
            refresh_runtime_dependencies()
            count = self.server.rescan_playlist()
            self._send_json({
                "count": count,
                "ffmpeg": bool(FFMPEG_BIN),
                "ffprobe": bool(FFPROBE_BIN),
                "numpy": np is not None,
            })
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")


# =============================================================================
# 5. OPTIONAL SELF-SIGNED HTTPS HELPER & CLI ENTRYPOINT
# =============================================================================

def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def create_temp_ssl_context() -> ssl.SSLContext | None:
    """Generate a temporary self-signed TLS cert with SAN via openssl for LAN HTTPS AudioWorklet."""
    openssl = shutil.which("openssl")
    if not openssl:
        print("[WARN] --https requested, but 'openssl' was not found on PATH. Falling back to HTTP.")
        return None
    tmpdir = Path(tempfile.mkdtemp(prefix=f"resonance_tls_{os.getpid()}_"))
    atexit.register(shutil.rmtree, tmpdir, True)
    cert_file = tmpdir / "cert.pem"
    key_file = tmpdir / "key.pem"
    san_entries = ["DNS:localhost", "IP:127.0.0.1"]
    lan_ip = _detect_lan_ip()
    if lan_ip:
        san_entries.append(f"IP:{lan_ip}")
    san_value = ",".join(san_entries)
    try:
        base_cmd = [
            openssl, "req", "-x509", "-newkey", "rsa:2048",
            "-keyout", str(key_file), "-out", str(cert_file),
            "-days", "7", "-nodes",
            "-subj", "/CN=localhost",
        ]
        res = subprocess.run(
            base_cmd + ["-addext", f"subjectAltName={san_value}"],
            capture_output=True,
            check=False,
        )
        if res.returncode != 0:
            subprocess.run(base_cmd, capture_output=True, check=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
        return ctx
    except Exception as exc:
        print(f"[WARN] Failed to create self-signed cert: {exc}. Falling back to HTTP.")
        return None



def main() -> None:
    parser = argparse.ArgumentParser(
        description="Host Resonance Industrial Spectrogram Audio Player with 4+ GB streaming & FFT support."
    )
    parser.add_argument("--dir", "-d", type=str, default=None,
                        help="Path to a local audio folder to mount and stream automatically.")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="Recursively include subfolders when scanning --dir.")
    parser.add_argument("--html", type=str, default=None,
                        help="Path to spectrogram_player.html (defaults to same directory as this script).")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (use 0.0.0.0 for LAN/Android).")
    parser.add_argument("--port", "-p", type=int, default=8000, help="Port to listen on (default: 8000).")
    parser.add_argument("--https", action="store_true", help="Serve over self-signed HTTPS (for LAN AudioWorklet).")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the browser.")
    parser.add_argument("--install-deps", action="store_true",
                        help="Automatically download and install missing dependencies (ffmpeg, numpy) without prompting.")
    parser.add_argument("--no-deps-prompt", action="store_true",
                        help="Skip interactive prompt for missing optional dependencies.")
    args = parser.parse_args()

    # A kill or a closed terminal must clean up temporary files as Ctrl+C does
    def _stop(signum, frame):
        for name in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None and signal.getsignal(number) != signal.SIG_IGN:  # respect nohup
            signal.signal(number, _stop)

    audio_dir: Path | None = None
    playlist: list[Path] = []
    if args.dir:
        audio_dir = Path(args.dir).expanduser().resolve()
        if not audio_dir.is_dir():
            print(f"[ERROR] --dir is not a folder: {audio_dir}")
            sys.exit(2)

    if deps_installer is not None:
        res = deps_installer.prompt_and_install_dependencies(
            auto_yes=args.install_deps,
            skip_prompt=args.no_deps_prompt,
        )
        if res.get("installed_any"):
            refresh_runtime_dependencies()

    remove_stale_temp_dirs()
    script_dir = Path(__file__).resolve().parent
    html_path = Path(args.html).resolve() if args.html else (script_dir / "spectrogram_player.html")
    if not html_path.exists():
        print(f"[ERROR] Could not find player HTML at: {html_path}")
        print("        Place spectrogram_player.html in the same folder or pass --html <path>.")
        sys.exit(1)

    if audio_dir is not None:
        playlist = scan_audio_directory(audio_dir, recursive=args.recursive)
        print(f"[INFO] Mounted directory: {audio_dir} ({len(playlist)} audio file(s))")

    loopback = args.host in ("127.0.0.1", "localhost", "::1")
    try:
        server = ResonanceHTTPServer(
            (args.host, args.port),
            PlayerRequestHandler,
            html_path,
            playlist,
            audio_dir=audio_dir,
            recursive=args.recursive,
            token=None if loopback else secrets.token_urlsafe(16),
            ssl_ctx=create_temp_ssl_context() if args.https else None,
        )
    except OSError as exc:
        print(f"[ERROR] Cannot listen on {args.host}:{args.port}: {exc.strerror}. Try --port <number>.")
        sys.exit(1)

    scheme = "https" if server.ssl_ctx is not None else "http"
    port = server.server_address[1]
    url = f"{scheme}://localhost:{port}/" if args.host in ("127.0.0.1", "0.0.0.0") else f"{scheme}://{args.host}:{port}/"
    suffix = f"?token={server.token}" if server.token else ""

    print("=" * 64)
    print(f"  Resonance Player Host Server running at: {url}{suffix}")
    if not loopback:
        lan_ip = _detect_lan_ip() if args.host == "0.0.0.0" else args.host
        if lan_ip:
            print(f"  From another device : {scheme}://{lan_ip}:{port}/{suffix}")
        if scheme == "http":
            print("  WARNING: plain HTTP on a network. Audio and token can be read in transit,")
            print("           and denoise / pitch-preserving speed are unavailable. Add --https.")
    print(f"  HTML Player : {html_path.name}")
    print(f"  FFmpeg      : {'OK (' + FFMPEG_BIN + ')' if FFMPEG_BIN else 'NOT FOUND (WAV only; no compressed spectrograms)'}")
    print(f"  NumPy FFT   : {'ENABLED (Vectorized)' if np is not None else 'NOT FOUND (long overviews are sampled previews)'}")
    print("  Press Ctrl+C to stop.")
    print("=" * 64)

    if not args.no_open:
        try:
            webbrowser.open(url + suffix)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] Shutting down Resonance Player Host Server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()