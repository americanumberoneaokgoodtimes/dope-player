---
name: gortex-send-json
description: "Work in the . · _send_json area — 106 symbols across 3 files (82% cohesion)"
---

# . · _send_json

106 symbols | 3 files | 82% cohesion

## When to Use

Use this skill when working on files in:
- ``
- `dope.py`
- `external-call::stdlib:mimetypes`

## Key Files

| File | Symbols |
|------|---------|
| `` | isfinite, startswith, pop, ipaddress, compare_digest, ... |
| `dope.py` | payload, _route, file_path, host_header, _client_left, ... |
| `external-call::stdlib:mimetypes` | mimetypes |

## Entry Points

- `dope.py::PlayerRequestHandler.do_POST`

## Connected Communities

- **tests +1 dirs · append** (8 cross-edges)
- **tests +1 dirs · Path** (6 cross-edges)
- **. +1 dirs · strip** (5 cross-edges)
- **tests +1 dirs · pack** (3 cross-edges)
- **tests +1 dirs · monotonic** (3 cross-edges)
- **. · transcoded_wav** (2 cross-edges)
- **. +2 dirs** (2 cross-edges)
- **. +1 dirs · _decode_pcm_bytes_to_mono** (2 cross-edges)
- **tests +1 dirs · remove_stale_temp_dirs** (1 cross-edges)
- **. · _sha256_file** (1 cross-edges)
- **. +1 dirs · page** (1 cross-edges)
- **tests +1 dirs · _req** (1 cross-edges)

## How to Explore

```
analyze(operation:"communities", id:"community-0")
explore(operation:"context", task:"understand . · _send_json", format:"gcx")
relations(operation:"usages", target:{symbol:"dope.py::PlayerRequestHandler.do_POST"}, format:"gcx")
```

_`format: "gcx"` returns the [GCX1 compact wire format](../../docs/wire-format.md) — round-trippable, ~27% fewer tokens than JSON. Drop it for JSON output; agents using `@gortex/wire` or the Go `github.com/gortexhq/gcx-go` package decode either._
