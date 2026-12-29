---
name: gortex-tests-1-dirs-append
description: "Work in the tests +1 dirs · append area — 80 symbols across 11 files (73% cohesion)"
---

# tests +1 dirs · append

80 symbols | 11 files | 73% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `deps_installer.py`
- `dope.py`
- `external-call::stdlib:sysconfig`
- `tests/test_deps_installer.py`
- `tests/test_dope_server.py`
- `tests/test_field_browser.py`
- `tests/test_field_channels.py`
- `tests/test_field_startup.py`
- `tests/test_leaks_bottlenecks.py`
- `tests/test_server_page_parity.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | join, exists, isatty, importlib.util, append, ... |
| `deps_installer.py` | input_fn, skip_prompt, build_install_commands, auto_yes, runner, ... |
| `dope.py` | eq_gains, vol_pct, t1, _equal_mix, meta, ... |
| `external-call::stdlib:sysconfig` | sysconfig |
| `tests/test_deps_installer.py` | test_prompt_skips_when_user_declines, test_auto_yes_never_overrides_system_protection, test_build_install_commands_termux_and_numpy, test_check_missing_dependencies, TestDepsInstaller |
| `tests/test_dope_server.py` | kill, test_wav_spectrogram_numpy_and_fallback_parity |
| `tests/test_field_browser.py` | setUp |
| `tests/test_field_channels.py` | mode, test_each_channel_of_wav_and_flac_can_be_viewed, path, peak, TestServerChannels |
| `tests/test_field_startup.py` | answer, prompt |
| `tests/test_leaks_bottlenecks.py` | setUp, source, remember, cmd, test_a_stream_dropped_before_it_starts_stops_its_decoder, ... |
| `tests/test_server_page_parity.py` | test_spectrogram_of_a_compressed_5_1_file_mixes_every_channel_equally |

## Entry Points

- `tests/test_dope_server.py::TestHttpServer.test_wav_spectrogram_numpy_and_fallback_parity`

## Connected Communities

- **tests +1 dirs · pack** (7 cross-edges)
- **tests +1 dirs · Path** (6 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (6 cross-edges)
- **tests +1 dirs · run** (4 cross-edges)
- **tests +1 dirs · _req** (3 cross-edges)
- **. · _send_json** (3 cross-edges)
- **. +1 dirs · strip** (2 cross-edges)
- **tests +1 dirs · monotonic** (1 cross-edges)
- **. · _build_accurate_ffmpeg_seek_cmd** (1 cross-edges)
- **. +1 dirs · get** (1 cross-edges)
- **tests · stereo** (1 cross-edges)
- **tests +1 dirs · wav_bytes** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-3")
explore(operation:"context", task:"understand tests +1 dirs · append", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_dope_server.py::TestHttpServer.test_wav_spectrogram_numpy_and_fallback_parity"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
