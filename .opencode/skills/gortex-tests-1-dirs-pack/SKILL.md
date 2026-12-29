---
name: gortex-tests-1-dirs-pack
description: "Work in the tests +1 dirs · pack area — 34 symbols across 8 files (64% cohesion)"
---

# tests +1 dirs · pack

34 symbols | 8 files | 64% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `tests/test_browser_e2e.py`
- `tests/test_dope_server.py`
- `tests/test_field_browser.py`
- `tests/test_field_channels.py`
- `tests/test_server_failures.py`
- `tests/test_server_page_parity.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | extend, pack |
| `dope.py` | t1, wav, _original_wav_slice, file_path, t0 |
| `tests/test_browser_e2e.py` | dur_sec, path, sr, _write_sine_wav, freq_hz |
| `tests/test_dope_server.py` | fmt_after_data, frames, sample_rate, channels, test_parse_wav_variants, ... |
| `tests/test_field_browser.py` | samples, sr, aiff_bytes |
| `tests/test_field_channels.py` | make, TestFilesOver4GB, test_rf64_is_read_to_its_last_sample, test_oversized_riff_is_not_silently_shortened, rf64, ... |
| `tests/test_server_failures.py` | test_a_wav_header_that_cannot_be_read_is_a_warning |
| `tests/test_server_page_parity.py` | write, name, blob |

## Entry Points

- `tests/test_dope_server.py::TestWavAndFft.test_parse_wav_variants`
- `tests/test_field_channels.py::TestFilesOver4GB.test_rf64_is_read_to_its_last_sample`

## Connected Communities

- **tests +1 dirs · Path** (8 cross-edges)
- **tests +1 dirs · append** (7 cross-edges)
- **. +1 dirs · get** (5 cross-edges)
- **tests +1 dirs · wav_bytes** (1 cross-edges)
- **tests +1 dirs · _req** (1 cross-edges)
- **tests +1 dirs · monotonic** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-43")
explore(operation:"context", task:"understand tests +1 dirs · pack", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_dope_server.py::TestWavAndFft.test_parse_wav_variants"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
