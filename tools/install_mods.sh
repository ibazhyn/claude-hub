#!/usr/bin/env bash
# Installs the hub's mods (mods/, folder marketplace "claude-hub-mods") into Claude Code on this machine.
# macOS, Linux and Git Bash on Windows; the PowerShell twin is tools/install_mods.ps1.
#
# A mod is a function-hook plugin: TypeScript that runs inside Claude Code (a pane, a status line, a row above
# the prompt) and adds nothing to the model's context. What each mod shows: orchestration/09_HUB_MODS.md.
#
#   1. Finds the Claude Code engine: the newest one the Claude desktop app keeps
#      (macOS ~/Library/Application Support/Claude/claude-code/<version>/<build>/claude, Linux
#      ~/.config/Claude/claude-code/..., Windows %APPDATA%\Claude\claude-code\...\claude.exe), else `claude` on PATH.
#   2. Validates the marketplace and every mod with `claude plugin validate` (read-only); stops on a failure.
#   3. Adds <hub>/mods as a folder marketplace, or refreshes it when already added from this folder. Added from
#      another folder: a stale entry (folder gone) is re-pointed here; a live one is left alone unless --force.
#   4. Installs every plugin marketplace.json lists, user scope. Installed ones are left as they are (a mod you
#      disabled stays disabled). No other plugin or marketplace is removed, disabled or changed.
#   5. Prints what it did.
#
#   bash tools/install_mods.sh             install (idempotent: run it again at any time)
#   bash tools/install_mods.sh --dry-run   print every command it would run; change nothing
#   bash tools/install_mods.sh --force     re-point the marketplace to this hub even if another hub holds it
#
# Skip entirely: HUB_SKIP_MODS=1. Disable one mod later: claude plugin disable hub-meter@claude-hub-mods
# Exit codes: 0 done (or skipped on request), 1 error, 3 Claude Code not found (nothing changed).
# Needs: bash, Python 3 (python3 or python; HUB_PYTHON overrides) to read JSON.
set -u

DRY=0
FORCE=0
for arg in "$@"; do
  case "$arg" in
    --dry-run|-n|--what-if) DRY=1 ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (use --dry-run, --force)" >&2; exit 1 ;;
  esac
done
MIN_VERSION="2.1.289"

if [ "$DRY" = 1 ]; then echo "install_mods: dry run (nothing is changed)"; else echo "install_mods: install"; fi
if [ "${HUB_SKIP_MODS:-}" = "1" ]; then
  echo "HUB_SKIP_MODS=1: mods skipped, nothing changed."
  exit 0
fi

HERE="$(cd "$(dirname "$0")" && pwd)"
# `pwd -W` (Git Bash on Windows) gives the native C:/... form the engine and a Windows Python understand.
MODS="$(cd "$HERE/../mods" && { pwd -W 2>/dev/null || pwd; })" || { echo "no mods/ folder next to tools/" >&2; exit 1; }
MANIFEST="$MODS/.claude-plugin/marketplace.json"
[ -f "$MANIFEST" ] || { echo "No marketplace manifest at $MANIFEST" >&2; exit 1; }

PY="${HUB_PYTHON:-}"
if [ -z "$PY" ]; then
  for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' >/dev/null 2>&1; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || { echo "Python 3 not found (python3/python; set HUB_PYTHON)" >&2; exit 1; }

# json_get <file|-> <expr>: evaluates a small Python expression over the parsed JSON `d`, prints the result lines.
json_get() {
  "$PY" -c '
import json, sys
src, expr = sys.argv[1], sys.argv[2]
try:
    d = json.load(sys.stdin if src == "-" else open(src, encoding="utf-8-sig"))
except Exception:
    d = None
r = eval(expr, {"d": d})
# LF only (a Windows Python would write CRLF); empty and None print nothing.
out = "".join("%s\n" % x for x in (r if isinstance(r, list) else [r]) if x is not None and x != "")
sys.stdout.buffer.write(out.encode("utf-8"))
' "$1" "$2"
}

MARKET="$(json_get "$MANIFEST" 'd["name"]')"
PLUGINS="$(json_get "$MANIFEST" '[p["name"] for p in d.get("plugins", [])]')"
echo "Mods folder : $MODS"
echo "Marketplace : $MARKET ($(echo $PLUGINS | tr ' ' ','))"

# --- the Claude Code engine ---------------------------------------------------------------------------------
CLAUDE=""
CANDIDATES=""
for root in "$HOME/Library/Application Support/Claude/claude-code" "${XDG_CONFIG_HOME:-$HOME/.config}/Claude/claude-code" \
            "${APPDATA:-/nonexistent}/Claude/claude-code" "${LOCALAPPDATA:-/nonexistent}/Claude/claude-code"; do
  [ -d "$root" ] || continue
  for exe in "$root"/*/*/claude "$root"/*/*/claude.exe; do
    [ -f "$exe" ] && CANDIDATES="$CANDIDATES$exe
"
  done
done
if [ -n "$CANDIDATES" ]; then
  # Newest engine version first (the version is the folder two levels up).
  CLAUDE="$(printf '%s' "$CANDIDATES" | "$PY" -c '
import os, re, sys
# Git Bash reports `claude` for `claude.exe`; keep what the interpreter itself sees as a file.
rows = [l.strip() for l in sys.stdin if l.strip() and os.path.isfile(l.strip())]
def key(p):
    v = os.path.basename(os.path.dirname(os.path.dirname(p)))
    nums = [int(x) for x in re.findall(r"\d+", v)] if re.match(r"^\d+(\.\d+){1,3}$", v) else [-1]
    return (nums, os.path.getmtime(p))
sys.stdout.buffer.write((sorted(rows, key=key)[-1] if rows else "").encode("utf-8"))
')"
fi
if [ -z "$CLAUDE" ] && command -v claude >/dev/null 2>&1; then CLAUDE="$(command -v claude)"; fi
if [ -z "$CLAUDE" ]; then
  echo "Claude Code not found (neither the desktop app's engine nor \`claude\` on PATH): mods not installed, nothing changed."
  echo "Install Claude Desktop or Claude Code, then run this script again."
  exit 3
fi
VERSION="$("$CLAUDE" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1)"
echo "Engine      : $CLAUDE (version ${VERSION:-unknown})"
if [ -z "$VERSION" ] || [ "$("$PY" -c 'import sys
a=[int(x) for x in sys.argv[1].split(".")]; b=[int(x) for x in sys.argv[2].split(".")]
sys.stdout.write("1" if a < b else "0")' "$VERSION" "$MIN_VERSION")" = 1 ]; then
  echo "WARNING: this engine is older than $MIN_VERSION (or its version is unknown): the mods may not validate or load." >&2
fi

run_claude() {
  if [ "$DRY" = 1 ]; then echo "  would run: claude $*"; return 0; fi
  echo "  run: claude $*"
  "$CLAUDE" "$@" || { echo "install_mods: FAILED - claude $* exited $?" >&2; exit 1; }
}

full_path() { "$PY" -c 'import os, sys; sys.stdout.buffer.write(os.path.normcase(os.path.realpath(sys.argv[1])).rstrip("/\\").encode("utf-8"))' "$1"; }

# --- 1. validate (read-only) --------------------------------------------------------------------------------
echo ""
echo "Validating:"
for target in "$MODS" $(for p in $PLUGINS; do echo "$MODS/$p"; done); do
  if ! out="$("$CLAUDE" plugin validate "$target" 2>&1)"; then
    echo "$out"
    echo "install_mods: FAILED - claude plugin validate $target failed: nothing was installed." >&2
    exit 1
  fi
  echo "  ok  $target"
done

# --- 2. the folder marketplace (idempotent) -----------------------------------------------------------------
echo ""
echo "Marketplace:"
DECLARED="$("$CLAUDE" plugin marketplace list --json 2>/dev/null | json_get - "next(([m.get('path') or m.get('installLocation') or '__no_path__'] for m in (d or []) if m.get('name') == '$MARKET'), [''])[0]")"
if [ -z "$DECLARED" ]; then
  run_claude plugin marketplace add "$MODS"
elif [ "$DECLARED" = "__no_path__" ] || [ "$(full_path "$DECLARED")" = "$(full_path "$MODS")" ]; then
  echo "  $MARKET already added from this folder; refreshing it"
  run_claude plugin marketplace update "$MARKET"
elif [ ! -d "$DECLARED" ] || [ "$FORCE" = 1 ]; then
  why="that folder no longer exists"; [ "$FORCE" = 1 ] && why="--force"
  echo "  $MARKET points at $DECLARED ($why); re-pointing it to $MODS"
  run_claude plugin marketplace remove "$MARKET"
  run_claude plugin marketplace add "$MODS"
else
  echo "WARNING: $MARKET is already added from another hub at $DECLARED - left as it is. Run with --force to use this hub's mods instead." >&2
fi

# --- 3. the plugins (install skips what is already installed) -----------------------------------------------
echo ""
echo "Mods:"
LIST="$("$CLAUDE" plugin list --json 2>/dev/null)"
for name in $PLUGINS; do
  id="$name@$MARKET"
  state="$(printf '%s' "$LIST" | json_get - "next((('enabled' if p.get('enabled', True) else 'disabled') for p in (d or []) if p.get('id') == '$id'), 'absent')")"
  case "$state" in
    absent) run_claude plugin install "$id" --scope user ;;
    disabled) echo "  $id installed but disabled by you - left disabled (enable: claude plugin enable $id)" ;;
    *) echo "  $id already installed and enabled (read from the folder: edits need only /reload-plugins)" ;;
  esac
done

echo ""
if [ "$DRY" = 1 ]; then
  echo "Dry run finished: nothing was changed."
  exit 0
fi
LIST="$("$CLAUDE" plugin list --json 2>/dev/null)"
for name in $PLUGINS; do
  id="$name@$MARKET"
  printf '  %s  %s\n' "$id" "$(printf '%s' "$LIST" | json_get - "next(('enabled=%s scope=%s' % (p.get('enabled'), p.get('scope')) for p in (d or []) if p.get('id') == '$id'), 'NOT INSTALLED')")"
done
echo ""
echo "Done. Restart Claude (or run /reload-plugins in an open session) to load the mods; /meter opens the meter."
exit 0
