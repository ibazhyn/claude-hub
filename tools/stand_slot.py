#!/usr/bin/env python3
"""Machine-wide stand slots: at most `max_stands` stands (worker + QA together) up at once.

A "stand" is the set of local servers one agent runs to check its work (web dev server, API, database).
Every agent acquires a slot before starting one and releases it when done; the cap comes from the resource
profile (tools/hub_resources.py -> max_stands; env HUB_MAX_STANDS overrides).

  python tools/stand_slot.py acquire <name> [<stand dir>...]   wait for a free slot, print "SLOT k".
        <name> = the agent's stand name (its folder under tmp/ or worktrees/). Extra arguments name the stand
        folders this holder runs, so tools/stand_reaper.py keeps them while the slot is held. Re-acquiring
        with the same name refreshes the slot (heartbeat) instead of taking a second one.
        --no-wait: print "BUSY" and exit 3 instead of waiting.  Waits at most 90 min, then exits 4.
  python tools/stand_slot.py release <name>
  python tools/stand_slot.py status [--json]
  python tools/stand_slot.py --selftest

A slot older than 120 min without a heartbeat counts as free (its holder died without releasing).
Slots live in tmp/_hub/stand-slots/ (gitignored).
"""
import argparse
import datetime
import json
import os
import sys
import tempfile
import time

sys.dont_write_bytecode = True
TOOLS = os.path.dirname(os.path.abspath(__file__))
HUB = os.path.dirname(TOOLS)
STALE_MIN = 120
WAIT_S = 15
MAX_WAIT_MIN = 90


def slot_dir(hub=None):
    return os.path.join(hub or HUB, "tmp", "_hub", "stand-slots")


def capacity():
    v = os.environ.get("HUB_MAX_STANDS")
    if v and v.isdigit():
        return max(1, int(v))
    try:
        sys.path.insert(0, TOOLS)
        import hub_resources
        return max(1, int(hub_resources.limit("max_stands", 2)))
    except Exception:
        return 2


def _now():
    return datetime.datetime.now()


def read_slots(d):
    """-> {k: data} for slot files that parse."""
    out = {}
    try:
        names = os.listdir(d)
    except Exception:
        return out
    for n in names:
        if n.startswith("slot-") and n.endswith(".json"):
            try:
                with open(os.path.join(d, n), encoding="utf-8") as fh:
                    out[int(n[5:-5])] = json.load(fh)
            except Exception:
                continue
    return out


def live(data, now=None):
    try:
        t = datetime.datetime.fromisoformat(data["since"])
    except Exception:
        return False
    return ((now or _now()) - t).total_seconds() < STALE_MIN * 60


def _write(path, data, exclusive):
    if exclusive:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def try_acquire(name, refs, n, d):
    """-> slot number or None. Never takes a second slot for the same name."""
    os.makedirs(d, exist_ok=True)
    now = _now()
    data = {"owner": name, "since": now.isoformat(timespec="seconds"), "pid": os.getpid(),
            "refs": [os.path.abspath(r) if os.sep in r or "/" in r else r for r in refs]}
    slots = read_slots(d)
    for k, v in slots.items():
        if v.get("owner") == name:
            data["refs"] = sorted(set(data["refs"]) | set(v.get("refs") or []))
            _write(os.path.join(d, "slot-%d.json" % k), data, False)
            return k
    for k in range(1, n + 1):
        p = os.path.join(d, "slot-%d.json" % k)
        cur = slots.get(k)
        if cur is None and not os.path.exists(p):
            try:
                _write(p, data, True)
                return k
            except FileExistsError:
                continue
        if cur is not None and (not cur.get("owner") or not live(cur, now)):
            _write(p, data, False)   # released, or stale (holder died without releasing)
            return k
    return None


def release(name, d):
    freed = []
    for k, v in read_slots(d).items():
        if v.get("owner") == name:
            p = os.path.join(d, "slot-%d.json" % k)
            # Mark free by overwriting: the hub never deletes from a tool an agent may run.
            _write(p, {"owner": None, "since": _now().isoformat(timespec="seconds")}, False)
            freed.append(k)
    return freed


def held(d=None):
    """-> [{slot, owner, since, refs}] of live slots (used by stand_reaper)."""
    d = d or slot_dir()
    now = _now()
    return [dict(v, slot=k) for k, v in sorted(read_slots(d).items()) if v.get("owner") and live(v, now)]


def selftest():
    res = []
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "slots")
        a = try_acquire("wt-a", [], 2, d)
        b = try_acquire("wt-b", ["tmp" + os.sep + "wt-b"], 2, d)
        c = try_acquire("wt-c", [], 2, d)
        res.append(("two slots taken, third refused", a == 1 and b == 2 and c is None))
        res.append(("re-acquire = heartbeat, same slot", try_acquire("wt-a", [], 2, d) == 1))
        res.append(("held lists both with refs", [h["owner"] for h in held(d)] == ["wt-a", "wt-b"]
                    and held(d)[1]["refs"][0].endswith("wt-b")))
        res.append(("release frees the slot", release("wt-a", d) == [1] and try_acquire("wt-c", [], 2, d) == 1))
        old = (_now() - datetime.timedelta(minutes=STALE_MIN + 1)).isoformat(timespec="seconds")
        _write(os.path.join(d, "slot-2.json"), {"owner": "wt-b", "since": old}, False)
        res.append(("stale slot is taken over", try_acquire("wt-d", [], 2, d) == 2))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", choices=("acquire", "release", "status"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("refs", nargs="*")
    ap.add_argument("--no-wait", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    d = slot_dir()
    if a.action == "status" or not a.action:
        n = capacity()
        h = held(d)
        if a.json:
            print(json.dumps({"capacity": n, "held": h}, indent=1))
        else:
            print("stand slots: %d of %d held" % (len(h), n))
            for s in h:
                print("  slot %d  %-30s since %s" % (s["slot"], s["owner"], s["since"]))
        return 0
    if not a.name:
        ap.error("a stand name is required")
    if a.action == "release":
        print("released %s" % (release(a.name, d) or "nothing"))
        return 0
    n = capacity()
    t0 = time.time()
    while True:
        k = try_acquire(a.name, a.refs, n, d)
        if k is not None:
            print("SLOT %d" % k)
            return 0
        if a.no_wait:
            print("BUSY")
            return 3
        if time.time() - t0 > MAX_WAIT_MIN * 60:
            print("no slot after %d min; stop finished stands (stand_reaper.py) and try once more" % MAX_WAIT_MIN)
            return 4
        time.sleep(WAIT_S)


if __name__ == "__main__":
    sys.exit(main())
