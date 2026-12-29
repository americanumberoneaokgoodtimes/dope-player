---
name: gortex-1-dirs-get
description: "Work in the . +1 dirs · get area — 47 symbols across 5 files (72% cohesion)"
---

# . +1 dirs · get

47 symbols | 5 files | 72% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `external-call::stdlib:wave`
- `tests/test_field_server.py`
- `tests/test_server_failures.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | unpack_from, keys |
| `dope.py` | parse_wav_header, file_path |
| `external-call::stdlib:wave` | wave |
| `tests/test_field_server.py` | test_foreign_host_is_refused_and_no_cors_is_sent, test_processed_export_has_a_valid_header, test_truncation_is_reported, path, width, ... |
| `tests/test_server_failures.py` | test_nothing_is_guessed_or_mixed_when_the_probe_is_unavailable, TestUnknownChannelCount, six_channel_flac, test_a_failed_probe_is_tried_again |

## Entry Points

- `tests/test_server_failures.py::TestUnknownChannelCount.test_nothing_is_guessed_or_mixed_when_the_probe_is_unavailable`
- `tests/test_field_server.py::TestExports.test_processed_export_has_a_valid_header`

## Connected Communities

- **tests +1 dirs · _req** (6 cross-edges)
- **tests +1 dirs · Path** (6 cross-edges)
- **tests +1 dirs · append** (5 cross-edges)
- **. · _send_json** (3 cross-edges)
- **tests +1 dirs · run** (2 cross-edges)
- **tests · stereo** (1 cross-edges)
- **tests +1 dirs · __init__** (1 cross-edges)
- **tests +1 dirs · monotonic** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-47")
explore(operation:"context", task:"understand . +1 dirs · get", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_server_failures.py::TestUnknownChannelCount.test_nothing_is_guessed_or_mixed_when_the_probe_is_unavailable"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
