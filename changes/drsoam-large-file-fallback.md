---
bump: patch
---

A file over 1 MB is now read instead of reported missing. The contents API inlines
`control-panel/docs/inventory.json` (1,129,493 bytes) as `encoding: "none"` with an
empty `content`, so `fleet_schedules()` raised on an empty string and the console
published `scheduled workflows UNKNOWN` on a file that was there and readable.
`_get_file()` asks for the same file's raw form when it is not inlined, and still
says UNKNOWN when nothing answers - a failed read is not an empty estate.
