---
name: gortex-1-dirs-web-audio-gain-db
description: "Work in the . +1 dirs · web_audio_gain_db area — 15 symbols across 3 files (69% cohesion)"
---

# . +1 dirs · web_audio_gain_db

15 symbols | 3 files | 69% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `external-call::stdlib:cmath`
- `tests/test_server_page_parity.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | log10, sqrt |
| `external-call::stdlib:cmath` | cmath |
| `tests/test_server_page_parity.py` | q, f0, test_server_eq_has_the_response_the_player_plays, freq, TestServerEq, ... |

## Connected Communities

- **tests +1 dirs · Path** (3 cross-edges)
- **tests +1 dirs · wav_bytes** (3 cross-edges)
- **tests +1 dirs · append** (2 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-56")
explore(operation:"context", task:"understand . +1 dirs · web_audio_gain_db", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
