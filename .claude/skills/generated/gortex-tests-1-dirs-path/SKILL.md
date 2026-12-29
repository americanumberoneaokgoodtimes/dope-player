---
name: gortex-tests-1-dirs-path
description: "Work in the tests +1 dirs · Path area — 96 symbols across 14 files (72% cohesion)"
---

# tests +1 dirs · Path

96 symbols | 14 files | 72% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `external-call::dep:test_field_browser.sync_playwright`
- `tests/browser_harness.py`
- `tests/test_browser_e2e.py`
- `tests/test_dope_server.py`
- `tests/test_field_browser.py`
- `tests/test_field_channels.py`
- `tests/test_field_server.py`
- `tests/test_field_startup.py`
- `tests/test_leaks_bottlenecks.py`
- `tests/test_server_failures.py`
- `tests/test_server_page_parity.py`
- `tests/test_server_playlist_browser.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | tempfile, Popen, load, sha1, urllib.request, ... |
| `dope.py` | _rebuild_track_map_locked, finish_request, work_dir, request, client_address, ... |
| `external-call::dep:test_field_browser.sync_playwright` | test_field_browser.sync_playwright |
| `tests/browser_harness.py` | launch, playwright |
| `tests/test_browser_e2e.py` | setUpClass |
| `tests/test_dope_server.py` | setUpClass, sample_rate, _goertzel_power, _parse_streamed_wav_pcm16, test_export_is_a_complete_wav_with_its_length, ... |
| `tests/test_field_browser.py` | tearDown, setUpClass |
| `tests/test_field_channels.py` | test_audio_that_ends_early_is_not_sent_as_silence, TestWrappedPlayback, test_server_presents_a_header_the_browser_can_follow, test_a_channel_the_file_does_not_have_is_refused |
| `tests/test_field_server.py` | setUp, configure_server |
| `tests/test_field_startup.py` | test_response_is_cut_short_and_not_cached, TestDecoderFailsMidStream |
| `tests/test_leaks_bottlenecks.py` | test_converted_files_do_not_pile_up_without_limit, test_one_decoder_uses_one_watchdog_thread, setUpClass, TestServerLeaks, tearDown, ... |
| `tests/test_server_failures.py` | Served, get, path, paths, setUp, ... |
| `tests/test_server_page_parity.py` | path, served_export, setUp, query |
| `tests/test_server_playlist_browser.py` | tearDown, setUpClass |

## Entry Points

- `tests/test_dope_server.py::TestHttpServer.test_export_two_stage_seeking_and_speed_parity`
- `tests/test_dope_server.py::TestHttpServer.test_export_streaming_large_sdcard_file`
- `tests/test_dope_server.py::TestHttpServer.test_export_eq_boost_limiter_prevents_s16_hard_clipping`
- `tests/test_leaks_bottlenecks.py::TestServerLeaks.test_converted_files_are_removed_when_the_server_is_killed_or_the_terminal_closes`
- `tests/test_dope_server.py::TestHttpServer.test_overview_ffmpeg_cancellation_and_no_cache_poison`

## Connected Communities

- **tests +1 dirs · wav_bytes** (12 cross-edges)
- **tests +1 dirs · pack** (11 cross-edges)
- **tests +1 dirs · append** (9 cross-edges)
- **. · _send_json** (7 cross-edges)
- **. +1 dirs · get** (5 cross-edges)
- **tests +1 dirs · _req** (5 cross-edges)
- **tests +1 dirs · run** (3 cross-edges)
- **tests +1 dirs · monotonic** (3 cross-edges)
- **. +1 dirs · strip** (2 cross-edges)
- **tests +1 dirs · remove_stale_temp_dirs** (2 cross-edges)
- **tests +1 dirs · __init__** (1 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (1 cross-edges)
- **. · transcoded_wav** (1 cross-edges)
- **. +1 dirs · start_export** (1 cross-edges)
- **. +1 dirs · web_audio_gain_db** (1 cross-edges)
- **. +2 dirs** (1 cross-edges)
- **. +1 dirs · socket** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-52")
explore(operation:"context", task:"understand tests +1 dirs · Path", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_dope_server.py::TestHttpServer.test_export_two_stage_seeking_and_speed_parity"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
