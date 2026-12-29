---
name: gortex-showtoast
description: "Work in the . · showToast area — 29 symbols across 1 files (77% cohesion)"
---

# . · showToast

29 symbols | 1 files | 77% cohesion

## When to Use

Use this skill when working on files in:
- `spectrogram_player.html`

## Key Files

| File | Symbols |
|------|---------|
| `spectrogram_player.html` | mountDirectoryPicker, exportSource, updateEqBandUI, toggleSpeechHighlightOverlay, originalWavSlice, ... |

## Connected Communities

- **. · runScan** (6 cross-edges)
- **. · decodeAndShow** (3 cross-edges)
- **. · startPlayback** (2 cross-edges)
- **. · block** (2 cross-edges)
- **. · setPlaylistOpen** (2 cross-edges)
- **. · handlePointerEnd** (1 cross-edges)
- **. · cycleChannelMode** (1 cross-edges)
- **. · renderProcessedSegment** (1 cross-edges)
- **. · handleTransportAction** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-20")
explore(operation:"context", task:"understand . · showToast", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
