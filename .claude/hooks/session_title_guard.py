#!/usr/bin/env python3
"""Session title guard for the Claude desktop app (CLAUDE.md §17). Standard library only; Python 3.8+.

Titles in the app's sidebar tell the user, at a glance, which session to write to:
  "🟢 <AREA> — <topic> — part N"   the ONE live session of a chain (exactly one 🟢 per chain)
  "🔵 <AREA> — <topic> — part N"   finished: nothing in flight, only the user's push/check left
  "<AREA> — <topic> — part N"      superseded old part (no emoji)
AREA = a repository key from project/REPOSITORIES.md, a name in control/hub-config.json -> sessions.areas, or
"Hub". With no repositories and no areas configured, any AREA is accepted (the format is still enforced).
Titles starting with a sessions.exempt_prefixes emoji (pinned utility sessions, e.g. a status board) pass.

Modes (each reads the hook JSON on stdin; any error -> silent allow):
  --pre-start      PreToolUse on mcp__ccd_session__start_session: deny a start whose title breaks the rule,
                   so a new part never appears in the sidebar without its 🟢 and area.
  --post-start     PostToolUse on the same tool: remind the starting session to drop its own 🟢 now.
  --session-start  SessionStart: first-turn title check; plus the daily sidebar-hygiene reminder when
                   control/sidebar-archive-last.txt does not hold today's date (§17). Desktop app only.
  --selftest
"""
import datetime
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
HUB = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(HOOK_DIR))
GREEN, BLUE, DASH = "\U0001F7E2", "\U0001F535", "—"
DEFAULT_EXEMPT = ("\U0001F4CA", "\U0001F4CC", "\U0001F4C5")


def is_desktop():
    forced = os.environ.get("HUB_DESKTOP")
    if forced in ("0", "1"):
        return forced == "1"
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT", "") == "claude-desktop"


def settings(hub):
    try:
        with open(os.path.join(hub, "control", "hub-config.json"), encoding="utf-8-sig") as fh:
            sec = json.load(fh).get("sessions") or {}
        return sec if isinstance(sec, dict) else {}
    except Exception:
        return {}


def areas(hub):
    names = []
    try:
        with open(os.path.join(hub, "project", "REPOSITORIES.md"), encoding="utf-8-sig") as fh:
            text = re.sub(r"<!--.*?-->", "", fh.read(), flags=re.S)
        names += re.findall(r"^##\s+`?([^`\s]+)`?\s*$", text, flags=re.M)
    except Exception:
        pass
    names += [a for a in settings(hub).get("areas") or [] if isinstance(a, str) and a.strip()]
    return names


def check(title, hub):
    """-> None when the title is fine for a NEW live part, else the reason."""
    sec = settings(hub)
    exempt = tuple(sec.get("exempt_prefixes") or DEFAULT_EXEMPT)
    if not title or title.startswith(exempt):
        return None
    m = re.match(r"^" + GREEN + r" (.+?) " + DASH + r" \S", title)
    if not m:
        return "it must look like '%s <AREA> %s <topic> %s part N'" % (GREEN, DASH, DASH)
    known = areas(hub)
    if known and m.group(1).strip().lower() not in {a.lower() for a in known + ["Hub"]}:
        return "AREA '%s' is not one of: %s" % (m.group(1).strip(), ", ".join(known + ["Hub"]))
    return None


def rule_text(hub):
    known = areas(hub)
    return ("Session titles (CLAUDE.md §17): '%s <AREA> %s <topic> %s part N' marks the one live session of a "
            "chain; '%s' = finished, only the user's push/check left; no emoji = superseded part. AREA: %s."
            % (GREEN, DASH, DASH, BLUE, ", ".join(known + ["Hub"]) if known else "a repository or area name"))


def emit(obj):
    sys.stdout.buffer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def read_stdin():
    try:
        raw = sys.stdin.buffer.read()
        return json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
    except Exception:
        return {}


def pre_start(ev, hub):
    title = ((ev.get("tool_input") or {}).get("title") or "").strip()
    why = check(title, hub)
    if not why:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "Title '%s' breaks the sidebar rule: %s. %s Call start_session again with "
                                        "a fixed title (a title fix, not a retry of a denied action)."
                                        % (title, why, rule_text(hub))}}


def post_start(ev):
    resp = json.dumps(ev.get("tool_response") or "", ensure_ascii=False).lower()
    if any(w in resp for w in ("refus", "denied", "only on the user", "error")):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
        "A session was just started. If it is the next part of THIS chain (handoff), detach it now and rename "
        "THIS session to the same title without the leading %s/%s - exactly one %s per chain. If it is an "
        "unrelated side session, keep your title." % (GREEN, BLUE, GREEN))}}


def archive_due(hub, today=None):
    today = today or datetime.date.today().isoformat()
    try:
        with open(os.path.join(hub, "control", "sidebar-archive-last.txt"), encoding="utf-8") as fh:
            return fh.read().strip()[:10] != today
    except Exception:
        return True


def session_start(hub):
    if not is_desktop():
        return None
    text = ("FIRST TURN, before other work: read this session's title (get_session 'self'). " + rule_text(hub)
            + " A wrong area, a missing %s while this session owns live work, or a stale %s/%s is fixed with "
              "set_session_title('self', ...). Pinned utility sessions keep their own emoji." % (GREEN, GREEN, BLUE))
    if archive_due(hub):
        text += (" SIDEBAR HYGIENE is due today (CLAUDE.md §17): archive - never delete - sessions idle since "
                 "before today, except the latest session of each area/chain, this session, running, pinned and "
                 "status-board sessions; more than 10 go to one background subagent; then write today's date "
                 "into control/sidebar-archive-last.txt.")
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def selftest():
    import shutil
    import tempfile
    res = []
    hub = tempfile.mkdtemp(prefix="title-guard-")
    saved = os.environ.get("HUB_DESKTOP")
    try:
        os.makedirs(os.path.join(hub, "project"))
        os.makedirs(os.path.join(hub, "control"))
        t = lambda s: {"tool_input": {"title": s}}
        res.append(("no repositories: any area in the right format passes",
                    pre_start(t(GREEN + " Shop — checkout fix — part 2"), hub) is None))
        res.append(("missing green marker denied", pre_start(t("Shop — checkout"), hub) is not None))
        with open(os.path.join(hub, "project", "REPOSITORIES.md"), "w", encoding="utf-8") as fh:
            fh.write("# Repository registry\n\n## shop-api\n- path: x\n\n<!--\n## example\n-->\n")
        with open(os.path.join(hub, "control", "hub-config.json"), "w", encoding="utf-8") as fh:
            json.dump({"sessions": {"areas": ["Web"], "exempt_prefixes": ["\U0001F4CA"]}}, fh)
        res.append(("registered repository key passes", pre_start(t(GREEN + " shop-api — x — part 1"), hub) is None))
        res.append(("configured area passes", pre_start(t(GREEN + " Web — restyle"), hub) is None))
        res.append(("Hub always passes", pre_start(t(GREEN + " Hub — cleanup"), hub) is None))
        d = pre_start(t(GREEN + " Billing — x"), hub)
        res.append(("unknown area denied with the list",
                    d and d["hookSpecificOutput"]["permissionDecision"] == "deny"
                    and "shop-api" in d["hookSpecificOutput"]["permissionDecisionReason"]
                    and "example" not in d["hookSpecificOutput"]["permissionDecisionReason"]))
        res.append(("blue marker refused for a new part", pre_start(t(BLUE + " Web — x"), hub) is not None))
        res.append(("exempt prefix passes", pre_start(t("\U0001F4CA Status"), hub) is None))
        res.append(("proposal start without title passes", pre_start({"tool_input": {}}, hub) is None))
        res.append(("post-start reminds to drop the marker", "rename" in json.dumps(post_start({"tool_response": "ok"}))))
        res.append(("post-start silent after a refusal", post_start({"tool_response": "Refused: only on the user's words"}) is None))
        os.environ["HUB_DESKTOP"] = "0"
        res.append(("session-start silent outside the desktop app", session_start(hub) is None))
        os.environ["HUB_DESKTOP"] = "1"
        s = json.dumps(session_start(hub), ensure_ascii=False)
        res.append(("session-start: title check + archive due", "FIRST TURN" in s and "SIDEBAR HYGIENE" in s))
        with open(os.path.join(hub, "control", "sidebar-archive-last.txt"), "w") as fh:
            fh.write(datetime.date.today().isoformat())
        res.append(("archive reminder only once a day", "SIDEBAR" not in json.dumps(session_start(hub))))
    finally:
        if saved is None:
            os.environ.pop("HUB_DESKTOP", None)
        else:
            os.environ["HUB_DESKTOP"] = saved
        shutil.rmtree(hub, ignore_errors=True)
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if "--selftest" in sys.argv:
        return selftest()
    try:
        if "--pre-start" in sys.argv:
            out = pre_start(read_stdin(), HUB)
        elif "--post-start" in sys.argv:
            out = post_start(read_stdin())
        elif "--session-start" in sys.argv:
            read_stdin()
            out = session_start(HUB)
        else:
            out = None
        if out:
            emit(out)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
