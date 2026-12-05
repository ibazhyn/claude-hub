#!/usr/bin/env python3
"""Hub disk hygiene: remove idle, merged worktrees and stale stand folders. Dry run by default.

Only the MAIN session runs `--apply` (or the SessionStart/Stop hook through `--hook`); workers and QA never
delete anything beyond what their own procedures name (QA's own temporary worktree).

Scope: direct children of <hub>/worktrees and <hub>/tmp only. Names starting with "_" or "." (tmp/_hub
runtime, .keep files) are never touched. Worktrees a Session keeps outside the hub are never touched.

A child may be removed only when ALL hold:
  * idle: its newest file is older than --days (node_modules, .git, build caches skipped);
  * not live: not named in control/board/*.md or in a goal file changed within --days, no stand lease
    (tmp/_hub/stand-keep/<name>.keep), no held stand slot, no running process whose cwd/command line is in it;
  * a git worktree additionally: HEAD is contained in a base branch of its repository (origin/HEAD, main,
    master, the working/default branch registered in project/REPOSITORIES.md, cleanup.bases in
    control/hub-config.json) or in a local branch (the branch stays, so no commit is lost); no modified
    tracked files - or, with --archive-dirty and idle >= --dirty-days, after `git diff HEAD` was saved to
    tmp/_hub/cleanup-archive/; untracked non-ignored files are copied there first (<= 20 MB, else kept).
Then `git worktree prune` per repository, and `git branch -d`-style removal of the local branch of each
removed worktree when its tip is in a base - never a protected branch (cleanup.protected_branches), never
a checked-out branch, never a remote branch.

Junction/symlink safety: the delete walker never follows a link - links are unlinked, their targets are
untouched (a node_modules junction into a real checkout survives).

  python tools/hub_cleanup.py                     dry run: what would go and why the rest stays
  python tools/hub_cleanup.py --apply [--days 2] [--archive-dirty] [--only NAME ...]
  python tools/hub_cleanup.py --hook              hooks: at most every 6 h starts a hidden
                                                  `--apply --auto` run (idle >= 1 day, dirty >= 7 days archived)
  python tools/hub_cleanup.py --selftest          on a throwaway repository in the system temp folder
Log: tmp/_hub/hub-cleanup.log (one line per run); reports: tmp/_hub/cleanup-reports/ (newest 20 kept).
"""
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
import hub_procs  # noqa: E402

HUB = os.path.dirname(TOOLS)
SKIP_DIRS = {"node_modules", ".git", ".angular", ".nx", ".next", "__pycache__", ".turbo", ".cache", "dist"}
DEFAULT_BASES = ["origin/HEAD", "main", "master", "origin/main", "origin/master"]
DEFAULT_PROTECTED = r"^(main|master|develop|dev|staging|production|prod|release.*|HEAD)$"
HOOK_EVERY_H = 6
LOCK_STALE_H = 2
ARCHIVE_UNTRACKED_MAX = 20 * 1024 * 1024
DIFF_MAX = 5 * 1024 * 1024
REPORTS_KEPT = 20
REPARSE = 0x400


def rt(hub, *p):
    return os.path.join(hub, "tmp", "_hub", *p)


def git(repo, *args, timeout=120):
    kw = {"creationflags": hub_procs.CREATE_NO_WINDOW} if hub_procs.WIN else {}
    try:
        r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, timeout=timeout,
                           errors="replace", **kw)
        return r.returncode, r.stdout.strip()
    except Exception as e:
        return 1, str(e)


def is_link(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE)


def unlink_link(path):
    """Remove a symlink/junction itself, never its target."""
    for fn in ((os.rmdir, os.unlink) if hub_procs.WIN else (os.unlink,)):
        try:
            fn(path)
            return True
        except OSError:
            continue
    return False


def rm_tree(path, errors):
    if is_link(path):
        if not unlink_link(path):
            errors.append("link " + path)
        return
    try:
        entries = list(os.scandir(path))
    except OSError as e:
        errors.append("%s: %s" % (path, e))
        return
    for e in entries:
        if is_link(e.path):
            if not unlink_link(e.path):
                errors.append("link " + e.path)
        elif e.is_dir(follow_symlinks=False):
            rm_tree(e.path, errors)
        else:
            try:
                os.chmod(e.path, stat.S_IWRITE | stat.S_IREAD)
                os.unlink(e.path)
            except OSError as ex:
                errors.append("%s: %s" % (e.path, ex))
    try:
        os.rmdir(path)
    except OSError as ex:
        errors.append("%s: %s" % (path, ex))


def newest_mtime(path, cap=20000):
    try:
        newest = os.lstat(path).st_mtime
    except OSError:
        return 0.0
    if not os.path.isdir(path) or is_link(path):
        return newest
    n = 0
    for top, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not is_link(os.path.join(top, d))]
        for f in files + dirs:
            n += 1
            try:
                newest = max(newest, os.lstat(os.path.join(top, f)).st_mtime)
            except OSError:
                pass
        if n > cap:
            break
    return newest


def config(hub):
    try:
        with open(os.path.join(hub, "control", "hub-config.json"), encoding="utf-8-sig") as fh:
            c = json.load(fh).get("cleanup") or {}
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def registered_branches(hub):
    try:
        import hub as hubmod
        return {r.get(k) for r in hubmod.repositories() for k in ("working_branch", "default_branch") if r.get(k)}
    except Exception:
        return set()


def live_text(hub, days):
    parts = []
    for p in glob.glob(os.path.join(hub, "control", "board", "*.md")):
        parts.append(open(p, encoding="utf-8", errors="replace").read())
    cutoff = time.time() - days * 86400
    for p in glob.glob(os.path.join(hub, "control", "goals", "*.md")):
        if os.path.getmtime(p) >= cutoff:
            parts.append(open(p, encoding="utf-8", errors="replace").read())
    return "\n".join(parts).lower()


def busy_names(hub, procs):
    import stand_reaper
    names = set()
    for p in procs:
        for t in (p.get("cwd"), p.get("cmdline")):
            n = stand_reaper.stand_of(t, hub)
            if n:
                names.add(n)
    return names


def assess(path, hub, a, ctx):
    """-> (removable, reason, plan dict)."""
    name = os.path.basename(path)
    idle_d = (time.time() - newest_mtime(path)) / 86400
    if a.only and name not in a.only:
        return False, "not selected", {}
    if idle_d < a.days:
        return False, "active %.1f d ago" % idle_d, {}
    if re.search(r"(?<![\w-])" + re.escape(name.lower()) + r"(?![\w-])", ctx["live"]):
        return False, "named in a live board/goal file", {}
    if name in ctx["busy"]:
        return False, "a running process uses it", {}
    if os.path.exists(rt(hub, "stand-keep", name + ".keep")):
        return False, "stand lease", {}
    import stand_reaper
    if stand_reaper.slot_holds(name, ctx["slots"]):
        return False, "stand slot held", {}
    gitfile = os.path.join(path, ".git")
    if not os.path.isfile(gitfile):
        if os.path.isdir(gitfile):
            return False, "a full repository (not a worktree) - left alone", {}
        return True, "idle %.1f d, not a git worktree" % idle_d, {}
    rc, common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    rc2, head = git(path, "rev-parse", "HEAD")
    if rc or rc2:
        return False, "git cannot read this worktree", {}
    repo = os.path.dirname(common) if os.path.basename(common) == ".git" else common
    _, branch = git(path, "symbolic-ref", "-q", "--short", "HEAD")
    bases = list(dict.fromkeys(DEFAULT_BASES + sorted(registered_branches(hub)) + list(ctx["cfg"].get("bases") or [])))
    in_base = next((b for b in bases if git(path, "merge-base", "--is-ancestor", head, b)[0] == 0), None)
    _, holders = git(path, "branch", "--format=%(refname:short)", "--contains", head)
    holders = [h for h in holders.splitlines() if h and not h.startswith("(")]
    if not in_base and not holders:
        return False, "HEAD %s is in no base and no branch - kept" % head[:8], {}
    _, dirty = git(path, "status", "--porcelain", "--untracked-files=no")
    plan = {"repo": repo, "branch": branch if in_base else "", "head": head, "diff": False, "untracked": []}
    if dirty:
        if not a.archive_dirty or idle_d < a.dirty_days:
            return False, "modified tracked files (use --archive-dirty after %s d)" % a.dirty_days, {}
        plan["diff"] = True
    _, untracked = git(path, "ls-files", "--others", "--exclude-standard")
    files = [f for f in untracked.splitlines() if f]
    size = sum(os.path.getsize(os.path.join(path, f)) for f in files if os.path.isfile(os.path.join(path, f)))
    if size > ARCHIVE_UNTRACKED_MAX:
        return False, "untracked files over 20 MB - kept", {}
    plan["untracked"] = files
    why = "idle %.1f d, HEAD in %s" % (idle_d, in_base or "branch " + holders[0])
    return True, why + (", dirty diff archived" if plan["diff"] else ""), plan


def archive(path, plan, hub, stamp):
    name = os.path.basename(path)
    dest = rt(hub, "cleanup-archive", "%s-%s" % (stamp, name))
    if plan.get("diff") or plan.get("untracked"):
        os.makedirs(dest, exist_ok=True)
    if plan.get("diff"):
        _, d = git(path, "diff", "HEAD")
        with open(os.path.join(dest, "tracked.diff"), "w", encoding="utf-8") as fh:
            fh.write(d[:DIFF_MAX])
    for f in plan.get("untracked") or []:
        src = os.path.join(path, f)
        if os.path.isfile(src) and not is_link(src):
            os.makedirs(os.path.dirname(os.path.join(dest, "untracked", f)), exist_ok=True)
            shutil.copy2(src, os.path.join(dest, "untracked", f))


def protected_re(cfg):
    try:
        return re.compile(cfg.get("protected_branches") or DEFAULT_PROTECTED)
    except re.error:
        return re.compile(DEFAULT_PROTECTED)


def drop_branch(repo, branch, head, cfg, out):
    if not branch or protected_re(cfg).match(branch):
        return
    _, wl = git(repo, "worktree", "list", "--porcelain")
    if ("branch refs/heads/" + branch) in wl.splitlines():
        return   # still checked out somewhere
    rc, tip = git(repo, "rev-parse", "refs/heads/" + branch)
    if rc or tip != head:
        return   # moved since we looked
    if git(repo, "update-ref", "-d", "refs/heads/" + branch, tip)[0] == 0:
        out.append("branch %s (%s) in %s" % (branch, tip[:8], repo))


def log(hub, text):
    try:
        os.makedirs(rt(hub), exist_ok=True)
        with open(rt(hub, "hub-cleanup.log"), "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), text))
    except Exception:
        pass


def run(a, hub=HUB):
    import stand_slot
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    procs = hub_procs.processes()
    ctx = {"live": live_text(hub, a.days), "busy": busy_names(hub, procs), "cfg": config(hub),
           "slots": stand_slot.held(stand_slot.slot_dir(hub))}
    rows, removed, errors, branches, repos = [], [], [], [], set()
    freed = 0
    for area in ("worktrees", "tmp"):
        base = os.path.join(hub, area)
        if not os.path.isdir(base):
            continue
        for e in sorted(os.scandir(base), key=lambda x: x.name):
            if e.name.startswith(("_", ".")) or e.name in ("README.md",):
                continue
            ok, why, plan = assess(e.path, hub, a, ctx)
            rows.append("%-6s %s/%s  %s" % ("REMOVE" if ok else "keep", area, e.name, why))
            if not ok or not a.apply:
                continue
            size = sum(os.path.getsize(os.path.join(t, f)) for t, _, fs in os.walk(e.path) for f in fs
                       if not is_link(os.path.join(t, f)) and os.path.isfile(os.path.join(t, f)))
            try:
                archive(e.path, plan, hub, stamp)
            except Exception as ex:
                rows[-1] = "keep   %s/%s  archive failed (%s)" % (area, e.name, ex)
                continue
            errs = []
            rm_tree(e.path, errs)
            errors += errs
            if not os.path.exists(e.path):
                removed.append("%s/%s" % (area, e.name))
                freed += size
                if plan.get("repo"):
                    repos.add(plan["repo"])
                    git(plan["repo"], "worktree", "prune")
                    drop_branch(plan["repo"], plan.get("branch"), plan.get("head"), ctx["cfg"], branches)
    report = rows + ["", "removed: %d, freed %.1f GB" % (len(removed), freed / 1024 ** 3)] + \
        ["branch removed: " + b for b in branches] + ["error: " + x for x in errors[:50]]
    if a.apply:
        os.makedirs(rt(hub, "cleanup-reports"), exist_ok=True)
        with open(rt(hub, "cleanup-reports", stamp + ".txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(report) + "\n")
        for old in sorted(glob.glob(rt(hub, "cleanup-reports", "*.txt")))[:-REPORTS_KEPT]:
            os.unlink(old)
        log(hub, "%s removed %d, freed %.1f GB, %d branches, %d errors" % (
            "auto" if a.auto else "manual", len(removed), freed / 1024 ** 3, len(branches), len(errors)))
    if not a.quiet:
        print("\n".join(report if rows else ["nothing under worktrees/ or tmp/"]))
        if not a.apply and any(r.startswith("REMOVE") for r in rows):
            print("(dry run - add --apply to remove the REMOVE rows)")
    return 0


def take_lock(hub):
    p = rt(hub, "hub-cleanup.lock")
    os.makedirs(rt(hub), exist_ok=True)
    try:
        if time.time() - os.path.getmtime(p) > LOCK_STALE_H * 3600:
            os.unlink(p)
    except OSError:
        pass
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return p
    except OSError:
        return None


def hook(hub):
    stamp = rt(hub, "hub-cleanup.last")
    try:
        if time.time() - os.path.getmtime(stamp) < HOOK_EVERY_H * 3600:
            return 0
    except OSError:
        pass
    try:
        os.makedirs(rt(hub), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(datetime.datetime.now().isoformat(timespec="seconds"))
        hub_procs.spawn_hidden([sys.executable, os.path.abspath(__file__), "--apply", "--auto", "--quiet"], hub,
                               rt(hub, "hub-cleanup.out"))
    except Exception as e:
        log(hub, "hook spawn failed: %s" % e)
    return 0


def selftest():
    res = []
    with tempfile.TemporaryDirectory() as tmp:
        hub = os.path.join(tmp, "hub")
        repo = os.path.join(tmp, "repo")
        outside = os.path.join(tmp, "outside")
        for d in (os.path.join(hub, "worktrees"), os.path.join(hub, "tmp", "_hub"), os.path.join(hub, "control",
                  "board"), repo, outside):
            os.makedirs(d)
        with open(os.path.join(outside, "precious.txt"), "w") as fh:
            fh.write("keep me")
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "test@example.invalid")
        git(repo, "config", "user.name", "test")
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("a")
        git(repo, "add", "a.txt")
        git(repo, "commit", "-q", "-m", "init")
        W = os.path.join(hub, "worktrees")
        git(repo, "worktree", "add", "-q", "--detach", os.path.join(W, "qa-merged"), "main")
        git(repo, "worktree", "add", "-q", "-b", "wt-feature", os.path.join(W, "wt-feature"), "main")
        with open(os.path.join(W, "wt-feature", "b.txt"), "w") as fh:
            fh.write("b")
        git(os.path.join(W, "wt-feature"), "add", "b.txt")
        git(os.path.join(W, "wt-feature"), "commit", "-q", "-m", "feature")
        git(repo, "worktree", "add", "-q", "--detach", os.path.join(W, "qa-dirty"), "main")
        with open(os.path.join(W, "qa-dirty", "a.txt"), "w") as fh:
            fh.write("changed")
        git(repo, "worktree", "add", "-q", "--detach", os.path.join(W, "qa-live"), "main")
        with open(os.path.join(hub, "control", "board", "X.md"), "w") as fh:
            fh.write("now: QA in qa-live\n")
        stale = os.path.join(hub, "tmp", "stale-stand")
        os.makedirs(os.path.join(stale, "logs"))
        with open(os.path.join(stale, "logs", "web.log"), "w") as fh:
            fh.write("x")
        link = os.path.join(stale, "node_modules")
        if hub_procs.WIN:
            hub_procs.run(["cmd", "/c", "mklink", "/J", link, outside])
        else:
            os.symlink(outside, link)
        os.makedirs(os.path.join(hub, "tmp", "fresh-stand"))
        with open(os.path.join(hub, "tmp", "fresh-stand", "f.txt"), "w") as fh:
            fh.write("new")
        old = time.time() - 5 * 86400
        for top in (W, stale):
            for t, ds, fs in os.walk(top, topdown=False):
                for f in fs + ds + ([""] if t == top else []):
                    p = os.path.join(t, f) if f else t
                    try:
                        os.utime(p, (old, old), follow_symlinks=False)
                    except (OSError, NotImplementedError):
                        try:
                            os.utime(p, (old, old))
                        except OSError:
                            pass
        res.append(("test link created", is_link(link)))
        ns = argparse.Namespace(apply=True, days=2, dirty_days=7, archive_dirty=False, only=None, auto=False,
                                quiet=True)
        run(ns, hub)
        ex = lambda *p: os.path.exists(os.path.join(hub, *p))
        res.append(("merged idle QA worktree removed", not ex("worktrees", "qa-merged")))
        res.append(("idle worktree on a branch removed, unmerged branch kept",
                    not ex("worktrees", "wt-feature") and git(repo, "rev-parse", "--verify", "wt-feature")[0] == 0))
        res.append(("dirty worktree kept without --archive-dirty", ex("worktrees", "qa-dirty")))
        res.append(("worktree named on the board kept", ex("worktrees", "qa-live")))
        res.append(("stale stand folder removed", not ex("tmp", "stale-stand")))
        res.append(("junction/symlink target untouched", os.path.isfile(os.path.join(outside, "precious.txt"))))
        res.append(("fresh folder and _hub runtime kept", ex("tmp", "fresh-stand") and ex("tmp", "_hub")))
        _, wl = git(repo, "worktree", "list", "--porcelain")
        res.append(("git worktree prune ran", "qa-merged" not in wl))
        ns.archive_dirty = True
        ns.dirty_days = 1
        run(ns, hub)
        arch = glob.glob(rt(hub, "cleanup-archive", "*qa-dirty", "tracked.diff"))
        res.append(("dirty worktree removed only after its diff was archived",
                    not ex("worktrees", "qa-dirty") and arch and "changed" in open(arch[0]).read()))
        res.append(("main checkout untouched", os.path.isfile(os.path.join(repo, "a.txt"))))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=float, default=2.0)
    ap.add_argument("--dirty-days", type=float, default=7.0)
    ap.add_argument("--archive-dirty", action="store_true")
    ap.add_argument("--only", nargs="+")
    ap.add_argument("--auto", action="store_true", help="hook mode: idle >= 1 day, dirty archived after 7 days")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.hook:
        return hook(HUB)
    if a.auto:
        a.days, a.archive_dirty = 1.0, True
    import stand_reaper
    if a.apply:
        stand_reaper.run(True, True)   # stop idle stands first, so their folders can go
        lock = take_lock(HUB)
        if not lock:
            print("another cleanup run holds tmp/_hub/hub-cleanup.lock")
            return 0
        try:
            return run(a)
        finally:
            try:
                os.unlink(lock)
            except OSError:
                pass
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
