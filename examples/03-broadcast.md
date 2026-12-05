# Example — a broadcast to every hub

The owner tells hub-alpha: "every repository must pin the formatter version — today". It concerns all hubs, so
it becomes a broadcast.

## 1. Log the order, mint the id, write the broadcast (hub-alpha)
```
python tools/hub.py net next-id REQ     -> REQ-alpha-20260105-03   (row in REQUESTS.md, from: owner, to: all)
python tools/hub.py net next-id BC      -> BC-20260105-01
```
Appended to `BROADCASTS.md` (the shape is in the comment at the top of the file):
```markdown
## BC-20260105-01 — 2026-01-05 13:20Z

- From: owner via hub-alpha
- To: all
- Priority: P1
- Directive: pin the formatter version in every product repository
- Scope / acceptance: lockfile updated, format check green in CI-less local build
- Implements: hub-alpha (shared config); others verify and adapt their repositories
- Board: T-alpha-20260105-04

### ACK
| hub | status | time | evidence (PR/commit) | note |
|-----|--------|------|----------------------|------|
| hub-alpha | ack | 2026-01-05 13:20Z | | |
```
`python tools/hub.py net publish -m "broadcast BC-20260105-01"`.

## 2. Every other hub sees it first on its next sync
```
hub-beta> python tools/hub.py net sync
net: shop-hubs @ 8d41c07 (pulled) | 2 new commit(s)
  5e0a2b4 hub-alpha: request REQ-alpha-20260105-03 [REQUESTS.md]
  8d41c07 hub-alpha: broadcast BC-20260105-01 [BROADCASTS.md]
ACK FIRST: BC-20260105-01 P1 - pin the formatter version in every product repository (python tools/hub.py net ack BC-20260105-01 ack, then act by priority)
```
```
python tools/hub.py net ack BC-20260105-01 ack
```
P1 = next in line after the current task (P0 would interrupt after the current commit). The work goes through
the normal pipeline (INBOX row tagged `net: BC-20260105-01` → Session → QA), then:
```
python tools/hub.py net ack BC-20260105-01 done --evidence "web#88"
```

## 3. Nobody forgets
A hub that was offline sees `ACK FIRST` at its first sync. `python tools/hub.py net stale` lists broadcasts still
without an ACK from a hub after two pull intervals, and the coordinator (if there is one) follows up in the
repository, not in the owner's chat.
