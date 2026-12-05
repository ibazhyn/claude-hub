#!/usr/bin/env python3
"""Hook and env wiring for this machine: print it, merge it into .claude/settings.local.json, or check it.

Hooks live in .claude/settings.local.json (not the shipped settings.json) because the interpreter and the
absolute hub path differ per machine. This tool builds the complete block for the interpreter recorded in
control/hub-config.json -> python_command (else the one running it):

  UserPromptSubmit  context_budget.py                        budget, handoff and desktop guidance
  PreToolUse        safety_guard.py (Bash|PowerShell|Write|Edit|NotebookEdit)
                    session_title_guard.py --pre-start (mcp__ccd_session__start_session)
  PostToolUse       session_title_guard.py --post-start (mcp__ccd_session__start_session)
  SessionStart      session_title_guard.py --session-start, hub_resources.py --write --quiet,
                    stand_reaper.py --hook, hub_cleanup.py --hook
  Stop              session_relay.py, stand_reaper.py --hook, hub_cleanup.py --hook
  PreCompact (auto) session_relay.py
  env               NODE_OPTIONS=--require <hub>/tools/pw-throttle.cjs (browser throttle)

  python tools/hub_hooks.py            print the JSON block
  python tools/hub_hooks.py --merge    merge into .claude/settings.local.json: replaces only this hub's own
                                       hook entries, keeps every other key and hook, backs the old file up to
                                       tmp/_hub/; idempotent
  python tools/hub_hooks.py --check    exit 1 and list what is missing when the local settings lack a hook
  python tools/hub_hooks.py --selftest
Hooks load when a session starts: after --merge, the NEXT session has them.
"""
import argparse
import copy
import datetime
import json
import os
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN = os.name == "nt"
OURS = ("context_budget.py", "safety_guard.py", "session_title_guard.py", "session_relay.py",
        "hub_resources.py", "stand_reaper.py", "hub_cleanup.py")
START = "mcp__ccd_session__start_session"


def interpreter(hub):
    try:
        with open(os.path.join(hub, "control", "hub-config.json"), encoding="utf-8-sig") as fh:
            cmd = json.load(fh).get("python_command")
        if isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd):
            return cmd
        if isinstance(cmd, str) and cmd.strip():
            return cmd.split()
    except Exception:
        pass
    if WIN and shutil.which("py"):
        return ["py", "-3"]
    return ["python3"] if shutil.which("python3") else [sys.executable]


def build(hub=HUB, py=None):
    py = py or interpreter(hub)
    sep = "\\" if WIN else "/"

    def h(rel, *flags):
        script = "${CLAUDE_PROJECT_DIR}" + sep + rel.replace("/", sep)
        return {"type": "command", "command": py[0], "args": py[1:] + [script] + list(flags)}

    hooks = {
        "UserPromptSubmit": [{"hooks": [h(".claude/hooks/context_budget.py")]}],
        "PreToolUse": [
            {"matcher": "Bash|PowerShell|Write|Edit|NotebookEdit", "hooks": [h(".claude/hooks/safety_guard.py")]},
            {"matcher": START, "hooks": [h(".claude/hooks/session_title_guard.py", "--pre-start")]},
        ],
        "PostToolUse": [{"matcher": START, "hooks": [h(".claude/hooks/session_title_guard.py", "--post-start")]}],
        "SessionStart": [{"hooks": [h(".claude/hooks/session_title_guard.py", "--session-start"),
                                    h("tools/hub_resources.py", "--write", "--quiet"),
                                    h("tools/stand_reaper.py", "--hook"),
                                    h("tools/hub_cleanup.py", "--hook")]}],
        "Stop": [{"hooks": [h(".claude/hooks/session_relay.py"), h("tools/stand_reaper.py", "--hook"),
                            h("tools/hub_cleanup.py", "--hook")]}],
        "PreCompact": [{"matcher": "auto", "hooks": [h(".claude/hooks/session_relay.py")]}],
    }
    throttle = os.path.join(hub, "tools", "pw-throttle.cjs")
    req = '--require "%s"' % throttle if " " in throttle else "--require " + throttle
    return {"hooks": hooks, "env": {"NODE_OPTIONS": req}}


def is_ours(group):
    for hk in group.get("hooks") or []:
        text = " ".join([str(hk.get("command", ""))] + [str(a) for a in hk.get("args") or []])
        if any(name in text for name in OURS):
            return True
    return False


def merge(existing, block):
    out = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    hooks = out.get("hooks") if isinstance(out.get("hooks"), dict) else {}
    for event, groups in block["hooks"].items():
        kept = [g for g in hooks.get(event) or [] if isinstance(g, dict) and not is_ours(g)]
        hooks[event] = kept + copy.deepcopy(groups)
    out["hooks"] = hooks
    env = out.get("env") if isinstance(out.get("env"), dict) else {}
    # A settings env value REPLACES the shell's NODE_OPTIONS in hub sessions, so the user's own options are
    # carried over: those already in the local settings, else the ones this shell has (e.g.
    # --max-old-space-size). Only an earlier copy of the throttle is dropped.
    current = env.get("NODE_OPTIONS")
    if current is None:
        current = inherited_node_options()
    env["NODE_OPTIONS"] = " ".join([block["env"]["NODE_OPTIONS"]] + node_option_tokens(current))
    out["env"] = env
    return out


def inherited_node_options():
    return os.environ.get("NODE_OPTIONS") or ""


def node_option_tokens(text):
    """NODE_OPTIONS words except any `--require <...pw-throttle.cjs>` (or -r / --require=) - order kept."""
    toks = re.findall(r'"[^"]*"|\S+', text or "")
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t in ("--require", "-r") and i + 1 < len(toks) and "pw-throttle.cjs" in toks[i + 1]:
            i += 2
            continue
        if t.startswith("--require=") and "pw-throttle.cjs" in t:
            i += 1
            continue
        out.append(t)
        i += 1
    return out


def missing(existing, block):
    gaps = []
    hooks = (existing or {}).get("hooks") or {}
    for event, groups in block["hooks"].items():
        have = json.dumps(hooks.get(event) or [])
        for g in groups:
            for hk in g["hooks"]:
                key = next(a for a in hk["args"] if a.endswith(".py")).replace("\\", "/").rsplit("/", 1)[-1]
                flags = [a for a in hk["args"] if a.startswith("--")]
                if key not in have or any(f not in have for f in flags):
                    gaps.append("%s: %s %s" % (event, key, " ".join(flags)))
    if "pw-throttle.cjs" not in str(((existing or {}).get("env") or {}).get("NODE_OPTIONS", "")):
        gaps.append("env: NODE_OPTIONS pw-throttle.cjs")
    return gaps


def local_path(hub):
    return os.path.join(hub, ".claude", "settings.local.json")


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def write_merged(hub=HUB):
    path = local_path(hub)
    existing = read_json(path)   # invalid JSON raises: never overwrite a file we could not read
    if os.path.exists(path):
        bdir = os.path.join(hub, "tmp", "_hub")
        os.makedirs(bdir, exist_ok=True)
        shutil.copy2(path, os.path.join(bdir, "settings.local.json.bak-" +
                                        datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")))
    merged = merge(existing, build(hub))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def selftest():
    res = []
    with tempfile.TemporaryDirectory() as hub:
        os.makedirs(os.path.join(hub, ".claude"))
        os.makedirs(os.path.join(hub, "control"))
        with open(os.path.join(hub, "control", "hub-config.json"), "w") as fh:
            json.dump({"python_command": ["py", "-3"] if WIN else ["python3"]}, fh)
        user_hook = {"matcher": "Write", "hooks": [{"type": "command", "command": "my-formatter"}]}
        with open(local_path(hub), "w") as fh:
            json.dump({"permissions": {"additionalDirectories": ["/x"]}, "env": {"NODE_OPTIONS": "--require /u/a.js"},
                       "hooks": {"PreToolUse": [user_hook]}}, fh)
        res.append(("fresh settings report every gap", len(missing(read_json(local_path(hub)), build(hub))) >= 10))
        write_merged(hub)
        first = read_json(local_path(hub))
        res.append(("merged: nothing missing", missing(first, build(hub)) == []))
        res.append(("user's own keys and hooks kept", first["permissions"]["additionalDirectories"] == ["/x"]
                    and user_hook in first["hooks"]["PreToolUse"]))
        res.append(("user's NODE_OPTIONS kept", "/u/a.js" in first["env"]["NODE_OPTIONS"]
                    and first["env"]["NODE_OPTIONS"].count("pw-throttle") == 1))
        blk = build(hub)
        mixed = merge({"env": {"NODE_OPTIONS": "--max-old-space-size=4096 --require /old/pw-throttle.cjs -r x.js"}}, blk)
        res.append(("other NODE_OPTIONS flags kept verbatim, old throttle dropped",
                    mixed["env"]["NODE_OPTIONS"] == blk["env"]["NODE_OPTIONS"] + " --max-old-space-size=4096 -r x.js"))
        global inherited_node_options
        saved = inherited_node_options
        inherited_node_options = lambda: "--max-old-space-size=8192"
        try:
            fresh = merge({}, blk)
        finally:
            inherited_node_options = saved
        res.append(("the shell's own NODE_OPTIONS carried into fresh settings",
                    fresh["env"]["NODE_OPTIONS"].endswith(" --max-old-space-size=8192")))
        write_merged(hub)
        res.append(("idempotent", read_json(local_path(hub)) == first))
        res.append(("backup written", len(os.listdir(os.path.join(hub, "tmp", "_hub"))) == 2))
        res.append(("interpreter from config", build(hub)["hooks"]["Stop"][0]["hooks"][0]["command"]
                    == ("py" if WIN else "python3")))
        with open(local_path(hub), "w") as fh:
            fh.write("{ broken")
        try:
            write_merged(hub)
            res.append(("invalid local settings are never overwritten", False))
        except ValueError:
            res.append(("invalid local settings are never overwritten", True))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.merge:
        print("merged into %s - the next session loads the hooks" % write_merged())
        return 0
    if a.check:
        gaps = missing(read_json(local_path(HUB)), build())
        print("hooks: all wired" if not gaps else "missing:\n  " + "\n  ".join(gaps))
        return 1 if gaps else 0
    print(json.dumps(build(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
