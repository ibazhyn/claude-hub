# BROADCASTS — directives to all hubs

Posted by the coordinator, or by a hub on the owner's request (`requested by <owner> via <hub>`). Id
`BC-YYYYMMDD-NN` is global (`hub.py net next-id BC`). Every addressed hub ACKs with
`hub.py net ack <BC-id> ack|in-progress|done|declined`. P0 interrupts a hub after its current commit; P1 goes
next; P2 follows PRIORITIES.md. A hub that was offline catches up on every pending broadcast at its first pull.

<!-- Copy this shape for a new broadcast (below this comment, newest last):

## BC-YYYYMMDD-NN — YYYY-MM-DD HH:MMZ

- From: <owner|coord> via <hub>
- To: all | hub-alpha, hub-beta
- Priority: P0 | P1 | P2
- Directive: the instruction, verbatim-ish, no secrets
- Scope / acceptance: what "done" means
- Implements: <hub or unclaimed>  (who changes shared code; the others verify/adapt)
- Board: T-... | —

### ACK
| hub | status | time | evidence (PR/commit) | note |
|-----|--------|------|----------------------|------|
-->
