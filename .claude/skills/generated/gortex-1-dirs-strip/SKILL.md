---
name: gortex-1-dirs-strip
description: "Work in the . +1 dirs · strip area — 16 symbols across 4 files (73% cohesion)"
---

# . +1 dirs · strip

16 symbols | 4 files | 73% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `external-call::dep:playwright.sync_api.sync_playwright`
- `tests/test_browser_e2e.py`
- `tests/test_server_playlist_browser.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | strip |
| `external-call::dep:playwright.sync_api.sync_playwright` | playwright.sync_api.sync_playwright |
| `tests/test_browser_e2e.py` | test_live_player_ui_and_playback, TestBrowserE2E, tearDownClass |
| `tests/test_server_playlist_browser.py` | test_server_folder_takes_over_again_after_local_files, row, index, TestServerPlaylist, test_previous_in_shuffle_returns_to_the_track_left_from_the_list, ... |

## Entry Points

- `tests/test_browser_e2e.py::TestBrowserE2E.test_live_player_ui_and_playback`

## Connected Communities

- **tests +1 dirs · append** (2 cross-edges)
- **tests +1 dirs · Path** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-57")
explore(operation:"context", task:"understand . +1 dirs · strip", format:"gcx")
relations(operation:"usages", target:{symbol:"tests/test_browser_e2e.py::TestBrowserE2E.test_live_player_ui_and_playback"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
