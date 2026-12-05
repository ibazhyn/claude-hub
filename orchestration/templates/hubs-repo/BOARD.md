# BOARD

One table. Statuses: `todo` / `claimed` / `in-progress` / `PR` / `merged` / `blocked`. `areas / files` and
`build` are mandatory: they show overlaps and red WIP. Change rows with `python tools/hub.py net add-task |
claim | release | takeover`; one row = one task; never rewrite another hub's row. Closed rows move to
`archive/board-YYYY-Www.md` weekly. A row whose owner wrote `[no-takeover]` in it is never taken over.

| id | task | goal | owner hub | status | product branch / PR | areas / files | build | updated |
|----|------|------|-----------|--------|---------------------|---------------|-------|---------|

## MERGE-QUEUE
Ordered; only the hub owning the top line merges, one at a time (PROTOCOL.md § Merge).

## WIP flags
Red WIP branches: never merged, never used as a base, until their owner (or whoever took over) makes them green.
