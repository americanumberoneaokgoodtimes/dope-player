---
name: gortex-2-dirs
description: "Work in the . +2 dirs area — 23 symbols across 5 files (79% cohesion)"
---

# . +2 dirs

23 symbols | 5 files | 79% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `tests/test_field_browser.py`
- `tests/test_server_page_parity.py`
- `tools/build_assets.py`

## Key Files

| File | Symbols |
|------|---------|
| `` | base64, b64encode, decode, re, sub, ... |
| `dope.py` | _natural_sort_key, text |
| `tests/test_field_browser.py` | test_no_external_resources, TestSelfContained |
| `tests/test_server_page_parity.py` | test_a_placeholder_from_a_host_app_is_left_to_the_host, advance, next_entry, TestNaturalTrackEnd, test_a_track_the_page_can_load_is_loaded_by_the_page |
| `tools/build_assets.py` | main, font_face, family, filename, weight |

## Connected Communities

- **tests +1 dirs · Path** (2 cross-edges)
- **tests +1 dirs · run** (2 cross-edges)
- **. · main** (1 cross-edges)
- **. · _send_json** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-53")
explore(operation:"context", task:"understand . +2 dirs", format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
