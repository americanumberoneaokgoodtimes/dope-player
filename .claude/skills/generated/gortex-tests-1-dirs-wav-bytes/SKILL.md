---
name: gortex-tests-1-dirs-wav-bytes
description: "Work in the tests +1 dirs · wav_bytes area — 89 symbols across 6 files (84% cohesion)"
---

# tests +1 dirs · wav_bytes

89 symbols | 6 files | 84% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `tests/test_field_browser.py`
- `tests/test_field_channels.py`
- `tests/test_field_server.py`
- `tests/test_leaks_bottlenecks.py`
- `tests/test_server_failures.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | hexdigest, hashlib, log, endswith, hypot, ... |
| `tests/test_field_browser.py` | seconds, hz, test_dropping_several_files_loads_all_of_them, left, test_missing_audioworklet_is_shown, ... |
| `tests/test_field_channels.py` | _pick, test_truncated_local_file_is_flagged, path, test_third_channel_can_be_isolated_and_exported, test_switching_track_during_an_export_keeps_the_record_of_the_exported_file, ... |
| `tests/test_field_server.py` | test_hash_matches_the_file |
| `tests/test_leaks_bottlenecks.py` | test_a_slow_failing_load_does_not_replace_the_newer_track, test_a_streamed_file_is_audible_again_after_scrubbing, test_hashing_for_an_export_happens_off_the_page_thread, test_live_map_is_not_repainted_on_every_frame |
| `tests/test_server_failures.py` | setUp |

## Entry Points

- `tests/test_field_browser.py::TestPlayer.test_large_local_wav_is_fully_scanned_and_exportable`
- `tests/test_field_channels.py::TestBrowserChannels.test_streamed_file_is_drawn_with_the_channel_that_is_heard`
- `tests/test_field_channels.py::TestBrowserChannels.test_switching_track_during_an_export_keeps_the_record_of_the_exported_file`
- `tests/test_field_browser.py::TestPlayer.test_displayed_time_matches_the_sound`
- `tests/test_field_channels.py::TestBrowserChannels.test_a_read_failure_during_a_scan_is_reported_not_left_scanning`

## Connected Communities

- **tests +1 dirs · pack** (21 cross-edges)
- **tests · open** (8 cross-edges)
- **tests +1 dirs · append** (7 cross-edges)
- **tests +1 dirs · Path** (5 cross-edges)
- **tests +1 dirs · _req** (4 cross-edges)
- **. +1 dirs · get** (4 cross-edges)
- **. +1 dirs · strip** (3 cross-edges)
- **tests +1 dirs · monotonic** (3 cross-edges)
- **. · _send_json** (2 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (2 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-46")
explore(operation:"context", task:"understand tests +1 dirs · wav_bytes", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_field_browser.py::TestPlayer.test_large_local_wav_is_fully_scanned_and_exportable"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
