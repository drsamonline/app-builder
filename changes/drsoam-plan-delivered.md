---
bump: patch
---

`plan_block()` now reads the queue's own accounting instead of matching names.

It reconciled the idea list against live repository names and nothing else, so an
idea built *into* another app, shipped inside an existing product, shipped as a
utility, or folded as a duplicate had no repository of its own and scored as
unbuilt. The dashboard card read "30 / 153" while `forge/QUEUE/PLAN.json` reported
37 of 37 builds done and **0 remaining** — every idea delivered, and the page told
the owner 123 were outstanding.

`plan.json` now carries one row per idea with the state it reached (`built-app`,
`merged`, `absorbed`, `shipped-repo`, `utility`, `duplicate`) and a `delivery`
block summing them. The block is the verdict: `delivered`, `remaining`, and the
breakdown. Name matching survives as `name_matched` — a cross-check that an idea
claiming its own repository has one — and is never the headline. A `plan.json`
without a `delivery` block still works: the old name match is the fallback.
