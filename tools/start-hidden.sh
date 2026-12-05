#!/bin/sh
# Start a long-lived local process (dev server, API, database) on macOS/Linux, detached from the agent's
# shell so it survives the call, with output to a log file. Windows equivalent: tools/start-hidden.ps1.
#
# RAM gate: waits (up to 15 min) while free RAM is below the floor - env HUB_MIN_FREE_RAM_GB, else
# min_free_ram_gb of the resource profile (tools/hub_resources.py) - and wakes tools/stand_reaper.py once.
# Exit 3 when the floor is never reached: stop your finished stands and try once more; never loop.
#
# Usage:  sh tools/start-hidden.sh <working dir> <log file> <command> [args...]
#   e.g.  sh tools/start-hidden.sh "$PWD" <hub>/tmp/<stand>/web.log npm run dev -- --port 4300
# Prints the new process id. Stop it later with `kill <pid>` (its process group: `kill -- -<pid>`) - only a
# pid you started.
set -u
if [ $# -lt 3 ]; then
  echo "usage: start-hidden.sh <working dir> <log file> <command> [args...]" >&2
  exit 2
fi
WORKDIR=$1; LOG=$2; shift 2
HUB=$(cd "$(dirname "$0")/.." && pwd)
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python
# Allowlist (defence in depth; the safety guard checks the same list first): only programs named in
# control/hub-config.json -> resources.launcher_allow, by bare name. Fails closed when Python is missing.
if ! $PY "$HUB/tools/hub_resources.py" --launcher-check "$1" >/dev/null 2>&1; then
  echo "start-hidden: '$1' is not on the launcher allowlist (control/hub-config.json -> resources.launcher_allow) - NOT started." >&2
  exit 4
fi
mkdir -p "$HUB/tmp/_hub"
FLOOR=${HUB_MIN_FREE_RAM_GB:-$($PY "$HUB/tools/hub_resources.py" --get min_free_ram_gb 2>/dev/null || echo 6)}
DEADLINE=$(( $(date +%s) + 900 )); WOKE=0
while :; do
  FREE=$($PY "$HUB/tools/hub_resources.py" --free 2>/dev/null || echo 9999)
  if awk "BEGIN{exit !($FREE >= $FLOOR)}"; then break; fi
  if [ $WOKE -eq 0 ]; then
    echo "$(date +%Y-%m-%dT%H:%M:%S) wait free=${FREE}GB floor=${FLOOR}GB cmd=$*" >> "$HUB/tmp/_hub/stand-gate.log"
    $PY "$HUB/tools/stand_reaper.py" --hook >/dev/null 2>&1
    WOKE=1
  fi
  if [ "$(date +%s)" -gt "$DEADLINE" ]; then
    echo "RAM gate: free ${FREE} GB < ${FLOOR} GB after 15 min - NOT started. Stop your finished stands, then start it once more; do not loop." >&2
    exit 3
  fi
  sleep 20
done
case $LOG in /*) ;; *) LOG="$(pwd)/$LOG" ;; esac
mkdir -p "$(dirname "$LOG")"
cd "$WORKDIR" || exit 1
if command -v setsid >/dev/null 2>&1; then
  setsid nohup "$@" >> "$LOG" 2>&1 < /dev/null &
else
  nohup "$@" >> "$LOG" 2>&1 < /dev/null &
fi
PID=$!
# Registry: tools/stand_reaper.py stops ONLY processes recorded here (pid + start time), never a user's own
# terminal or editor that merely sits in a worktree.
mkdir -p "$HUB/tmp/_hub/stands"
printf 'pid=%s\nstarted=%s\nworkdir=%s\nlog=%s\n' "$PID" "$(date +%s)" "$(pwd)" "$LOG" > "$HUB/tmp/_hub/stands/$PID.txt"
echo $PID
