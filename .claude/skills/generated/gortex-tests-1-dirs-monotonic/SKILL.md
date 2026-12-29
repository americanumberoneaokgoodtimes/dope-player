---
name: gortex-tests-1-dirs-monotonic
description: "Work in the tests +1 dirs · monotonic area — 37 symbols across 5 files (68% cohesion)"
---

# tests +1 dirs · monotonic

37 symbols | 5 files | 68% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `tests/test_field_server.py`
- `tests/test_leaks_bottlenecks.py`
- `tests/test_server_failures.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | discard, time, monotonic, TimeoutExpired, unpack, ... |
| `dope.py` | file_path, run_ffmpeg, abandoned, _watch, b, ... |
| `tests/test_field_server.py` | test_idle_client_does_not_block_others |
| `tests/test_leaks_bottlenecks.py` | test_a_stalled_decoder_is_still_stopped |
| `tests/test_server_failures.py` | value, name, test_an_unreadable_file_is_not_probed_on_every_request, name, test_a_stuck_transcode_gives_up, ... |

## Entry Points

- `tests/test_server_failures.py::TestUnknownChannelCount.test_an_unreadable_file_is_not_probed_on_every_request`

## Connected Communities

- **tests +1 dirs · Path** (8 cross-edges)
- **. +1 dirs · get** (3 cross-edges)
- **tests +1 dirs · _req** (3 cross-edges)
- **tests +1 dirs · append** (2 cross-edges)
- **. +1 dirs · start_export** (1 cross-edges)
- **tests +1 dirs · pack** (1 cross-edges)
- **. · _send_json** (1 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-36")
explore(operation:"context", task:"understand tests +1 dirs · monotonic", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_server_failures.py::TestUnknownChannelCount.test_an_unreadable_file_is_not_probed_on_every_request"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
