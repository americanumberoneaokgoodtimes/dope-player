---
name: gortex-tests-open
description: "Work in the tests · open area — 15 symbols across 1 files (64% cohesion)"
---

# tests · open

15 symbols | 1 files | 64% cohesion

## When to Use

Use this skill when working on files in:
- `tests/test_leaks_bottlenecks.py`

## Key Files

| File | Symbols |
|------|---------|
| `tests/test_leaks_bottlenecks.py` | init_script, test_a_paused_player_stops_redrawing_every_frame, test_a_large_mp3_picked_in_the_page_gets_its_whole_spectrogram, test_a_large_mp3_redraws_on_channel_mode_change, blob, ... |

## Entry Points

- `tests/test_leaks_bottlenecks.py::TestPageWork.test_scrubbing_is_heard_without_chopping`
- `tests/test_leaks_bottlenecks.py::TestPageWork.test_a_large_mp3_redraws_on_channel_mode_change`
- `tests/test_leaks_bottlenecks.py::TestPageWork.test_a_large_mp3_picked_in_the_page_gets_its_whole_spectrogram`
- `tests/test_leaks_bottlenecks.py::TestPageWork.test_pausing_during_a_scrub_stops_the_sound`
- `tests/test_leaks_bottlenecks.py::TestPageWork.test_seeking_and_pausing_do_not_click`

## Connected Communities

- **tests +1 dirs · wav_bytes** (8 cross-edges)
- **tests +1 dirs · pack** (2 cross-edges)
- **tests +1 dirs · monotonic** (2 cross-edges)
- **tests +1 dirs · run** (2 cross-edges)
- **. +1 dirs · strip** (1 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-50")
explore(operation:"context", task:"understand tests · open", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_leaks_bottlenecks.py::TestPageWork.test_scrubbing_is_heard_without_chopping"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
