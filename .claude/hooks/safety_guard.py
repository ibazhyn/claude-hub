#!/usr/bin/env python3
"""PreToolUse safety guard of this hub, for the Bash, PowerShell, Write, Edit and NotebookEdit tools.

It denies, however the command is quoted, chained or wrapped (bash -c, powershell -Command, cmd /c,
eval, subshells, command substitutions, heredocs fed to a shell, the hub's hidden launchers
tools/start-hidden.sh / .ps1, Start-Process, cmd `start`, nohup / setsid):
  * destructive git: reset (except `reset [HEAD] -- <paths>`), clean (except dry runs), checkout of paths
    (anything but `checkout -b <name>`), restore of the working tree, stash other than list/show, rebase,
    commit --amend / -a, add -A / -u / . , forced or deleting pushes (--force, -f, --force-with-lease,
    --delete, --mirror, +refspec, :ref), any push that is not a plain top-level `git push ...` (an option
    between git and push: -C, -c, --git-dir, --no-pager ...; git behind env, command, exec, xargs, &, a
    nested shell or substitution; git as a path or git.exe - the confirmation rule matches only the plain
    form), branch -D / -M / -C / -f, filter-branch / filter-repo, update-ref, reflog expire / delete,
    gc --prune, prune, removal of a worktree that is neither under the hub's worktrees/ nor a temporary
    hub-wt-* under the system temp directory;
  * author overrides (--author, -c user.*, `git config user.*` writes, GIT_AUTHOR_* / GIT_COMMITTER_*)
    and hook bypasses (--no-verify, commit -n, core.hooksPath);
  * recursive deletion of a repository root, a .git directory, the home directory, a drive root, the hub
    or its ledgers, a registered repository, or the current directory;
  * commit messages it cannot read (-F, -C, -c, --fixup, --squash, --template, no -m, a bare variable),
    PowerShell here-string syntax in the Bash tool, hub ids in their compound shapes (G-..., W###-S###,
    S###-R## / -A##, IN-..., a W### named as a wave) / hub names / our units of work anywhere in the
    message (a lowercase determiner before a capitalised Wave/Session, or a numbered one), junk subjects,
    and subjects that miss control/hub-config.json -> commit.subject_regex when one is configured
    (until one is, a subject may not open with a bracketed prefix such as "[hub]");
  * Write/Edit/NotebookEdit inside any .git directory, or outside the write roots: the hub, the system temp
    directory, Claude's own project folder for this hub, and control/hub-config.json -> write_roots;
  * a start-hidden launcher that is not this hub's own tools/start-hidden.* (a look-alike such as
    evil-start-hidden.ps1 or a copy inside another repository), or whose arguments cannot be parsed;
    `git symbolic-ref` writes; `--apply` of tools/hub_cleanup.py / stand_reaper.py from a subagent;
  * anything the shell computes where the guard must see a literal (fail closed): $(...), backticks, $VAR,
    ${VAR}, $env:X, %VAR%, @splat or a process substitution in the program name (PowerShell: behind & or .),
    in the git subcommand or its options, in any argument of a git command other than the read-only ones
    (a commit message excepted), in the command handed to bash/sh -c, powershell -Command, cmd /c, eval,
    Invoke-Expression (also when piped), wsl, start, Start-Process or a hidden launcher; a wildcard as the
    program; a git alias set with -c alias.*. $PWD / $HOME / $env:USERPROFILE are resolved, not refused.
    The ps1 launcher's -CommandLine is judged by every rule (git, rm -r, rd /s, Remove-Item -Recurse);
  * allowlists, fail closed: the hidden launchers start only programs in control/hub-config.json ->
    resources.launcher_allow (bare names; LAUNCHER_NEVER - shells, env, find, xargs, git, rm ... - can never be
    added; cmd.exe /c only around allowed programs; no inline code, scripts only inside the hub / a registered
    repository / temp, npx only for a tool in node_modules/.bin, logs and redirections only in output roots);
    `git -c` only SAFE_GIT_C keys, no --config-env, --exec-path=, --git-dir / --work-tree outside the roots;
    `git config` writes only SAFE_GIT_CONFIG_WRITE keys of the local repository; GIT_* environment only
    SAFE_GIT_ENV; git --output / format-patch -o only into output roots (never .git / .claude); git long
    options matched by every unique prefix git accepts (--forc = --force); send-pack / http-push,
    --upload-pack / --receive-pack / --exec, submodule foreach, bisect run;
  * code it cannot read: inline code (python -c, node -e, perl -e ...), a shell reading its script from stdin
    (`... | sh`), source / . of a script, a shell alias, find -exec / -delete, PowerShell & (expr) /
    [scriptblock]::Create / Set-Alias, and - inside a command substitution or a PowerShell (...) group - any
    script, interpreter or project runner (sh x.sh, python x.py other than this hub's tools/*.py, npm, make);
  * with the Hub Network enabled (control/hub-config.json -> network, push_policy coordination): from inside
    the coordination clone any push other than the plain `git push origin <network.repo.branch>`. Commits in
    that clone may carry network ids; product repositories keep every rule above.

It is the floor of the contract, not the standard: CLAUDE.md and orchestration/04_GIT_SAFETY_AND_COMMITS.md
bind in full. Protocol: the tool call arrives as JSON on stdin. To deny, print hookSpecificOutput with
permissionDecision "deny" and exit 0; to allow, print nothing and exit 0. It fails OPEN on an unreadable
payload or an internal error, so a malformed payload can never brick a session; internal errors are noted
in safety_guard.err beside this file. If a command cannot be tokenized, a conservative pattern scan runs
instead. Standard library only; Python 3.8+.

Tests: python tools/guard_test.py
"""
import datetime
import json
import os
import re
import sys
import tempfile

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
HUB = os.path.dirname(os.path.dirname(HOOK_DIR))
IS_WIN = os.name == "nt"
ERRLOG = os.path.join(HOOK_DIR, "safety_guard.err")
# The override exists for tools/guard_test.py; it is read from Claude Code's environment, which a command
# being checked cannot change.
CONFIG_PATH = os.environ.get("HUB_GUARD_CONFIG") or os.path.join(HUB, "control", "hub-config.json")

# Only shapes that are unmistakably ours. A bare S300, W123 or -R10 can be a product term (a model number, a
# flag), so a lone S###, W### or -R## is not refused; the contract still keeps our ids out of every message.
DEFAULT_BANNED = [
    (r"\bG-\d{8}-\d{3}\b", "a hub goal id (G-YYYYMMDD-NNN)"),
    (r"\bW\d{3}-S\d{3}\b", "a hub Session id (W###-S###)"),
    (r"\bS\d{3}-[RA]\d{2}\b", "a hub repair or continuation suffix (S###-R## / S###-A##)"),
    (r"(?i)\b(?:waves?\s*#?\s*W\d{3}|W\d{3}\s+waves?)\b", "a hub wave id (W### named as a wave)"),
    (r"\bIN-\d{8}-[A-Za-z0-9]+", "a hub INBOX id (IN-YYYYMMDD-...)"),
    (r"(?i)\bclaude[\s_-]*hub\b", "the hub's own name"),
    (r"(?i)\bhub-(?:orchestrator|session-worker|qa-reviewer|context-analyst|intake|setup|handoff)\b",
     "the name of a hub agent or skill"),
    (r"(?i)\bagent[\s_-]*hub\b", "the name of orchestration tooling"),
]
IDENTITY_KEYS = ("user.name", "user.email", "author.name", "author.email", "committer.name",
                 "committer.email")
HUB_STATE_DIRS = ("control", "project", "tasks", "results", "context", "archive", ".claude", "orchestration",
                  "tools")
POSIX_SHELLS = ("bash", "sh", "zsh", "dash", "ksh", "ash", "fish")
PS_SHELLS = ("powershell", "pwsh")
# The hidden launchers (tools/start-hidden.*) start ONLY these programs (allowlist, fail closed). Override:
# control/hub-config.json -> resources.launcher_allow (a list of bare program names). Names in
# LAUNCHER_NEVER are refused even when listed there: they run other programs or arbitrary code.
LAUNCHER_ALLOW_DEFAULT = ("node", "npm", "npx", "pnpm", "yarn", "python", "python3", "py")
LAUNCHER_NEVER = frozenset(POSIX_SHELLS + PS_SHELLS + (
    "cmd", "env", "find", "busybox", "toybox", "stdbuf", "watch", "chronic", "unbuffer", "parallel", "xargs",
    "nohup", "setsid", "nice", "ionice", "taskset", "flock", "timeout", "time", "sudo", "doas", "su", "runuser",
    "script", "eval", "exec", "command", "builtin", "wsl", "start", "git", "rm", "rmdir", "rd", "del", "erase",
    "perl", "ruby", "php", "lua", "wscript", "cscript", "mshta", "rundll32", "regsvr32", "msiexec", "forfiles",
    "schtasks", "at", "make", "gmake", "awk", "gawk", "sed", "ssh", "scp", "curl", "wget"))
# Interpreters that run inline code (-c / -e ...) the guard cannot read.
INLINE_CODE = {
    "python": ("-c",), "python3": ("-c",), "py": ("-c",), "pythonw": ("-c",),
    "node": ("-e", "--eval", "-p", "--print"), "deno": ("eval",), "bun": ("-e", "--eval", "-p", "--print"),
    "perl": ("-e", "-E"), "ruby": ("-e",), "php": ("-r",), "lua": ("-e",), "osascript": ("-e",),
}
SCRIPT_EXT = (".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".py", ".js", ".mjs", ".cjs", ".ts",
              ".pl", ".rb", ".php", ".vbs", ".jse", ".wsf", ".hta")
# -c keys a read-only git command may carry; every other -c / --config-env is refused (some run commands:
# core.fsmonitor, core.pager, diff.external, core.sshCommand, include.path ...).
SAFE_GIT_C = re.compile(r"(?i)^(?:color\.[\w.-]+|core\.quotepath|core\.autocrlf|core\.safecrlf|core\.longpaths|"
                        r"advice\.[\w.-]+|column\.[\w.-]+|i18n\.[\w.-]+|log\.date|log\.decorate)$")
# `git config` keys a command may write (local repository only); everything else is refused.
SAFE_GIT_CONFIG_WRITE = re.compile(r"(?i)^(?:color\.[\w.-]+|core\.quotepath|core\.autocrlf|core\.safecrlf|"
                                   r"core\.longpaths|core\.filemode|advice\.[\w.-]+|column\.[\w.-]+|i18n\.[\w.-]+|"
                                   r"push\.autosetupremote|push\.default|init\.defaultbranch|rerere\.enabled|"
                                   r"branch\.[^.]+\.description)$")
# GIT_* environment a command may set (exact values); every other GIT_* assignment is refused.
SAFE_GIT_ENV = {"GIT_PAGER": ("cat", ""), "GIT_TERMINAL_PROMPT": ("0",), "GIT_OPTIONAL_LOCKS": ("0",),
                "GIT_EDITOR": ("true", ":"), "GIT_MERGE_AUTOEDIT": ("no",)}

RULE = ("The subject names the product change: the repository's convention (project/CONVENTIONS.md), else "
        "'type(scope): outcome'. The Session id belongs in the result file, not in git. See "
        "orchestration/04_GIT_SAFETY_AND_COMMITS.md.")
AUTHOR_MSG = ("changing the commit author or committer is blocked (--author, -c user.*, git config user.*, "
              "GIT_AUTHOR_*/GIT_COMMITTER_*). Commits are authored by the identity recorded at setup; if "
              "`git config user.email` is wrong, stop and tell the user, who fixes it.")
HOOKS_MSG = "bypassing git hooks is blocked (--no-verify, commit -n, core.hooksPath). Fix what the hook reports."
PUSH_FORM_BASH = 'cd "<repo>" && git push <remote> <branch>'
PUSH_FORM_PS = 'Set-Location "<repo>" first, then git push <remote> <branch> as a command of its own'
PUSH_FORM_MSG = ("git push is blocked in this form (%s): the permission rules ask the user to confirm only a "
                 "plain git push run from inside the repository. Push only as: %s "
                 "(orchestration/04_GIT_SAFETY_AND_COMMITS.md, Pushing).")
MSGFILE_MSG = ("%s is blocked: give the commit message inline with -m (one -m per paragraph) so its subject "
               "can be checked. -m \"$(cat <<'EOF' ... EOF)\" is also readable.")
UNREADABLE_MSG = ("the commit message could not be read, so it could not be checked. Pass it inline with -m "
                  "'<subject>' -m '<body>', or -m \"$(cat <<'EOF' ... EOF)\".")
HERESTRING_MSG = ("-m @'...'@ is PowerShell here-string syntax and this is the Bash tool. Bash passes the @ "
                  "through literally, so git would record the subject \"@\" with your real subject on line two "
                  "- and amend is forbidden, so it would be permanent. From Bash use one quoted -m per "
                  "paragraph: git commit -m 'type(scope): outcome' -m 'body' -- <paths>. Then check it with "
                  "git log -1 --format=%s")


class Deny(Exception):
    pass


class ParseError(Exception):
    pass


class Word(str):
    """A shell word; `quoted` is True when any part of it came from a quoted string; `dyn` when the shell
    expands part of it (a variable, a command substitution); `glob` when it holds an unquoted wildcard."""
    quoted = False
    dyn = False
    glob = False


def deny(msg):
    raise Deny(msg)


def note(why):
    """A guard that fails must say so somewhere. Bounded to the last 50 lines."""
    try:
        old = []
        if os.path.exists(ERRLOG):
            with open(ERRLOG, encoding="utf-8", errors="replace") as fh:
                old = fh.readlines()[-49:]
        with open(ERRLOG, "w", encoding="utf-8") as fh:
            fh.writelines(old)
            fh.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), why))
    except Exception:
        pass


# ----------------------------------------------------------------------------------------------- config

def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as fh:   # -sig: a file saved with a BOM still parses
            cfg = json.load(fh)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


class Ctx(object):
    def __init__(self, cwd, cfg, subagent=False):
        self.cwds = [cwd]
        self.subagent = subagent   # the call comes from a subagent (the payload names agent_id / agent_type)
        self.bodies = []
        roots = cfg.get("write_roots")
        self.write_roots = [os.path.expanduser(r) for r in (roots if isinstance(roots, list) else [])
                            if isinstance(r, str) and r.strip()]
        commit = cfg.get("commit") if isinstance(cfg.get("commit"), dict) else {}
        self.subject_regex = commit.get("subject_regex") or cfg.get("commit_subject_regex") or None
        # The built-in list is the floor: config entries are added to it, never replace it, so patterns that
        # a newer engine ships reach an installation whose control/hub-config.json predates them.
        self.banned = list(DEFAULT_BANNED)
        known = set(p for p, _ in self.banned)
        banned = commit.get("banned")
        for b in (banned if isinstance(banned, list) else []):
            if isinstance(b, dict) and b.get("pattern") and str(b["pattern"]) not in known:
                self.banned.append((str(b["pattern"]), str(b.get("why") or "a banned pattern")))
                known.add(str(b["pattern"]))
        # Hub Network (CLAUDE.md §16): the registered coordination clone, while the network is enabled.
        net = cfg.get("network") if isinstance(cfg.get("network"), dict) else {}
        repo = net.get("repo") if isinstance(net.get("repo"), dict) else {}
        path = repo.get("local_path") if net.get("enabled") is True else None
        self.coord = norm(msys(os.path.expanduser(path))) if isinstance(path, str) and path.strip() else None
        self.coord_branch = str(repo.get("branch") or "main")
        res = cfg.get("resources") if isinstance(cfg.get("resources"), dict) else {}
        allow = res.get("launcher_allow")
        if not isinstance(allow, list):
            allow = LAUNCHER_ALLOW_DEFAULT
        self.launcher_allow = frozenset(base_cmd(str(a)) for a in allow
                                        if isinstance(a, str) and a.strip()) - LAUNCHER_NEVER
        self.launch = 0      # > 0 while judging what a hidden launcher starts
        self.sub_depth = 0   # > 0 while judging a command substitution / PowerShell (...) group

    def in_coord(self, base):
        return bool(self.coord) and is_within(base, self.coord)


# ------------------------------------------------------------------------------------------------ paths

def home():
    return os.path.expanduser("~")


def msys(p):
    """Git Bash paths on Windows: /c/Projects/x -> C:\\Projects\\x, /tmp/x -> <temp>\\x."""
    if not IS_WIN or not p.startswith("/"):
        return p
    m = re.match(r"^/([A-Za-z])(/.*)?$", p)
    if m:
        return m.group(1).upper() + ":" + (m.group(2) or "/").replace("/", "\\")
    if p == "/tmp" or p.startswith("/tmp/"):
        return tempfile.gettempdir() + p[4:].replace("/", "\\")
    return p


def norm(p):
    try:
        return os.path.normcase(os.path.realpath(p))
    except Exception:
        return os.path.normcase(os.path.abspath(p))


def is_within(child, parent):
    """Normalized paths: child equals parent or lies below it."""
    if child == parent:
        return True
    return child.startswith(parent if parent.endswith(os.sep) else parent + os.sep)


def is_fs_root(p):
    drive, rest = os.path.splitdrive(p)
    return rest in ("", "/", "\\")


def temp_roots():
    roots = [tempfile.gettempdir(), os.environ.get("TMP"), os.environ.get("TEMP"), os.environ.get("TMPDIR")]
    if not IS_WIN:
        roots += ["/tmp", "/var/tmp"]
    return [norm(r) for r in roots if r]


def claude_base():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home(), ".claude")


def claude_dirs():
    """Claude's own folders for this hub: the project folder (auto memory lives there) and plans."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", HUB)
    return [norm(os.path.join(claude_base(), "projects", slug)), norm(os.path.join(claude_base(), "plans"))]


def expand(s):
    """Expand ~ and environment references; None when something stays unresolved."""
    s = s.strip()
    if not s:
        return None
    s = re.sub(r"(?i)^(?:microsoft\.powershell\.core\\)?filesystem::", "", s)
    if s == "~" or s.startswith("~/") or s.startswith("~\\"):
        s = home() + s[1:]

    def ps_env(m):
        v = os.environ.get(m.group(1))
        if v is None and m.group(1).upper() in ("USERPROFILE", "HOME"):
            v = home()
        return v if v is not None else "\x00"
    s = re.sub(r"(?i)\$env:([A-Za-z_][A-Za-z0-9_]*)", ps_env, s)
    s = re.sub(r"\$\{?HOME\}?(?![A-Za-z0-9_])", lambda m: home(), s)
    s = os.path.expandvars(s)
    if "\x00" in s or "$" in s or "`" in s:
        return None
    if IS_WIN and re.search(r"%[^%\\/]+%", s):
        return None
    return s


def cut_glob(s):
    """A wildcard target deletes inside its directory: judge the directory."""
    m = re.search(r"[*?\[]", s)
    if not m:
        return s
    head = s[:m.start()]
    k = max(head.rfind("/"), head.rfind("\\"))
    if k < 0:
        return "."
    if k == 0:
        return s[0]
    base = head[:k]
    if IS_WIN and re.match(r"^[A-Za-z]:$", base):
        return base + "\\"
    return base


def resolve_targets(t, ctx):
    s = expand(t)
    if s is None:
        return None
    s = msys(s)
    if IS_WIN and re.match(r"^[A-Za-z]:$", s):
        s += "\\"
    s = cut_glob(s)
    if os.path.isabs(s):
        return [norm(s)]
    return [norm(os.path.join(c, s)) for c in ctx.cwds]


def protected_reason(p, ctx):
    if is_fs_root(p):
        return "a drive or filesystem root"
    if is_within(norm(home()), p):
        return "the home directory or one of its parents"
    if is_within(norm(HUB), p):
        return "this hub or one of its parents"
    if any(p == r for r in temp_roots()):
        return "the system temp directory itself"
    cb = norm(claude_base())
    if is_within(cb, p) or is_within(p, cb):
        return "Claude's own configuration and memory folder"
    for d in HUB_STATE_DIRS:
        if is_within(p, norm(os.path.join(HUB, d))):
            return "the hub's own state (%s/) - archive instead of deleting" % d
    for r in ctx.write_roots:
        if is_within(norm(msys(r)), p):
            return "a registered repository or one of its parents"
    if ".git" in re.split(r"[\\/]", p):
        return "a .git directory"
    if os.path.exists(os.path.join(p, ".git")):
        return "a repository root (it contains .git)"
    for c in ctx.cwds:
        if is_within(c, p):
            return "the current directory or one of its parents"
    return None


def check_delete(targets, ctx, what):
    if not targets:
        deny("%s with no explicit target is blocked: piped or implicit input cannot be inspected. Name a "
             "literal path." % what)
    for t in targets:
        paths = resolve_targets(t, ctx)
        if paths is None:
            deny("%s of '%s' is blocked: the target holds a variable or substitution that cannot be resolved "
                 "here. Use a literal path." % (what, t))
        for p in paths:
            why = protected_reason(p, ctx)
            if why:
                deny("%s of '%s' is blocked: it is %s. That would destroy work nobody can recover. Delete only "
                     "specific build or scratch folders inside a repository, and remove a temporary worktree "
                     "with `git worktree remove`." % (what, t, why))


def is_temp_worktree(p):
    """Temporary = strictly below the hub's worktrees/ folder (QA's fail-first worktrees; it never holds a
    Session's work), or named hub-wt-* AND under a temp root. A Session's parallel worktree (wt-<SESSION-ID>)
    or any other worktree may hold uncommitted work, so the guard never removes it."""
    hub_wt = norm(os.path.join(HUB, "worktrees"))
    if p != hub_wt and is_within(p, hub_wt):
        return True
    named = os.path.basename(p.rstrip("\\/")).lower().startswith("hub-wt-")
    return named and any(is_within(p, r) and p != r for r in temp_roots())


# ------------------------------------------------------------------------------------------- tokenizers

ANSI_C = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"', "a": "\a", "b": "\b",
          "e": "\x1b", "f": "\f", "v": "\v", "0": "\0"}
PS_ESC = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
          "e": "\x1b"}
SUB = "\x00S%d\x00"
SUB_MARK = "\x00S"
BASH_VAR = re.compile(r"\$[A-Za-z_{0-9@*#?!$-]")
PS_VAR = re.compile(r"\$[A-Za-z_{?^$:]")
CMD_VAR = re.compile(r"%[^%\s]+%|![^!\s]+!")
HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([A-Za-z_][A-Za-z0-9_]*))")


def extract_heredocs(text, bodies):
    """Replace each terminated heredoc with a placeholder word and keep its body aside.

    The body of `cat > file <<EOF` is data, not commands; the body of `bash <<EOF` is a script, and the
    body of `-m "$(cat <<'EOF' ...)"` is a commit message. Unterminated ones are left alone."""
    out = []
    pos = 0
    while True:
        m = HEREDOC_RE.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        delim = m.group(2) or m.group(3) or m.group(4)
        strip_tabs = m.group(1) == "-"
        nl = text.find("\n", m.end())
        if nl < 0:
            out.append(text[pos:])
            break
        i = nl + 1
        found = None
        while i <= len(text):
            j = text.find("\n", i)
            line = text[i:] if j < 0 else text[i:j]
            cmp = line.lstrip("\t") if strip_tabs else line
            if cmp.rstrip("\r") == delim:
                found = (i, len(text) if j < 0 else j + 1)
                break
            if j < 0:
                break
            i = j + 1
        if not found:
            out.append(text[pos:m.end()])
            pos = m.end()
            continue
        body = text[nl + 1:found[0]]
        if body.endswith("\n"):
            body = body[:-1]
        bodies.append(body.rstrip("\r"))
        out.append(text[pos:m.start()])
        out.append(" \x00H%d\x00 " % (len(bodies) - 1))
        out.append(text[m.end():nl + 1])
        pos = found[1]
    return "".join(out)


def read_balanced(text, i, dialect):
    """From just after an opening parenthesis: -> (inner text, index after the closing one)."""
    depth = 1
    start = i
    n = len(text)
    while i < n:
        c = text[i]
        if dialect == "bash" and c == "\\":
            i += 2
            continue
        if dialect == "ps" and c == "`":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated quote")
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] in ("\\" if dialect == "bash" else "`"):
                    i += 2
                    continue
                if text[i] == "$" and i + 1 < n and text[i + 1] == "(":
                    _, i = read_balanced(text, i + 2, dialect)
                    continue
                i += 1
            if i >= n:
                raise ParseError("unterminated quote")
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    raise ParseError("unbalanced parenthesis")


class Splitter(object):
    """Collects words into simple commands."""

    def __init__(self, dyncheck=None):
        self.cmds = []
        self.words = []
        self.cur = []
        self.in_word = False
        self.quoted = False
        self.dyn = False
        self.glob = False
        self.dyncheck = dyncheck   # cmd: %VAR% / !VAR! are found in the finished word

    def add(self, s, quoted=False, dyn=False):
        self.cur.append(s)
        self.in_word = True
        self.quoted = self.quoted or quoted
        self.dyn = self.dyn or dyn or (SUB_MARK in s)
        if not quoted and re.search(r"[*?\[]", s):
            self.glob = True

    def end_word(self):
        if self.in_word:
            w = Word("".join(self.cur))
            w.quoted = self.quoted
            w.dyn = self.dyn or bool(self.dyncheck and self.dyncheck(w))
            w.glob = self.glob
            self.words.append(w)
        self.cur = []
        self.in_word = False
        self.quoted = False
        self.dyn = False
        self.glob = False

    def end_cmd(self):
        self.end_word()
        if self.words:
            self.cmds.append(self.words)
        self.words = []


def split_bash(text, subs):
    sp = Splitter()
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n and text[i + 1] == "\n":
                i += 2
                continue
            if i + 1 < n:
                sp.add(text[i + 1], True)
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated single quote")
            sp.add(text[i + 1:j], True)
            i = j + 1
            continue
        if c == "$" and text.startswith("$'", i):
            j = i + 2
            buf = []
            while j < n and text[j] != "'":
                if text[j] == "\\" and j + 1 < n:
                    buf.append(ANSI_C.get(text[j + 1], "\\" + text[j + 1]))
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise ParseError("unterminated $'...'")
            sp.add("".join(buf), True)
            i = j + 1
            continue
        if c == '"':
            j = i + 1
            buf = []
            dq_dyn = False
            while j < n and text[j] != '"':
                ch = text[j]
                if ch == "\\" and j + 1 < n:
                    if text[j + 1] in '"\\$`':
                        buf.append(text[j + 1])
                        j += 2
                        continue
                    if text[j + 1] == "\n":
                        j += 2
                        continue
                if ch == "$" and BASH_VAR.match(text, j):
                    dq_dyn = True
                if ch == "$" and text.startswith("$((", j):
                    inner, k = read_balanced(text, j + 2, "bash")
                    buf.append("$(" + inner + ")")
                    j = k
                    continue
                if ch == "$" and j + 1 < n and text[j + 1] == "(":
                    inner, k = read_balanced(text, j + 2, "bash")
                    subs.append(inner)
                    buf.append(SUB % (len(subs) - 1))
                    j = k
                    continue
                if ch == "`":
                    k = text.find("`", j + 1)
                    if k < 0:
                        raise ParseError("unterminated backtick")
                    subs.append(text[j + 1:k])
                    buf.append(SUB % (len(subs) - 1))
                    j = k + 1
                    continue
                buf.append(ch)
                j += 1
            if j >= n:
                raise ParseError("unterminated double quote")
            sp.add("".join(buf), True, dq_dyn)
            i = j + 1
            continue
        if c == "$" and text.startswith("$((", i):
            inner, k = read_balanced(text, i + 2, "bash")
            sp.add("$(" + inner + ")", dyn=True)
            i = k
            continue
        if c == "$" and BASH_VAR.match(text, i):
            sp.add(c, dyn=True)
            i += 1
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            inner, k = read_balanced(text, i + 2, "bash")
            subs.append(inner)
            sp.add(SUB % (len(subs) - 1))
            i = k
            continue
        if c == "`":
            k = text.find("`", i + 1)
            if k < 0:
                raise ParseError("unterminated backtick")
            subs.append(text[i + 1:k])
            sp.add(SUB % (len(subs) - 1))
            i = k + 1
            continue
        if c == "#" and not sp.in_word:
            k = text.find("\n", i)
            i = n if k < 0 else k
            continue
        if c in " \t\r":
            sp.end_word()
            i += 1
            continue
        if c in "\n;":
            sp.end_cmd()
            i += 1
            continue
        if c == "&":
            if sp.in_word and sp.cur and sp.cur[-1].endswith((">", "<")):
                sp.add(c)
                i += 1
                continue
            if text.startswith("&>", i):
                sp.end_word()
                sp.add("&>")
                sp.end_word()
                i += 2
                continue
            sp.end_cmd()
            i += 2 if text.startswith("&&", i) else 1
            continue
        if c == "|":
            sp.end_cmd()
            i += 2 if (text.startswith("||", i) or text.startswith("|&", i)) else 1
            continue
        if c in "<>" and i + 1 < n and text[i + 1] == "(":
            inner, k = read_balanced(text, i + 2, "bash")
            subs.append(inner)
            sp.add(SUB % (len(subs) - 1))
            i = k
            continue
        if c in "()":
            sp.end_cmd()
            i += 1
            continue
        if c in "{}" and not sp.in_word and (i + 1 >= n or text[i + 1] in " \t\r\n;"):
            sp.end_cmd()
            i += 1
            continue
        sp.add(c)
        i += 1
    sp.end_cmd()
    return sp.cmds


def ps_subexpressions(body, subs):
    out = []
    i = 0
    while i < len(body):
        if body.startswith("$(", i):
            inner, k = read_balanced(body, i + 2, "ps")
            subs.append(inner)
            out.append(SUB % (len(subs) - 1))
            i = k
            continue
        out.append(body[i])
        i += 1
    return "".join(out)


def split_ps(text, subs):
    sp = Splitter()
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "@" and i + 1 < n and text[i + 1] in "'\"" and not sp.in_word:
            q = text[i + 1]
            j = i + 2
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] in "\r\n":
                if text[j] == "\r" and j + 1 < n and text[j + 1] == "\n":
                    j += 1
                start = j + 1
                m = re.compile(r"\r?\n" + re.escape(q) + "@").search(text, j)
                if not m:
                    raise ParseError("unterminated here-string")
                body = text[start:m.start()] if m.start() >= start else ""
                hs_dyn = False
                if q == '"':
                    hs_dyn = bool(PS_VAR.search(body))
                    body = ps_subexpressions(body, subs)
                sp.add(body, True, hs_dyn)
                i = m.end()
                continue
        if c == "'":
            j = i + 1
            buf = []
            while True:
                k = text.find("'", j)
                if k < 0:
                    raise ParseError("unterminated single quote")
                if k + 1 < n and text[k + 1] == "'":
                    buf.append(text[j:k] + "'")
                    j = k + 2
                    continue
                buf.append(text[j:k])
                break
            sp.add("".join(buf), True)
            i = k + 1
            continue
        if c == '"':
            j = i + 1
            buf = []
            dq_dyn = False
            while j < n:
                ch = text[j]
                if ch == "`" and j + 1 < n:
                    buf.append(PS_ESC.get(text[j + 1], text[j + 1]))
                    j += 2
                    continue
                if ch == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        buf.append('"')
                        j += 2
                        continue
                    break
                if ch == "$" and PS_VAR.match(text, j):
                    dq_dyn = True
                if ch == "$" and j + 1 < n and text[j + 1] == "(":
                    inner, k = read_balanced(text, j + 2, "ps")
                    subs.append(inner)
                    buf.append(SUB % (len(subs) - 1))
                    j = k
                    continue
                buf.append(ch)
                j += 1
            if j >= n:
                raise ParseError("unterminated double quote")
            sp.add("".join(buf), True, dq_dyn)
            i = j + 1
            continue
        if c == "`":
            if i + 1 < n and text[i + 1] in "\r\n":
                i += 2
                if i < n and text[i - 1] == "\r" and text[i] == "\n":
                    i += 1
                continue
            if i + 1 < n:
                sp.add(text[i + 1], True)
            i += 2
            continue
        if c == "<" and text.startswith("<#", i):
            k = text.find("#>", i + 2)
            i = n if k < 0 else k + 2
            continue
        if c == "#" and not sp.in_word:
            k = text.find("\n", i)
            i = n if k < 0 else k
            continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            inner, k = read_balanced(text, i + 2, "ps")
            subs.append(inner)
            sp.add(SUB % (len(subs) - 1))
            i = k
            continue
        if (c == "$" and PS_VAR.match(text, i)) or \
                (c == "@" and not sp.in_word and i + 1 < n and re.match(r"[A-Za-z_]", text[i + 1])):
            sp.add(c, dyn=True)   # $name, ${name}, $env:X, @splat
            i += 1
            continue
        if c in " \t\r":
            sp.end_word()
            i += 1
            continue
        if c in "\n;":
            sp.end_cmd()
            i += 1
            continue
        if c == "|":
            sp.end_cmd()
            i += 2 if text.startswith("||", i) else 1
            continue
        if c == "&":
            if text.startswith("&&", i):
                sp.end_cmd()
                i += 2
                continue
            if sp.in_word:
                sp.add(c)
                i += 1
                continue
            sp.words.append(Word("&"))
            i += 1
            continue
        if c == "(" and (sp.words or sp.in_word):
            # A parenthesised group inside a command - `git status (bash x.sh)`, `& ('gi'+'t') push`,
            # `[Math]::Max(1, 2)` - runs first and hands its value on: a substitution, judged as one (and a
            # computed program behind & / . is refused).
            inner, k = read_balanced(text, i + 1, "ps")
            subs.append(inner)
            sp.add(SUB % (len(subs) - 1))
            i = k
            continue
        if c in "(){}":
            sp.end_cmd()
            i += 1
            continue
        sp.add(c)
        i += 1
    sp.end_cmd()
    return sp.cmds


def split_cmd(text):
    sp = Splitter(lambda w: bool(CMD_VAR.search(w)))
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "^" and i + 1 < n:
            sp.add(text[i + 1], True)
            i += 2
            continue
        if c == '"':
            j = text.find('"', i + 1)
            j = n if j < 0 else j
            sp.add(text[i + 1:j], True)
            i = j + 1
            continue
        if c in " \t\r":
            sp.end_word()
            i += 1
            continue
        if c == "\n":
            sp.end_cmd()
            i += 1
            continue
        if c == "&" and sp.in_word and i and text[i - 1] in "<>" and not text.startswith("&&", i):
            sp.add(c)   # 2>&1: a redirection, not a command separator
            i += 1
            continue
        if c in "&|":
            sp.end_cmd()
            i += 2 if text.startswith(c * 2, i) else 1
            continue
        if c in "()":
            sp.end_cmd()
            i += 1
            continue
        sp.add(c)
        i += 1
    sp.end_cmd()
    return sp.cmds


# -------------------------------------------------------------------------------------------- analysis

AUTHOR_ENV = re.compile(r"(?i)\bGIT_(?:AUTHOR|COMMITTER)_(?:NAME|EMAIL)\b['\"]?\s*[=,]")
AUTHOR_ENV_PS = re.compile(r"(?i)\benv:GIT_(?:AUTHOR|COMMITTER)_(?:NAME|EMAIL)\b")
REDIR_OP = re.compile(r"^(?:\d+|&|\*)?(?:>>?|<<<|<|>&|<&|>\|)$")
REDIR_ATTACHED = re.compile(r"^(?:\d+|&|\*)?(?:>>?|<|>&|<&|>\|)\S+$")
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
HEREDOC_REF = re.compile(r"\x00H(\d+)\x00")


SAFE_REFS = re.compile(r"(?i)\$\{?(?:PWD|HOME)\}?(?![A-Za-z0-9_])|\$env:(?:USERPROFILE|HOME)(?![A-Za-z0-9_])")
LITERAL_FORM = ("write the command out literally - no $(...), backticks, $VAR, $env:X, %VAR% or wildcards in the "
                "program name, the git subcommand or anything handed to a wrapper or launcher")


def nonliteral(word):
    """True when the shell would compute part of this word: a command substitution, a variable (other than
    $PWD / $HOME / $env:USERPROFILE, which the guard resolves itself), %VAR%, a splat."""
    s = str(word)
    if SUB_MARK in s:
        return True
    if not getattr(word, "dyn", False):
        return False
    rest = SAFE_REFS.sub("", s)
    return bool("$" in rest or CMD_VAR.search(rest) or rest.startswith("@") or rest == s)


def shown(word):
    return re.sub(r"\x00S\d+\x00", "$(...)", str(word))[:80]


def require_literal(words, what):
    for w in words:
        if nonliteral(w):
            deny("%s holds '%s', which the shell computes at run time, so what actually runs cannot be checked "
                 "- %s." % (what, shown(w), LITERAL_FORM))


def base_cmd(word):
    w = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com"):
        if w.endswith(ext):
            return w[:-len(ext)]
    return w


def strip_redirections(words):
    out, herestrings = [], []
    i = 0
    while i < len(words):
        w = words[i]
        if not getattr(w, "quoted", False):
            if REDIR_OP.match(w):
                if w.endswith("<<<") and i + 1 < len(words):
                    herestrings.append(words[i + 1])
                i += 2
                continue
            if REDIR_ATTACHED.match(w):
                i += 1
                continue
        out.append(w)
        i += 1
    return out, herestrings


def skip_prefixes(words, i):
    while i < len(words):
        w = base_cmd(words[i])
        if w in ("sudo", "doas"):
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-u", "-g", "-h", "-p", "-C", "-D", "-U", "-r", "-t") else 1
            continue
        if w in ("if", "then", "else", "elif", "do", "while", "until", "!") and not getattr(words[i], "quoted", False):
            i += 1   # shell keywords: the command after them runs
            continue
        if w in ("command", "builtin", "exec", "nohup", "setsid", "time", "&", ".", "call"):   # & . : PowerShell
            i += 1
            while w not in ("&", ".") and i < len(words) and words[i].startswith("-"):
                i += 1
            continue
        if w == "nice":
            i += 1
            if i < len(words) and words[i] == "-n":
                i += 2
            elif i < len(words) and re.match(r"^-\d+$", words[i]):
                i += 1
            continue
        if w == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or ASSIGN.match(words[i])):
                i += 2 if words[i] in ("-u", "-C", "-S") else 1
            continue
        if w == "xargs":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a") else 1
            continue
        if w == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-s", "-k") else 1
            i += 1
            continue
        # Command runners: the command after their options runs - judge it.
        if w in ("stdbuf", "chronic", "unbuffer", "busybox", "toybox", "ionice", "caffeinate"):
            i += 1
            valued = {"stdbuf": ("-i", "-o", "-e"), "ionice": ("-c", "-n", "-p", "-P", "-u")}.get(w, ())
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in valued else 1
            continue
        if w == "taskset":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1   # the CPU mask
            continue
        break
    return i


def analyze(text, dialect, ctx, depth):
    if depth > 6:
        deny("the command nests shells or substitutions too deeply to inspect. Run simpler commands.")
    if dialect == "bash":
        text = extract_heredocs(text, ctx.bodies)
    if AUTHOR_ENV.search(text) or (dialect == "ps" and AUTHOR_ENV_PS.search(text)):
        deny(AUTHOR_MSG)
    text_checks(text, dialect, ctx)
    subs = []
    if dialect == "bash":
        cmds = split_bash(text, subs)
    elif dialect == "ps":
        cmds = split_ps(text, subs)
    else:
        cmds = split_cmd(text)
    for words in cmds:
        analyze_simple(words, dialect, ctx, subs, depth)
    ctx.sub_depth += 1
    try:
        for inner in subs:
            analyze(inner, dialect, ctx, depth + 1)
    finally:
        ctx.sub_depth -= 1


PS_ENV_GIT = re.compile(r"(?i)\$env:(GIT_\w+)\s*[+]?=\s*(?:'([^']*)'|\"([^\"$`]*)\"|(\S*))")
PS_ENV_ITEM_GIT = re.compile(r"(?i)\b(?:set-item|si|new-item|ni|set-content|sc|add-content|ac)\b[^;|\n]*\benv:\\?GIT_|"
                             r"SetEnvironmentVariable\(\s*['\"]GIT_")
CMD_SET_GIT = re.compile(r"(?i)(?:^|[&|(\s])set\s+\"?(GIT_\w+)=([^\"&|\r\n]*)")
PS_SCRIPTBLOCK = re.compile(r"(?i)\[(?:System\.Management\.Automation\.)?scriptblock\]\s*::\s*Create\b|"
                            r"\.InvokeCommand\s*\.\s*(?:InvokeScript|NewScriptBlock)\b")
PS_ALIAS = re.compile(r"(?i)(?:^|[\s;|{(])(?:set-alias|new-alias|sal|nal)\b")
PS_DIR_DELETE = re.compile(r"(?i)\[(?:System\.)?IO\.(?:Directory|DirectoryInfo)\]\s*::\s*Delete\s*\(\s*(?:'([^']*)'|\"([^\"$`]*)\")?")


def git_env_ok(name, value):
    return name.upper() in SAFE_GIT_ENV and value.strip().strip("'\"") in SAFE_GIT_ENV[name.upper()]


GIT_ENV_MSG = ("setting %s for git is blocked: git environment variables (GIT_DIR, GIT_CONFIG_*, GIT_SSH_COMMAND, "
               "GIT_EXEC_PATH ...) redirect git or make it run other commands, out of sight of every rule. Only "
               "GIT_PAGER=cat, GIT_TERMINAL_PROMPT=0, GIT_OPTIONAL_LOCKS=0, GIT_EDITOR=true and "
               "GIT_MERGE_AUTOEDIT=no are allowed.")


def text_checks(text, dialect, ctx):
    """Whole-text checks for constructs the word splitter cannot see as such."""
    if dialect == "ps":
        for m in PS_ENV_GIT.finditer(text):
            val = next((g for g in m.groups()[1:] if g is not None), "")
            if not git_env_ok(m.group(1), val):
                deny(GIT_ENV_MSG % ("$env:" + m.group(1)))
        if PS_ENV_ITEM_GIT.search(text):
            deny(GIT_ENV_MSG % "a GIT_* variable")
        if PS_SCRIPTBLOCK.search(text):
            deny("a script block built from a string ([scriptblock]::Create, InvokeScript) runs text the guard "
                 "cannot check - write the commands out literally.")
        if PS_ALIAS.search(text):
            deny("defining an alias (Set-Alias / New-Alias) hides the command that actually runs - call the "
                 "program by its own name.")
        for m in PS_DIR_DELETE.finditer(text):
            target = m.group(1) if m.group(1) is not None else m.group(2)
            if target is None:
                deny("[IO.Directory]::Delete with a computed path cannot be checked - %s." % LITERAL_FORM)
            check_delete([target], ctx, "[IO.Directory]::Delete")
    elif dialect == "cmd":
        for m in CMD_SET_GIT.finditer(text):
            if not git_env_ok(m.group(1), m.group(2)):
                deny(GIT_ENV_MSG % m.group(1))


def git_launch(raw, words, i, depth):
    """How git was reached, or None when it is the plain first word of a top-level command - the only form
    the push confirmation rule (`ask` in .claude/settings.json) matches."""
    if depth:
        return "git runs inside a nested shell, eval or command substitution"
    k = next((j for j, w in enumerate(raw) if w is words[i]), len(raw))
    if k:
        return "'%s' comes before git" % " ".join(raw[:k])
    quoted = getattr(words[i], "quoted", False)
    if words[i] != "git" or quoted:
        return "git is invoked as '%s'%s" % (words[i], ", quoted" if quoted else "")
    return None


PYTHONS = ("python", "python3", "py", "pythonw")
LAUNCHER_PS_PARAMS = ("commandline", "workingdirectory", "minfreegb")
LAUNCHER_FORM = ("use the hub's own launcher with literal arguments: `sh tools/start-hidden.sh <dir> <log> <command> "
                 "[args]` or `powershell -NoProfile -ExecutionPolicy Bypass -File tools/start-hidden.ps1 "
                 "-CommandLine '<command line>' -WorkingDirectory '<dir>'`")


def launcher_kind(word):
    """'sh' / 'ps1' when the word names a start-hidden launcher script (or a look-alike), else None."""
    b = str(word).replace("\\", "/").rsplit("/", 1)[-1].lower()
    if b.endswith("start-hidden.sh"):
        return "sh"
    if b.endswith("start-hidden.ps1"):
        return "ps1"
    if "start-hidden" in b:   # start-hidden, start-hidden.sh.bak ...: a look-alike, judged (and refused) as one
        return "ps1" if ".ps1" in b else "sh"
    return None


def resolve_dir(word, ctx):
    """A literal directory argument -> normalized absolute path; None when it cannot be resolved."""
    if str(word).strip() in ("$PWD", "${PWD}", ".", "$(pwd)", "$pwd"):
        return ctx.cwds[-1]
    s = expand(word)
    if s is None:
        return None
    s = msys(s)
    return norm(s if os.path.isabs(s) else os.path.join(ctx.cwds[-1], s))


PATHEXT_SHADOW = ("", ".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
                  ".msc")
PKG_SUB_DENY = ("dlx", "create", "init", "add", "install", "i", "ci", "remove", "rm", "uninstall", "un", "publish",
                "link", "ln", "unlink", "patch", "patch-commit", "up", "update", "upgrade", "import", "env", "setup",
                "self-update", "global", "explore", "edit", "rebuild", "rb", "audit", "pack", "deploy", "exec-env",
                "node", "set", "config", "c", "plugin", "policies", "workspaces", "workspace", "recursive", "-r")
NPM_SUB_OK = ("run", "run-script", "rum", "urn", "start", "test", "t", "tst", "restart", "stop", "exec", "x")
PKG_DIR_OPTS = ("--prefix", "-c", "--call", "-C", "--dir", "--cwd", "-w", "--workspace-root", "--workspace",
                "--workspaces", "-ws", "--filter", "-F", "--global", "-g", "--location", "--userconfig",
                "--globalconfig", "--node-options", "--script-shell", "--shell")


def with_pwd(word, cwd):
    """Replace $PWD / ${PWD} / $pwd / $(pwd) in a word by `cwd` (the guard knows the directory; the hook
    process's own PWD variable would be the wrong one)."""
    return re.sub(r"\$\{PWD\}|\$\(pwd\)|(?i:\$pwd)(?![A-Za-z0-9_])", lambda m: cwd.replace("\\", "/"), str(word))


def inside_code_roots(word, ctx):
    """A script path the launcher may run: inside the hub, a registered repository or the system temp
    directory, never inside .git. -> True / False."""
    # $PWD was expanded by the shell that ran the launcher, in the directory before the launch.
    s = expand(with_pwd(word, ctx.cwds[-2] if len(ctx.cwds) > 1 else ctx.cwds[-1]))
    if s is None:
        return False
    s = msys(s)
    p = norm(s if os.path.isabs(s) else os.path.join(ctx.cwds[-1], s))
    if ".git" in re.split(r"[\\/]", p):
        return False
    roots = [norm(HUB)] + temp_roots() + [norm(msys(r)) for r in ctx.write_roots]
    return any(is_within(p, r) for r in roots)


def check_output_path(word, ctx, what):
    """A file a command writes by itself (a launcher log, a redirection inside a launched command line, git
    --output): only the hub's tmp/ results/ worktrees/, the system temp directory or a registered repository,
    never inside .git or .claude."""
    s = expand(str(word).strip().strip("'\""))
    if s is None or nonliteral(word):
        deny("%s '%s' is not a literal path, so where it writes cannot be checked - %s." % (what, shown(word),
                                                                                            LITERAL_FORM))
    s = msys(s)
    p = norm(s if os.path.isabs(s) else os.path.join(ctx.cwds[-1], s))
    parts = [x.lower() for x in re.split(r"[\\/]", p)]
    roots = [norm(os.path.join(HUB, d)) for d in ("tmp", "results", "worktrees")] + temp_roots() + \
        [norm(msys(r)) for r in ctx.write_roots]
    if ".git" in parts or ".claude" in parts or not any(is_within(p, r) for r in roots):
        deny("%s '%s' is blocked: a command may write files only under the hub's tmp/, results/ or worktrees/, "
             "the system temp directory or a registered repository, and never inside .git or .claude." %
             (what, word))


def parse_python(args):
    """-> (kind, value): kind = code | module | script | info | stdin."""
    j = 0
    info = False
    while j < len(args):
        a = str(args[j])
        if a == "-":
            return "stdin", None
        if a == "--":
            j += 1
            break
        if a.startswith("--"):
            if a in ("--version", "--help", "--help-env", "--help-xoptions", "--help-all"):
                info = True
            j += 2 if a == "--check-hash-based-pycs" else 1
            continue
        if a.startswith("-") and len(a) > 1:
            if re.match(r"^-\d", a) or a.startswith("-V:"):   # py -3 / py -3.12 / py -V:3.12
                j += 1
                continue
            k = 1
            while k < len(a):
                ch = a[k]
                if ch == "c":
                    return "code", None
                if ch == "m":
                    val = a[k + 1:] or (str(args[j + 1]) if j + 1 < len(args) else "")
                    return "module", val
                if ch in "WX":
                    if k + 1 == len(a):
                        j += 1
                    break
                if ch in "Vh?":
                    info = True
                k += 1
            j += 1
            continue
        return "script", args[j]
    if j < len(args):
        return "script", args[j]
    return ("info", None) if info else ("stdin", None)


def parse_node(args):
    """-> (kind, value): kind = code | script | test | info | stdin."""
    j = 0
    while j < len(args):
        a = str(args[j])
        if a == "-":
            return "stdin", None
        if a == "--":
            j += 1
            break
        name = a.split("=", 1)[0]
        if name in ("--eval", "--print"):
            return "code", None
        if name in ("--test", "--run"):
            return "test", None
        if name in ("--version", "--help", "--check", "--v8-options"):
            return "info", None
        if a.startswith("--"):
            j += 2 if a in ("--require", "--import", "--loader", "--experimental-loader", "--input-type",
                            "--conditions", "--env-file", "--title", "--inspect-port") else 1
            continue
        if a.startswith("-") and len(a) > 1:
            flags = a[1:]
            if "e" in flags or "p" in flags:
                return "code", None
            if "v" in flags or "h" in flags or "c" in flags:
                return "info", None
            j += 2 if flags[-1] in "rC" else 1
            continue
        return "script", args[j]
    if j < len(args):
        return "script", args[j]
    return "stdin", None


def check_launched(raw, words, dialect, ctx):
    """What a hidden launcher starts: one program from the allowlist, by bare name, with literal arguments,
    no inline code, scripts only from the hub / a registered repository, no package downloads. Returns "cmd"
    when the program is the `cmd.exe /c` wrapper (its inner command line is judged the same way)."""
    allowed = ", ".join(sorted(ctx.launcher_allow)) or "nothing"

    def fail(why):
        deny("the hidden launcher starts only programs on its allowlist (control/hub-config.json -> "
             "resources.launcher_allow; now: %s), named by their bare name with literal arguments: %s; %s."
             % (allowed, why, LAUNCHER_FORM))

    require_literal(words, "the hidden launcher's command")
    for k, w in enumerate(raw):   # output redirections: a log file only where logs belong
        # (an attached target may be quoted - >"C:/x.log" - so the attached form is checked even then)
        if not getattr(w, "quoted", False) and REDIR_OP.match(w) and ">" in w and not w.endswith("&") \
                and k + 1 < len(raw):
            check_output_path(raw[k + 1], ctx, "the launched command's output file")
        elif REDIR_ATTACHED.match(w) and ">" in w:
            tgt = re.sub(r"^(?:\d+|&|\*)?(?:>>?|>\|)", "", str(w))
            if not tgt.startswith("&"):
                check_output_path(tgt, ctx, "the launched command's output file")
    if not words:
        fail("no program")
    prog = str(words[0])
    if re.search(r"[\\/:]", prog):
        fail("'%s' is a path - name the program by its bare name so PATH resolves it" % prog)
    b = base_cmd(prog)
    args = [str(a) for a in words[1:]]
    if b == "cmd" and dialect == "cmd":
        j = 0
        while j < len(args) and args[j].lower() in ("/d", "/s", "/q", "/e:on", "/e:off", "/v:off"):
            j += 1
        if j >= len(args) or args[j].lower() != "/c" or j + 1 >= len(args):
            fail("cmd.exe only as `cmd.exe /c \"<allowed program> <args> > <log> 2>&1\"`")
        return "cmd"
    if b not in ctx.launcher_allow:
        fail("'%s' is not on it" % prog)
    if IS_WIN or dialect == "cmd":
        wd = ctx.cwds[-1]
        for ext in PATHEXT_SHADOW:
            if os.path.isfile(os.path.join(wd, b + ext)):
                fail("the working directory holds '%s%s', which Windows would run instead of the real %s" %
                     (b, ext, b))
    if b in PYTHONS:
        kind, val = parse_python(args)
        if kind == "code":
            fail("inline code (python -c) cannot be checked")
        if kind == "stdin":
            fail("python with no script reads its code from stdin")
        if kind == "module" and str(val).split(".", 1)[0].lower() in ("pip", "pip3", "pipx", "ensurepip", "uv"):
            fail("python -m %s installs packages from elsewhere" % val)
        if kind == "script" and not inside_code_roots(val, ctx):
            fail("the script '%s' is outside the hub, the registered repositories and the temp directory" % val)
        return None
    if b == "node":
        kind, val = parse_node(args)
        if kind == "code":
            fail("inline code (node -e / -p) cannot be checked")
        if kind == "stdin":
            fail("node with no script reads its code from stdin")
        if kind == "script" and not inside_code_roots(val, ctx):
            fail("the script '%s' is outside the hub, the registered repositories and the temp directory" % val)
        return None
    if b in ("npm", "pnpm", "yarn", "npx"):
        pos = []
        for a in args:
            if a == "--":
                break
            name = a.split("=", 1)[0]
            if name in PKG_DIR_OPTS or name in ("-y", "--yes", "-p", "--package"):
                fail("'%s %s' runs a package or a shell command from elsewhere" % (b, a))
            if not a.startswith("-"):
                pos.append(a)
        sub = pos[0].lower() if pos else ""
        binary = None
        if b == "npx":
            binary = pos[0] if pos else ""
        elif b == "npm":
            if sub not in NPM_SUB_OK:
                fail("npm '%s' is not a run/start/test/exec of the project's own scripts" % (sub or "(none)"))
            if sub in ("exec", "x"):
                binary = pos[1] if len(pos) > 1 else ""
        else:
            if not sub or sub in PKG_SUB_DENY:
                fail("%s '%s' installs, downloads or changes packages" % (b, sub))
            if sub in ("exec", "x"):
                binary = pos[1] if len(pos) > 1 else ""
        if binary is not None:
            bindir = os.path.join(ctx.cwds[-1], "node_modules", ".bin")
            if not binary or re.search(r"[@/\\:]", binary[1:] if binary.startswith("@") else binary) or not any(
                    os.path.isfile(os.path.join(bindir, binary + e)) for e in ("", ".cmd", ".exe")):
                fail("'%s' is not a tool installed in the working directory's node_modules/.bin, so %s would "
                     "download and run a package from the registry" % (binary or "(none)", b))
    return None


def check_launcher(path_word, rest, ctx, subs, depth):
    """tools/start-hidden.sh / .ps1 start ANY command detached: the command they wrap is judged by every rule,
    and only this hub's own copy of the launcher may be used (a look-alike elsewhere is denied)."""
    kind = launcher_kind(path_word)
    own = norm(os.path.join(HUB, "tools", "start-hidden." + kind))
    p = resolve_dir(path_word, ctx)
    if p is None or p != own:
        deny("'%s' is not this hub's own launcher (tools/start-hidden.%s), so what it starts cannot be checked; "
             "%s." % (path_word, kind, LAUNCHER_FORM))
    if kind == "sh":
        if len(rest) < 3:
            deny("the hidden launcher needs <dir> <log> <command>; its arguments could not be parsed, so the "
                 "command it starts cannot be checked - %s." % LAUNCHER_FORM)
        workdir, inner = rest[0], list(rest[2:])
        require_literal(rest[1:], "the hidden launcher's command")
        check_output_path(rest[1], ctx, "the hidden launcher's log file")
        dialect = "bash"
    else:
        require_literal(rest, "the hidden launcher's -CommandLine")
        named, pos = {}, []
        k = 0
        while k < len(rest):
            a = rest[k]
            if a.startswith("-") and len(a) > 1 and getattr(a, "quoted", False) and ":" not in a:
                deny("the hidden launcher's argument '%s' starts with a dash, so how it binds cannot be told - %s."
                     % (a, LAUNCHER_FORM))
            if a.startswith("-") and len(a) > 1:
                name, colon, val = a[1:].partition(":")
                hits = [p_ for p_ in LAUNCHER_PS_PARAMS if p_.startswith(name.lower())] if name else []
                if len(hits) != 1 or hits[0] in named:
                    deny("the hidden launcher's parameter '%s' could not be parsed, so the command it starts cannot "
                         "be checked - %s." % (a, LAUNCHER_FORM))
                if not colon:
                    k += 1
                    if k >= len(rest):
                        deny("the hidden launcher's parameter '%s' has no value - %s." % (a, LAUNCHER_FORM))
                    val = rest[k]
                named[hits[0]] = val
            else:
                pos.append(a)
            k += 1
        for p_ in LAUNCHER_PS_PARAMS:
            if p_ not in named and pos:
                named[p_] = pos.pop(0)
        if pos or not str(named.get("commandline") or "").strip():
            deny("the hidden launcher's arguments could not be parsed (the command line must be ONE quoted "
                 "-CommandLine value), so the command it starts cannot be checked - %s." % LAUNCHER_FORM)
        workdir = named.get("workingdirectory")
        inner = None
    wd = resolve_dir(workdir, ctx) if workdir is not None else ctx.cwds[-1]
    if wd is None:
        deny("the hidden launcher's working directory '%s' is not a literal path, so the command it starts "
             "cannot be checked - %s." % (workdir, LAUNCHER_FORM))
    ctx.cwds.append(wd)
    ctx.launch += 1
    try:
        if inner is not None:
            analyze_simple(inner, dialect, ctx, subs, depth + 1)
        else:
            # Win32_Process.Create runs the line as is: every program in it must be on the launcher's
            # allowlist (cmd.exe /c only as a wrapper of one), and every other rule applies too.
            analyze(named["commandline"], "cmd", ctx, depth + 1)
    finally:
        ctx.launch -= 1
        ctx.cwds.pop()


START_PROCESS_SWITCHES = ("loaduserprofile", "nonewwindow", "passthru", "wait", "usenewenvironment")
START_PROCESS_VALUES = ("credential", "workingdirectory", "redirectstandarderror", "redirectstandardinput",
                        "redirectstandardoutput", "verb", "windowstyle", "environment")


def check_start_process(args, ctx, depth):
    """PowerShell Start-Process <file> [-ArgumentList ...]: the started program is judged like a command."""
    filepath, arglist, wd, pos = None, [], None, []
    k = 0
    while k < len(args):
        a = args[k]
        al = a.lower()
        if al.startswith("-") and len(al) > 1 and not getattr(a, "quoted", False):
            name = al[1:].split(":", 1)[0]
            if name in ("filepath", "path", "pspath") or (len(name) >= 2 and "filepath".startswith(name)):
                filepath = args[k + 1] if k + 1 < len(args) else None
                k += 2
                continue
            if name in ("argumentlist", "args") or (len(name) >= 2 and "argumentlist".startswith(name)):
                rest = args[k + 1:]
                stop = next((n for n, w in enumerate(rest) if w.startswith("-") and not getattr(w, "quoted", False)),
                            len(rest))
                arglist = list(rest[:stop])
                k += 1 + stop
                continue
            if any(s.startswith(name) for s in START_PROCESS_SWITCHES):
                k += 1
                continue
            if any(v.startswith(name) for v in START_PROCESS_VALUES):
                if "workingdirectory".startswith(name) and k + 1 < len(args):
                    wd = args[k + 1]
                k += 2
                continue
            k += 1
            continue
        pos.append(a)
        k += 1
    if filepath is None and pos:
        filepath = pos.pop(0)
    if not arglist and pos:
        arglist = pos
    if not filepath:
        return
    require_literal([filepath] + list(arglist), "the program handed to Start-Process")
    if launcher_kind(filepath):
        deny("Start-Process of the hidden launcher hides the command it starts - %s." % LAUNCHER_FORM)
    line = " ".join([str(filepath)] + [str(w).replace(",", " ") for w in arglist])
    d = resolve_dir(wd, ctx) if wd is not None else ctx.cwds[-1]
    ctx.cwds.append(d or ctx.cwds[-1])
    try:
        analyze(line, "cmd", ctx, depth + 1)
    finally:
        ctx.cwds.pop()


def check_git_env(words):
    """Bash assignments (FOO=1 cmd, env FOO=1 cmd, export FOO=1): GIT_* only from the safe list."""
    for w in words:
        m = re.match(r"^(GIT_[A-Za-z0-9_]*)\+?=(.*)$", str(w), re.S)
        if m and not git_env_ok(m.group(1), m.group(2)):
            deny(GIT_ENV_MSG % m.group(1))


SUB_RUNNERS = ("deno", "bun", "perl", "ruby", "php", "lua", "osascript", "wscript", "cscript", "mshta", "make",
               "gmake", "npm", "npx", "pnpm", "yarn", "rscript", "java", "dotnet", "go", "cargo", "gradle",
               "gradlew", "mvn", "mvnw", "ant", "rake", "invoke-command", "icm", "start-job", "sajb")


def check_code_runner(cmd, prog, args, dialect, ctx, fed):
    """Inline code (-c / -e ...) anywhere; inside a substitution also any script or interpreter run."""
    kind = None
    if cmd in PYTHONS:
        kind, val = parse_python([str(a) for a in args])
    elif cmd == "node":
        kind, val = parse_node([str(a) for a in args])
    elif cmd in INLINE_CODE:
        flags = INLINE_CODE[cmd]
        for a in args:
            a = str(a)
            if a == "--":
                break
            if a.split("=", 1)[0] in flags or (a.startswith("-") and not a.startswith("--") and
                                               any(len(f) == 2 and f[1] in a[1:] for f in flags)):
                kind = "code"
                break
    if kind == "code":
        deny("inline code handed to %s (-c / -e / eval) cannot be checked by the guard. Write the code to a file "
             "under the hub's tmp/ and run that file, or run the commands themselves." % cmd)
    if not ctx.sub_depth or ctx.launch:
        return
    why = None
    if cmd in PYTHONS:
        ok = kind == "info" or (kind == "script" and is_hub_tool(val, ctx))
        why = None if ok else "python runs code other than one of this hub's own tools/*.py"
    elif cmd == "node":
        why = None if kind == "info" else "node runs a script"
    elif cmd in SUB_RUNNERS:
        why = "%s runs project scripts or code" % cmd
    elif str(prog).lower().endswith(SCRIPT_EXT):
        why = "'%s' is a script" % prog
    elif re.search(r"[\\/]", str(prog)) and cmd != "git":
        why = "'%s' is a program given by a path" % prog
    if why:
        deny("a command substitution runs a script or an interpreter (%s), and whatever it does rides on the "
             "command around it unseen. Run it as a command of its own." % why)


def is_hub_tool(word, ctx):
    s = expand(str(word))
    if s is None:
        return False
    s = msys(s)
    p = norm(s if os.path.isabs(s) else os.path.join(ctx.cwds[-1], s))
    return os.path.dirname(p) == norm(os.path.join(HUB, "tools")) and p.endswith(".py")


def check_hub_tool(args, ctx):
    """`--apply` of the hub's cleanup tools is the main session's job (CLAUDE.md §20): denied in a subagent."""
    if not ctx.subagent:
        return
    script = next((a for a in args if not a.startswith("-")), "")
    b = str(script).replace("\\", "/").rsplit("/", 1)[-1].lower()
    if b in ("hub_cleanup.py", "stand_reaper.py") and "--apply" in args:
        deny("%s --apply is run only by the main session; a worker or QA stops only the processes it started "
             "itself (by pid) and deletes nothing (CLAUDE.md §20)." % b)


def check_program(words, i, dialect):
    """The program a command runs must be named literally. In PowerShell a bare `$x` or `$(...)` statement only
    prints a value; it runs something only behind the call operator & or the dot-source operator."""
    w = words[i]
    if dialect == "ps":
        if nonliteral(w) or getattr(w, "glob", False):
            if not any(str(x) in ("&", ".") and not getattr(x, "quoted", False) for x in words[:i]):
                return
        else:
            return
    if nonliteral(w):
        deny("the program to run is '%s', which the shell computes at run time, so what it runs cannot be "
             "checked - %s." % (shown(w), LITERAL_FORM))
    if getattr(w, "glob", False) and str(w) not in ("[", "[[", "?"):
        deny("the program to run is the wildcard '%s', so what it runs cannot be checked - %s." % (w, LITERAL_FORM))


def analyze_simple(words, dialect, ctx, subs, depth):
    herestrings = []
    raw = words
    if dialect in ("bash", "ps") or ctx.launch:
        words, herestrings = strip_redirections(words)
    if ctx.launch and check_launched(raw, words, dialect, ctx) != "cmd":
        return
    i = 0
    if dialect == "bash":
        while i < len(words) and ASSIGN.match(words[i]):
            i += 1
        if i < len(words) and words[i] in (".", "source") and not getattr(words[i], "quoted", False):
            deny("sourcing a script (source / .) runs code the guard cannot check. Run the commands themselves, "
                 "or call the tool directly (a virtualenv: its bin/python, not `source .../activate`).")
    i = skip_prefixes(words, i)
    check_git_env(words[:i])
    if i >= len(words):
        return
    check_program(words, i, dialect)
    if dialect == "cmd" and not getattr(words[i], "quoted", False) and re.search(r"[\\/:]", words[i]):
        # CreateProcess resolves an unquoted spaced path: C:/Program Files/x/rm.exe -rf ... runs rm.exe.
        for n in range(1, min(7, len(words) - i)):
            cand = Word(" ".join(words[i:i + n + 1]))
            if re.search(r"(?i)\.(?:exe|com|bat|cmd)$", cand):
                cand.quoted = True
                analyze_simple(list(words[:i]) + [cand] + list(words[i + n + 1:]), dialect, ctx, subs, depth)
                break
    cmd = base_cmd(words[i])
    args = words[i + 1:]
    heredocs = [int(k) for a in args for k in HEREDOC_REF.findall(a)]
    if cmd in ("export", "declare", "typeset", "readonly", "local", "setx"):
        check_git_env([a for a in args if not a.startswith("-")] if cmd != "setx" else
                      ["%s=%s" % (args[0], args[1])] if len(args) >= 2 else [])
    check_code_runner(cmd, words[i], args, dialect, ctx, bool(heredocs or herestrings))
    if cmd == "find":
        for a in args:
            if a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"):
                deny("find %s runs a command or deletes/writes files for every match, out of sight of every rule. "
                     "List the matches with find, then act on literal paths." % a)
    if dialect == "bash" and (cmd == "alias" and any("=" in a for a in args) or
                              cmd == "shopt" and "expand_aliases" in args):
        deny("defining a shell alias hides the command that actually runs - call the program by its own name.")
    if cmd in ("cp", "copy", "xcopy", "robocopy", "mv", "move", "copy-item", "cpi", "move-item", "mi", "ln",
               "install", "rsync", "new-item", "ni") and any("start-hidden" in str(a).lower() for a in args):
        deny("copying or linking the hidden launcher makes a look-alike that the launcher rules no longer pin. "
             "Run the hub's own tools/start-hidden.* from the hub root.")
    if cmd == "watch":
        j = 0
        while j < len(args) and args[j].startswith("-"):
            j += 2 if args[j] in ("-n", "--interval") else 1
        require_literal(args[j:], "the command handed to watch")
        analyze(" ".join(args[j:]), "bash", ctx, depth + 1)
        return
    if cmd in ("send-pack", "git-send-pack", "git-receive-pack", "git-upload-pack", "git-http-push"):
        deny("%s talks to a remote directly, outside the push rules. Use a plain `git push`." % cmd)

    if cmd in ("cd", "pushd", "chdir", "set-location", "sl", "push-location"):
        track_cd(args, ctx)
        return
    if cmd == "git":
        analyze_git(args, dialect, ctx, subs, git_launch(raw, words, i, depth))
        return
    if cmd in ("git-filter-repo", "git-filter-branch"):
        deny("rewriting history (%s) is blocked. History is never rewritten here." % cmd)
    if launcher_kind(cmd):   # executed directly: ./tools/start-hidden.sh ..., & tools\start-hidden.ps1 ...
        check_launcher(words[i], args, ctx, subs, depth)
        return
    if cmd in PYTHONS:
        check_hub_tool(args, ctx)
    if cmd in POSIX_SHELLS:
        j = 0
        script = None
        has_c = stdin_flag = launched = False
        while j < len(args):
            a = args[j]
            if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                has_c = True
                if j + 1 < len(args):
                    require_literal(args[j + 1:j + 2], "the command handed to %s -c" % cmd)
                    analyze(args[j + 1], "bash", ctx, depth + 1)
                break
            if a in ("-o", "+o", "-O", "+O"):
                j += 2
                continue
            if a.startswith("-") or a.startswith("+"):
                stdin_flag = stdin_flag or (a.startswith("-") and not a.startswith("--") and "s" in a[1:])
                j += 1
                continue
            if launcher_kind(a):
                launched = True
                check_launcher(a, args[j + 1:], ctx, subs, depth)
            else:
                require_literal([a], "the script handed to %s" % cmd)
                script = a
            break
        if not has_c and not launched:
            if (script is None or stdin_flag) and not heredocs and not herestrings:
                deny("%s with no -c command reads its script from stdin (a pipe such as `... | %s`), which "
                     "the guard cannot check. Run the commands themselves." % (cmd, cmd))
            if script is not None and (ctx.sub_depth or ctx.launch):
                deny("a command substitution runs the script '%s' through %s, and whatever it does rides on "
                     "the command around it unseen. Run it as a command of its own." % (script, cmd))
        for k in heredocs:
            analyze(ctx.bodies[k], "bash", ctx, depth + 1)
        for h in herestrings:
            analyze(h, "bash", ctx, depth + 1)
        return
    if cmd in PS_SHELLS:
        for j, a in enumerate(args):
            al = a.lower()
            if al == "-ec" or (len(al) >= 2 and "-encodedcommand".startswith(al)):
                deny("an encoded PowerShell command cannot be inspected. Run the command in plain text.")
            if len(al) >= 2 and "-command".startswith(al):
                require_literal(args[j + 1:], "the command handed to %s -Command" % cmd)
                if [str(x) for x in args[j + 1:j + 2]] == ["-"]:
                    deny("%s -Command - reads its commands from stdin, which the guard cannot check." % cmd)
                analyze(" ".join(args[j + 1:]), "ps", ctx, depth + 1)
                break
            if al in ("-file", "-f") or (not al.startswith("-") and al.endswith(".ps1")):
                k = j + 1 if al.startswith("-") else j
                if k < len(args) and launcher_kind(args[k]):
                    check_launcher(args[k], args[k + 1:], ctx, subs, depth)
                elif ctx.sub_depth or ctx.launch:
                    deny("a command substitution runs a PowerShell script through %s, and whatever it does rides "
                         "on the command around it unseen. Run it as a command of its own." % cmd)
                break
        for k in heredocs:
            analyze(ctx.bodies[k], "ps", ctx, depth + 1)
        for h in herestrings:
            analyze(h, "ps", ctx, depth + 1)
        return
    if cmd == "cmd":
        for j, a in enumerate(args):
            if a.lower() in ("/c", "/k", "/r", "//c", "//k"):
                require_literal(args[j + 1:], "the command handed to cmd %s" % a)
                analyze(" ".join(args[j + 1:]), "cmd", ctx, depth + 1)
                break
        return
    if dialect == "cmd" and cmd == "start":
        # start ["title"] [/flags] <program> [args]: the program runs detached - judge it like any command.
        j = 0
        if j < len(args) and getattr(args[j], "quoted", False):
            j += 1
        while j < len(args) and args[j].startswith("/"):
            j += 2 if args[j].lower() == "/d" else 1
        if j < len(args):
            require_literal(args[j:], "the program handed to start")
            analyze_simple(list(args[j:]), "cmd", ctx, subs, depth + 1)
        return
    if dialect == "ps" and cmd in ("start-process", "saps", "start"):
        check_start_process(args, ctx, depth)
        return
    if cmd == "eval" and dialect == "bash":
        require_literal(args, "the command handed to eval")
        analyze(" ".join(args), "bash", ctx, depth + 1)
        return
    if cmd in ("invoke-expression", "iex") and dialect == "ps":
        code = [a for a in args if not a.lower().startswith("-c")]
        if not code:
            deny("Invoke-Expression with no literal command (piped or parenthesised input) cannot be checked - %s."
                 % LITERAL_FORM)
        require_literal(code, "the command handed to Invoke-Expression")
        analyze(" ".join(a for a in args if not a.lower().startswith("-c")), "ps", ctx, depth + 1)
        return
    if cmd == "wsl":
        j = 0
        while j < len(args) and args[j].startswith("-"):
            if args[j] in ("-e", "--exec", "--"):
                j += 1
                break
            j += 2 if args[j] in ("-d", "--distribution", "-u", "--user", "--cd") else 1
        require_literal(args[j:], "the command handed to wsl")
        analyze(" ".join(args[j:]), "bash", ctx, depth + 1)
        return
    if dialect == "bash" and cmd == "rm":
        rm_posix(args, ctx)
    elif dialect == "ps" and cmd in ("remove-item", "rm", "ri", "rmdir", "rd", "del", "erase"):
        rm_ps(args, ctx)
    elif dialect == "cmd" and cmd in ("rd", "rmdir", "del", "erase"):
        rm_cmd(args, ctx)
    elif dialect == "cmd" and cmd == "rm":   # rm.exe (Git's usr/bin on PATH) reached through CreateProcess / cmd
        rm_posix(args, ctx)
    elif dialect == "cmd" and cmd in ("remove-item", "ri"):
        rm_ps(args, ctx)


def track_cd(args, ctx):
    target = None
    for j, a in enumerate(args):
        if a.lower() in ("-path", "-literalpath", "-lp") and j + 1 < len(args):
            target = args[j + 1]
    if target is None:
        plain = [a for a in args if not a.startswith("-")]
        target = plain[0] if plain else "~"
    if target == "-":
        return
    s = expand(target)
    if s is None:
        return
    s = msys(s)
    if not os.path.isabs(s):
        s = os.path.join(ctx.cwds[-1], s)
    ctx.cwds.append(norm(s))


def rm_posix(args, ctx):
    recursive = any(nonliteral(a) for a in args)   # a computed word may be -rf: judge every target
    targets = []
    opts = True
    for a in args:
        if opts and a == "--":
            opts = False
            continue
        if opts and a.startswith("--"):
            recursive = recursive or a == "--recursive"
            continue
        if opts and a.startswith("-") and len(a) > 1:
            recursive = recursive or "r" in a[1:] or "R" in a[1:]
            continue
        targets.append(a)
    if recursive:
        check_delete(targets, ctx, "rm -r")


def rm_ps(args, ctx):
    recursive = any(nonliteral(a) for a in args)
    targets = []
    i = 0
    while i < len(args):
        a = args[i]
        al = a.lower()
        if al in ("/s", "/q", "/f"):
            recursive = recursive or al == "/s"
            i += 1
            continue
        if al.startswith("-") and len(al) > 1:
            name = al[1:].split(":", 1)[0]
            if name and "recurse".startswith(name):
                recursive = True
            elif (len(name) >= 2 and ("path".startswith(name) or "literalpath".startswith(name))) \
                    or name in ("lp", "pspath"):
                if ":" in a[1:]:
                    targets.append(a.split(":", 1)[1])
                elif i + 1 < len(args):
                    targets.append(args[i + 1])
                    i += 1
            elif name in ("include", "exclude", "filter", "credential", "stream"):
                i += 1
            i += 1
            continue
        targets.extend(p.strip() for p in a.split(",") if p.strip())
        i += 1
    if recursive:
        check_delete(targets, ctx, "Remove-Item -Recurse")


def rm_cmd(args, ctx):
    if any(a.lower() in ("/s", "//s") or nonliteral(a) for a in args):
        check_delete([a for a in args if not a.startswith("/")], ctx, "a recursive rd/del")


# ----------------------------------------------------------------------------------------- git rules

READONLY_GIT = frozenset((
    "log", "diff", "show", "status", "rev-parse", "merge-base", "ls-files", "ls-tree", "ls-remote", "blame",
    "grep", "cat-file", "describe", "shortlog", "rev-list", "for-each-ref", "show-ref", "name-rev", "diff-tree",
    "diff-files", "diff-index", "whatchanged", "count-objects", "var", "version", "help", "check-ignore",
    "check-attr", "cherry", "range-diff", "show-branch"))


def opt_is(t, *fulls):
    """git (parse-options) accepts any unique prefix of a long option: --forc means --force. True when the
    long option `t` (its name before =) is such a prefix of one of `fulls`."""
    name = str(t).split("=", 1)[0]
    return name.startswith("--") and len(name) >= 3 and any(f.startswith(name) for f in fulls)


def check_git_location(val, opt, ctx):
    s = expand(str(val)) if val else None
    if s is None or nonliteral(val):
        deny("git %s '%s' is not a literal path - %s." % (opt, shown(val), LITERAL_FORM))
    s = msys(s)
    p = norm(s if os.path.isabs(s) else os.path.join(ctx.cwds[-1], s))
    roots = [norm(HUB)] + temp_roots() + [norm(msys(r)) for r in ctx.write_roots] + ([ctx.coord] if ctx.coord else [])
    if not any(is_within(p, r) for r in roots):
        deny("git %s '%s' points outside the hub, the registered repositories and the temp directory. Work in "
             "a registered repository with git -C <repo> instead." % (opt, val))


def check_git_options(sub, rest, ctx):
    """Options of any git subcommand that write files, run programs or skip hooks."""
    k = 0
    while k < len(rest):
        t = str(rest[k])
        if t == "--":
            break
        name = t.split("=", 1)[0]
        if opt_is(t, "--no-verify") and len(name) >= 5:
            deny(HOOKS_MSG)
        if len(name) >= 4 and opt_is(t, "--upload-pack", "--receive-pack", "--exec"):
            deny("git %s %s makes git run another program on the remote side or locally. Use the default." %
                 (sub, t))
        if sub == "clone" and (t == "-u" or (t.startswith("-u") and not t.startswith("--"))):
            deny("git clone -u (--upload-pack) runs another program. Use the default.")
        if sub == "difftool" and (t == "-x" or opt_is(t, "--extcmd") and len(name) >= 5):
            deny("git difftool --extcmd runs an arbitrary program. Read the diff with git diff.")
        out = None
        if len(name) >= 5 and opt_is(t, "--output", "--output-directory"):
            out = t.split("=", 1)[1] if "=" in t else (rest[k + 1] if k + 1 < len(rest) else "")
            k += 0 if "=" in t else 1
        elif sub in ("format-patch", "archive") and t.startswith("-o") and not t.startswith("--"):
            out = t[2:] or (rest[k + 1] if k + 1 < len(rest) else "")
            k += 0 if t[2:] else 1
        if out is not None:
            check_output_path(out, ctx, "git %s output" % sub)
        k += 1
    if sub == "submodule" and any(str(t).lower() == "foreach" for t in rest):
        deny("git submodule foreach runs a shell command in every submodule, out of sight of every rule. Run "
             "the git command in each submodule with git -C <path>.")
    if sub == "bisect" and rest and str(rest[0]).lower() == "run":
        deny("git bisect run runs a script for every step, out of sight of every rule. Bisect by hand.")


def analyze_git(args, dialect, ctx, subs, launch=None):
    """`launch`: how git was reached when not as the plain first word of a top-level command (git_launch)."""
    i = 0
    cfgs = []
    cpath = None
    while i < len(args):
        a = args[i]
        if a == "-C":
            cpath = args[i + 1] if i + 1 < len(args) else None
            i += 2
            continue
        if a == "-c":
            if i + 1 < len(args):
                cfgs.append(args[i + 1])
            i += 2
            continue
        if a == "--config-env" or a.startswith("--config-env="):
            deny("git --config-env takes a config value from an environment variable, so what git does cannot be "
                 "checked (core.fsmonitor, core.pager, diff.external ... run commands). Leave git's config alone.")
        if a.startswith("--exec-path="):
            deny("git --exec-path=<dir> makes git run its subcommands from another folder. Leave it unset.")
        if a in ("--git-dir", "--work-tree") or a.startswith("--git-dir=") or a.startswith("--work-tree="):
            val = a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
            check_git_location(val, a.split("=", 1)[0], ctx)
            i += 1 if "=" in a else 2
            continue
        if a in ("--namespace", "--super-prefix", "--attr-source", "--list-cmds"):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        break
    require_literal(args[:i + 1], "the git command (its options or subcommand)")
    for c in cfgs:
        key = c.split("=", 1)[0].strip().lower()
        if key in IDENTITY_KEYS:
            deny(AUTHOR_MSG)
        if key == "core.hookspath":
            deny(HOOKS_MSG)
        if key.startswith("alias."):
            deny("a git alias set on the command line (-c %s) hides the git command that actually runs - "
                 "write that command out." % key)
        if not SAFE_GIT_C.match(key):
            deny("git -c %s is blocked: a config override can make git run commands (core.fsmonitor, core.pager, "
                 "diff.external, core.sshCommand, include.path ...) or push differently (remote.*.mirror). Only "
                 "display keys (color.*, core.quotepath, advice.* ...) may be set with -c." % key)
    if i >= len(args):
        return
    sub = args[i].lower()
    rest = list(args[i + 1:])
    check_git_options(sub, rest, ctx)
    if sub not in READONLY_GIT:
        # A computed argument could be --force, --hard, -D...: only a commit message may be computed.
        k = 0
        while k < len(rest):
            a = rest[k]
            if sub == "commit" and a in ("-m", "--message"):
                k += 2
                continue
            if sub == "commit" and (a.startswith("--message=") or (a.startswith("-m") and not a.startswith("--"))):
                k += 1
                continue
            require_literal([a], "git %s" % sub)
            k += 1
    base = ctx.cwds[-1]
    if cpath:
        s = expand(cpath)
        if s is not None:
            s = msys(s)
            base = norm(s if os.path.isabs(s) else os.path.join(base, s))
    rule = GIT_RULES.get(sub)
    if rule:
        rule(rest, dialect, ctx, subs, base)
    if sub == "push":
        # The `ask` rule in .claude/settings.json matches a command that starts `git push` and nothing else, so
        # any other spelling would push without the confirmation the contract requires.
        how = launch
        if not how and i:
            how = "'%s' comes between git and push" % " ".join(args[:i])
        quoted = getattr(args[i], "quoted", False)
        if not how and (args[i] != "push" or quoted):
            how = "push is written as '%s'%s" % (args[i], ", quoted" if quoted else "")
        if how:
            deny(PUSH_FORM_MSG % (how, PUSH_FORM_PS if dialect == "ps" else PUSH_FORM_BASH))
        if ctx.in_coord(base):
            coord_push(rest, ctx)


def coord_push(rest, ctx):
    """push_policy coordination: from the board clone only `git push origin <branch>`, nothing else."""
    words = [t for t in rest if t != "--"]
    if words != ["origin", ctx.coord_branch]:
        deny("in the coordination clone only `git push origin %s` is allowed (no options, no other remote or "
             "refspec, never forced or deleting); got `git push %s`. Board writes normally go through "
             "`python tools/hub.py net publish` (orchestration/07_HUB_OF_HUBS.md)." % (ctx.coord_branch,
                                                                                      " ".join(rest)))


def short_flags(t):
    return t[1:] if t.startswith("-") and not t.startswith("--") and len(t) > 1 else ""


def g_reset(rest, dialect, ctx, subs, base):
    toks = [t for t in rest if t not in ("-q", "--quiet")]
    if "--" in toks:
        k = toks.index("--")
        before, after = toks[:k], toks[k + 1:]
        if after and (not before or (len(before) == 1 and before[0].upper() == "HEAD")):
            return
    if any(opt_is(t, "--hard", "--merge", "--keep") for t in toks):
        deny("git reset --hard/--merge/--keep is blocked: it discards uncommitted work, and the tree may hold "
             "the user's or a peer's changes. Nothing here is ever reset.")
    deny("git reset is blocked except `git reset [HEAD] -- <paths>`: moving the branch rewrites local history. "
         "To unstage a file use `git restore --staged <file>`.")


def g_clean(rest, dialect, ctx, subs, base):
    for t in rest:
        if t == "--dry-run" or "n" in short_flags(t):
            return
    deny("git clean is blocked (only a dry run -n is allowed): it deletes untracked files that may be the "
         "user's or a peer's work, with no way back.")


def g_checkout(rest, dialect, ctx, subs, base):
    toks = [t for t in rest if t not in ("-q", "--quiet")]
    if not toks:
        return
    if "-b" in toks:
        k = toks.index("-b")
        if k + 1 < len(toks) and not toks[k + 1].startswith("-"):
            others = toks[:k] + toks[k + 2:]
            opts = [t for t in others if t.startswith("-")]
            pos = [t for t in others if not t.startswith("-")]
            if all(o in ("--track", "--no-track", "-t") for o in opts) and len(pos) <= 1 \
                    and "." not in pos:
                return
    deny("git checkout is blocked except `git checkout -b <new-branch>`: `checkout <path>`, `checkout -- "
         "<path>` and `checkout .` silently overwrite uncommitted work. Switch branches with `git switch "
         "<branch>`, create one with `git switch -c <name>`, unstage with `git restore --staged <file>`.")


def g_switch(rest, dialect, ctx, subs, base):
    for t in rest:
        if t in ("-f", "-C") or opt_is(t, "--discard-changes", "--force", "--force-create", "--orphan") or \
                any(ch in short_flags(t) for ch in "fC"):
            deny("git switch %s is blocked: it discards or overwrites work. A plain `git switch <branch>` "
                 "refuses when local changes would be lost - let it." % t)


def g_restore(rest, dialect, ctx, subs, base):
    staged = worktree = False
    for t in rest:
        if t == "--":
            break
        if t == "--staged":
            staged = True
        elif t.startswith("--") and t.split("=", 1)[0] not in ("--staged", "--quiet", "--source"):
            worktree = True   # --worktree, an abbreviation of it, or an option the guard does not know
        else:
            f = short_flags(t)
            staged = staged or "S" in f
            worktree = worktree or "W" in f
    if staged and not worktree:
        return
    deny("git restore of the working tree is blocked: it discards uncommitted changes. Only "
         "`git restore --staged <file>` (unstage) is allowed.")


def g_stash(rest, dialect, ctx, subs, base):
    if rest and rest[0].lower() in ("list", "show"):
        return
    deny("git stash is blocked (only `stash list` / `stash show`): stashing hides the user's or a peer's work "
         "in a shared tree, and pops lose it.")


def g_rebase(rest, dialect, ctx, subs, base):
    deny("git rebase is blocked: history is never rewritten here.")


def g_history(rest, dialect, ctx, subs, base):
    deny("rewriting refs or history (filter-branch, filter-repo, update-ref, prune) is blocked.")


def g_reflog(rest, dialect, ctx, subs, base):
    if rest and rest[0].lower() in ("expire", "delete"):
        deny("git reflog expire/delete is blocked: the reflog is the last way back to lost commits.")


def g_gc(rest, dialect, ctx, subs, base):
    if any(opt_is(t, "--prune") and len(t.split("=", 1)[0]) >= 4 for t in rest):
        deny("git gc --prune is blocked: it deletes unreachable commits that may still be needed. Plain "
             "`git gc` is fine.")


def g_push(rest, dialect, ctx, subs, base):
    for t in rest:
        if t == "--":
            continue
        if opt_is(t, "--force", "--force-with-lease", "--force-if-includes", "--delete", "--mirror", "--prune"):
            deny("git push %s is blocked: it overwrites or deletes remote history." % t)
        if t.startswith("--"):
            continue
        f = short_flags(t)
        if f:
            if "f" in f or "d" in f:
                deny("git push %s is blocked: it overwrites or deletes remote history." % t)
            continue
        if t.startswith("+") or (t.startswith(":") and len(t) > 1):
            deny("git push with the refspec '%s' is blocked: a leading + forces, a leading : deletes." % t)


def g_branch(rest, dialect, ctx, subs, base):
    force = False
    for t in rest:
        if t == "--":
            break
        if t.startswith("--"):
            force = force or opt_is(t, "--force")
            continue
        f = short_flags(t)
        if any(ch in f for ch in "DMC"):
            deny("git branch %s is blocked: it deletes or overwrites a branch. `git branch -d <merged>` is "
                 "allowed." % t)
        force = force or "f" in f
    if force:
        deny("git branch --force is blocked: it resets or deletes a branch regardless of its commits.")


def g_add(rest, dialect, ctx, subs, base):
    after_dd = False
    for t in rest:
        if t == "--":
            after_dd = True
            continue
        if not after_dd:
            if t in ("-A", "-u") or opt_is(t, "--all", "--update", "--no-ignore-removal") or \
                    any(ch in short_flags(t) for ch in "Au"):
                deny("git add %s is blocked: it stages everything, including the user's or a peer's changes. "
                     "Stage explicit task-owned paths: git add -- <paths>." % t)
            if t.startswith("-"):
                continue
        if t in (".", "./", ".\\", ":/", ":/*", ":(top)", "*", ":"):
            deny("git add %s is blocked: it stages everything, including the user's or a peer's changes. "
                 "Stage explicit task-owned paths: git add -- <paths>." % t)


def g_config(rest, dialect, ctx, subs, base):
    """Reading any key is fine. Writing is an allowlist: only display/convenience keys of the local repository
    (SAFE_GIT_CONFIG_WRITE). Identity keys are an author override, core.hooksPath a hook bypass, and keys such
    as core.fsmonitor, core.sshCommand, diff.external, alias.*, include.*, filter.*, remote.*.mirror|push run
    commands or turn the next plain push into a forced one."""
    read_opts = ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool", "-l",
                 "--list")
    plain_opts = ("--local", "--worktree", "--show-origin", "--show-scope", "--name-only", "--null", "-z",
                  "--includes", "--no-includes", "--bool", "--int", "--bool-or-int", "--path", "--expiry-date",
                  "--fixed-value", "--global", "--system")
    valued = ("--type", "--default", "-f", "--file", "--blob", "--comment")
    pos, reading, unknown, scope = [], False, False, None
    k = 0
    while k < len(rest):
        t = str(rest[k])
        name = t.split("=", 1)[0]
        if name in read_opts:
            reading = True
        elif name in valued:
            if name in ("-f", "--file", "--blob"):
                scope = name
            k += 0 if "=" in t else 1
        elif name in plain_opts:
            if name in ("--global", "--system"):
                scope = name
        elif t.startswith("-"):
            unknown = True   # --add, --unset, --replace-all, --edit, an abbreviation ...: treated as a write
        else:
            pos.append(t)
        k += 1
    if pos and pos[0].lower() in ("list", "get"):
        return
    if reading and not unknown:
        return
    if pos and pos[0].lower() in ("set", "unset", "rename-section", "remove-section", "edit"):
        pos = pos[1:]
        unknown = True
    if not unknown and len(pos) <= 1:
        return   # `git config <key>` reads it
    key = pos[0].lower() if pos else ""
    if key in IDENTITY_KEYS:
        deny(AUTHOR_MSG)
    if key == "core.hookspath":
        deny(HOOKS_MSG)
    if scope or not key or not SAFE_GIT_CONFIG_WRITE.match(key) or unknown and not SAFE_GIT_CONFIG_WRITE.match(key):
        deny("git config writing '%s'%s is blocked: only display and convenience keys of this repository "
             "(color.*, core.autocrlf, push.autoSetupRemote ...) may be written. Others run commands (core.fsmonitor, "
             "core.sshCommand, diff.external, alias.*, filter.*, include.*) or turn the next plain push into a "
             "forced or mirrored one (remote.*.mirror / push). Ask the user to change it." %
             (key or "(no key)", (" with " + scope) if scope else ""))


def g_worktree(rest, dialect, ctx, subs, base):
    if not rest or rest[0].lower() != "remove":
        return
    targets = [t for t in rest[1:] if not t.startswith("-")]
    if not targets:
        deny("git worktree remove without a path cannot be checked.")
    for t in targets:
        s = expand(t)
        if s is None:
            deny("git worktree remove '%s': the path cannot be resolved here. Use a literal path." % t)
        s = msys(s)
        if dialect == "ps" and os.sep == "/":
            s = s.replace("\\", "/")  # PowerShell on macOS/Linux accepts \ as a path separator
        p = norm(s if os.path.isabs(s) else os.path.join(base, s))
        if not is_temp_worktree(p):
            deny("git worktree remove '%s' is blocked: only temporary worktrees (inside the hub's worktrees/ "
                 "folder, or named hub-wt-* under the system temp directory) may be removed. Other worktrees "
                 "may hold someone's work - leave them and name them in the result." % t)


def g_commit(rest, dialect, ctx, subs, base):
    msgs = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            break
        if t.startswith("--"):
            name, eq, val = t.partition("=")
            full = [f for f in ("--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash",
                                "--template", "--amend", "--all", "--author", "--reset-author") if opt_is(name, f)]
            if full and name not in full:   # an abbreviation (git accepts any unique prefix)
                if len(full) > 1:
                    deny("git commit %s is an abbreviation git may read as %s. Write the option out in full."
                         % (t, " or ".join(full)))
                name = full[0]
            if name == "--message":
                if eq:
                    msgs.append(val)
                elif i + 1 < len(rest):
                    msgs.append(rest[i + 1])
                    i += 1
            elif name in ("--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--template"):
                deny(MSGFILE_MSG % name)
            elif name == "--amend":
                deny("git commit --amend is blocked: a landed commit is never rewritten. A follow-up problem is "
                     "a second commit.")
            elif name == "--all":
                deny("git commit --all is blocked: it sweeps every modified tracked file, including the user's "
                     "or a peer's. Commit explicit paths: git commit -m '<subject>' -- <paths>.")
            elif name in ("--author", "--reset-author"):
                deny(AUTHOR_MSG)
            i += 1
            continue
        if t.startswith("-") and len(t) > 1:
            j = 1
            while j < len(t):
                ch = t[j]
                if ch in "mFCct":
                    if j + 1 < len(t):
                        val = t[j + 1:]
                    elif i + 1 < len(rest):
                        val = rest[i + 1]
                        i += 1
                    else:
                        val = None
                    if ch == "m":
                        if val is not None:
                            msgs.append(val)
                    else:
                        deny(MSGFILE_MSG % ("-" + ch))
                    break
                if ch in "Su":
                    break
                if ch == "a":
                    deny("git commit -a is blocked: it sweeps every modified tracked file, including the "
                         "user's or a peer's. Commit explicit paths: git commit -m '<subject>' -- <paths>.")
                if ch == "n":
                    deny(HOOKS_MSG)
                j += 1
            i += 1
            continue
        i += 1
    check_messages(msgs, dialect, ctx, subs, board=ctx.in_coord(base))


HEREDOC_CAT = re.compile(r"^\s*cat\s+(?:-\s+)?\x00H(\d+)\x00\s*$")
SUB_REF = re.compile(r"\x00S(\d+)\x00")
BARE_VAR = re.compile(r"^\s*\$\{?[A-Za-z_][A-Za-z0-9_:]*\}?\s*$")
# Our units of work: numbered ("Wave 29"; in the subject also "session #3"), or pointed at as ours - a
# lowercase determiner before the capitalised noun our bookkeeping uses ("both Sessions", "this Wave").
# Product wording stays legal: "a session cookie", "every session", "each Session field", "Session tokens",
# and Title Case subjects such as "Fix Login For Every Session". Quantifiers (each, every, all, same,
# another, other) are product wording far more often than bookkeeping, so they are not in the list.
UNIT_NUM_ANY = re.compile(r"\b(?:Waves?|Sessions?)\s*#?\d+\b")
UNIT_NUM_SUBJECT = re.compile(r"(?i)\b(?:waves?|sessions?)\s*#?\d+\b")
UNIT_OURS = re.compile(r"\b(?:this|that|our|both|previous|next|last|earlier|later|first|second|third)\s+"
                       r"(?:Waves?|Sessions?)(?:'s)?\b")


def resolve_message(m, subs, ctx):
    def repl(mm):
        h = HEREDOC_CAT.match(subs[int(mm.group(1))])
        if h:
            return ctx.bodies[int(h.group(1))]
        raise Deny(UNREADABLE_MSG)
    return SUB_REF.sub(repl, m)


def check_messages(msgs, dialect, ctx, subs, board=False):
    """`board`: a commit in the coordination clone - network ids are its vocabulary there, so only readability
    and junk are checked (product repositories keep every ban)."""
    if not msgs:
        deny(UNREADABLE_MSG)
    texts = []
    for m in msgs:
        if dialect == "bash" and m.startswith("@"):
            deny(HERESTRING_MSG)
        if BARE_VAR.match(m):
            deny(UNREADABLE_MSG)
        texts.append(resolve_message(m, subs, ctx))
    subject = ""
    for line in texts[0].splitlines():
        if line.strip():
            subject = line.strip()
            break
    full = "\n".join(texts)
    # Junk, not shape: an empty subject, one starting with @ or a quote (a mangled here-string), or fewer than
    # four letters or digits in any script ("wip", "."; "v1.2.0" passes). Shape is checked only against a
    # configured subject_regex.
    if not subject or subject[0] in "@'\"`" or len(re.findall(r"[^\W_]", subject)) < 4:
        deny("the commit subject %r is not a subject. %s" % (subject, RULE))
    if board:
        return
    for pattern, why in ctx.banned:
        try:
            hit = re.search(pattern, full)
        except re.error:
            continue
        if hit:
            deny("the commit message contains %s ('%s'). That is the hub's internal bookkeeping, and everyone "
                 "who reads the history reads it. %s" % (why, hit.group(0), RULE))
    if UNIT_NUM_SUBJECT.search(subject) or UNIT_NUM_ANY.search(full) or UNIT_OURS.search(full):
        deny("the commit message names one of the hub's units of work (a wave or a Session). Say what changed "
             "in the product instead. %s" % RULE)
    if ctx.subject_regex:
        try:
            ok = re.search(ctx.subject_regex, subject) is not None
        except re.error:
            ok = True
        if not ok:
            deny("the commit subject %r does not match this hub's commit convention %r (control/hub-config.json "
                 "-> commit.subject_regex, from project/CONVENTIONS.md). %s" % (subject, ctx.subject_regex, RULE))
    elif subject.startswith("["):
        # No convention is configured yet: a bracketed prefix is neither the conventional form nor an observed
        # house style, and it is how internal bookkeeping ("[hub] ...") reaches a history.
        deny("the commit subject %r opens with a bracketed prefix, and no repository convention that uses one "
             "is configured. %s" % (subject, RULE))


def g_symref(rest, dialect, ctx, subs, base):
    """symbolic-ref reads are fine; writing or deleting one moves HEAD behind the user's back."""
    plain = [t for t in rest if not t.startswith("-")]
    if len(plain) >= 2 or any(t in ("-d", "--delete") for t in rest):
        deny("git symbolic-ref that writes or deletes a ref is blocked: it switches or breaks HEAD without a "
             "checkout. Reading it (`git symbolic-ref --short HEAD`) is fine.")


def g_sendpack(rest, dialect, ctx, subs, base):
    deny("git send-pack / http-push / receive-pack update a remote directly, outside the push rules and the "
         "confirmation they get. Use a plain `git push <remote> <branch>`.")


GIT_RULES = {
    "symbolic-ref": g_symref,
    "reset": g_reset, "clean": g_clean, "checkout": g_checkout, "switch": g_switch, "restore": g_restore,
    "stash": g_stash, "rebase": g_rebase, "filter-branch": g_history, "filter-repo": g_history,
    "update-ref": g_history, "prune": g_history, "reflog": g_reflog, "gc": g_gc, "push": g_push,
    "branch": g_branch, "add": g_add, "config": g_config, "worktree": g_worktree, "commit": g_commit,
    "send-pack": g_sendpack, "http-push": g_sendpack, "receive-pack": g_sendpack,
}

FALLBACK = [
    (r"(?i)\bgit\b[^\n;|&]*\breset\b", "git reset"),
    (r"(?i)\bgit\b[^\n;|&]*\bclean\b", "git clean"),
    (r"(?i)\bgit\b[^\n;|&]*\b(?:rebase|filter-branch|filter-repo|update-ref|stash)\b", "a history rewrite or stash"),
    (r"(?i)\bgit\b[^\n;|&]*\bpush\b[^\n;|&]*(?:--force|--delete|--mirror|\s-[A-Za-z]*[fd]\b|\s\+)",
     "a forced or deleting push"),
    (r"(?i)\bgit\b[^\n;|&]*\bcommit\b", "a git commit whose message cannot be checked"),
    (r"(?i)\bgit\b[^\n;|&]*\bcheckout\b", "git checkout"),
    (r"(?i)--no-verify", "--no-verify"),
    (r"(?i)\brm\s+-[A-Za-z]*[rR]", "a recursive rm"),
    (r"(?i)\bremove-item\b[^\n;|&]*\s-r", "a recursive Remove-Item"),
    (r"(?i)\b(?:rd|rmdir|del)\b[^\n;|&]*\s/s\b", "a recursive delete"),
]


def fallback(cmd):
    for rx, what in FALLBACK:
        if re.search(rx, cmd):
            deny("the command could not be parsed reliably, and it appears to contain %s. Rewrite it as simple "
                 "commands with balanced quotes." % what)


# ---------------------------------------------------------------------------------------------- checks

def check_write(path, ctx):
    p = msys(os.path.expanduser(path.strip()))
    if not os.path.isabs(p):
        p = os.path.join(ctx.cwds[0], p)
    pn = norm(p)
    if ".git" in re.split(r"[\\/]", pn):
        deny("writing inside a .git directory (%s) is blocked: git's internals change only through git "
             "commands." % path)
    roots = [norm(HUB)] + temp_roots() + claude_dirs() + [norm(msys(r)) for r in ctx.write_roots]
    if any(is_within(pn, r) for r in roots):
        return
    deny("writing outside the hub's write roots is blocked: %s. Allowed: this hub, the registered repositories "
         "(control/hub-config.json -> write_roots, filled by hub-setup) and the system temp directory. To work "
         "in another repository, register it first: 'add repository <name>, path <path>'." % path)


def check_shell(cmd, dialect, ctx):
    try:
        analyze(cmd, dialect, ctx, 0)
    except ParseError:
        fallback(cmd)


def main():
    data = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8")
    if not data or not data.strip():
        return
    try:
        ev = json.loads(data.decode("utf-8-sig", "replace"))
    except Exception:
        return
    if not isinstance(ev, dict):
        return
    tool = str(ev.get("tool_name") or "")
    ti = ev.get("tool_input")
    if not isinstance(ti, dict):
        return
    cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) and ev.get("cwd").strip() else os.getcwd()
    ctx = Ctx(norm(msys(cwd)), load_config(), bool(ev.get("agent_id") or ev.get("agent_type")))
    try:
        if tool in ("Write", "Edit", "NotebookEdit", "MultiEdit"):
            path = ti.get("file_path") or ti.get("notebook_path")
            if isinstance(path, str) and path.strip():
                check_write(path, ctx)
        elif tool in ("Bash", "PowerShell"):
            cmd = ti.get("command")
            if isinstance(cmd, str) and cmd.strip():
                check_shell(cmd, "bash" if tool == "Bash" else "ps", ctx)
    except Deny as d:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": "hub safety guard: " + str(d)}}
        sys.stdout.write(json.dumps(out))
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # fail closed: a crashing guard must never wave a call through
        note("unhandled %s: %s" % (type(e).__name__, e))
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "hub safety guard crashed (%s); the call is refused - fix the guard, "
                                        "see its log" % type(e).__name__}}))
        sys.stdout.flush()
    sys.exit(0)
