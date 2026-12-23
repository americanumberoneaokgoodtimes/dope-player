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
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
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
SPEC_BINS = SPEC_FFT_SIZE >> 1  # Default 1024 frequency bins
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
        return {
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
    except Exception:
        return None


def probe_audio_info(file_path: Path) -> dict:
    """Probe duration, sample rate, channels, and WAV geometry for any audio file."""
    size = file_path.stat().st_size
    info = {
        "name": file_path.name,
        "size": size,
        "duration": 0.0,
        "sample_rate": 48000,
        "channels": 2,
        "wav": None,
        "has_spectrogram": False,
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

    info["has_spectrogram"] = bool(FFMPEG_BIN)
    return info


# =============================================================================
# 2. SERVER-SIDE MULTI-RESOLUTION FFT ENGINE (NUMPY VECTORIZED + PYTHON FALLBACK)
# =============================================================================

def _normalize_channel_mode(ch_mode: str | None) -> str:
    m = (ch_mode or "L+R").upper().strip()
    return m if m in ("L+R", "L", "R", "L-R") else "L+R"


def _ffmpeg_channel_args(channel_mode: str) -> list[str]:
    if channel_mode == "L":
        return ["-af", "pan=mono|c0=c0", "-ac", "1"]
    if channel_mode == "R":
        return ["-af", "pan=mono|c0=c1", "-ac", "1"]
    if channel_mode == "L-R":
        return ["-af", "pan=mono|c0=0.7*c0-0.7*c1", "-ac", "1"]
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


def _fft_peak_hold_u8(
    samples, total_len: int, start_idx: int, end_idx: int, fft_size: int = SPEC_FFT_SIZE
) -> bytes:
    """Compute peak-hold Blackman-Harris FFT across 1-3 frames inside [start_idx, end_idx]."""
    tbl = _get_fft_tables(fft_size)
    n = tbl["size"]
    bins = tbl["bins"]
    span = max(1, end_idx - start_idx)
    passes = 3 if span > n * 6 else (2 if span > n * 2 else 1)
    half = n >> 1

    if np is not None:
        frames = np.zeros((passes, n), dtype=np.float32)
        for p in range(passes):
            center = start_idx + int(((p + 0.5) / passes) * span)
            s0 = max(0, min(max(0, total_len - n), center - half))
            seg = samples[s0 : s0 + n]
            frames[p, : len(seg)] = seg
        frames -= frames.mean(axis=1, keepdims=True)
        spec = np.fft.rfft(frames * tbl["win_np"], axis=1)[:, :bins]
        mags = np.max(np.abs(spec), axis=0) * tbl["inv_scale"]
        db = 20.0 * np.log10(mags + 1e-8)
        db_span = -SPEC_DB_MIN
        q = np.clip(np.rint((db + db_span) * (255.0 / db_span)), 0, 255).astype(np.uint8)
        return q.tobytes()

    best = None
    for p in range(passes):
        center = start_idx + int(((p + 0.5) / passes) * span)
        s0 = max(0, min(max(0, total_len - n), center - half))
        row = _fft_db_u8_single(samples[s0 : s0 + n], fft_size=n)
        if best is None:
            best = bytearray(row)
        else:
            for k in range(bins):
                if row[k] > best[k]:
                    best[k] = row[k]
    return bytes(best)


def _build_accurate_ffmpeg_seek_cmd(
    file_path: Path, t0: float, dur: float, analysis_sr: int, channel_mode: str = "L+R"
) -> list[str]:
    """
    Hybrid two-stage FFmpeg seek:
      - Fast coarse input seek (-ss before -i) jumps 2.0s before `t0` in <5ms even in 4+ GB files.
      - Exact output trim (-ss after -i) decodes just the 2.0s lead-in for 100% sample-accurate alignment.
    """
    ch_args = _ffmpeg_channel_args(_normalize_channel_mode(channel_mode))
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

    if f0 > 20.0:
        for _ in range(4):
            filters.append(f"highpass=f={f0:.1f}")
    if f1 > f0 + 40.0 and f1 < 23900.0:
        for _ in range(4):
            filters.append(f"lowpass=f={f1:.1f}")

    eq_freqs = [60, 170, 350, 1000, 2500, 5000, 10000, 16000]
    for freq, g in zip(eq_freqs, eq_list):
        if abs(g) >= 0.25:
            filters.append(f"equalizer=f={freq}:t=q:w=1.4:g={g:.2f}")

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
    cmd.extend(["-i", str(file_path), "-vn", "-map_metadata", "-1"])
    if filters:
        cmd.extend(["-af", ",".join(filters)])
    cmd.extend([
        "-t", f"{(export_dur / speed) + 0.1:.4f}",
        "-c:a", "pcm_s16le",
        "-f", "wav",
        "pipe:1",
    ])
    return cmd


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
):
    """
    Prepare a sample-accurate viewport spectrogram stream for arbitrarily large (4+ GB) files.
    Returns (actual_cols, bins, analysis_sr, t0, t1, chunk_iterator) or None.
    """
    if cancel_event is None:
        cancel_event = threading.Event()

    tbl = _get_fft_tables(fft_size)
    n = tbl["size"]
    bins = tbl["bins"]
    cols = max(32, min(420, int(cols)))
    ch_mode = _normalize_channel_mode(channel_mode)
    dur = float(info.get("duration") or 0.0)
    sr = int(info.get("sample_rate") or 48000)
    analysis_sr = min(48000, max(8000, sr))

    t0 = max(0.0, t0)
    if dur > 0:
        t1 = min(dur, max(t0 + 0.05, t1))
    else:
        t1 = max(t0 + 0.05, t1)
    t_span = max(0.05, t1 - t0)

    # FAST PATH 1: Direct byte-seek on WAV/RF64 files (handles 4+ GB WAVs in ~20ms, zero ffmpeg)
    wav = info.get("wav")
    if wav and wav.get("is_pcm_wav"):
        data_off = wav["data_offset"]
        data_sz = wav["data_size"]
        bpf = wav["bytes_per_frame"]
        total_frames = data_sz // bpf
        half = n >> 1
        samples_per_col = (t_span * sr) / float(cols)
        passes = 3 if samples_per_col > n * 6 else (2 if samples_per_col > n * 2 else 1)

        def _wav_gen():
            batch_cols = 16
            if np is not None:
                win_np = tbl["win_np"]
                inv_scale = tbl["inv_scale"]
                db_span = -SPEC_DB_MIN
                inv_db_scale = 255.0 / db_span
                with file_path.open("rb") as f:
                    for b_start in range(0, cols, batch_cols):
                        if cancel_event.is_set():
                            return
                        b_end = min(cols, b_start + batch_cols)
                        b_len = b_end - b_start
                        max_mags = np.zeros((b_len, bins), dtype=np.float32)
                        for p in range(passes):
                            frames = np.zeros((b_len, n), dtype=np.float32)
                            for j in range(b_len):
                                c = b_start + j
                                t_col = t0 + ((c + (p + 0.5) / passes) / cols) * t_span
                                center = int(t_col * sr)
                                start_frame = max(0, min(max(0, total_frames - n), center - half))
                                seek_pos = data_off + start_frame * bpf
                                max_read = max(0, (data_off + data_sz) - seek_pos)
                                f.seek(seek_pos)
                                raw = f.read(min(n * bpf, max_read))
                                mono = _decode_pcm_bytes_to_mono(
                                    raw,
                                    wav["channels"],
                                    wav["bits_per_sample"],
                                    wav["audio_format"],
                                    channel_mode=ch_mode,
                                    fft_size=n,
                                )
                                seg = np.asarray(mono, dtype=np.float32)
                                if seg.size > 0:
                                    limit = min(n, seg.size)
                                    frames[j, :limit] = seg[:limit] - float(seg[:limit].mean())
                            spec = np.fft.rfft(frames * win_np, axis=1)[:, :bins]
                            mags = np.abs(spec) * inv_scale
                            np.maximum(max_mags, mags, out=max_mags)
                        db = 20.0 * np.log10(max_mags + 1e-8)
                        q = np.clip(np.rint((db + db_span) * inv_db_scale), 0, 255).astype(np.uint8)
                        yield q.tobytes()
                return

            batch = bytearray()
            with file_path.open("rb") as f:
                for c in range(cols):
                    if cancel_event.is_set():
                        return
                    best_row = None
                    for p in range(passes):
                        t_col = t0 + ((c + (p + 0.5) / passes) / cols) * t_span
                        center = int(t_col * sr)
                        start_frame = max(0, min(max(0, total_frames - n), center - half))
                        seek_pos = data_off + start_frame * bpf
                        max_read = max(0, (data_off + data_sz) - seek_pos)
                        f.seek(seek_pos)
                        raw = f.read(min(n * bpf, max_read))
                        mono = _decode_pcm_bytes_to_mono(
                            raw,
                            wav["channels"],
                            wav["bits_per_sample"],
                            wav["audio_format"],
                            channel_mode=ch_mode,
                            fft_size=n,
                        )
                        row = _fft_db_u8_single(mono, fft_size=n)
                        if best_row is None:
                            best_row = bytearray(row)
                        else:
                            for k in range(bins):
                                if row[k] > best_row[k]:
                                    best_row[k] = row[k]
                    batch.extend(best_row)
                    if len(batch) >= batch_cols * bins:
                        yield bytes(batch)
                        batch.clear()
            if batch and not cancel_event.is_set():
                yield bytes(batch)

        return cols, bins, sr, t0, t1, _wav_gen()

    # FAST PATH 2: FFmpeg extraction for compressed 4+ GB FLAC / MP3 / OGG / M4A
    if not FFMPEG_BIN:
        return None

    # Zoomed-in window (<= 45 seconds): single hybrid-seek decode gives 100% sample-accurate FFT
    if t_span <= 45.0:
        cmd = _build_accurate_ffmpeg_seek_cmd(file_path, t0, t_span, analysis_sr, channel_mode=ch_mode)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=25, check=False)
            raw = proc.stdout
            if proc.returncode != 0 or not raw or len(raw) < 16:
                detail = _sanitize_ffmpeg_stderr_tail(proc.stderr)
                if not detail and proc.returncode != 0:
                    detail = f"ffmpeg exited with code {proc.returncode}"
                if detail:
                    print(f"[WARN] ffmpeg zoomed spectrogram failed ({file_path.name}): {detail}")
                    if error_out is not None:
                        error_out["stderr"] = detail
                return None
            if np is not None:
                samples = np.frombuffer(raw, dtype="<f4")
                total = samples.size
            else:
                n_s = len(raw) // 4
                samples = struct.unpack(f"<{n_s}f", raw[: n_s * 4])
                total = n_s
            if total < 64:
                detail = _sanitize_ffmpeg_stderr_tail(proc.stderr)
                if detail:
                    print(f"[WARN] ffmpeg zoomed spectrogram short output ({file_path.name}): {detail}")
                    if error_out is not None:
                        error_out["stderr"] = detail
                return None

            def _zoom_gen():
                samples_per_col = total / float(cols)
                if np is not None:
                    # Fully vectorized batched multi-pass peak-hold FFT in NumPy (~10x faster)
                    passes = 3 if samples_per_col > n * 5 else (2 if samples_per_col > n * 1.8 else 1)
                    half = n >> 1
                    win_np = tbl["win_np"]
                    inv_scale = tbl["inv_scale"]
                    db_span = -SPEC_DB_MIN
                    max_mags = np.zeros((cols, bins), dtype=np.float32)

                    for p in range(passes):
                        if cancel_event.is_set():
                            return
                        frames = np.zeros((cols, n), dtype=np.float32)
                        for c in range(cols):
                            center = int(((c + (p + 0.5) / passes) / cols) * total)
                            s0 = max(0, min(max(0, total - n), center - half))
                            seg = samples[s0 : s0 + n]
                            frames[c, : seg.size] = seg
                        frames -= frames.mean(axis=1, keepdims=True)
                        spec = np.fft.rfft(frames * win_np, axis=1)[:, :bins]
                        mags = np.abs(spec) * inv_scale
                        np.maximum(max_mags, mags, out=max_mags)

                    db = 20.0 * np.log10(max_mags + 1e-8)
                    q = np.clip(np.rint((db + db_span) * (255.0 / db_span)), 0, 255).astype(np.uint8)
                    yield q.tobytes()
                else:
                    batch = bytearray()
                    for c in range(cols):
                        if cancel_event.is_set():
                            return
                        s_start = int((c / cols) * total)
                        s_end = max(s_start + 1, int(((c + 1) / cols) * total))
                        batch.extend(_fft_peak_hold_u8(samples, total, s_start, s_end, fft_size=n))
                        if len(batch) >= 16 * bins:
                            yield bytes(batch)
                            batch.clear()
                    if batch and not cancel_event.is_set():
                        yield bytes(batch)

            return cols, bins, analysis_sr, t0, t1, _zoom_gen()
        except Exception as exc:
            detail = _sanitize_ffmpeg_stderr_tail(str(exc))
            print(f"[WARN] ffmpeg zoomed spectrogram failed ({file_path.name}): {detail}")
            if error_out is not None and detail:
                error_out["stderr"] = detail
            return None

    # Wide overview (> 45s, e.g. 12-minute initial view or multi-hour 4+ GB FLAC/MP3):
    # Parallel fast input-seeking with multi-frame peak-hold & non-blocking cancellation on client abort
    sample_cols = min(cols, 144 if cols <= 180 else (240 if cols <= 280 else 360))
    slice_dur = max(0.08, (n * 2.0) / float(analysis_sr))
    workers = min(12, max(4, (os.cpu_count() or 4) * 2))

    ch_args = _ffmpeg_channel_args(ch_mode)
    active_procs: set[subprocess.Popen] = set()
    proc_lock = threading.Lock()
    error_logged = False

    def _kill_active_overview_procs() -> None:
        cancel_event.set()
        with proc_lock:
            procs = list(active_procs)
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
            except OSError:
                pass

    def _extract_col(c_idx: int) -> bytes:
        nonlocal error_logged
        if cancel_event.is_set():
            return bytes(bins)
        t_col = t0 + ((c_idx + 0.5) / sample_cols) * t_span
        proc: subprocess.Popen | None = None
        try:
            proc = subprocess.Popen(
                [
                    FFMPEG_BIN, "-v", "error",
                    "-threads", "1",
                    "-probesize", "32768", "-analyzeduration", "0",
                    "-flags2", "fast",
                    "-ss", f"{t_col:.4f}",
                    "-i", str(file_path),
                    "-t", f"{slice_dur:.4f}",
                    "-vn", *ch_args,
                    "-ar", str(analysis_sr),
                    "-f", "f32le", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            with proc_lock:
                if cancel_event.is_set():
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.communicate(timeout=1.0)
                    except Exception:
                        pass
                    return bytes(bins)
                active_procs.add(proc)

            deadline = time.monotonic() + 8.0
            raw = b""
            stderr_bytes = b""
            while True:
                if cancel_event.is_set():
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.communicate(timeout=1.0)
                    except Exception:
                        pass
                    return bytes(bins)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.communicate(timeout=1.0)
                    except Exception:
                        pass
                    return bytes(bins)
                try:
                    raw, stderr_bytes = proc.communicate(timeout=min(0.05, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue

            if proc.returncode != 0 and not cancel_event.is_set():
                detail = _sanitize_ffmpeg_stderr_tail(stderr_bytes) or f"ffmpeg exited with code {proc.returncode}"
                with proc_lock:
                    if error_out is not None and "stderr" not in error_out:
                        error_out["stderr"] = detail
                    if not error_logged:
                        error_logged = True
                        print(f"[WARN] ffmpeg overview spectrogram slice failed ({file_path.name}): {detail}")

            if cancel_event.is_set() or not raw or len(raw) < 16:
                return bytes(bins)
            if np is not None:
                samples = np.frombuffer(raw, dtype="<f4")
                total = samples.size
            else:
                n_s = len(raw) // 4
                samples = struct.unpack(f"<{n_s}f", raw[: n_s * 4])
                total = n_s
            return _fft_peak_hold_u8(samples, total, 0, total, fft_size=n)
        except Exception as exc:
            detail = _sanitize_ffmpeg_stderr_tail(str(exc))
            if detail and not cancel_event.is_set():
                with proc_lock:
                    if error_out is not None and "stderr" not in error_out:
                        error_out["stderr"] = detail
                    if not error_logged:
                        error_logged = True
                        print(f"[WARN] ffmpeg overview spectrogram error ({file_path.name}): {detail}")
            return bytes(bins)
        finally:
            if proc is not None:
                with proc_lock:
                    active_procs.discard(proc)

    def _overview_gen():
        batch = bytearray()
        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            for row in pool.map(_extract_col, range(sample_cols)):
                if cancel_event.is_set():
                    break
                batch.extend(row)
                if len(batch) >= 4 * bins:
                    yield bytes(batch)
                    batch.clear()
            if batch and not cancel_event.is_set():
                yield bytes(batch)
        finally:
            _kill_active_overview_procs()
            pool.shutdown(wait=False, cancel_futures=True)

    return sample_cols, bins, analysis_sr, t0, t1, _overview_gen()


# =============================================================================
# 3. INJECTED HOST BRIDGE SCRIPT (Playlist, 4+ GB Streaming & Volume Sync)
# =============================================================================

BRIDGE_SCRIPT = r"""
<script>
(() => {
  let serverPlaylist = [];
  let serverIndex = 0;
  let serverVolume = 80;
  const STREAM_THRESHOLD = 96 * 1024 * 1024;

  async function loadServerTrack(idx, autoplay) {
    if (!serverPlaylist.length || !window.PlayerAPI) return;
    serverIndex = ((idx % serverPlaylist.length) + serverPlaylist.length) % serverPlaylist.length;
    const item = serverPlaylist[serverIndex];
    await window.PlayerAPI.loadExternalTrack(
      item.url,
      item.name,
      autoplay,
      serverIndex,
      serverPlaylist.length,
      {
        id: item.id,
        size: item.size,
        infoUrl: item.info_url,
        specUrl: item.spec_url,
        exportUrl: item.export_url,
        forceStream: item.size > STREAM_THRESHOLD
      }
    );
  }

  function loadNextTrackImpl() {
    if (!serverPlaylist.length) return;
    loadServerTrack(serverIndex + 1, true);
  }

  function loadPrevTrackImpl() {
    if (!serverPlaylist.length) return;
    loadServerTrack(serverIndex - 1, true);
  }

  async function syncServerPlaylist(autoLoadFirst = false) {
    try {
      const resp = await fetch('/api/playlist');
      if (!resp.ok) return false;
      const data = await resp.json();
      if (Array.isArray(data.tracks) && data.tracks.length > 0) {
        serverPlaylist = data.tracks;
        window.AndroidBridge.loadNextTrack = loadNextTrackImpl;
        window.AndroidBridge.loadPrevTrack = loadPrevTrackImpl;
        window.PlayerAPI?.setServerPlaylist?.(serverPlaylist);
        if (autoLoadFirst && !window.PlayerAPI?.isUsingLocalPlaylist?.()) {
          await loadServerTrack(0, false);
        }
        return true;
      } else {
        serverPlaylist = [];
        serverIndex = 0;
        window.AndroidBridge.loadNextTrack = loadNextTrackImpl;
        window.AndroidBridge.loadPrevTrack = loadPrevTrackImpl;
        window.PlayerAPI?.setServerPlaylist?.([]);
        return false;
      }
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
    loadNextTrack: loadNextTrackImpl,
    loadPrevTrack: loadPrevTrackImpl,
    loadTrackAt: (idx, autoplay = true) => {
      loadServerTrack(idx, autoplay);
    },
    setServerIndex: (idx) => {
      if (!serverPlaylist.length) return;
      serverIndex = ((idx % serverPlaylist.length) + serverPlaylist.length) % serverPlaylist.length;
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
    ):
        super().__init__(server_address, handler_cls)
        self.html_path = html_path
        self.audio_dir = audio_dir
        self.recursive = recursive
        self._lock = threading.Lock()
        self.playlist = list(playlist)
        self.track_map: dict[str, Path] = {}
        self._rebuild_track_map_locked()
        self.volume_percent = 80
        self.info_cache: OrderedDict[tuple[str, int, int], dict] = OrderedDict()
        self.spec_cache: OrderedDict[tuple, tuple] = OrderedDict()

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
                return len(self.playlist)
        scanned = scan_audio_directory(self.audio_dir, recursive=self.recursive)
        with self._lock:
            self.playlist = scanned
            self._rebuild_track_map_locked()
            self.info_cache.clear()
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
        info = probe_audio_info(file_path)
        with self._lock:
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

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"[{self.address_string()}] {fmt % args}\n")

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Expose-Headers",
            "Content-Range, Accept-Ranges, Content-Length, "
            "X-Spec-Cols, X-Spec-Bins, X-Spec-SampleRate, X-Spec-DbMin, X-Spec-T0, X-Spec-T1",
        )

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK, head_only: bool = False) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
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
        info = self.server.get_audio_info(file_path)
        self._send_json(
            {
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
                self._send_cors_headers()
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
                    self._send_cors_headers()
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                end = min(end, file_size - 1)
                status = HTTPStatus.PARTIAL_CONTENT
            except ValueError:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self._send_cors_headers()
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        content_len = (end - start) + 1 if file_size > 0 else 0
        self.send_response(status)
        self._send_cors_headers()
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
                f.seek(start)
                remaining = content_len
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/audio/"):
            file_path = self._parse_track_ref("/api/audio/", path)
            if file_path is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
                return
            self._serve_audio_stream(file_path, head_only=True)
            return
        if path in ("/", "/index.html", f"/{self.server.html_path.name}"):
            if not self.server.html_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, f"Missing {self.server.html_path.name}")
                return
            body = self._build_injected_html()
            self.send_response(HTTPStatus.OK)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return
        if path == "/api/playlist":
            self._handle_playlist(head_only=True)
            return
        if path.startswith("/api/info/"):
            self._handle_info(path, head_only=True)
            return
        if path == "/api/volume":
            self._handle_volume_get(head_only=True)
            return
        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # 1. Serve main HTML player with host bridge injected
        if path in ("/", "/index.html", f"/{self.server.html_path.name}"):
            if not self.server.html_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, f"Missing {self.server.html_path.name}")
                return
            body = self._build_injected_html()
            self.send_response(HTTPStatus.OK)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return

        # 2. Mounted directory playlist
        if path == "/api/playlist":
            self._handle_playlist(head_only=False)
            return

        # 3. Audio file metadata probe
        if path.startswith("/api/info/"):
            self._handle_info(path, head_only=False)
            return

        # 4. Audio file HTTP Range streaming
        if path.startswith("/api/audio/"):
            file_path = self._parse_track_ref("/api/audio/", path)
            if file_path is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
                return
            self._serve_audio_stream(file_path, head_only=False)
            return

        # 5. Viewport Multi-Resolution Spectrogram streaming (WAV byte-seek + FFmpeg hybrid seek)
        if path.startswith("/api/spectrogram/"):
            file_path = self._parse_track_ref("/api/spectrogram/", path)
            if file_path is None or not file_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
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
                ch_mode = _normalize_channel_mode(query.get("ch", ["L+R"])[0])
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
                raw_bytes, actual_cols, actual_bins, analysis_sr, c_t0, c_t1 = cached
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(raw_bytes)))
                self.send_header("X-Spec-Cols", str(actual_cols))
                self.send_header("X-Spec-Bins", str(actual_bins))
                self.send_header("X-Spec-SampleRate", str(analysis_sr))
                self.send_header("X-Spec-DbMin", str(int(SPEC_DB_MIN)))
                self.send_header("X-Spec-T0", f"{c_t0:.4f}")
                self.send_header("X-Spec-T1", f"{c_t1:.4f}")
                self.send_header("Cache-Control", "public, max-age=300")
                self.end_headers()
                try:
                    self.wfile.write(raw_bytes)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            cancel_event = threading.Event()
            error_out: dict = {}
            prep = prepare_server_spectrogram_stream(
                file_path,
                t0,
                t1,
                cols,
                info,
                fft_size=req_fft,
                channel_mode=ch_mode,
                cancel_event=cancel_event,
                error_out=error_out,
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
            total_bytes = actual_cols * actual_bins
            assembled = bytearray()
            completed_ok = False
            try:
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(total_bytes))
                self.send_header("X-Spec-Cols", str(actual_cols))
                self.send_header("X-Spec-Bins", str(actual_bins))
                self.send_header("X-Spec-SampleRate", str(analysis_sr))
                self.send_header("X-Spec-DbMin", str(int(SPEC_DB_MIN)))
                self.send_header("X-Spec-T0", f"{c_t0:.4f}")
                self.send_header("X-Spec-T1", f"{c_t1:.4f}")
                self.send_header("Cache-Control", "public, max-age=300")
                self.end_headers()

                for chunk in chunk_iter:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    assembled.extend(chunk)
                completed_ok = not cancel_event.is_set()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                cancel_event.set()
                self.close_connection = True
                return
            finally:
                cancel_event.set()
                if hasattr(chunk_iter, "close"):
                    chunk_iter.close()

            if completed_ok and len(assembled) == total_bytes and not error_out.get("stderr"):
                self.server.put_cached_spec(
                    cache_key,
                    (bytes(assembled), actual_cols, actual_bins, analysis_sr, c_t0, c_t1),
                )
            return

        # 6. Server-side filtered WAV export (for large >96MB server tracks via FFmpeg)
        if path.startswith("/api/export/"):
            file_path = self._parse_track_ref("/api/export/", path)
            if file_path is None or not file_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "Track not found")
                return
            if not FFMPEG_BIN:
                self._send_json(
                    {"error": "Server export requires ffmpeg"},
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
                return

            info = self.server.get_audio_info(file_path)
            dur = float(info.get("duration") or 0.0)
            try:
                raw_t0 = float(query.get("t0", ["0"])[0])
                t1_default = dur if dur > 0 else 60.0
                raw_t1 = float(query.get("t1", [str(t1_default)])[0])
                f0 = float(query.get("f0", ["0"])[0])
                f1 = float(query.get("f1", ["0"])[0])
                raw_speed = float(query.get("speed", ["1.0"])[0])
                raw_vol = float(query.get("vol", ["100"])[0])
                eq_raw = query.get("eq", [""])[0]
                raw_eq = [float(x) for x in eq_raw.split(",") if x.strip()][:8]
                if not all(math.isfinite(v) for v in (raw_t0, raw_t1, f0, f1, raw_speed, raw_vol, *raw_eq)):
                    raise ValueError("Non-finite export parameter")
                t0 = max(0.0, raw_t0)
                if dur > 0:
                    t1 = min(dur, max(t0 + 0.05, raw_t1))
                else:
                    t1 = max(t0 + 0.05, raw_t1)
                ch_mode = _normalize_channel_mode(query.get("ch", ["L+R"])[0])
                speed = max(0.25, min(2.0, raw_speed))
                vol_pct = max(0.0, min(300.0, raw_vol))
                eq_gains = [max(-12.0, min(12.0, g)) for g in raw_eq]
            except ValueError:
                self._send_json(
                    {"error": "Invalid export query parameters"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return

            cmd = _build_accurate_ffmpeg_export_cmd(
                file_path,
                t0,
                t1,
                f0,
                f1,
                ch_mode=ch_mode,
                speed=speed,
                vol_pct=vol_pct,
                eq_gains=eq_gains,
            )

            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as exc:
                detail = _sanitize_ffmpeg_stderr_tail(str(exc)) or "Failed to launch ffmpeg"
                print(f"[WARN] /api/export/ spawn failed ({file_path.name}): {detail}")
                self._send_json(
                    {"error": "Server export failed", "detail": detail},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return

            stderr_buf = bytearray()

            def _drain_stderr() -> None:
                try:
                    if proc.stderr is None:
                        return
                    while True:
                        chunk = proc.stderr.read(4096)
                        if not chunk:
                            break
                        stderr_buf.extend(chunk)
                        if len(stderr_buf) > 4096:
                            del stderr_buf[:-4096]
                except Exception:
                    pass
                finally:
                    if proc.stderr is not None:
                        try:
                            proc.stderr.close()
                        except OSError:
                            pass

            stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
            stderr_thread.start()

            try:
                first_chunk = proc.stdout.read(65536) if proc.stdout is not None else b""
                if not first_chunk:
                    rc = proc.wait()
                    stderr_thread.join(timeout=2.0)
                    detail = _sanitize_ffmpeg_stderr_tail(bytes(stderr_buf)) or f"ffmpeg exited with code {rc}"
                    print(f"[WARN] /api/export/ failed ({file_path.name}): {detail}")
                    self._send_json(
                        {"error": "Server export failed", "detail": detail},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                    return

                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", file_path.stem).lower()
                suffix = "bandpass" if (f0 > 20.0 or (f1 > 0 and f1 < 23900.0)) else "filtered"
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Disposition", f'attachment; filename="{stem}_{suffix}.wav"')
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

                def _write_chunk(data: bytes) -> None:
                    self.wfile.write(f"{len(data):X}\r\n".encode("ascii") + data + b"\r\n")
                    self.wfile.flush()

                _write_chunk(first_chunk)
                while True:
                    chunk = proc.stdout.read(65536) if proc.stdout is not None else b""
                    if not chunk:
                        break
                    _write_chunk(chunk)

                rc = proc.wait()
                stderr_thread.join(timeout=2.0)
                if rc == 0:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                else:
                    detail = _sanitize_ffmpeg_stderr_tail(bytes(stderr_buf)) or f"ffmpeg exited with code {rc}"
                    print(f"[WARN] /api/export/ failed mid-stream ({file_path.name}): {detail}")
                    self.close_connection = True
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                self.close_connection = True
            finally:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
                stderr_thread.join(timeout=1.0)
            return

        # 7. Volume state getter
        if path == "/api/volume":
            self._handle_volume_get(head_only=False)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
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
    tmpdir = Path(tempfile.mkdtemp(prefix="resonance_tls_"))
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
    parser.add_argument(
        "--dir", "-d", type=str, default=None,
        help="Path to a local audio folder to mount and stream automatically."
    )
    parser.add_argument(
        "--recursive", "-r", action="store_true",
        help="Recursively include subfolders when scanning --dir."
    )
    parser.add_argument(
        "--html", type=str, default=None,
        help="Path to spectrogram_player.html (defaults to same directory as this script)."
    )
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (use 0.0.0.0 for LAN/Android).")
    parser.add_argument("--port", "-p", type=int, default=8000, help="Port to listen on (default: 8000).")
    parser.add_argument("--https", action="store_true", help="Serve over self-signed HTTPS (for LAN AudioWorklet).")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the browser.")
    parser.add_argument(
        "--install-deps", action="store_true",
        help="Automatically download and install missing dependencies (ffmpeg, numpy) without prompting."
    )
    parser.add_argument(
        "--no-deps-prompt", action="store_true",
        help="Skip interactive prompt for missing optional dependencies."
    )
    args = parser.parse_args()

    if deps_installer is not None:
        res = deps_installer.prompt_and_install_dependencies(
            auto_yes=args.install_deps,
            skip_prompt=args.no_deps_prompt,
        )
        if res.get("installed_any"):
            refresh_runtime_dependencies()

    script_dir = Path(__file__).resolve().parent
    html_path = Path(args.html).resolve() if args.html else (script_dir / "spectrogram_player.html")
    if not html_path.exists():
        print(f"[ERROR] Could not find player HTML at: {html_path}")
        print("        Place spectrogram_player.html in the same folder or pass --html <path>.")
        sys.exit(1)

    audio_dir: Path | None = None
    playlist: list[Path] = []
    if args.dir:
        audio_dir = Path(args.dir).expanduser().resolve()
        playlist = scan_audio_directory(audio_dir, recursive=args.recursive)
        print(f"[INFO] Mounted directory: {audio_dir} ({len(playlist)} audio file(s))")

    server = ResonanceHTTPServer(
        (args.host, args.port),
        PlayerRequestHandler,
        html_path,
        playlist,
        audio_dir=audio_dir,
        recursive=args.recursive,
    )

    scheme = "http"
    if args.https:
        ssl_ctx = create_temp_ssl_context()
        if ssl_ctx is not None:
            server.socket = ssl_ctx.wrap_socket(server.socket, server_side=True)
            scheme = "https"

    display_host = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
    url = f"{scheme}://{display_host}:{args.port}/"

    print("=" * 64)
    print(f"  Resonance Player Host Server running at: {url}")
    print(f"  HTML Player : {html_path.name}")
    print(f"  FFmpeg      : {'OK (' + FFMPEG_BIN + ')' if FFMPEG_BIN else 'NOT FOUND (WAV slice + Live FFT only)'}")
    print(f"  NumPy FFT   : {'ENABLED (Vectorized)' if np is not None else 'Pure-Python Fallback'}")
    print("  Press Ctrl+C to stop.")
    print("=" * 64)

    if not args.no_open:
        try:
            webbrowser.open(url)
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