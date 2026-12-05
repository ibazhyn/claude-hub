#!/usr/bin/env python3
"""Stand reaper: stop local dev-server stands nobody uses any more. Standard library; psutil optional.

Why: agents start stands (web dev server, API, database) hidden and detached (tools/start-hidden.*), so a
stand does not die with its agent. Left alone, finished stands pile up and hold tens of GB of RAM.

What a stand is: a process the hub's own launcher started - tools/start-hidden.sh / .ps1 record every launch
in tmp/_hub/stands/<pid>.txt (pid, start time, working dir) - plus all its descendants. A record counts only
while a live process has that pid AND a start time within START_SLACK_S of the recorded one, so a reused pid
is never hit. Records are grouped into stands by name: the <name> of <hub>/worktrees/<name> or
<hub>/tmp/<name> that holds the working dir or log, else "pid-<pid>". Names starting with "_" or "." are
hub runtime and never stands.

Never touched: any process that was not recorded by the launcher - the user's own terminals, editors, file
managers, apps and browser, even when their working directory or command line lies inside worktrees/ or
tmp/ (the dry run lists those as "unregistered - never stopped"); any process that descends from a running
Claude Code process (an agent's own shells and background tasks end with their session); this process and
its ancestors. Nothing on disk is deleted except the launcher's own records of processes that are gone.

A stand is KEPT while any of these holds (checked in this order):
  1. lease    tmp/_hub/stand-keep/<name>.keep whose first line is `until=YYYY-MM-DDTHH:MM` in the future
              (written only when the user asked to keep a stand up to look at it);
  2. slot     a live tools/stand_slot.py slot names it (owner name or one of the slot's refs);
  3. grace    its youngest root process is younger than stand_grace_min;
  4. in use   another process holds an open TCP connection to a port the stand listens on (a browser tab,
              curl, a test runner). If connections cannot be read on this machine, the stand is kept;
  5. activity a file in its folder (depth <= 3, skipping node_modules/.git/build caches) or its worktree's git
              index changed within stand_idle_min.
Otherwise the whole process tree is stopped (children first).

Playwright browsers: headless browsers from a Playwright install (chrome-headless-shell, an `ms-playwright`
path or a `playwright_` profile) whose driver process is gone for > 2 min, or that are alive > 90 min, are
stopped too. The user's own browser never matches.

Limits come from tools/hub_resources.py (stand_idle_min, stand_grace_min).

  python tools/stand_reaper.py               dry run: the table of stands and what would happen
  python tools/stand_reaper.py --apply       really stop abandoned stands
  python tools/stand_reaper.py --hook        for SessionStart/Stop hooks: at most every 3 min, starts a hidden
                                             `--apply --quiet` run in the background and returns at once
  python tools/stand_reaper.py --selftest    decision logic on synthetic processes (stops nothing)
Log: tmp/_hub/stand-reaper.log
"""
import argparse
import datetime
import os
import re
import sys
import tempfile
import time

sys.dont_write_bytecode = True
TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
import hub_procs  # noqa: E402

HUB = os.path.dirname(TOOLS)
SKIP_DIRS = {"node_modules", ".git", ".next", ".angular", ".nx", "dist", "build", ".turbo", ".cache",
             "__pycache__", "pgdata", "logs", ".venv", "venv", "target"}
HOOK_EVERY_MIN = 3
BROWSER_ORPHAN_MIN = 2
BROWSER_MAX_MIN = 90
CLAUDE_RE = re.compile(r"(^|[\\/])claude(\.exe)?$|@anthropic-ai[\\/]claude-code|claude-code[\\/]", re.I)


def norm(s):
    return (s or "").replace("\\", "/").lower()


def runtime(hub, *parts):
    return os.path.join(hub, "tmp", "_hub", *parts)


def stand_of(text, hub):
    t = norm(text)
    for area in ("worktrees", "tmp"):
        root = norm(os.path.join(hub, area)).rstrip("/") + "/"
        i = t.find(root)
        if i >= 0:
            m = re.match(r"([^/\s\"']+)", t[i + len(root):])
            if m and not m.group(1).startswith(("_", ".")):
                return m.group(1)
    return None


def is_claude(p):
    return bool(CLAUDE_RE.search(p.get("name") or "")) or bool(CLAUDE_RE.search((p.get("cmdline") or "")[:400]))


def protected_pids(procs, me=None):
    """Pids that descend from a running Claude Code process, plus this process and its ancestors."""
    by = {p["pid"]: p for p in procs}
    kids = hub_procs.children_map(procs)
    out = set()
    for p in procs:
        if is_claude(p):
            out.add(p["pid"])
            out.update(hub_procs.descendants(p["pid"], kids))
    cur = me if me is not None else os.getpid()
    while cur in by and cur not in (0, 1):
        out.add(cur)
        nxt = by[cur]["ppid"]
        if nxt == cur:
            break
        cur = nxt
    return out


START_SLACK_S = 120


def records(hub):
    """The launcher's registry -> [{pid, started, workdir, log, name, file}]; unreadable records are skipped."""
    d = runtime(hub, "stands")
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".txt"):
            continue
        rec = {"file": os.path.join(d, fn)}
        try:
            with open(rec["file"], encoding="utf-8-sig") as fh:
                for line in fh:
                    k, sep, v = line.strip().partition("=")
                    if sep:
                        rec[k.strip()] = v.strip()
            rec["pid"] = int(rec["pid"])
            rec["started"] = float(rec["started"]) if rec.get("started") else None
        except Exception:
            continue
        rec["name"] = (stand_of(rec.get("workdir"), hub) or stand_of(rec.get("log"), hub)
                       or "pid-%d" % rec["pid"])
        out.append(rec)
    return out


def matches(rec, p):
    """The live process is the one the launcher recorded (pid reuse guard)."""
    if not p:
        return False
    if rec.get("started") is None or p.get("started") is None:
        return False
    return abs(p["started"] - rec["started"]) <= START_SLACK_S


def group(procs, hub, protect, recs=None):
    """-> ({name: [proc, ...]}, stale records). Only launcher-recorded roots and their descendants."""
    kids = hub_procs.children_map(procs)
    by = {p["pid"]: p for p in procs}
    stands, stale = {}, []
    for rec in (records(hub) if recs is None else recs):
        p = by.get(rec["pid"])
        if not matches(rec, p):
            stale.append(rec)
            continue
        if p["pid"] in protect:
            continue
        members = stands.setdefault(rec["name"], {})
        members[p["pid"]] = p
        for d in hub_procs.descendants(p["pid"], kids):
            if d in by and d not in protect:
                members.setdefault(d, by[d])
    return {n: list(m.values()) for n, m in stands.items()}, stale


def unregistered(procs, hub, protect, stands):
    """Processes inside worktrees/ or tmp/ that the launcher did not record: shown, never stopped."""
    taken = {p["pid"] for plist in stands.values() for p in plist}
    out = []
    for p in procs:
        if p["pid"] in protect or p["pid"] in taken:
            continue
        name = stand_of(p.get("cwd"), hub) or stand_of(p.get("cmdline"), hub)
        if name:
            out.append((name, p))
    return out


def roots(plist):
    pids = {p["pid"] for p in plist}
    return [p for p in plist if p["ppid"] not in pids]


def lease_until(name, hub):
    try:
        with open(runtime(hub, "stand-keep", name + ".keep"), encoding="utf-8") as fh:
            m = re.match(r"until=(\d{4}-\d\d-\d\dT\d\d:\d\d)", fh.readline().strip())
        return datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M") if m else None
    except Exception:
        return None


def slot_holds(name, slots):
    core = re.sub(r"^wt-", "", name)
    for s in slots:
        owner = norm(s.get("owner"))
        if owner in (name, core) or re.sub(r"^wt-", "", owner) == core:
            return s.get("owner")
        for r in s.get("refs") or []:
            r = norm(r).rstrip("/")
            if r == name or r.endswith("/" + name):
                return s.get("owner")
    return None


def last_activity(name, hub, max_files=6000, extra=()):
    newest, seen = 0.0, 0
    bases = [os.path.join(hub, area, name) for area in ("worktrees", "tmp")]
    bases += [d for d in extra if d and d not in bases]
    for base in bases:
        if not os.path.isdir(base):
            continue
        gitfile = os.path.join(base, ".git")
        if os.path.isfile(gitfile):
            try:
                with open(gitfile, encoding="utf-8") as fh:
                    gd = fh.read().split("gitdir:", 1)[1].strip()
                newest = max(newest, os.path.getmtime(os.path.join(gd, "index")))
            except Exception:
                pass
        for top, dirs, files in os.walk(base):
            depth = os.path.relpath(top, base).count(os.sep)
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(top, d))
                       and depth < 3]
            for f in files:
                seen += 1
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(top, f)))
                except Exception:
                    pass
                if seen > max_files:
                    return newest
    return newest


def in_use(plist, conns):
    """True/False, or None when connections cannot be read."""
    if conns is None:
        return None
    pids = {p["pid"] for p in plist}
    ports = {lp for pid, lp, rp, st in conns if pid in pids and st == "LISTEN" and lp}
    if not ports:
        return False
    return any(st == "ESTABLISHED" and rp in ports and pid not in pids for pid, lp, rp, st in conns)


def decide(name, plist, now, hub, slots, conns, limits, dirs=()):
    """-> (keep, reason)."""
    until = lease_until(name, hub)
    if until and until > datetime.datetime.now():
        return True, "lease until %s" % until.strftime("%Y-%m-%d %H:%M")
    owner = slot_holds(name, slots)
    if owner:
        return True, "slot held by %s" % owner
    starts = [p["started"] for p in roots(plist) if p.get("started")]
    if not starts or now - max(starts) < limits["stand_grace_min"] * 60:
        return True, "startup grace"
    use = in_use(plist, conns)
    if use is None:
        return True, "connections unreadable here - kept"
    if use:
        return True, "connected"
    idle = max(0.0, (now - last_activity(name, hub, extra=dirs)) / 60)
    if idle < limits["stand_idle_min"]:
        return True, "active %.0f min ago" % idle
    return False, "idle %.0f min, no connection, no lease" % min(idle, 99999)


def is_pw_browser(p):
    c = norm(p.get("cmdline"))
    return "chrome-headless-shell" in norm(p.get("name")) or "ms-playwright" in c or "playwright_" in c


def browser_victims(procs, now):
    pids = {p["pid"] for p in procs}
    by = {p["pid"]: p for p in procs}
    out = []
    for p in procs:
        if not is_pw_browser(p) or not p.get("started"):
            continue
        if p["ppid"] in by and is_pw_browser(by[p["ppid"]]):
            continue   # a child of a browser: stopped with its root
        age = (now - p["started"]) / 60
        if (p["ppid"] not in pids and age > BROWSER_ORPHAN_MIN) or age > BROWSER_MAX_MIN:
            out.append((p, "orphaned" if p["ppid"] not in pids else "alive %.0f min" % age))
    return out


def limits_now():
    try:
        import hub_resources
        lim = hub_resources.profile()["limits"]
        return {"stand_idle_min": lim["stand_idle_min"], "stand_grace_min": lim["stand_grace_min"]}
    except Exception:
        return {"stand_idle_min": 5, "stand_grace_min": 10}


def log(hub, text):
    try:
        os.makedirs(runtime(hub), exist_ok=True)
        with open(runtime(hub, "stand-reaper.log"), "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), text))
    except Exception:
        pass


def hook(hub):
    stamp = runtime(hub, "stand-reaper.last")
    try:
        if time.time() - os.path.getmtime(stamp) < HOOK_EVERY_MIN * 60:
            return 0
    except OSError:
        pass
    try:
        os.makedirs(runtime(hub), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(datetime.datetime.now().isoformat(timespec="seconds"))
        hub_procs.spawn_hidden([sys.executable, os.path.abspath(__file__), "--apply", "--quiet"], hub,
                               runtime(hub, "stand-reaper.out"))
    except Exception as e:
        log(hub, "hook spawn failed: %s" % e)
    return 0


def forget(rec):
    """Remove one launcher record file (only files inside tmp/_hub/stands, named <pid>.txt)."""
    f = rec.get("file") or ""
    if os.path.basename(os.path.dirname(f)) == "stands" and re.match(r"^\d+\.txt$", os.path.basename(f)):
        try:
            os.remove(f)
        except OSError:
            pass


def run(apply, quiet, hub=HUB):
    import stand_slot
    procs = hub_procs.processes()
    now = time.time()
    protect = protected_pids(procs)
    recs = records(hub)
    stands, stale = group(procs, hub, protect, recs)
    conns = hub_procs.connections() if stands else []
    slots = stand_slot.held(stand_slot.slot_dir(hub))
    lim = limits_now()
    reaped, rows = [], []
    for name in sorted(stands):
        pids = {p["pid"] for p in stands[name]}
        dirs = [r.get("workdir") for r in recs if r["pid"] in pids and r.get("workdir")]
        keep, why = decide(name, stands[name], now, hub, slots, conns, lim, dirs)
        rows.append("%-6s %-40s %3d proc  %s" % ("keep" if keep else "STOP", name, len(stands[name]), why))
        if not keep and apply:
            hub_procs.kill_tree([p["pid"] for p in roots(stands[name])], procs)
            reaped.append(name)
            log(hub, "stopped %s (%d processes): %s" % (name, len(stands[name]), why))
            for r in recs:
                if r["pid"] in pids:
                    forget(r)
    if apply:
        for r in stale:   # the recorded process is gone (or its pid was reused): drop only the record
            forget(r)
    for name, p in unregistered(procs, hub, protect, stands):
        if not quiet:
            rows.append("%-6s %-40s %3d proc  unregistered (not started by the launcher) - never stopped"
                        % ("skip", "%s pid %d" % (name, p["pid"]), 1))
    for p, why in browser_victims(procs, now):
        rows.append("%-6s %-40s %3d proc  playwright browser, %s" % ("STOP", "pid %d" % p["pid"], 1, why))
        if apply:
            hub_procs.kill_tree([p["pid"]], procs)
            reaped.append("browser %d" % p["pid"])
            log(hub, "stopped playwright browser pid %d: %s" % (p["pid"], why))
    if quiet:
        if reaped:
            print("stand_reaper: stopped %s" % ", ".join(reaped))
    else:
        print("\n".join(rows) if rows else "no hub stands running")
        if not apply and any(r.startswith("STOP") for r in rows):
            print("(dry run - add --apply to stop the STOP rows)")
    return 0


def selftest():
    res = []
    now = time.time()
    with tempfile.TemporaryDirectory() as hub:
        for d in ("worktrees/wt-old", "worktrees/wt-busy", "tmp/qa-new", "tmp/_hub/stand-keep", "tmp/kept"):
            os.makedirs(os.path.join(hub, *d.split("/")))
        old = now - 3600
        for d in ("worktrees/wt-old", "tmp/kept"):
            f = os.path.join(hub, *d.split("/"), "a.txt")
            with open(f, "w") as fh:
                fh.write("x")
            os.utime(f, (old, old))
        with open(os.path.join(hub, "worktrees", "wt-busy", "b.txt"), "w") as fh:
            fh.write("x")
        with open(os.path.join(hub, "tmp", "_hub", "stand-keep", "kept.keep"), "w") as fh:
            fh.write("until=2999-01-01T00:00 user is looking\n")
        W = os.path.join(hub, "worktrees")
        T = os.path.join(hub, "tmp")
        procs = [
            {"pid": 10, "ppid": 1, "name": "claude", "cmdline": "claude", "cwd": "", "started": old},
            {"pid": 11, "ppid": 10, "name": "bash", "cmdline": "bash", "cwd": os.path.join(W, "wt-old"), "started": old},
            {"pid": 20, "ppid": 1, "name": "node", "cmdline": "node serve", "cwd": os.path.join(W, "wt-old"), "started": old},
            {"pid": 21, "ppid": 20, "name": "node", "cmdline": "node worker", "cwd": "", "started": old},
            {"pid": 30, "ppid": 1, "name": "node", "cmdline": "node " + os.path.join(W, "wt-busy", "x.js"), "cwd": "", "started": old},
            {"pid": 40, "ppid": 1, "name": "py", "cmdline": "py api", "cwd": os.path.join(T, "qa-new"), "started": now - 60},
            {"pid": 50, "ppid": 1, "name": "pg", "cmdline": "postgres -D " + os.path.join(T, "kept", "pg"), "cwd": "", "started": old},
            {"pid": 60, "ppid": 1, "name": "node", "cmdline": "node", "cwd": os.path.join(T, "_hub"), "started": old},
            {"pid": 70, "ppid": 1, "name": "chrome", "cmdline": "chrome.exe --profile-directory=Default", "cwd": "", "started": old},
            {"pid": 80, "ppid": 999, "name": "chrome-headless-shell", "cmdline": "x/ms-playwright/chromium", "cwd": "", "started": old},
            {"pid": 81, "ppid": 80, "name": "chrome-headless-shell", "cmdline": "x/ms-playwright/chromium --type=renderer", "cwd": "", "started": old},
            {"pid": 90, "ppid": 1, "name": "node", "cmdline": "node", "cwd": os.path.join(W, "wt-conn"), "started": old},
            # the user's own idle terminal and editor inside a worktree - never registered, never stopped
            {"pid": 100, "ppid": 1, "name": "bash", "cmdline": "-bash", "cwd": os.path.join(W, "wt-old"), "started": old},
            {"pid": 110, "ppid": 1, "name": "code", "cmdline": "code " + os.path.join(W, "wt-old", "a.txt"), "cwd": "", "started": old},
            # pid 120 was recorded long ago and is now reused by an unrelated process
            {"pid": 120, "ppid": 1, "name": "bash", "cmdline": "bash", "cwd": os.path.join(W, "wt-old"), "started": old},
            {"pid": 140, "ppid": 1, "name": "node", "cmdline": "node api", "cwd": "", "started": old},
        ]
        sd = os.path.join(hub, "tmp", "_hub", "stands")
        os.makedirs(sd)
        for pid, wd, log_, started in ((20, os.path.join(W, "wt-old"), "", old), (30, "", os.path.join(W, "wt-busy", "x.log"), old),
                                       (40, os.path.join(T, "qa-new"), "", now - 60), (50, os.path.join(T, "kept"), "", old),
                                       (90, os.path.join(W, "wt-conn"), "", old), (120, os.path.join(W, "wt-old"), "", old - 86400),
                                       (130, os.path.join(W, "wt-old"), "", old), (140, os.path.join(hub, "elsewhere"), "", old)):
            with open(os.path.join(sd, "%d.txt" % pid), "w", encoding="utf-8") as fh:
                fh.write("pid=%d\nstarted=%d\nworkdir=%s\nlog=%s\n" % (pid, started, wd, log_))
        prot = protected_pids(procs, me=-1)
        st, stale = group(procs, hub, prot)
        allp = [p["pid"] for v in st.values() for p in v]
        res.append(("agent shell under a Claude process is protected", 11 in prot and 11 not in allp))
        res.append(("recorded stand + its descendants", sorted(p["pid"] for p in st["wt-old"]) == [20, 21]))
        res.append(("stand named by recorded working dir or log", "wt-busy" in st and "kept" in st))
        res.append(("idle user terminal and editor inside a worktree are NOT selected", 100 not in allp and 110 not in allp))
        res.append(("reused pid and dead pid are stale records, never stopped",
                    120 not in allp and sorted(r["pid"] for r in stale) == [120, 130]))
        res.append(("record outside the hub folders is named pid-<pid>", "pid-140" in st))
        un = [p["pid"] for _, p in unregistered(procs, hub, prot, st)]
        res.append(("unregistered processes are only listed", 100 in un and 110 in un and 120 in un and 20 not in un))
        res.append(("hub runtime (_hub) and user apps are never stands",
                    "_hub" not in st and 60 not in allp and 70 not in allp))
        lim = {"stand_idle_min": 5, "stand_grace_min": 10}
        conns = [(20, 4200, None, "LISTEN"), (90, 4300, None, "LISTEN"), (777, 51000, 4300, "ESTABLISHED"),
                 (21, 51001, 4200, "ESTABLISHED")]
        d = lambda n, slots=(): decide(n, st[n], now, hub, list(slots), conns, lim)
        res.append(("idle stand is stopped (own internal connection ignored)", d("wt-old")[0] is False))
        res.append(("recent file activity keeps it", d("wt-busy") == (True, "active 0 min ago")))
        res.append(("startup grace keeps a young stand", d("qa-new") == (True, "startup grace")))
        res.append(("lease keeps it", d("kept")[1].startswith("lease")))
        res.append(("browser connection keeps it", d("wt-conn") == (True, "connected")))
        res.append(("held slot keeps it (wt- prefix ignored)", d("wt-old", [{"owner": "old", "refs": []}])[0]))
        res.append(("slot ref path keeps it", d("wt-old", [{"owner": "x", "refs": [os.path.join(W, "wt-old")]}])[0]))
        res.append(("unreadable connections keep it", decide("wt-old", st["wt-old"], now, hub, [], None, lim)[0]))
        bv = browser_victims(procs, now)
        res.append(("orphaned playwright browser stopped once (root only), user chrome untouched",
                    [p["pid"] for p, _ in bv] == [80]))
    res.append(("this machine's process list is readable", len(hub_procs.processes()) > 3))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.hook:
        return hook(HUB)
    try:
        return run(a.apply, a.quiet)
    except Exception as e:
        log(HUB, "error: %s" % e)
        print("stand_reaper: %s" % e, file=sys.stderr)
        return 0 if a.quiet else 1


if __name__ == "__main__":
    sys.exit(main())
