---
name: gortex-runscan
description: "Work in the . · runScan area — 27 symbols across 1 files (79% cohesion)"
---

# . · runScan

27 symbols | 1 files | 79% cohesion

## When to Use

Use this skill when working on files in:
- `spectrogram_player.html`

## Key Files

| File | Symbols |
|------|---------|
| `spectrogram_player.html` | paint, columnSpan, setSpecPreview, configureFFTEngine, mp3Chunk, ... |

## Connected Communities

- **. · computeSpeechMask** (3 cross-edges)
- **. · cycleChannelMode** (3 cross-edges)
- **. · read** (3 cross-edges)
- **. · showToast** (3 cross-edges)
- **. · decodeAndShow** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-18")
explore(operation:"context", task:"understand . · runScan", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
