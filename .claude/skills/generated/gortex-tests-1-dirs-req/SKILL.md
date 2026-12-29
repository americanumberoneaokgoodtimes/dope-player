---
name: gortex-tests-1-dirs-req
description: "Work in the tests +1 dirs · _req area — 44 symbols across 5 files (75% cohesion)"
---

# tests +1 dirs · _req

44 symbols | 5 files | 75% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `tests/test_deps_installer.py`
- `tests/test_dope_server.py`
- `tests/test_field_startup.py`
- `tests/test_server_failures.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | StringIO, contextlib.redirect_stdout, contextlib, struct, loads, ... |
| `tests/test_deps_installer.py` | cmd, fake_runner, kw |
| `tests/test_dope_server.py` | TestHttpServer, path, test_sanitize_ffmpeg_stderr_tail_and_500_errors_and_rescan, method, tearDownClass, ... |
| `tests/test_field_startup.py` | test_termux_takes_numpy_from_pkg, TestInstaller, cmd, check, test_other_pip_failures_do_not_offer_to_override_system_protection, ... |
| `tests/test_server_failures.py` | test_a_parser_failure_is_logged, track, TestDamagedHeader |

## Entry Points

- `tests/test_dope_server.py::TestHttpServer.test_sanitize_ffmpeg_stderr_tail_and_500_errors_and_rescan`
- `tests/test_dope_server.py::TestHttpServer.test_spectrogram_channel_modes_and_export`
- `tests/test_dope_server.py::TestHttpServer.test_head_endpoints_and_threadsafe_volume_get`
- `tests/test_dope_server.py::TestHttpServer.test_playlist_and_range_streaming`

## Connected Communities

- **tests +1 dirs · Path** (11 cross-edges)
- **. · _send_json** (6 cross-edges)
- **tests +1 dirs · append** (5 cross-edges)
- **tests +1 dirs · wav_bytes** (2 cross-edges)
- **tests +1 dirs · pack** (1 cross-edges)
- **. +1 dirs · get** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-42")
explore(operation:"context", task:"understand tests +1 dirs · _req", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_dope_server.py::TestHttpServer.test_sanitize_ffmpeg_stderr_tail_and_500_errors_and_rescan"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
