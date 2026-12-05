# Example — a network task becomes local Sessions

Two hubs share the board `shop-hubs`: `hub-alpha` (desktop) and `hub-beta` (laptop). The owner wants the cart
rounding fixed. Everything below is what the hubs run; nobody waits for a human.

## 1. The owner's order is logged, the task is created (hub-alpha, on the owner's words)
```
python tools/hub.py net next-id REQ                    -> REQ-alpha-20260105-01
python tools/hub.py net add-task "Fix cart total rounding" --goal L2 --areas "src/cart/**"
                                                       -> added T-alpha-20260105-02 (todo) - pushed
```
REQUESTS.md gets a row (`owner → hub-alpha`, "cart totals must round to the cent", `open`, `T-alpha-20260105-02`)
and is published: `python tools/hub.py net publish -m "request REQ-alpha-20260105-01"`.

## 2. Both hubs want it — the first pushed claim wins
```
hub-alpha> python tools/hub.py net claim T-alpha-20260105-02 --branch alpha/cart-rounding
claimed T-alpha-20260105-02 as hub-alpha - pushed 3f2c9a1. Next: an INBOX row tagged `net: T-alpha-20260105-02` ...

hub-beta>  python tools/hub.py net claim T-alpha-20260105-02
net claim: T-alpha-20260105-02 is already claimed by hub-alpha (status claimed, updated 2026-01-05 14:20Z).
The first pushed claim wins - pick another row (python tools/hub.py net status).
```

## 3. Intake in hub-alpha — the normal pipeline
`control/INBOX.md` gets the row verbatim, tagged `net: T-alpha-20260105-02`. `hub-intake` writes Session
`W004-S001` (one distinct problem → one Session) for the `shop-api` repository; a fresh worker fixes it in its
worktree, commits locally (`fix(cart): totals round half up to the cent` — no hub or network ids in the product
commit), a fresh QA passes it.

## 4. Key events go to the board, nothing else
```
python tools/hub.py net release T-alpha-20260105-02 in-progress --build green   # after the product commit
python tools/hub.py net release T-alpha-20260105-02 PR --pr shop-api#41         # PR opened
```
`hubs/hub-alpha.md` (PLAN step 2 → done, Next) and `journal/hub-alpha/2026-01-05.md` are edited and published
with the PR step: `python tools/hub.py net publish -m "T-alpha-20260105-02 PR open, QA PASS"`.

## 5. Peer review and merge
hub-beta's next `net sync` shows the PR in the delta; it reads the diff, finds a missing test for negative
totals, writes `REV-beta-20260105-01` (Status `open`) and publishes. hub-alpha's next sync prints
`review to you: REV-beta-20260105-01`; a repair Session adds the test, the review gets `Response: fixed`. The PR
reaches the top of `## MERGE-QUEUE`, is rebased on fresh main, the gate re-runs, it merges; the live check on a
fixed sample passes → `net release T-alpha-20260105-02 merged`, the request becomes `done`.

## 6. If hub-alpha had gone silent
After 24 h without a pushed change on the claim, any hub sees it in `python tools/hub.py net stale` and can run
`python tools/hub.py net takeover T-alpha-20260105-02 --note "limit reached on alpha"` — the takeover note to
hub-alpha is part of the same push; work continues from the pushed WIP branch.
