---
name: gortex-startplayback
description: "Work in the . · startPlayback area — 36 symbols across 1 files (73% cohesion)"
---

# . · startPlayback

36 symbols | 1 files | 73% cohesion

## When to Use

Use this skill when working on files in:
- `spectrogram_player.html`

## Key Files

| File | Symbols |
|------|---------|
| `spectrogram_player.html` | handleNaturalTrackEnd, scrubTo, getActiveSpectralSelection, ensureAudioGraph, getPipelineLatencySec, ... |

## Entry Points

- `spectrogram_player.html#script:1195::bindScrubber`

## Connected Communities

- **. · decodeAndShow** (9 cross-edges)
- **. · handleTransportAction** (5 cross-edges)
- **. · cycleChannelMode** (5 cross-edges)
- **. · runScan** (4 cross-edges)
- **. · showToast** (3 cross-edges)
- **. · handlePointerEnd** (3 cross-edges)
- **. · drawSelectionBox** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-21")
explore(operation:"context", task:"understand . · startPlayback", format:"gcx")
relations(operation:"usages", target:{symbol:"spectrogram_player.html#script:1195::bindScrubber"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
