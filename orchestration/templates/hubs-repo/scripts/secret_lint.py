#!/usr/bin/env python3
"""Secret lint for the coordination board. Standard library only; Python 3.8+; any OS.

  python scripts/secret_lint.py --staged        what `git commit` is about to record (the pre-commit hook)
  python scripts/secret_lint.py --rev HEAD      every file of a commit
  python scripts/secret_lint.py FILE...         files on disk

It refuses `.env*` files and text that looks like a credential: private key blocks, provider tokens,
cloud access keys, a URL carrying a user name and password, and long random values assigned to or placed
right after a word such as key, token, secret or password. It prints `file:line: <pattern name>` and never
the matched value. Exit 0 = clean, 1 = findings, 2 = usage or git error.

The same rules exist as scripts/secret-lint.sh for machines without Python; keep the two in step.
"""
import os
import re
import subprocess
import sys

PATTERNS = [
    ("private-key-block", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("sk-style-api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("credentials-in-url", re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@'\"<>]+:[^\s/@'\"<>]+@")),
    ("secret-assignment", re.compile(
        r"(?i)\b[A-Za-z0-9_.-]*(?:key|token|secret|password|passwd|pwd)[A-Za-z0-9_.-]*\s*[:=]\s*['\"]?"
        r"[A-Za-z0-9+/_.=-]{20,}")),
    ("long-value-near-secret-word", re.compile(
        r"(?i)\b(?:token|secret|password|api[_-]?key|private[_-]?key)\b\W{1,4}[A-Za-z0-9+/]{32,}")),
]
ENV_FILE = re.compile(r"(^|/)\.env(\.[^/]*)?$")


def scan_text(text):
    """[(line_number, pattern_name)] for one text; values are never returned."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for name, rx in PATTERNS:
            if rx.search(line):
                out.append((n, name))
                break
    return out


def is_env_file(path):
    return bool(ENV_FILE.search(path.replace("\\", "/")))


def scan_blob(path, data):
    """Findings for one file: [(path, line, name)]."""
    if is_env_file(path):
        return [(path, 0, "env-file")]
    if b"\x00" in data[:8192]:
        return []
    return [(path, n, name) for n, name in scan_text(data.decode("utf-8", "replace"))]


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()))
    return r.stdout


def scan_staged(repo="."):
    names = _git(repo, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").decode("utf-8", "replace")
    found = []
    for path in [p for p in names.split("\x00") if p]:
        found += scan_blob(path, _git(repo, "show", ":" + path))
    return found


def scan_rev(repo=".", rev="HEAD"):
    names = _git(repo, "ls-tree", "-r", "-z", "--name-only", rev).decode("utf-8", "replace")
    found = []
    for path in [p for p in names.split("\x00") if p]:
        found += scan_blob(path, _git(repo, "show", "%s:%s" % (rev, path)))
    return found


def scan_files(paths):
    found = []
    for p in paths:
        try:
            with open(p, "rb") as fh:
                found += scan_blob(p, fh.read())
        except OSError:
            continue
    return found


def report(found, out=sys.stdout):
    for path, line, name in found:
        out.write("%s:%s: %s\n" % (path, line, name if name != "env-file" else ".env files never enter this repo"))
    if found:
        out.write("secret lint: %d finding(s) - remove them (name the variable, never its value); nothing "
                  "was recorded.\n" % len(found))


def main(argv):
    try:
        if not argv or argv[0] == "--staged":
            found = scan_staged(".")
        elif argv[0] == "--rev":
            found = scan_rev(".", argv[1] if len(argv) > 1 else "HEAD")
        elif argv[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            found = scan_files(argv)
    except RuntimeError as e:
        sys.stderr.write("secret lint: %s\n" % e)
        return 2
    report(found)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
