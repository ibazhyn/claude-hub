# REQUESTS — orders, logged BEFORE work starts

From the owner(s) or the coordinator (or a hub relaying the owner's words). Statuses: `open` / `in-progress` /
`done` / `rejected`. Id: `REQ-<hub>-YYYYMMDD-NN` (`hub.py net next-id REQ`); an order with no hub uses
`owner` or `coord`. Work without a logged order is a violation.

| id | time | from | to hub | summary (verbatim-ish) | status | board id |
|----|------|------|--------|------------------------|--------|----------|
