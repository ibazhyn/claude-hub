#!/usr/bin/env python3
"""Status board: one line per work chain, read by a status ("HQ") session for almost no tokens.

Each main session owns ONE file, control/board/<CHAIN>.md, and overwrites it (Write tool) at start, at every
material change (Session landed, QA verdict, waiting for the user, paused, done) and at handoff - the next part
takes over the same file with its own session id. Format (one `key: value` per line):

    chain:   CHECKOUT-FIX                  stable across handoff parts
    session: <session id of the current part>
    title:   🟢 shop-api — checkout fix — part 3
    state:   running | user | done | stalled | paused
    now:     what is happening, <= 90 chars
    next:    exact next step, <= 90 chars
    user:    what the user must do (push / decide / sign in) or -
    updated: YYYY-MM-DD HH:MM               local time

Sessions never message the status session with progress: it reads this board.

  python tools/board.py            compact view (done chains hidden)
  python tools/board.py --all      include done chains
  python tools/board.py --selftest
"""
import datetime as dt
import os
import sys
import tempfile

sys.dont_write_bytecode = True
BOARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "control", "board")
ICON = {"running": "\U0001F7E2", "user": "\U0001F7E1", "done": "✅", "stalled": "\U0001F534",
        "paused": "⏸"}
ORDER = {"user": 0, "stalled": 1, "running": 2, "paused": 3, "done": 4}
STALE_H = 2   # a 'running' line not updated for this long is shown with '?'


def parse(path):
    d = {"chain": os.path.splitext(os.path.basename(path))[0]}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if ":" in line and not line.lstrip().startswith("#"):
                k, v = line.split(":", 1)
                d.setdefault(k.strip().lower(), v.split("  #")[0].strip())
    return d


def age_h(s, now=None):
    try:
        t = dt.datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return None
    return ((now or dt.datetime.now()) - t).total_seconds() / 3600


def render(rows, show_all=False, now=None):
    rows = sorted(rows, key=lambda r: ORDER.get(r.get("state", ""), 9))
    out = []
    for r in rows:
        st = r.get("state", "?")
        if st == "done" and not show_all:
            continue
        a = age_h(r.get("updated", ""), now)
        icon = ICON.get(st, "?")
        if st == "running" and (a is None or a > STALE_H):
            icon += "?"
        ago = "?" if a is None else ("%dm" % int(a * 60) if a < 1 else "%.0fh" % a)
        block = "%s %s (%s) - %s\n   -> %s" % (icon, r["chain"], ago, r.get("now", "-"), r.get("next", "-"))
        if r.get("user", "-") not in ("-", "", "nothing"):
            block += "\n   you: %s" % r["user"]
        if r.get("title"):
            block += "\n   [%s](#%s)" % (r["title"], r.get("session", ""))
        out.append(block)
    return "\n".join(out) if out else "(board is empty)"


def load(board=BOARD):
    try:
        names = sorted(n for n in os.listdir(board) if n.endswith(".md") and n != "README.md")
    except OSError:
        return []
    return [parse(os.path.join(board, n)) for n in names]


def selftest():
    res = []
    with tempfile.TemporaryDirectory() as d:
        now = dt.datetime(2030, 1, 1, 12, 0)
        files = {"A": "state: running\nnow: building\nnext: QA\nupdated: 2030-01-01 11:50\ntitle: t\nsession: s1\n",
                 "B": "state: user\nnow: waiting\nnext: push\nuser: push main\nupdated: 2030-01-01 09:00\n",
                 "C": "state: done\nupdated: 2030-01-01 08:00\n",
                 "D": "state: running\nupdated: 2030-01-01 06:00\n"}
        for k, v in files.items():
            with open(os.path.join(d, k + ".md"), "w", encoding="utf-8") as fh:
                fh.write(v)
        with open(os.path.join(d, "README.md"), "w") as fh:
            fh.write("state: running\n")
        out = render(load(d), now=now)
        res.append(("user-waiting chains first", out.index(" B ") < out.index(" A ")))
        res.append(("done hidden by default, shown with --all", " C " not in out and " C " in render(load(d), True, now)))
        res.append(("stale running line flagged", ICON["running"] + "? D" in out))
        res.append(("what the user must do is shown", "you: push main" in out))
        res.append(("README is not a chain", "README" not in out))
    res.append(("empty board", render([]) == "(board is empty)"))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if "--selftest" in sys.argv:
        return selftest()
    print(render(load(), "--all" in sys.argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
