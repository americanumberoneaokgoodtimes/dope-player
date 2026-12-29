---
name: gortex-decodeandshow
description: "Work in the . · decodeAndShow area — 42 symbols across 1 files (75% cohesion)"
---

# . · decodeAndShow

42 symbols | 1 files | 75% cohesion

## When to Use

Use this skill when working on files in:
- `spectrogram_player.html`

## Key Files

| File | Symbols |
|------|---------|
| `spectrogram_player.html` | mediaDuration, tag, applyViewportZoomPan, applyLoadedBuffer, tag, ... |

## Entry Points

- `spectrogram_player.html#script:1195::synthesizeDemoTrack`

## Connected Communities

- **. · startPlayback** (11 cross-edges)
- **. · runScan** (10 cross-edges)
- **. · showToast** (7 cross-edges)
- **. · cycleChannelMode** (5 cross-edges)
- **. · handlePointerEnd** (5 cross-edges)
- **. · handleTransportAction** (3 cross-edges)
- **. · setPlaylistOpen** (2 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-15")
explore(operation:"context", task:"understand . · decodeAndShow", format:"gcx")
relations(operation:"usages", target:{symbol:"spectrogram_player.html#script:1195::synthesizeDemoTrack"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
