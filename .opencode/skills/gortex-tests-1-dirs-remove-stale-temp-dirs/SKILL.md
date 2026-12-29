---
name: gortex-tests-1-dirs-remove-stale-temp-dirs
description: "Work in the tests +1 dirs · remove_stale_temp_dirs area — 14 symbols across 6 files (64% cohesion)"
---

# tests +1 dirs · remove_stale_temp_dirs

14 symbols | 6 files | 64% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `tests/browser_harness.py`
- `tests/test_field_browser.py`
- `tests/test_leaks_bottlenecks.py`
- `tests/test_server_playlist_browser.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | rmtree, getuid, gettempdir, match, shutil, ... |
| `dope.py` | server_close, remove_stale_temp_dirs |
| `tests/browser_harness.py` | stop, close |
| `tests/test_field_browser.py` | tearDownClass |
| `tests/test_leaks_bottlenecks.py` | tearDownClass, stop |
| `tests/test_server_playlist_browser.py` | tearDownClass |

## Connected Communities

- **tests +1 dirs · Path** (2 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-40")
explore(operation:"context", task:"understand tests +1 dirs · remove_stale_temp_dirs", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
