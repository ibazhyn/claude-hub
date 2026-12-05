#!/usr/bin/env python3
"""Hub Network ("hub of hubs") - the `net` command group of tools/hub.py. Standard library only; Python 3.8+.

Several Claude Hubs coordinate through one private git repository (the coordination board, `<project>-hubs`):
a BOARD of tasks and claims, REQUESTS, BROADCASTS with ACK tables, REVIEWS, per-hub status files, a journal
and messages. Protocol: orchestration/07_HUB_OF_HUBS.md. Contract: CLAUDE.md §16. Off unless
control/hub-config.json -> network.enabled is true; a hub without the network behaves exactly as before.

  python tools/hub.py net init --project <slug> [--hub-name <name>] [--remote <url>] [--owner <gh-owner>]
                               [--dest <path>] [--role hub|coordinator] [--schedule]
        create the private board repository (through `gh`, or use --remote for an existing empty or seeded
        repository on any host), clone it next to the hub, seed the template, register this hub, push.
  python tools/hub.py net join <url|owner/repo|path> [--hub-name <name>] [--dest <path>] [--schedule]
        the same for the second and every further hub: clone, seed only missing files, register, push.
        --hub-name defaults to a slug of this computer's name (unique per machine); a taken name is refused.
        A repository URL with embedded credentials (https://user:token@...) is refused, never stored.
  python tools/hub.py net sync [--quiet]      pull (as a script, never by the model) + compact delta
  python tools/hub.py net status [--brief]    pending ACKs, reviews to me, my claims, queue position, pull age
                                              (--brief with the network off: one "net: off" line, exit 0)
  python tools/hub.py net add-task "<title>" --goal L# --areas "<globs>"   a BOARD row (todo)
  python tools/hub.py net claim <T-id> [--branch <b>] [--areas <globs>]    atomic; the first pushed claim wins
  python tools/hub.py net release <T-id> <status> [--pr <ref>] [--build green|red] [--branch <b>]
  python tools/hub.py net takeover <T-id> [--note <text>]                 only when the claim is stale
  python tools/hub.py net ack <BC-id> <status> [--evidence <ref>] [--note <text>]
  python tools/hub.py net publish -m "<message>"   commit + push the board files you edited (key events)
  python tools/hub.py net next-id T|REQ|REV|IDEA|Q|BC|IN [--to <hub|all>] [--slug <word>] [--peek]
  python tools/hub.py net stale               everything past the network.stall thresholds
  python tools/hub.py net lint [--staged|--rev <rev>]   secret lint of the board (never prints values)
  python tools/hub.py net doctor [--full]     PASS/FAIL checklist of the setup (orchestration/07 § Setup check)
  python tools/hub.py net schedule --print|--install [--platform windows|macos|linux|all]   hourly pull

Every write to the board is a short commit on top of the freshly fetched main, pushed without force; a
rejected push is retried on the new main. Nothing here deletes, resets or force-pushes, and nothing prints
an environment value or a matched secret. `--now <ISO>` (before the subcommand) fixes the clock for tests.
"""
import datetime
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile

HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(HUB, "orchestration", "templates", "hubs-repo")
PROTOCOL_SRC = os.path.join(HUB, "orchestration", "07_HUB_OF_HUBS.md")
CONFIG = os.path.join(HUB, "control", "hub-config.json")
NET_DIR = os.path.join(HUB, "control", "network")
CURSOR = os.path.join(NET_DIR, "cursor.json")
IDS_LOG = os.path.join(NET_DIR, "ids.log")
REPOS_MD = os.path.join(HUB, "project", "REPOSITORIES.md")
GUARD = os.path.join(HUB, ".claude", "hooks", "safety_guard.py")

RESERVED = ("coordinator", "coord", "owner", "all", "template", "hub", "hubs")
SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
BOARD_STATUSES = ("todo", "claimed", "in-progress", "PR", "merged", "blocked")
ACK_STATUSES = ("pending", "ack", "in-progress", "done", "declined")
ID_KINDS = ("T", "REQ", "REV", "IDEA", "Q", "BC", "IN")
EMPTY = ("", "-", "—", "–", "none", "n/a")
REQUIRED_FILES = ("README.md", "PROTOCOL.md", "CHEATSHEET.md", "BOARD.md", "REQUESTS.md", "BROADCASTS.md",
                  "REVIEWS.md", "PROBLEMS.md", "GOALS.md", "PRIORITIES.md", "DAILY.md", "hubs/_TEMPLATE.md",
                  "control/INBOX/_TEMPLATE.md", "strategy/DECISIONS.md", "strategy/OPEN-QUESTIONS.md",
                  "scripts/secret-lint.sh", "scripts/secret_lint.py")
MAX_FILE_BYTES = 512 * 1024
HOOK_MARK = "claude-hub net secret lint"

DEFAULT_NETWORK = {
    "enabled": False,
    "project": None,
    "hub_name": None,
    "hub_code": None,
    "role": "hub",
    "repo": {"remote": None, "local_path": None, "branch": "main"},
    "pull_interval_min": 60,
    "stall": {"claim_hours": 24, "pr_hours": 48, "review_hours": 12, "coordinator_hours": 24,
              "hub_silent_min": 120},
    "merge": {"windows_local": [], "timezone": "UTC", "max_prod_deploys_per_day": None, "min_merge_gap_min": 6,
              "gate": ["qa_pass", "local_build_green"], "post_window_verify": True},
    "coordinator_scan_hours": 2,
}

NOW = None  # epoch seconds when --now is given


class NetError(Exception):
    """A refusal or failure with a message for the user; exit code 2 (1 for lint/doctor findings)."""


# ----------------------------------------------------------------------------------------------- basics

def now():
    return NOW if NOW is not None else datetime.datetime.now(datetime.timezone.utc).timestamp()


def stamp(ts=None):
    """Board time: `YYYY-MM-DD HH:MMZ` (UTC), sortable and parseable."""
    t = datetime.datetime.fromtimestamp(now() if ts is None else ts, datetime.timezone.utc)
    return t.strftime("%Y-%m-%d %H:%MZ")


def today(fmt="%Y-%m-%d"):
    return datetime.datetime.fromtimestamp(now(), datetime.timezone.utc).strftime(fmt)


def parse_time(s):
    """Epoch seconds from the time shapes the board uses, or None. A time without a zone is UTC."""
    if not s:
        return None
    s = s.strip().strip("`'\"")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*"
                 r"(Z|UTC|[+-]\d{2}:?\d{2})?", s)
    if not m:
        return None
    y, mo, d, hh, mm, ss, tz = m.groups()
    t = datetime.datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0),
                          tzinfo=datetime.timezone.utc)
    off = 0
    if tz and tz not in ("Z", "UTC"):
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        off = sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    return t.timestamp() - off


def ago(seconds):
    s = max(0, int(seconds))
    if s < 3600:
        return "%dm" % (s // 60)
    if s < 172800:
        return "%dh" % (s // 3600)
    return "%dd" % (s // 86400)


def posix_sh():
    """The POSIX shell git itself uses for hooks.

    On Windows, PATH often resolves `bash` to C:\\Windows\\System32\\bash.exe (WSL), which cannot read
    Windows paths, so prefer Git for Windows' own sh.exe next to `git --exec-path`."""
    if os.name == "nt":
        try:
            p = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, timeout=30)
            core = p.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            core = ""
        if core:
            root = os.path.normpath(os.path.join(core, "..", "..", ".."))
            for cand in (os.path.join(root, "bin", "sh.exe"), os.path.join(root, "usr", "bin", "sh.exe")):
                if os.path.isfile(cand):
                    return cand
        for name in ("sh", "bash"):
            found = shutil.which(name)
            if found and "system32" not in found.lower():
                return found
        return None
    return shutil.which("sh") or shutil.which("bash")


def run(args, cwd=None, inp=None, env=None, timeout=120):
    try:
        r = subprocess.run(args, cwd=cwd, input=inp, capture_output=True, env=env, timeout=timeout)
    except FileNotFoundError:
        return 127, "", "%s: not found" % args[0]
    except subprocess.TimeoutExpired:
        return 124, "", "%s: timed out" % args[0]
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def git(clone, *args, inp=None, env=None, check=True):
    code, out, err = run(["git", "-C", clone] + list(args), inp=inp, env=env)
    if check and code != 0:
        raise NetError("git %s failed: %s" % (" ".join(args[:2]), (err or out).strip()[-400:]))
    return out.strip() if check else (code, out.strip(), err.strip())


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def norm(p):
    return os.path.normcase(os.path.realpath(os.path.expanduser(p)))


def within(child, parent):
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def load_lint():
    spec = importlib.util.spec_from_file_location("hub_secret_lint", os.path.join(TEMPLATE, "scripts",
                                                                                  "secret_lint.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ----------------------------------------------------------------------------------------------- config

def load_cfg():
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            c = json.load(fh)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def save_cfg(cfg):
    with open(CONFIG, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def merged(defaults, value):
    out = {}
    for k, v in defaults.items():
        got = value.get(k) if isinstance(value, dict) else None
        out[k] = merged(v, got) if isinstance(v, dict) else (v if got is None else got)
    if isinstance(value, dict):
        for k, v in value.items():
            out.setdefault(k, v)
    return out


def net_cfg(cfg=None):
    """The network block with defaults filled in; a missing block reads as disabled."""
    cfg = load_cfg() if cfg is None else cfg
    return merged(DEFAULT_NETWORK, cfg.get("network") if isinstance(cfg.get("network"), dict) else {})


def require_enabled():
    net = net_cfg()
    path = net["repo"].get("local_path")
    if not net.get("enabled") or not path:
        raise NetError("the hub network is off for this hub (control/hub-config.json -> network.enabled). "
                       "Enable it: python tools/hub.py net init ... (new network) or net join <repo> (existing).")
    if not os.path.isdir(os.path.join(path, ".git")):
        raise NetError("the coordination clone is missing at network.repo.local_path (%s). Re-run net join "
                       "with the same repository to restore it." % path)
    return net


def cursor():
    try:
        with open(CURSOR, encoding="utf-8") as fh:
            c = json.load(fh)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def save_cursor(c):
    os.makedirs(NET_DIR, exist_ok=True)
    with open(CURSOR, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(c, fh, indent=2)
        fh.write("\n")


# --------------------------------------------------------------------------------------------- markdown

def cells(line):
    s = line.strip()
    if len(s) < 2 or not (s.startswith("|") and s.endswith("|")):
        return None
    return [c.strip() for c in s[1:-1].split("|")]


def fmt_row(cs):
    return "| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cs) + " |"


def find_table(lines, keys, start=0, stop=None):
    """(header_index, header, [(line_index, cells)]) of the first table whose header names every key."""
    stop = len(lines) if stop is None else stop
    for i in range(start, max(start, stop - 1)):
        h, sep = cells(lines[i]), cells(lines[i + 1])
        if not h or not sep or not all(re.match(r"^:?-{2,}:?$", c) for c in sep):
            continue
        low = [c.lower() for c in h]
        if all(any(k == c or (len(k) > 2 and k in c) for c in low) for k in keys):
            rows, j = [], i + 2
            while j < stop and cells(lines[j]) is not None:
                rows.append((j, cells(lines[j])))
                j += 1
            return i, h, rows
    return None, None, []


def col(header, key):
    low = [c.lower() for c in header]
    for n, c in enumerate(low):
        if c == key:
            return n
    for n, c in enumerate(low):
        if key in c:
            return n
    return None


BOARD_KEYS = {"id": "id", "task": "task", "goal": "goal", "owner": "owner", "status": "status",
              "branch": "branch", "areas": "areas", "build": "build", "updated": "updated"}


class Board(object):
    """BOARD.md as records. The `net` commands use only this API, so a different storage (one file per task)
    can replace the table without touching them (orchestration/07_HUB_OF_HUBS.md, decision 2)."""

    def __init__(self, text):
        self.lines = (text or "").split("\n")
        self.hi, self.header, self.rows_raw = find_table(self.lines, ("id", "status", "owner"))
        if self.hi is None:
            raise NetError("BOARD.md has no task table with id / owner hub / status columns.")
        self.idx = dict((k, col(self.header, v)) for k, v in BOARD_KEYS.items())

    def rows(self):
        out = []
        for li, cs in self.rows_raw:
            r = {"_line": li}
            for k, n in self.idx.items():
                r[k] = cs[n] if n is not None and n < len(cs) else ""
            if r["id"]:
                out.append(r)
        return out

    def get(self, tid):
        for r in self.rows():
            if r["id"] == tid:
                return r
        return None

    def update(self, tid, **changes):
        r = self.get(tid)
        if r is None:
            raise NetError("%s is not on the BOARD (check the id: python tools/hub.py net status)." % tid)
        cs = cells(self.lines[r["_line"]])
        cs += [""] * (len(self.header) - len(cs))
        for k, v in changes.items():
            n = self.idx.get(k)
            if n is not None:
                cs[n] = v
        self.lines[r["_line"]] = fmt_row(cs)

    def append(self, **values):
        cs = [""] * len(self.header)
        for k, v in values.items():
            n = self.idx.get(k)
            if n is not None:
                cs[n] = v
        at = (self.rows_raw[-1][0] if self.rows_raw else self.hi + 1) + 1
        self.lines.insert(at, fmt_row(cs))

    def text(self):
        return "\n".join(self.lines)

    def section(self, title):
        """Non-empty bullet/numbered lines under `## <title>` (MERGE-QUEUE, WIP flags)."""
        out, on = [], False
        for line in self.lines:
            if line.startswith("## "):
                on = line[3:].strip().lower().startswith(title.lower())
                continue
            if on and re.match(r"^\s*(?:\d+\.|[-*])\s+\S", line) and "<!--" not in line:
                out.append(re.sub(r"^\s*(?:\d+\.|[-*])\s+", "", line).strip())
        return out


def owner_of(row):
    o = (row.get("owner") or "").strip()
    return "" if o.lower() in EMPTY else o


def mask_comments(lines):
    """The same lines with everything inside <!-- ... --> blanked, so examples are never parsed as records."""
    out, inside = [], False
    for l in lines:
        keep = ""
        rest = l
        while rest:
            if inside:
                j = rest.find("-->")
                if j < 0:
                    rest = ""
                else:
                    inside, rest = False, rest[j + 3:]
            else:
                j = rest.find("<!--")
                if j < 0:
                    keep, rest = keep + rest, ""
                else:
                    keep, inside, rest = keep + rest[:j], True, rest[j + 4:]
        out.append(keep)
    return out


def sections(text, prefix):
    """{id: (start, end, lines)} for `## <prefix>-...` sections (comment-masked lines, same indices)."""
    lines = mask_comments((text or "").split("\n"))
    heads = [(i, m.group(1)) for i, l in enumerate(lines) for m in [re.match(r"^##\s+(%s-[A-Za-z0-9-]+)" % prefix, l)]
             if m]
    out = {}
    for n, (i, sid) in enumerate(heads):
        end = len(lines)
        for j in range(i + 1, len(lines)):
            if lines[j].startswith("## "):
                end = j
                break
        out[sid] = (i, end, lines)
    return out


def field(lines, start, end, name):
    for l in lines[start:end]:
        m = re.match(r"^\s*-\s*%s:\s*(.*)$" % re.escape(name), l, re.I)
        if m:
            return m.group(1).strip()
        m = re.search(r"\b%s:\s*(\S+)" % re.escape(name), l)
        if m and name in ("To", "From"):
            return m.group(1).strip()
    return ""


def addressed(to_text, me, code):
    t = (to_text or "").lower()
    return bool(re.search(r"\ball\b", t)) or me.lower() in t or bool(re.search(r"\b%s\b" % re.escape(code), t))


# ------------------------------------------------------------------------------------------ board model

def hub_file(net, name=None):
    return "hubs/%s.md" % (name or net["hub_name"])


def set_hub_status(text, **fields):
    """Rewrite `- <Field>: value` lines of a hubs/<hub>.md (Last active, Available again, Current task)."""
    lines = (text or "").split("\n")
    for name, value in fields.items():
        label = name.replace("_", " ")
        rx = re.compile(r"^(\s*-\s*%s:\s*)(.*)$" % re.escape(label), re.I)
        hit = False
        for i, l in enumerate(lines):
            m = rx.match(l)
            if m:
                lines[i] = m.group(1) + value
                hit = True
                break
        if not hit:
            for i, l in enumerate(lines):
                if l.strip().lower() == "## status":
                    lines.insert(i + 1, "- %s: %s" % (label[0].upper() + label[1:], value))
                    break
    return "\n".join(lines)


def hub_field(text, name):
    m = re.search(r"^\s*-\s*%s:\s*(.*)$" % re.escape(name), text or "", re.I | re.M)
    return m.group(1).strip() if m else ""


def broadcasts(text):
    """[{id, to, priority, directive, acks: {hub: status}, start, end}]"""
    out = []
    for sid, (s, e, lines) in sections(text, "BC").items():
        acks = {}
        hi, h, rows = find_table(lines, ("hub", "status"), s, e)
        if hi is not None:
            for _, cs in rows:
                if cs and cs[0]:
                    acks[cs[0]] = (cs[col(h, "status")] if col(h, "status") is not None else "").strip()
        out.append({"id": sid, "to": field(lines, s, e, "To"), "priority": field(lines, s, e, "Priority"),
                    "directive": field(lines, s, e, "Directive"), "acks": acks, "start": s, "end": e})
    return out


def pending_broadcasts(text, me, code):
    return [b for b in broadcasts(text) if addressed(b["to"], me, code)
            and b["acks"].get(me, "pending").lower() == "pending"]


def reviews_to(text, me, code):
    out = []
    for sid, (s, e, lines) in sections(text, "REV").items():
        to = field(lines, s, e, "To")
        st = field(lines, s, e, "Status").split()[0].lower() if field(lines, s, e, "Status") else "open"
        if (me.lower() in to.lower() or re.search(r"\b%s\b" % re.escape(code), to.lower())) and st == "open":
            out.append(sid)
    return out


def requests_to(text, me, code):
    lines = (text or "").split("\n")
    hi, h, rows = find_table(lines, ("id", "status"))
    out = []
    if hi is None:
        return out
    ti, si = col(h, "to"), col(h, "status")
    for _, cs in rows:
        if not cs or not cs[0] or ti is None or si is None or ti >= len(cs) or si >= len(cs):
            continue
        if cs[si].lower() == "open" and addressed(cs[ti], me, code):
            out.append(cs[0])
    return out


# ------------------------------------------------------------------------------------------- git board

def branch_of(net):
    return net["repo"].get("branch") or "main"


def rev(clone, ref):
    code, out, _ = git(clone, "rev-parse", "--verify", "-q", ref + "^{commit}", check=False)
    return out if code == 0 and out else None


def is_ancestor(clone, a, b):
    return git(clone, "merge-base", "--is-ancestor", a, b, check=False)[0] == 0


def dirty_tracked(clone):
    out = git(clone, "status", "--porcelain", "--untracked-files=no")
    return [l[3:] for l in out.splitlines() if l.strip()]


def fetch(clone, branch):
    code, out, err = git(clone, "fetch", "-q", "origin", "+refs/heads/%s:refs/remotes/origin/%s" % (branch, branch),
                         check=False)
    if code != 0 and "couldn't find remote ref" not in err.lower():
        raise NetError("could not fetch the coordination repository: %s" % redact(err.strip())[-300:])


def integrate(clone, branch, do_fetch=True):
    """Bring the local clone up to origin/<branch>. Runs as this script's own git process: the model never
    rebases (the guard refuses it). Returns a short state word."""
    if do_fetch:
        fetch(clone, branch)
    remote = rev(clone, "origin/" + branch)
    head = rev(clone, "HEAD")
    if not remote:
        return "remote empty"
    if head == remote:
        return "up to date"
    if not head or is_ancestor(clone, head, remote):
        code, out, err = git(clone, "merge", "--ff-only", "-q", "origin/" + branch, check=False)
        if code != 0:
            raise NetError("the pull stopped: your unpublished edits touch files that changed on the board "
                           "(%s). Publish them first: python tools/hub.py net publish -m \"<what>\"."
                           % ", ".join(dirty_tracked(clone)[:5]))
        return "pulled"
    if is_ancestor(clone, remote, head):
        return "ahead"
    if dirty_tracked(clone):
        raise NetError("the board moved and you have unpublished edits (%s): publish them first."
                       % ", ".join(dirty_tracked(clone)[:5]))
    code, _, _ = git(clone, "rebase", "-q", "origin/" + branch, check=False)
    if code == 0:
        return "rebased"
    git(clone, "rebase", "--abort", check=False)
    code, _, _ = git(clone, "merge", "--no-ff", "--no-edit", "-q", "origin/" + branch, check=False)
    if code == 0:
        return "merged"
    conflicted = git(clone, "diff", "--name-only", "--diff-filter=U", check=False)[1].split()
    raise NetError("your board commit and another hub's edit changed the same lines in %s. The merge is open "
                   "in the clone: keep BOTH sides' rows (never drop another hub's line), remove the conflict "
                   "markers, then run: python tools/hub.py net publish -m \"merge board\"." % ", ".join(conflicted))


def push(clone, branch, src="HEAD"):
    """True on success, False when the remote moved (retry after integrating); raises on other errors."""
    code, out, err = git(clone, "push", "-q", "origin", "%s:refs/heads/%s" % (src, branch), check=False)
    if code == 0:
        return True
    e = (err or out).lower()
    if "non-fast-forward" in e or "fetch first" in e or "rejected" in e or "stale info" in e:
        return False
    raise NetError("push to the coordination repository failed: %s" % redact((err or out).strip())[-300:])


def push_with_retry(clone, branch, tries=5):
    for _ in range(tries):
        if push(clone, branch):
            git(clone, "branch", "-q", "--set-upstream-to=origin/" + branch, check=False)
            return
        integrate(clone, branch)
    raise NetError("the board kept moving: %d pushes were rejected. Run net sync and try again." % tries)


def lint_texts(changes):
    lint = load_lint()
    found = []
    for path, text in changes.items():
        found += lint.scan_blob(path, text.encode("utf-8"))
    if found:
        raise NetError("secret lint refused the change - %s. Name the variable, never its value; nothing was "
                       "pushed." % "; ".join("%s:%s %s" % f for f in found))


def transact(net, mutate, message, tries=6):
    """Read the board at the freshly fetched origin/<branch>, apply `mutate(read) -> {path: text}`, commit the
    result on top of that commit (a private index, so the working tree is never touched) and push it. A
    rejected push means another hub pushed first: fetch and re-run `mutate`, which then sees their change - so
    for a claim the first pushed claim wins and the loser gets the refusal `mutate` raises."""
    clone, branch = net["repo"]["local_path"], branch_of(net)
    skip = os.environ.get("HUB_NET_TEST_STALE_FIRST") == "1"   # tests: simulate a race lost after reading
    for attempt in range(tries):
        if not (skip and attempt == 0):
            fetch(clone, branch)
        base = rev(clone, "origin/" + branch)
        if not base:
            raise NetError("the coordination repository is empty - the first hub runs net init.")

        def reader(path, _b=base):
            code, out, _ = run(["git", "-C", clone, "show", "%s:%s" % (_b, path)])
            return out if code == 0 else None

        changes = mutate(reader)
        if not changes:
            return None
        lint_texts(changes)
        fd, idx = tempfile.mkstemp(prefix="hub-net-index-")
        os.close(fd)
        env = dict(os.environ, GIT_INDEX_FILE=idx)
        try:
            git(clone, "read-tree", base, env=env)
            for path, text in changes.items():
                blob = git(clone, "hash-object", "-w", "--stdin", inp=text.encode("utf-8"))
                git(clone, "update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path), env=env)
            tree = git(clone, "write-tree", env=env)
        finally:
            try:
                os.remove(idx)   # this process's own temporary index file
            except OSError:
                pass
        commit = git(clone, "commit-tree", tree, "-p", base, "-m", message)
        if push(clone, branch, commit):
            fetch(clone, branch)
            try:
                integrate(clone, branch, do_fetch=False)
            except NetError as e:
                print("note: pushed %s, but the local clone was not updated: %s" % (commit[:7], e))
            return commit
    raise NetError("the board kept moving: %d pushes were rejected. Run net sync and try again." % tries)


def heartbeat(text, net, **extra):
    fields = {"Last_active": stamp()}
    fields.update(extra)
    return set_hub_status(text, **fields)


# ---------------------------------------------------------------------------------------------- ids

def id_corpus(clone):
    parts = []
    for root, dirs, files in os.walk(clone):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            if f.endswith((".md", ".txt", ".log")):
                parts.append(read(os.path.join(root, f)) or "")
    parts.append(git(clone, "log", "--all", "--format=%s%n%b", check=False)[1])
    parts.append(read(IDS_LOG) or "")
    return "\n".join(parts)


def next_id(net, kind, to=None, slug=None, peek=False, clone_corpus=None):
    clone = net["repo"]["local_path"]
    corpus = clone_corpus if clone_corpus is not None else id_corpus(clone)
    code = net["hub_code"]
    d = today("%Y%m%d")
    kind = kind.upper()
    if kind == "BC":
        base = "BC-%s-" % d
    elif kind == "IN":
        to = (to or "all").lower()
        s = re.sub(r"[^a-z0-9]+", "-", (slug or "").lower()).strip("-")[:40]
        if not s:
            raise NetError("next-id IN needs --slug <words>, e.g. --slug cart-rounding")
        new = "IN-%s-%s-%s" % (today("%Y%m%d-%H%M"), to, s)
        n, cand = 1, new
        while cand in corpus:
            n += 1
            cand = "%s-%d" % (new, n)
        new = cand
        base = None
    elif kind in ("T", "REQ", "REV", "IDEA", "Q"):
        base = "%s-%s-%s-" % (kind, code, d)
    else:
        raise NetError("next-id takes one of %s" % "|".join(ID_KINDS))
    if base is not None:
        nums = [int(x) for x in re.findall(re.escape(base) + r"(\d{2,})", corpus)]
        new = "%s%02d" % (base, max(nums + [0]) + 1)
    if not peek:
        os.makedirs(NET_DIR, exist_ok=True)
        with open(IDS_LOG, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (stamp(), new))
    return new


# -------------------------------------------------------------------------------------------- staleness

def blame_times(clone, path, ref="HEAD"):
    """[(commit_time, line_text)] for every line of `path` at `ref`."""
    code, out, _ = run(["git", "-C", clone, "blame", "--line-porcelain", ref, "--", path])
    if code != 0:
        return []
    res, t = [], None
    for l in out.split("\n"):
        if l.startswith("committer-time "):
            t = int(l.split()[1])
        elif l.startswith("\t"):
            res.append((t or 0, l[1:]))
    return res


def gh_usable():
    if not shutil.which("gh"):
        return False, "gh is not installed"
    code, _, err = run(["gh", "auth", "status"], timeout=20)
    return (True, "") if code == 0 else (False, "gh is not signed in or not working")


def product_repos():
    text = read(REPOS_MD) or ""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out = []
    for block in re.split(r"(?m)^## ", text)[1:]:
        path = re.search(r"(?m)^- path:\s*(.+?)\s*$", block)
        kind = re.search(r"(?m)^- kind:\s*(\S+)", block)
        if path and not (kind and kind.group(1) == "coordination"):
            out.append((block.split("\n", 1)[0].strip(), os.path.expanduser(path.group(1))))
    return out


def stale_items(net, with_prs=True):
    clone = net["repo"]["local_path"]
    st = net["stall"]
    t = now()
    me = net["hub_name"]
    items, notes = [], []
    times = dict((line.strip(), ts) for ts, line in blame_times(clone, "BOARD.md"))
    board = Board(read(os.path.join(clone, "BOARD.md")) or "")
    hubs = {}
    hubs_dir = os.path.join(clone, "hubs")
    for f in sorted(os.listdir(hubs_dir)) if os.path.isdir(hubs_dir) else []:
        if f.endswith(".md") and not f.startswith("_"):
            txt = read(os.path.join(hubs_dir, f)) or ""
            last = parse_time(hub_field(txt, "Last active"))
            if last is None:
                c, o, _ = run(["git", "-C", clone, "log", "-1", "--format=%ct", "--", "hubs/" + f])
                last = int(o.strip()) if c == 0 and o.strip() else None
            hubs[f[:-3]] = {"last": last, "available": hub_field(txt, "Available again")}
    for name, h in hubs.items():
        if name == me or h["last"] is None:
            continue
        idle = t - h["last"]
        limit = (st["coordinator_hours"] * 3600) if name == "coordinator" else st["hub_silent_min"] * 60
        if idle > limit:
            items.append({"kind": "coordinator-silent" if name == "coordinator" else "hub-silent", "id": name,
                          "idle": idle, "text": "%s silent %s (limit %s)%s" % (
                              name, ago(idle), ago(limit),
                              " -> its claims may be taken over" if idle > 86400 and name != "coordinator" else
                              (" -> ask the owners directly" if name == "coordinator" else " -> message it"))})
    for r in board.rows():
        line = board.lines[r["_line"]].strip()
        ts = times.get(line)
        if ts is None:
            continue
        idle = t - ts
        owner = owner_of(r)
        status = r["status"].strip()
        if status in ("claimed", "in-progress") and owner:
            oh = hubs.get(owner, {})
            out_of_limit = oh.get("last") is not None and t - oh["last"] > 86400
            if idle > st["claim_hours"] * 3600 or out_of_limit:
                items.append({"kind": "claim", "id": r["id"], "owner": owner, "idle": idle,
                              "text": "claim %s (%s, %s) idle %s%s -> takeover allowed: python tools/hub.py net "
                                      "takeover %s" % (r["id"], owner, status, ago(idle),
                                                       ", owner silent > 24h" if out_of_limit else "", r["id"])})
        elif status == "PR" and idle > st["pr_hours"] * 3600:
            items.append({"kind": "pr", "id": r["id"], "owner": owner, "idle": idle,
                          "text": "PR %s (%s) idle %s -> owner rebases or closes within a day, else "
                                  "strategy/OPEN-QUESTIONS.md" % (r["id"], owner or "?", ago(idle))})
        if r["build"].strip().lower() == "red" and status not in ("merged",):
            items.append({"kind": "red-wip", "id": r["id"], "owner": owner, "idle": idle,
                          "text": "red WIP %s (%s): never merge it or build on it" % (r["id"], owner or "?")})
    rev_lines = blame_times(clone, "REVIEWS.md")
    rtext = "\n".join(l for _, l in rev_lines)
    for sid, (s, e, lines) in sections(rtext, "REV").items():
        status = field(lines, s, e, "Status")
        if status.split()[:1] == ["open"]:
            ts = max(rev_lines[k][0] for k in range(s, min(e, len(rev_lines))))
            if t - ts > st["review_hours"] * 3600:
                items.append({"kind": "review", "id": sid, "idle": t - ts,
                              "text": "review %s to %s unanswered %s" % (sid, field(lines, s, e, "To") or "?",
                                                                      ago(t - ts))})
    bc_lines = blame_times(clone, "BROADCASTS.md")
    btext = "\n".join(l for _, l in bc_lines)
    for b in broadcasts(btext):
        ts = bc_lines[b["start"]][0] if b["start"] < len(bc_lines) else t
        targets = [h for h in hubs if h != "coordinator" and addressed(b["to"], h, h[4:] if h.startswith("hub-")
                                                                        else h)]
        late = [h for h in targets if b["acks"].get(h, "pending").lower() == "pending"]
        if late and t - ts > 2 * net["pull_interval_min"] * 60:
            items.append({"kind": "broadcast", "id": b["id"], "idle": t - ts,
                          "text": "broadcast %s without ACK from %s after %s" % (b["id"], ", ".join(late), ago(t - ts))})
    if with_prs:
        ok, why = gh_usable()
        if not ok:
            notes.append("product PR check skipped: %s (BOARD rows in status PR are checked above)" % why)
        elif not product_repos():
            notes.append("product PR check skipped: no product repository registered")
        else:
            for key, path in product_repos():
                code, out, _ = run(["gh", "pr", "list", "--json", "number,title,updatedAt,headRefName",
                                    "--limit", "50"], cwd=path, timeout=40)
                if code != 0:
                    notes.append("product PR check skipped for %s: gh pr list failed" % key)
                    continue
                for pr in json.loads(out or "[]"):
                    up = parse_time(pr.get("updatedAt"))
                    if up and t - up > st["pr_hours"] * 3600:
                        items.append({"kind": "product-pr", "id": "%s#%s" % (key, pr.get("number")), "idle": t - up,
                                      "text": "product PR %s#%s (%s) idle %s" % (key, pr.get("number"),
                                                                                pr.get("headRefName"), ago(t - up))})
    return items, notes


# ------------------------------------------------------------------------------------------- summaries

def summary(net):
    clone = net["repo"]["local_path"]
    me, code = net["hub_name"], net["hub_code"]
    board = Board(read(os.path.join(clone, "BOARD.md")) or "")
    mine = [r for r in board.rows() if owner_of(r) == me and r["status"] not in ("merged",)]
    queue = board.section("MERGE-QUEUE")
    pos = next((n + 1 for n, q in enumerate(queue) for r in mine if r["id"] in q), None)
    items, notes = stale_items(net, with_prs=False)
    return {
        "pending_bc": [b["id"] for b in pending_broadcasts(read(os.path.join(clone, "BROADCASTS.md")), me, code)],
        "reviews_to_me": reviews_to(read(os.path.join(clone, "REVIEWS.md")), me, code),
        "requests_to_me": requests_to(read(os.path.join(clone, "REQUESTS.md")), me, code),
        "my_claims": ["%s %s" % (r["id"], r["status"]) for r in mine],
        "queue_position": pos,
        "red_wip": [i["id"] for i in items if i["kind"] == "red-wip"],
        "stale": len([i for i in items if i["kind"] != "red-wip"]),
        "at": stamp(),
    }


def brief_line():
    """One line for `hub.py status --brief`, or None when the network is off (output then unchanged)."""
    net = net_cfg()
    if not net.get("enabled"):
        return None
    c = cursor()
    last = parse_time(c.get("last_pull"))
    s = c.get("summary") or {}
    overdue = last is None or now() - last > 2 * net["pull_interval_min"] * 60
    return ("network: %s in %s | last pull %s%s | ACK pending %d | reviews to me %d | my claims %d | stale %d"
            " -> python tools/hub.py net sync" % (
                net.get("hub_name"), os.path.basename(net["repo"].get("local_path") or "?"),
                (ago(now() - last) + " ago") if last else "never", " (OVERDUE)" if overdue else "",
                len(s.get("pending_bc", [])), len(s.get("reviews_to_me", [])), len(s.get("my_claims", [])),
                s.get("stale", 0)))


# ---------------------------------------------------------------------------------------- setup (init)

def validate_slug(value, what):
    v = (value or "").strip().lower()
    if not SLUG.match(v):
        raise NetError("%s must be an ASCII slug: lowercase letters, digits and inner hyphens, 1-32 characters "
                       "(got %r)." % (what, value))
    return v


def default_hub_name():
    """A slug of this computer's name, so two machines never pick the same default; '' when none fits."""
    raw = re.sub(r"[^a-z0-9]+", "-", (platform.node() or "").split(".")[0].lower()).strip("-")[:32].strip("-")
    return raw if raw and SLUG.match(raw) and raw not in RESERVED else ""


def hub_identity(name, role):
    if role == "coordinator":
        return "coordinator", "coord"
    code = validate_slug(re.sub(r"^hub-", "", (name or "").strip().lower()), "--hub-name")
    if code in RESERVED:
        raise NetError("the hub name %r is reserved (%s). Pick another, e.g. the machine's role: alpha, "
                       "laptop, build." % (name, ", ".join(RESERVED)))
    return "hub-" + code, code


def inside_other_repo(path):
    p = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.exists(os.path.join(p, ".git")):
            return p
        up = os.path.dirname(p)
        if up == p:
            return None
        p = up


USERINFO = re.compile(r"(?i)^([a-z][a-z0-9+.-]*://)([^/@\s]*)@")


def redact(text):
    """Hide any user:password@ / token@ part of URLs in text that is printed or stored in an error."""
    return re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1***@", text or "")


def check_remote(remote):
    """Refuse a remote that git would read as an option, or that carries credentials (they would land in
    control/hub-config.json, project/REPOSITORIES.md, the clone's .git/config and printed output). SSH user
    names without a password (ssh://git@host/..., git@host:...) are fine."""
    remote = (remote or "").strip()
    if not remote:
        raise NetError("the board repository is missing: give <owner>/<repo>, a URL or a local path.")
    if remote.startswith("-"):
        raise NetError("the board repository may not start with '-' (git would read it as an option).")
    m = USERINFO.match(remote)
    if m:
        scheme, info = m.group(1).lower(), m.group(2)
        if ":" in info or not scheme.startswith("ssh"):
            raise NetError("the repository URL carries credentials (%s); they would be stored in the hub's files "
                           "and printed. Give the URL without them and let git's credential manager, `gh auth "
                           "login` or an SSH key authenticate." % redact(remote))
    return remote


def same_remote(a, b):
    def k(u):
        u = (u or "").strip().rstrip("/")
        u = re.sub(r"\.git$", "", u)
        u = re.sub(r"^git@([^:]+):", r"https://\1/", u)
        return u.replace("\\", "/").lower()
    return k(a) == k(b)


def gh_create(owner, repo):
    ok, why = gh_usable()
    if not ok:
        raise NetError("creating the board needs the GitHub CLI: install gh and run `gh auth login`, then repeat "
                       "(or pass --remote <url> of an empty private repository on any host). Reason: %s." % why)
    if not owner:
        code, out, _ = run(["gh", "api", "user", "--jq", ".login"], timeout=30)
        owner = out.strip()
        if code != 0 or not owner:
            raise NetError("could not read the GitHub login (gh api user); pass --owner <user-or-org>.")
    full = "%s/%s" % (owner, repo)
    code, _, _ = run(["gh", "repo", "view", full], timeout=30)
    if code != 0:
        code, out, err = run(["gh", "repo", "create", full, "--private", "--description",
                              "Coordination board for Claude Hubs (no code, no secrets)"], timeout=60)
        if code != 0:
            raise NetError("gh repo create failed: %s" % (err or out).strip()[-300:])
    code, out, _ = run(["gh", "repo", "view", full, "--json", "isPrivate", "--jq", ".isPrivate"], timeout=30)
    if out.strip() != "true":
        raise NetError("%s exists but is not private. A board is always private: make it private, then "
                       "repeat." % full)
    run(["gh", "api", "-X", "PUT", "repos/%s/actions/permissions" % full, "-F", "enabled=false"], timeout=30)
    return "https://github.com/%s.git" % full, full


def hook_text():
    py = sys.executable.replace("\\", "/")
    return ("#!/bin/sh\n# %s - installed by `python tools/hub.py net init|join`; local, never committed.\n"
            "# Python variant first (any OS with Python); POSIX shell variant otherwise.\n"
            "if [ -x \"%s\" ] && [ -f scripts/secret_lint.py ]; then\n  exec \"%s\" scripts/secret_lint.py --staged\n"
            "fi\nexec sh scripts/secret-lint.sh\n" % (HOOK_MARK, py, py))


def install_hook(clone):
    hooks = git(clone, "rev-parse", "--git-path", "hooks")
    hooks = hooks if os.path.isabs(hooks) else os.path.join(clone, hooks)
    path = os.path.join(hooks, "pre-commit")
    old = read(path)
    if old is not None and HOOK_MARK not in old:
        raise NetError("the clone already has a different pre-commit hook (%s). Add `sh scripts/secret-lint.sh` "
                       "to it yourself; nothing was changed." % path)
    if old != hook_text():
        write(path, hook_text())
        os.chmod(path, 0o755)
    return path


def seed(clone, subst):
    """Copy every template file that is missing; existing files are never touched. Returns written paths."""
    written = []
    files = []
    for root, dirs, fs in os.walk(TEMPLATE):
        for f in fs:
            files.append(os.path.relpath(os.path.join(root, f), TEMPLATE).replace("\\", "/"))
    files.append("PROTOCOL.md")
    for rel in sorted(set(files)):
        dest = os.path.join(clone, rel)
        if os.path.exists(dest):
            continue
        src = PROTOCOL_SRC if rel == "PROTOCOL.md" else os.path.join(TEMPLATE, rel)
        text = read(src)
        if text is None:
            continue
        if "_TEMPLATE" not in rel and rel != "PROTOCOL.md":
            for k, v in subst.items():
                text = text.replace("{{%s}}" % k, v)
        write(dest, text)
        if rel.endswith(".sh"):
            os.chmod(dest, 0o755)
        written.append(rel)
    return written


def machine_line():
    mem = ""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong), ("c", ctypes.c_ulonglong),
                            ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong), ("f", ctypes.c_ulonglong)]
            ms = MS()
            ms.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            mem = ", %d GB RAM" % round(ms.total / 2 ** 30)
        elif hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            mem = ", %d GB RAM" % round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30)
    except Exception:
        mem = ""
    return "%s, %s CPU%s" % (platform.system() or "unknown OS", os.cpu_count() or "?", mem)


def register_repo_record(project, net):
    text = read(REPOS_MD)
    if text is None:
        return False
    key = "%s-hubs" % project
    if re.search(r"(?m)^## %s\s*$" % re.escape(key), text):
        return False
    rec = ("\n## %s\n- aliases: board, coordination, hubs\n- path: %s\n- purpose: coordination board of the hub "
           "network (text only: tasks, claims, broadcasts, reviews) - never product code\n- kind: coordination\n"
           "- working_branch: %s\n- default_branch: %s\n- remote: %s\n- vcs: git\n- push_policy: coordination\n"
           "- notes: written by hub.py net init/join; board writes go through `python tools/hub.py net ...` "
           "(orchestration/07_HUB_OF_HUBS.md)\n" % (key, net["repo"]["local_path"], branch_of(net),
                                                    branch_of(net), net["repo"]["remote"]))
    text = text.replace("_No repositories registered yet. The first conversation registers them._\n", "")
    write(REPOS_MD, text.rstrip("\n") + "\n" + rec)
    return True


def cmd_setup(a, create):
    cfg = load_cfg()
    old = net_cfg(cfg)
    role = a.role or old.get("role") or "hub"
    if role not in ("hub", "coordinator"):
        raise NetError("--role is hub or coordinator")
    name_arg = a.hub_name or (old.get("hub_name") if old.get("enabled") else None)
    if not name_arg and role == "hub":
        name_arg = default_hub_name()   # the computer's name: unique per machine in practice
        if not name_arg:
            raise NetError("--hub-name is required here (this computer's name is not a usable slug): a short "
                           "unique name for this machine, e.g. alpha or laptop.")
        print("hub name: %s (from this computer's name; pass --hub-name to choose another)" % name_arg)
    name, code = hub_identity(name_arg, role)
    remote = a.remote if create else a.repo
    if remote is not None:
        remote = check_remote(remote)
    if not create:
        if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", remote) and not os.path.exists(remote):
            remote = "https://github.com/%s.git" % remote
        elif os.path.isdir(remote):
            remote = os.path.abspath(remote)
    if create:
        project = validate_slug(a.project or old.get("project"), "--project")
    else:
        base = re.sub(r"\.git$", "", remote.rstrip("/\\").replace("\\", "/").split("/")[-1])
        project = validate_slug(a.project or re.sub(r"-hubs$", "", base), "--project")
    if old.get("enabled") and old.get("hub_name") and (old["hub_name"] != name or
                                                       (old.get("project") and old["project"] != project)):
        raise NetError("this hub is already %s in network %s. One hub belongs to one network; to rename it, "
                       "edit control/hub-config.json -> network by hand." % (old["hub_name"], old["project"]))
    repo_name = project + "-hubs"
    full = None
    if create and not remote:
        remote, full = gh_create(a.owner, repo_name)
    dest = os.path.abspath(os.path.expanduser(a.dest or old["repo"].get("local_path") or
                                              os.path.join(os.path.dirname(HUB), repo_name)))
    if within(dest, HUB):
        raise NetError("the clone must live outside the hub folder (got %s)." % dest)
    outer = inside_other_repo(dest)
    if outer:
        raise NetError("the clone would sit inside another git repository (%s). Choose --dest outside every "
                       "repository, e.g. next to the hub folder." % outer)
    if os.path.isdir(os.path.join(dest, ".git")):
        got = git(dest, "remote", "get-url", "origin", check=False)[1]
        if not same_remote(got, remote):
            raise NetError("%s already holds a clone of a different repository (origin %s)." % (dest, redact(got)))
    elif os.path.exists(dest) and os.listdir(dest):
        raise NetError("%s exists and is not empty; choose another --dest." % dest)
    else:
        if dest.startswith("-"):
            raise NetError("the clone path may not start with '-'.")
        code_, out, err = run(["git", "clone", "-q", "--", remote, dest], timeout=300)
        if code_ != 0:
            raise NetError("git clone failed: %s" % redact((err or out).strip())[-300:])
    branch = old["repo"].get("branch") or "main"
    fetch(dest, branch)
    has_remote_main = rev(dest, "origin/" + branch) is not None
    if not has_remote_main:
        if not create:
            raise NetError("the repository is empty: the first hub creates the network with net init.")
        if not rev(dest, "HEAD"):
            git(dest, "symbolic-ref", "HEAD", "refs/heads/" + branch)
    else:
        cur = git(dest, "rev-parse", "--abbrev-ref", "HEAD", check=False)[1]
        if cur != branch:
            raise NetError("the clone is on branch %r; the board lives on %r only." % (cur, branch))
        integrate(dest, branch)
    if not git(dest, "config", "user.email", check=False)[1]:
        raise NetError("NEED: a git identity in the clone (git config user.email) - the same one recorded for "
                       "the product repositories.")
    if os.path.isdir(os.path.join(dest, ".github", "workflows")):
        raise NetError("the repository has .github/workflows. A board never runs CI: remove that folder through "
                       "the repository's own review, then repeat. Nothing was changed.")
    install_hook(dest)
    subst = {"PROJECT": project, "DATE": today(), "OWNER": a.owner or "the owner(s)"}
    written = seed(dest, subst)
    hf = os.path.join(dest, hub_file({"hub_name": name}))
    first = not os.path.exists(hf)
    if not first and not (old.get("enabled") and old.get("hub_name") == name):
        raise NetError("the name %s is already taken on this board (hubs/%s.md). Choose another --hub-name." %
                       (name, name))
    if first:
        tpl = read(os.path.join(dest, "hubs", "_TEMPLATE.md")) or "# {{HUB_NAME}}\n## Status\n- Last active: {{NOW}}\n"
        for k, v in {"HUB_NAME": name, "HUB_CODE": code, "MACHINE": machine_line(), "HUB_FOLDER":
                     os.path.basename(HUB), "ROLE": "coordinator (not a code hub)" if role == "coordinator" else
                     "hub", "DATE": today(), "NOW": stamp()}.items():
            tpl = tpl.replace("{{%s}}" % k, v)
        write(hf, tpl)
        written.append(hub_file({"hub_name": name}))
        jr = "journal/%s/%s.md" % (name, today())
        jt = read(os.path.join(dest, jr)) or "# %s journal %s\n" % (name, today())
        write(os.path.join(dest, jr), jt.rstrip("\n") + "\n- %s joined the network (%s).\n" % (stamp(), role))
        mr = "messages/%s.md" % today()
        mt = read(os.path.join(dest, mr)) or "# Messages %s\n" % today()
        write(os.path.join(dest, mr), mt.rstrip("\n") + "\n\n## %s from %s to all\nHello: %s joined (%s, %s). "
              "PLAN is in hubs/%s.md; current task: none yet.\n" % (today("%H:%M UTC"), name, name, role,
                                                                     machine_line(), name))
        written += [jr, mr]
    if written:
        git(dest, "add", "--", *sorted(set(written)))
        msg = "chore: seed coordination board" if not has_remote_main else "chore: register %s" % name
        code_, out, err = git(dest, "commit", "-q", "-m", msg, check=False)
        if code_ != 0:
            raise NetError("the first commit was refused: %s" % (out + "\n" + err).strip()[-600:])
    if git(dest, "status", "--porcelain", "-b", check=False)[1].find("ahead") >= 0 or not has_remote_main:
        push_with_retry(dest, branch)
    new = merged(DEFAULT_NETWORK, cfg.get("network") if isinstance(cfg.get("network"), dict) else {})
    new.update({"enabled": True, "project": project, "hub_name": name, "hub_code": code, "role": role})
    new["repo"].update({"remote": remote, "local_path": dest, "branch": branch})
    cfg["schema_version"] = max(2, int(cfg.get("schema_version") or 1))
    cfg["network"] = new
    roots = cfg.get("write_roots") if isinstance(cfg.get("write_roots"), list) else []
    if not any(norm(r) == norm(dest) for r in roots if isinstance(r, str)):
        roots.append(dest)
    cfg["write_roots"] = roots
    save_cfg(cfg)
    register_repo_record(project, new)
    c = cursor()
    head = rev(dest, "HEAD")
    c.update({"last_pull": stamp(), "last_pull_head": head})
    c.setdefault("last_seen_head", head)
    c["summary"] = summary(new)
    save_cursor(c)
    sched = ""
    if a.schedule:
        sched = schedule(new, install=True)
    print("network %s: board %s (%s) | clone %s" % ("created" if create and not has_remote_main else "joined",
                                                   full or redact(remote), "private" if full else "privacy: check on the host",
                                                   dest))
    print("this hub: %s (id code %s, role %s) | %s" % (name, code, role, "registered" if first else
                                                       "already registered, nothing duplicated"))
    print("rules: CLAUDE.md §16 (engine); protocol: PROTOCOL.md in the board = orchestration/07_HUB_OF_HUBS.md")
    print("hourly pull: %s" % (sched or "not installed - python tools/hub.py net schedule --install"))
    print("invite another person: add them as a collaborator of the private repository, then on their hub: "
          "python tools/hub.py net join %s --hub-name <their-name>" % (full or redact(remote)))
    print("next: open a new session and write \"continue\"")


# -------------------------------------------------------------------------------------------- commands

def cmd_sync(a):
    net = require_enabled()
    clone, branch = net["repo"]["local_path"], branch_of(net)
    c = cursor()
    state = integrate(clone, branch)
    head = rev(clone, "HEAD")
    c.update({"last_pull": stamp(), "last_pull_head": head})
    s = summary(net)
    c["summary"] = s
    if a.quiet:
        save_cursor(c)
        return 0
    seen = c.get("last_seen_head")
    if seen and not rev(clone, seen):
        seen = None
    rng = ("%s..HEAD" % seen) if seen else "-10"
    log = git(clone, "log", "--reverse", "--no-merges", "--format=@@%h\t%an\t%s", "--name-only",
              *(["%s..HEAD" % seen] if seen else ["-10"]))
    entries = []
    for chunk in log.split("@@")[1:]:
        lines = [l for l in chunk.split("\n") if l.strip()]
        h, author, subj = (lines[0].split("\t") + ["", ""])[:3]
        files = lines[1:]
        entries.append("  %s %s: %s [%s]" % (h, author, subj[:70], ", ".join(files[:3]) +
                                              (" +%d" % (len(files) - 3) if len(files) > 3 else "")))
    me, code = net["hub_name"], net["hub_code"]
    print("net: %s @ %s (%s) | %s" % (os.path.basename(clone), (head or "?")[:7], state,
                                      "%d new commit(s)" % len(entries) if seen else "first look: last 10 commits"))
    for e in entries[-12:]:
        print(e)
    if len(entries) > 12:
        print("  ... %d older; git -C \"%s\" log --stat %s" % (len(entries) - 12, clone, rng))
    new_files = git(clone, "diff", "--name-only", "--diff-filter=A", seen, "HEAD").split() if seen else []
    letters = [f for f in new_files if f.startswith("control/INBOX/IN-") and
               re.search(r"-(all|%s|%s)-" % (re.escape(code), re.escape(me)), f)]
    bcs = pending_broadcasts(read(os.path.join(clone, "BROADCASTS.md")), me, code)
    for b in bcs:
        print("ACK FIRST: %s %s - %s (python tools/hub.py net ack %s ack, then act by priority)" % (
            b["id"], b["priority"] or "", b["directive"][:90], b["id"]))
    for r in s["reviews_to_me"]:
        print("review to you: %s in REVIEWS.md - answer on this pull" % r)
    for r in s["requests_to_me"]:
        print("request to you (open): %s in REQUESTS.md" % r)
    for f in letters:
        print("letter for you: %s -> INBOX row tagged net: <task-id>" % f)
    if s["my_claims"]:
        print("your claims: %s%s" % (", ".join(s["my_claims"]), (" | merge queue position %d" % s["queue_position"])
                                     if s["queue_position"] else ""))
    items, notes = stale_items(net)
    for i in items:
        print("watchdog: " + i["text"])
    for n in notes:
        print("note: " + n)
    if not (bcs or s["reviews_to_me"] or s["requests_to_me"] or letters or items):
        print("nothing waits for you on the board")
    c["last_seen_head"] = head
    save_cursor(c)
    return 0


def cmd_status(a):
    if a.brief and not net_cfg().get("enabled"):
        print("net: off (control/hub-config.json -> network.enabled is false)")
        return 0   # a brief status is read by scripts and status lines: "off" is a state, not an error
    net = require_enabled()
    clone = net["repo"]["local_path"]
    s = summary(net)
    last = parse_time(cursor().get("last_pull"))
    print("net: %s as %s | last pull %s | ACK pending %d | reviews to me %d | requests to me %d | my claims %d%s"
          " | red WIP %d | stale %d" % (
              os.path.basename(clone), net["hub_name"], (ago(now() - last) + " ago") if last else "never",
              len(s["pending_bc"]), len(s["reviews_to_me"]), len(s["requests_to_me"]), len(s["my_claims"]),
              (" (queue #%d)" % s["queue_position"]) if s["queue_position"] else "", len(s["red_wip"]), s["stale"]))
    if a.brief:
        return 0
    for k in ("pending_bc", "reviews_to_me", "requests_to_me", "my_claims", "red_wip"):
        if s[k]:
            print("  %s: %s" % (k.replace("_", " "), ", ".join(s[k])))
    board = Board(read(os.path.join(clone, "BOARD.md")) or "")
    todo = [r for r in board.rows() if r["status"] == "todo" and not owner_of(r)]
    print("  unclaimed todo: %s" % (", ".join("%s (%s)" % (r["id"], r["goal"]) for r in todo[:8]) or "none"))
    return 0


def cmd_add_task(a):
    net = require_enabled()
    tid = next_id(net, "T")

    def mutate(rd):
        b = Board(rd("BOARD.md"))
        if b.get(tid):
            raise NetError("%s already exists on the board; run the command again for a fresh id." % tid)
        b.append(id=tid, task=a.title, goal=a.goal or "—", owner="—", status="todo", branch="—",
                 areas=a.areas or "—", build="—", updated=stamp())
        return {"BOARD.md": b.text()}
    transact(net, mutate, "task %s: %s" % (tid, a.title[:60]))
    print("added %s (todo) - pushed" % tid)
    return 0


def overlap(a_areas, b_areas):
    def parts(s):
        return [re.sub(r"[*]+.*$", "", p.strip()).rstrip("/") for p in re.split(r"[,\s]+", s or "")
                if p.strip() and p.strip() not in EMPTY]
    for x in parts(a_areas):
        for y in parts(b_areas):
            if x and y and (x.startswith(y) or y.startswith(x)):
                return True
    return False


def cmd_claim(a):
    net = require_enabled()
    me = net["hub_name"]
    warn = []

    def mutate(rd):
        b = Board(rd("BOARD.md"))
        r = b.get(a.task_id)
        if r is None:
            raise NetError("%s is not on the board." % a.task_id)
        owner = owner_of(r)
        if owner == me:
            return {}
        if owner or r["status"] not in ("todo",):
            raise NetError("%s is already claimed by %s (status %s, updated %s). The first pushed claim wins - "
                           "pick another row (python tools/hub.py net status)." % (a.task_id, owner or "nobody",
                                                                                   r["status"], r["updated"]))
        areas = a.areas or r["areas"]
        del warn[:]
        for o in b.rows():
            if o["id"] != a.task_id and o["status"] in ("claimed", "in-progress", "PR") and overlap(areas, o["areas"]):
                warn.append("%s (%s) works on overlapping areas %s - message it before starting" % (
                    o["id"], owner_of(o) or "?", o["areas"]))
        b.update(a.task_id, owner=me, status="claimed", branch=a.branch or r["branch"], areas=areas,
                 updated=stamp())
        hf = hub_file(net)
        return {"BOARD.md": b.text(), hf: heartbeat(rd(hf), net, Current_task="%s (goal %s)" % (a.task_id, r["goal"]))}
    got = transact(net, mutate, "claim %s by %s" % (a.task_id, me))
    for w in warn:
        print("warning: " + w)
    if got is None:
        print("%s is already yours - nothing to push" % a.task_id)
    else:
        print("claimed %s as %s - pushed %s. Next: an INBOX row tagged `net: %s`, then the normal pipeline."
              % (a.task_id, me, got[:7], a.task_id))
    return 0


def cmd_release(a):
    net = require_enabled()
    me = net["hub_name"]
    if a.status not in BOARD_STATUSES:
        raise NetError("status is one of %s" % ", ".join(BOARD_STATUSES))

    def mutate(rd):
        b = Board(rd("BOARD.md"))
        r = b.get(a.task_id)
        if r is None:
            raise NetError("%s is not on the board." % a.task_id)
        owner = owner_of(r)
        if owner and owner != me:
            raise NetError("%s belongs to %s; only its owner changes it (a stale claim: net takeover)." %
                           (a.task_id, owner))
        ch = {"status": a.status, "updated": stamp()}
        if a.status == "todo":
            ch["owner"] = "—"
        elif not owner:
            ch["owner"] = me
        if a.pr or a.branch:
            ch["branch"] = a.pr or a.branch
        if a.build:
            ch["build"] = a.build
        b.update(a.task_id, **ch)
        hf = hub_file(net)
        return {"BOARD.md": b.text(), hf: heartbeat(rd(hf), net)}
    got = transact(net, mutate, "%s %s by %s" % (a.task_id, a.status, me))
    print("%s -> %s - pushed %s" % (a.task_id, a.status, (got or "nothing")[:7]))
    return 0


def cmd_takeover(a):
    net = require_enabled()
    me = net["hub_name"]
    fresh(net)
    items, _ = stale_items(net, with_prs=False)
    eligible = dict((i["id"], i) for i in items if i["kind"] == "claim")

    def mutate(rd):
        b = Board(rd("BOARD.md"))
        r = b.get(a.task_id)
        if r is None:
            raise NetError("%s is not on the board." % a.task_id)
        owner = owner_of(r)
        if owner == me:
            return {}
        if "[no-takeover]" in " ".join(str(v) for k, v in r.items() if k != "_line").lower():
            raise NetError("the owner marked %s [no-takeover]; it overrides the takeover rule." % a.task_id)
        if a.task_id not in eligible:
            raise NetError("%s is not stale (claims become takeover-able after network.stall.claim_hours "
                           "without a pushed change, or when the owner is silent > 24h). Message %s instead."
                           % (a.task_id, owner or "its owner"))
        b.update(a.task_id, owner=me, status="in-progress", updated=stamp())
        mr = "messages/%s.md" % today()
        mt = rd(mr) or "# Messages %s\n" % today()
        mt = mt.rstrip("\n") + ("\n\n## %s from %s to %s\nTakeover of %s (idle %s). Continuing from %s. %s "
                                "Reply here to continue jointly or confirm the handover; no silent reverts.\n" % (
                                    today("%H:%M UTC"), me, owner, a.task_id, ago(eligible[a.task_id]["idle"]),
                                    r["branch"] or "its pushed WIP branch", a.note or ""))
        hf = hub_file(net)
        return {"BOARD.md": b.text(), mr: mt, hf: heartbeat(rd(hf), net, Current_task=a.task_id)}
    got = transact(net, mutate, "takeover %s by %s" % (a.task_id, me))
    print("took over %s - pushed %s; the previous owner got a message" % (a.task_id, (got or "nothing")[:7]))
    return 0


def cmd_ack(a):
    net = require_enabled()
    me = net["hub_name"]
    if a.status not in ACK_STATUSES:
        raise NetError("ACK status is one of %s" % ", ".join(ACK_STATUSES))

    def mutate(rd):
        text = rd("BROADCASTS.md") or ""
        bc = next((b for b in broadcasts(text) if b["id"] == a.bc_id), None)
        if bc is None:
            raise NetError("%s is not in BROADCASTS.md." % a.bc_id)
        lines = text.split("\n")
        hi, h, rows = find_table(lines, ("hub", "status"), bc["start"], bc["end"])
        row = fmt_row([me, a.status, stamp(), a.evidence or "", a.note or ""] + [""] * max(0, len(h or []) - 5)
                      if h else [me, a.status, stamp(), a.evidence or "", a.note or ""])
        if hi is None:
            at = bc["end"]
            while at > bc["start"] and not lines[at - 1].strip():
                at -= 1
            lines[at:at] = ["", "### ACK", "| hub | status | time | evidence (PR/commit) | note |",
                            "|-----|--------|------|----------------------|------|", row]
        else:
            hit = [li for li, cs in rows if cs and cs[0] == me]
            if hit:
                lines[hit[0]] = row
            else:
                lines.insert((rows[-1][0] if rows else hi + 1) + 1, row)
        hf = hub_file(net)
        return {"BROADCASTS.md": "\n".join(lines), hf: heartbeat(rd(hf), net)}
    got = transact(net, mutate, "ack %s %s by %s" % (a.bc_id, a.status, me))
    print("%s: %s %s - pushed %s" % (a.bc_id, me, a.status, (got or "nothing")[:7]))
    return 0


def owned_elsewhere(path, me):
    for pfx in ("hubs/", "journal/", "recaps/"):
        if path.startswith(pfx):
            rest = path[len(pfx):]
            if rest.startswith(("_TEMPLATE", "README")):
                return False
            who = re.split(r"[/.]", rest)[0]
            return who != me
    return False


def cmd_publish(a):
    net = require_enabled()
    clone, branch, me = net["repo"]["local_path"], branch_of(net), net["hub_name"]
    gitdir = git(clone, "rev-parse", "--git-dir")
    gitdir = gitdir if os.path.isabs(gitdir) else os.path.join(clone, gitdir)
    if os.path.exists(os.path.join(gitdir, "MERGE_HEAD")):
        unresolved = git(clone, "diff", "--name-only", "--diff-filter=U", check=False)[1].split()
        marked = [f for f in unresolved if re.search(r"^(<{7}|>{7}|={7})( |$)", read(os.path.join(clone, f)) or "",
                                                       re.M)]
        if marked:
            raise NetError("conflict markers remain in %s: keep both sides' lines, remove the markers, then "
                           "publish again." % ", ".join(marked))
        if unresolved:
            git(clone, "add", "--", *unresolved)
        git(clone, "commit", "-q", "--no-edit")
    hf = os.path.join(clone, hub_file(net))
    if os.path.exists(hf):
        write(hf, heartbeat(read(hf), net))
    out = run(["git", "-C", clone, "status", "--porcelain", "-z", "--untracked-files=all"])[1]
    paths, bad = [], []
    entries = out.split("\x00")
    for e in entries:
        if len(e) < 4:
            continue
        xy, p = e[:2], e[3:]
        if "D" in xy:
            bad.append("%s is deleted - board files are never deleted (move rows to archive/ instead)" % p)
            continue
        paths.append(p)
    lint = load_lint()
    for p in paths:
        full = os.path.join(clone, p)
        if p.startswith(".github/"):
            bad.append("%s: a board never holds CI or workflows" % p)
        elif lint.is_env_file(p):
            bad.append("%s: .env files never enter the board" % p)
        elif owned_elsewhere(p, me):
            bad.append("%s belongs to another hub - write to it through messages/ or REVIEWS.md" % p)
        elif os.path.isfile(full) and os.path.getsize(full) > MAX_FILE_BYTES:
            bad.append("%s is larger than %d KB - keep the board small (results/ summaries, archive/)" %
                       (p, MAX_FILE_BYTES // 1024))
    if bad:
        raise NetError("nothing was published: " + "; ".join(bad))
    found = lint.scan_files([os.path.join(clone, p) for p in paths])
    if found:
        raise NetError("secret lint refused: %s. Name the variable, never its value; nothing was published." %
                       "; ".join("%s:%s %s" % (os.path.relpath(f, clone), n, k) for f, n, k in found))
    if paths:
        git(clone, "add", "--", *paths)
        code, o, e = git(clone, "commit", "-q", "-m", a.message, check=False)
        if code != 0:
            raise NetError("the commit was refused: %s" % (o + "\n" + e).strip()[-600:])
    head, remote = rev(clone, "HEAD"), rev(clone, "origin/" + branch)
    if head and head != remote and not (remote and is_ancestor(clone, head, remote)):
        integrate(clone, branch)
        push_with_retry(clone, branch)
        print("published %s - pushed %s" % (", ".join(paths) or "pending commits", rev(clone, "HEAD")[:7]))
    else:
        print("nothing to publish")
    c = cursor()
    c["summary"] = summary(net)
    save_cursor(c)
    return 0


def cmd_next_id(a):
    net = require_enabled()
    print(next_id(net, a.kind, to=a.to, slug=a.slug, peek=a.peek))
    return 0


def fresh(net):
    """Best-effort pull before a read that must see the latest board (stale, takeover)."""
    try:
        integrate(net["repo"]["local_path"], branch_of(net))
    except NetError as e:
        print("note: working on the local copy (%s)" % e)


def cmd_stale(a):
    net = require_enabled()
    fresh(net)
    items, notes = stale_items(net)
    for i in items:
        print(i["text"])
    for n in notes:
        print("note: " + n)
    if not items:
        print("nothing stale")
    return 0


def cmd_lint(a):
    lint = load_lint()
    net = net_cfg()
    clone = a.path or net["repo"].get("local_path")
    if not clone or not os.path.isdir(clone):
        raise NetError("no coordination clone: pass --path <clone> or enable the network.")
    found = []
    try:
        if a.staged or not a.rev:
            found += lint.scan_staged(clone)
        if a.rev or not a.staged:
            if rev(clone, a.rev or "HEAD"):
                found += lint.scan_rev(clone, a.rev or "HEAD")
    except RuntimeError as e:
        raise NetError(str(e))
    lint.report(found)
    if not found:
        print("secret lint: clean")
    return 1 if found else 0


# ----------------------------------------------------------------------------------------------- doctor

def guard_verdict(cmd, cwd):
    ev = {"session_id": "net-doctor", "hook_event_name": "PreToolUse", "tool_name": "Bash",
          "tool_input": {"command": cmd}, "cwd": cwd}
    code, out, _ = run([sys.executable, "-B", GUARD], inp=json.dumps(ev).encode("utf-8"), timeout=60)
    return "deny" if '"deny"' in out else "allow"


def cmd_doctor(a):
    net = net_cfg()
    res = []

    def check(ok, what, hint="", level=None):
        res.append((level or ("PASS" if ok else "FAIL"), what, "" if ok else hint))
    if not net.get("enabled"):
        print("FAIL  network.enabled is false - run net init or net join first")
        return 1
    clone, branch, me = net["repo"]["local_path"], branch_of(net), net["hub_name"]
    remote = net["repo"].get("remote") or ""
    m = re.match(r"^https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", remote)
    if m:
        ok, why = gh_usable()
        if ok:
            code, out, _ = run(["gh", "repo", "view", m.group(1), "--json", "isPrivate", "--jq", ".isPrivate"],
                               timeout=30)
            check(out.strip() == "true", "board repository %s is private" % m.group(1), "make it private on GitHub")
        else:
            res.append(("WARN", "privacy of %s not verified" % m.group(1), why + " - run gh auth login"))
    else:
        res.append(("SKIP", "privacy check: the remote is not on GitHub", "confirm the repository is private on "
                                                                         "its host"))
    isrepo = os.path.isdir(os.path.join(clone or "", ".git"))
    check(isrepo, "clone exists at network.repo.local_path", "re-run net join with the same repository")
    if not isrepo:
        for r in res:
            print("%-5s %s%s" % (r[0], r[1], (" -> " + r[2]) if r[2] else ""))
        return 1
    outer = inside_other_repo(clone)
    check(not outer and not within(clone, HUB), "clone lies outside every other git repository and the hub",
          "move it next to the hub folder")
    roots = load_cfg().get("write_roots") or []
    check(any(norm(r) == norm(clone) for r in roots if isinstance(r, str)), "clone path is in write_roots",
          "re-run net join (it adds the path)")
    got = git(clone, "remote", "get-url", "origin", check=False)[1]
    check(same_remote(got, remote), "clone origin matches network.repo.remote", "origin is %s" % redact(got))
    missing = [f for f in REQUIRED_FILES if not os.path.exists(os.path.join(clone, f))]
    missing += [p for p in (hub_file(net), "journal/%s" % me, "messages/%s.md" % today()) if not
                os.path.exists(os.path.join(clone, p))]
    check(not missing, "board files present", "missing: %s (re-run net join; today's messages file appears with "
                                              "the first message of the day)" % ", ".join(missing))
    check(not os.path.isdir(os.path.join(clone, ".github", "workflows")), "no .github/workflows (no CI, no Actions)",
          "remove the folder through review; a board never runs CI")
    hooks = git(clone, "rev-parse", "--git-path", "hooks")
    hooks = hooks if os.path.isabs(hooks) else os.path.join(clone, hooks)
    hook = os.path.join(hooks, "pre-commit")
    check(HOOK_MARK in (read(hook) or ""), "pre-commit secret lint installed", "re-run net join")
    # a fake token staged into a throwaway index must be refused by the real hook
    fd, idx = tempfile.mkstemp(prefix="hub-net-doctor-")
    os.close(fd)
    try:
        env = dict(os.environ, GIT_INDEX_FILE=idx)
        head = rev(clone, "HEAD")
        if head:
            git(clone, "read-tree", head, env=env)
        fake = "API_TOKEN=" + "Zx9" * 10 + "\n"
        blob = git(clone, "hash-object", "-w", "--stdin", inp=fake.encode("utf-8"))
        git(clone, "update-index", "--add", "--cacheinfo", "100644,%s,doctor-fake-token.txt" % blob, env=env)
        sh = posix_sh()
        if sh:
            code, out, _ = run([sh, hook], cwd=clone, env=env)
            check(code != 0 and "doctor-fake-token.txt" in out and "Zx9Zx9" not in out,
                  "pre-commit refuses a staged fake token (and never prints it)", "hook output: %s" % out[:200])
        else:
            res.append(("SKIP", "hook dry run: no sh on PATH", "git runs it with its own sh at commit time"))
    finally:
        try:
            os.remove(idx)
        except OSError:
            pass
    check(guard_verdict('cd "%s" && git push origin %s' % (clone, branch), HUB) == "allow" and
          guard_verdict('cd "%s" && git push --force origin %s' % (clone, branch), HUB) == "deny" and
          guard_verdict('cd "%s" && git push origin other' % clone, HUB) == "deny",
          "guard: plain `git push origin %s` from the clone allowed; force and other refspecs denied" % branch,
          "check control/hub-config.json -> network and .claude/hooks/safety_guard.py")
    st = schedule(net, install=False, check_only=True)
    check(st == "installed", "hourly pull scheduled", "python tools/hub.py net schedule --install")
    try:
        fetch(clone, branch)
        check(True, "fetch from the board works")
    except NetError as e:
        check(False, "fetch from the board works", str(e))
    ht = read(os.path.join(clone, hub_file(net))) or ""
    check("## Plan" in ht and hub_field(ht, "Last active"), "%s has a Plan and Last active" % hub_file(net),
          "fill them in and publish")
    hello = any(("from %s to all" % me) in (read(os.path.join(clone, "messages", f)) or "")
                for f in (os.listdir(os.path.join(clone, "messages")) if os.path.isdir(os.path.join(clone, "messages"))
                          else []))
    check(hello, "hello message recorded in messages/", "write one and publish")
    if a.full:
        code, out, _ = run([sys.executable, os.path.join(HUB, "tools", "guard_test.py")], timeout=900)
        check(code == 0, "python tools/guard_test.py green", out.strip().splitlines()[-1] if out.strip() else "")
    else:
        res.append(("SKIP", "guard suite: run with --full (python tools/guard_test.py)", ""))
    res.append(("SKIP", "two-hub claim race: exercised by python tools/net_test.py", ""))
    for r in res:
        print("%-5s %s%s" % (r[0], r[1], (" -> " + r[2]) if r[2] else ""))
    return 1 if any(r[0] == "FAIL" for r in res) else 0


# --------------------------------------------------------------------------------------------- schedule

def sched_platform(p=None):
    if p:
        return p
    return {"nt": "windows"}.get(os.name) or ("macos" if sys.platform == "darwin" else "linux")


def schedule_spec(net, plat):
    every = max(5, int(net.get("pull_interval_min") or 60))
    hub_py = os.path.join(HUB, "tools", "hub.py")
    tag = "claude-hub-net-sync-%s" % (net.get("hub_name") or "hub")
    if plat == "windows":
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.exists(pyw):
            tr = '"%s" "%s" net sync --quiet' % (pyw, hub_py)
        else:
            tr = ('powershell.exe -NoProfile -WindowStyle Hidden -Command "& \'%s\' \'%s\' net sync --quiet"'
                  % (sys.executable, hub_py))
        return {"name": tag, "command": ["schtasks", "/Create", "/SC", "MINUTE", "/MO", str(every), "/TN", tag,
                                         "/TR", tr],
                "text": 'schtasks /Create /SC MINUTE /MO %d /TN %s /TR "%s"' % (every, tag, tr.replace('"', '\\"'))}
    if plat == "macos":
        label = "io.github.claude-hub.netsync.%s" % (net.get("hub_name") or "hub")
        path = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", label + ".plist")
        plist = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
                 "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\"><dict>\n"
                 "  <key>Label</key><string>%s</string>\n  <key>ProgramArguments</key><array>"
                 "<string>%s</string><string>%s</string><string>net</string><string>sync</string>"
                 "<string>--quiet</string></array>\n  <key>StartInterval</key><integer>%d</integer>\n"
                 "  <key>RunAtLoad</key><true/>\n</dict></plist>\n" % (label, sys.executable, hub_py, every * 60))
        return {"name": label, "path": path, "plist": plist,
                "text": "%s\n(then: launchctl load -w %s)\n%s" % (path, path, plist)}
    line = "*/%d * * * * \"%s\" \"%s\" net sync --quiet >/dev/null 2>&1 # %s" % (
        every, sys.executable, hub_py, tag) if every < 60 else \
        "0 * * * * \"%s\" \"%s\" net sync --quiet >/dev/null 2>&1 # %s" % (sys.executable, hub_py, tag)
    return {"name": tag, "line": line, "text": "crontab line (appended, existing lines kept):\n" + line}


def schedule(net, install=False, check_only=False, plat=None):
    plat = sched_platform(plat)
    spec = schedule_spec(net, plat)
    if plat == "windows":
        present = run(["schtasks", "/Query", "/TN", spec["name"]], timeout=30)[0] == 0
    elif plat == "macos":
        present = os.path.exists(spec["path"])
    else:
        code, out, _ = run(["crontab", "-l"], timeout=30)
        present = code == 0 and spec["name"] in out
    if check_only:
        return "installed" if present else "missing"
    if present:
        return "already installed (%s)" % spec["name"]
    if not install:
        return spec["text"]
    if plat == "windows":
        code, out, err = run(spec["command"], timeout=60)
        if code != 0:
            raise NetError("schtasks refused: %s" % (err or out).strip()[-200:])
    elif plat == "macos":
        write(spec["path"], spec["plist"])
        run(["launchctl", "load", "-w", spec["path"]], timeout=30)
    else:
        code, out, _ = run(["crontab", "-l"], timeout=30)
        old = out if code == 0 else ""
        code, o, e = run(["crontab", "-"], inp=(old.rstrip("\n") + ("\n" if old.strip() else "") + spec["line"] +
                                               "\n").encode("utf-8"), timeout=30)
        if code != 0:
            raise NetError("crontab refused: %s" % (e or o).strip()[-200:])
    return "installed (%s, every %d min, hidden)" % (spec["name"], int(net.get("pull_interval_min") or 60))


def cmd_schedule(a):
    net = net_cfg()
    if not net.get("enabled") and not a.print_only:
        raise NetError("enable the network first (net init / net join).")
    if a.print_only:
        plats = ("windows", "macos", "linux") if a.platform == "all" else (sched_platform(a.platform),)
        for p in plats:
            print("[%s]\n%s" % (p, schedule_spec(net, p)["text"]))
        return 0
    print("hourly pull: " + schedule(net, install=True))
    return 0


# -------------------------------------------------------------------------------------------- argparse

def register(sub):
    """Called from tools/hub.py main(): adds the `net` command group."""
    n = sub.add_parser("net", help="Hub Network commands (orchestration/07_HUB_OF_HUBS.md)", description=__doc__,
                       formatter_class=__import__("argparse").RawDescriptionHelpFormatter)
    n.add_argument("--now", help="fix the clock (ISO time) - for tests and dry runs")
    ns = n.add_subparsers(dest="net_cmd")
    p = ns.add_parser("init")
    p.add_argument("--project")
    p.add_argument("--hub-name")
    p.add_argument("--remote")
    p.add_argument("--owner")
    p.add_argument("--dest")
    p.add_argument("--role", choices=("hub", "coordinator"))
    p.add_argument("--schedule", action="store_true", help="also install the hourly pull")
    p.set_defaults(net_fn=lambda a: cmd_setup(a, True))
    p = ns.add_parser("join")
    p.add_argument("repo")
    p.add_argument("--project")
    p.add_argument("--hub-name")
    p.add_argument("--owner")
    p.add_argument("--dest")
    p.add_argument("--role", choices=("hub", "coordinator"))
    p.add_argument("--schedule", action="store_true")
    p.set_defaults(net_fn=lambda a: cmd_setup(a, False))
    p = ns.add_parser("sync")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(net_fn=cmd_sync)
    p = ns.add_parser("status")
    p.add_argument("--brief", action="store_true")
    p.set_defaults(net_fn=cmd_status)
    p = ns.add_parser("add-task")
    p.add_argument("title")
    p.add_argument("--goal")
    p.add_argument("--areas")
    p.set_defaults(net_fn=cmd_add_task)
    p = ns.add_parser("claim")
    p.add_argument("task_id")
    p.add_argument("--branch")
    p.add_argument("--areas")
    p.set_defaults(net_fn=cmd_claim)
    p = ns.add_parser("release")
    p.add_argument("task_id")
    p.add_argument("status")
    p.add_argument("--pr")
    p.add_argument("--branch")
    p.add_argument("--build", choices=("green", "red"))
    p.set_defaults(net_fn=cmd_release)
    p = ns.add_parser("takeover")
    p.add_argument("task_id")
    p.add_argument("--note")
    p.set_defaults(net_fn=cmd_takeover)
    p = ns.add_parser("ack")
    p.add_argument("bc_id")
    p.add_argument("status")
    p.add_argument("--evidence")
    p.add_argument("--note")
    p.set_defaults(net_fn=cmd_ack)
    p = ns.add_parser("publish")
    p.add_argument("-m", "--message", required=True)
    p.set_defaults(net_fn=cmd_publish)
    p = ns.add_parser("next-id")
    p.add_argument("kind", type=str.upper, choices=ID_KINDS)
    p.add_argument("--to")
    p.add_argument("--slug")
    p.add_argument("--peek", action="store_true")
    p.set_defaults(net_fn=cmd_next_id)
    p = ns.add_parser("stale")
    p.set_defaults(net_fn=cmd_stale)
    p = ns.add_parser("lint")
    p.add_argument("--staged", action="store_true")
    p.add_argument("--rev")
    p.add_argument("--path", help="a clone other than network.repo.local_path")
    p.set_defaults(net_fn=cmd_lint)
    p = ns.add_parser("doctor")
    p.add_argument("--full", action="store_true", help="also run python tools/guard_test.py")
    p.set_defaults(net_fn=cmd_doctor)
    p = ns.add_parser("schedule")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--print", dest="print_only", action="store_true")
    g.add_argument("--install", action="store_true")
    p.add_argument("--platform", choices=("windows", "macos", "linux", "all"))
    p.set_defaults(net_fn=cmd_schedule)
    n.set_defaults(fn=dispatch, net_parser=n)


def dispatch(a):
    global NOW
    if a.now:
        NOW = parse_time(a.now)
        if NOW is None:
            raise SystemExit("net: --now takes an ISO time, e.g. 2026-01-05T12:00Z")
    fn = getattr(a, "net_fn", None)
    if not fn:
        a.net_parser.print_help()
        return 2
    try:
        return fn(a) or 0
    except NetError as e:
        sys.stderr.write("net %s: %s\n" % (a.net_cmd, e))
        return 2
