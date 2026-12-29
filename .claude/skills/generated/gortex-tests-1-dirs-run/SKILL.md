---
name: gortex-tests-1-dirs-run
description: "Work in the tests +1 dirs · run area — 16 symbols across 9 files (50% cohesion)"
---

# tests +1 dirs · run

16 symbols | 9 files | 50% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `external-call::stdlib:atexit`
- `external-call::stdlib:dope`
- `tests/test_dope_server.py`
- `tests/test_field_server.py`
- `tests/test_field_startup.py`
- `tests/test_frontend_dsp.py`
- `tests/test_server_failures.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | SSLContext, run, ssl |
| `dope.py` | create_temp_ssl_context |
| `external-call::stdlib:atexit` | atexit |
| `external-call::stdlib:dope` | dope |
| `tests/test_dope_server.py` | test_bridge_script_empty_to_nonempty_rescan_in_node |
| `tests/test_field_server.py` | configure_server |
| `tests/test_field_startup.py` | test_latency_follows_the_stages_in_use, TestPitchStageBypass |
| `tests/test_frontend_dsp.py` | test_speech_mask_and_worklets_in_node, TestFrontendDspWithNode, test_export_parity_roi_mask_and_audio_resume_in_node, test_short_roi_dc_zeroing_and_spectral_selection_clearing_in_node |
| `tests/test_server_failures.py` | TestUnknownFormatBadge, test_the_page_shows_no_rate_badge_for_an_unknown_format |

## Connected Communities

- **tests +1 dirs · Path** (6 cross-edges)
- **tests +1 dirs · append** (3 cross-edges)
- **. +1 dirs · socket** (1 cross-edges)
- **tests +1 dirs · _req** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-32")
explore(operation:"context", task:"understand tests +1 dirs · run", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
