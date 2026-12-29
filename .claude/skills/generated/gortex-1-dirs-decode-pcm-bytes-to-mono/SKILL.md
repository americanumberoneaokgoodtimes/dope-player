---
name: gortex-1-dirs-decode-pcm-bytes-to-mono
description: "Work in the . +1 dirs · _decode_pcm_bytes_to_mono area — 50 symbols across 5 files (79% cohesion)"
---

# . +1 dirs · _decode_pcm_bytes_to_mono

50 symbols | 5 files | 79% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `external-call::stdlib:numpy`
- `tests/test_dope_server.py`
- `tests/test_field_server.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | upper, log2, cos, fullmatch |
| `dope.py` | _decode_pcm_bytes_to_mono, tbl, ch_mode, start, _effective_channel_mode, ... |
| `external-call::stdlib:numpy` | numpy |
| `tests/test_dope_server.py` | test_decode_pcm_channel_modes_and_24bit, TestWavAndFft, v, test_fft_0dbfs_calibration_and_dc_rejection, _pack24 |
| `tests/test_field_server.py` | channel_mode, test_every_short_burst_is_visible, _overview, path, TestOverviewCoverage, ... |

## Entry Points

- `tests/test_field_server.py::TestOverviewCoverage.test_every_short_burst_is_visible`
- `tests/test_dope_server.py::TestWavAndFft.test_decode_pcm_channel_modes_and_24bit`

## Connected Communities

- **tests +1 dirs · append** (7 cross-edges)
- **. +1 dirs · get** (6 cross-edges)
- **tests +1 dirs · Path** (6 cross-edges)
- **tests +1 dirs · run** (2 cross-edges)
- **tests +1 dirs · wav_bytes** (2 cross-edges)
- **. +1 dirs · web_audio_gain_db** (1 cross-edges)
- **. +1 dirs · strip** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-7")
explore(operation:"context", task:"understand . +1 dirs · _decode_pcm_bytes_to_mono", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_field_server.py::TestOverviewCoverage.test_every_short_burst_is_visible"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
