# 08 — Sessions, handoff, resources and operating safety

The details behind `CLAUDE.md` §17–§25. The contract states the rule; this file says how to carry it out.
Tools named here are standard-library Python (psutil optional), each with `--help` and `--selftest`.

## 1. Session titles (desktop app) — §17

The Claude desktop app lists sessions in a sidebar. The title is how the user finds the right one.

| marker | meaning |
|---|---|
| `🟢 <AREA> — <topic> — part N` | the one live session of a chain: write here |
| `🔵 <AREA> — <topic> — part N` | finished: nothing in flight, no next part, only the user's push/check left |
| `<AREA> — <topic> — part N` | superseded old part |

- AREA is a repository key from `project/REPOSITORIES.md`, a name in `control/hub-config.json` →
  `sessions.areas`, or `Hub`. Never a goal, wave or session id.
- Exactly one 🟢 per chain. A session given new work while 🔵 goes back to 🟢 in the first tool call of that
  turn, before any dispatch. 🔵 is set only when nothing is in flight and no request of the user is open.
- Pinned utility sessions (a status board, a daily report) keep their own emoji (`sessions.exempt_prefixes`).
- Enforced by `.claude/hooks/session_title_guard.py`: PreToolUse on `mcp__ccd_session__start_session` denies a
  bad title (fix the title and call again — that is a fix, not a retry of a denied action); PostToolUse reminds
  the starting session to drop its own 🟢; SessionStart injects the first-turn title check.
- Renaming your own session is routine; if the app asks for approval because the user edited the title
  himself, rename only at handoff/finish, never mid-work just to restyle.

## 2. Sidebar hygiene — §17

Once a day, at the first turn of the first main session of the day (the SessionStart hook reminds you while
`control/sidebar-archive-last.txt` does not hold today's date):

1. `list_sessions` (limit 500).
2. Archive — never delete — every session whose last activity is before today 00:00 local time, **except**:
   the latest session of each area/chain (by the AREA in its title), this session, running sessions, pinned
   sessions, status-board sessions, and a 🟢 session that still owns live work in `control/board/`.
3. More than 10 to archive → one background subagent gets the id list; the main context stays small.
4. Write today's date (`YYYY-MM-DD`) into `control/sidebar-archive-last.txt` (gitignored).
A refused call is noted and never retried. Archived sessions can be restored from the app's archive list.

## 3. Auto-handoff — §18

Every call re-reads the whole context, so a session's cost grows with the square of its length. Thresholds
live in `control/hub-config.json` → `context_budget` (values for a 1M window; a 200k window scales them):

| key | 1M default | meaning |
|---|---|---|
| `warn_tokens` | 150k | keep raw output out of this context |
| `prompt_refresh_tokens` | 200k | keep `control/NEXT-SESSION-PROMPT.md` current from here on |
| `early_handoff_tokens` | 250k | on the first turn the **user's own message** begins, start the next part |
| `handoff_tokens` | 350k | hand off at the first safe point |
| `stop_tokens` | 400k | start nothing new here |
| `agent_forecast_tokens` | 8k | expected cost to this session of one agent in flight (dispatch + result) |

**Forecast:** on a user turn, if the context plus `agent_forecast_tokens` × the agents you are about to have
in flight would pass `handoff_tokens`, start the next part on this turn even below the early window, and
launch the wave from the new part.

**CLI / headless:** `.claude/hooks/session_relay.py` (Stop + PreCompact) starts a background session itself
(`control/handoff/RELAY-*.md`; one relay at a time via `control/locks/RELAY.lock`) and stops this one.
The shipped values fit a 200k window; the hook recalibrates for 1M once a session passes 200k, and when the
user says the model has a 1M window, set the 1M values in `context_budget` at once.

**Desktop app** (detected from `CLAUDE_CODE_ENTRYPOINT=claude-desktop`; `HUB_DESKTOP=1/0` forces it): the app
opens a session only on a turn the user's own message began — a turn begun by an agent notification, a
cron tick or another session's message is refused. So:
1. From `early_handoff_tokens`, the first user turn starts the next part **before answering anything else**:
   refresh the goal file and `control/NEXT-SESSION-PROMPT.md` (hub-handoff skill), then
   `start_session` with `initiation: "user_asked"`, a fresh context, no worktree, title
   `🟢 <AREA> — <topic> — part N+1`, the full prompt as `prompt`. Then `detach_session(<new id>)` (otherwise each
   turn end of the new part wakes this one), drop the 🟢 from this session's title, delete this session's usage
   guard, and stop. Straggling agent results that land here are forwarded to the new part in one message.
2. Past the threshold on a turn the user did not begin: launch only what the goal strictly needs, keep the
   handoff current, put ONE red line at the top of the reply with the full copy-paste prompt
   (`🔴 NEW SESSION NEEDED — prompt below`), and start the session on the user's next message.
3. **Never** open a session through a scheduled task, cron, routine or remote trigger: such runs start
   without the session's permissions and stall unseen. A one-shot cron *inside* the new session to resume
   after a usage pause is fine (§24).
4. A session started by another session obeys the same rule: only the user's own message unlocks a start.
5. The relay hook never launches a CLI session inside the app (it would not appear in the sidebar); past
   `stop_tokens` it blocks the Stop once per session with this instruction.

**A message to a superseded part.** A part without an emoji that receives the user's message does no product
work. In that same turn it routes the user's words verbatim to the live part (session message if the live
part is under the early window, otherwise `start_session` of the next part with the state of both), records
the INBOX row as `routed`, and answers the user in one line with the link to the live part.

## 4. Resources sized to RAM — §19

`python tools/hub.py resources` (= `tools/hub_resources.py`) prints the tier picked from total RAM:

| tier | RAM | stands at once | min free RAM to start a stand | Playwright browsers × pages | parallel agents | stand idle-stop |
|---|---|---|---|---|---|---|
| small | ≤ 16 GB | 1 | 3 GB | 1 × 1 | 2 | 5 min |
| medium | ≤ 32 GB | 2 | 6 GB | 1 × 2 | 4 | 5 min |
| large | ≤ 64 GB | 4 | 12 GB | 2 × 2 | 8 | 5 min |
| xlarge | > 64 GB | 6 | 20 GB | 3 × 3 | 12 | 10 min |

Override in `control/hub-config.json` → `resources`: `"tier": "small"` pins a tier; `"override":
{"max_stands": 3}` changes one limit; `"tiers": {...}` replaces a tier's table; env `HUB_<LIMIT>` wins over
all. The SessionStart hook writes the effective profile to `tmp/_hub/resources.json`, read by the launch and
throttle scripts.

**A stand** = the local servers one agent runs to check its work. Rules for every worker and QA:
- `python tools/stand_slot.py acquire <stand-name> <stand dir>` before starting one (waits for a free slot),
  `release <stand-name>` when done. The stand lives under `tmp/<stand-name>` or `worktrees/<name>`.
- Start servers only hidden: Windows `tools/start-hidden.ps1` (WMI, no window, RAM gate), macOS/Linux
  `tools/start-hidden.sh` (`setsid nohup`, RAM gate), always from the hub root by the literal relative path
  (the allow rules match only that form) and with literal arguments:
  `sh tools/start-hidden.sh <dir> <hub>/tmp/<stand>/web.log npm run dev -- --port 4300` /
  `powershell -NoProfile -ExecutionPolicy Bypass -File tools/start-hidden.ps1 -CommandLine 'cmd.exe /c "npm run dev -- --port 4300 > <hub>\tmp\<stand>\web.log 2>&1"' -WorkingDirectory '<dir>'`.
  **The launchers start only allow-listed programs** (fail closed, checked by the safety guard and again by
  both launcher scripts): `control/hub-config.json` → `resources.launcher_allow`, default
  `["node", "npm", "npx", "pnpm", "yarn", "python", "python3", "py"]`. The program is named by its bare name
  (PATH resolves it; never a path, and never a same-named file in the working directory, which Windows would run
  first); `cmd.exe /c "…"` is accepted only as a wrapper whose every command is itself allow-listed. Refused even
  when listed: shells, `env`, `find`, `xargs`, `watch`, `busybox`, `git`, `rm` and other command runners. Within
  allowed programs: no inline code (`python -c`, `node -e`), scripts only inside the hub, a registered repository
  or the temp directory, `npm` only `run`/`start`/`test`/`exec`, `pnpm`/`yarn` no `dlx`/`add`/`install`/`create`,
  `npx` / `npm exec` only for a tool already in the working directory's `node_modules/.bin` (never a registry
  download). The log file and any `>` redirection must lie under the hub's `tmp/`, `results/`, `worktrees/`, the
  temp directory or a registered repository. **To add a program** (a database such as `pg_ctl`, another dev
  server): append its bare name to `resources.launcher_allow` — the user's decision, because the launcher then
  starts it without a prompt; prefer starting it through a project script (`npm run db`). Every other rule still
  applies to the wrapped command (a wrapped `git push`, `reset --hard` or `rm -rf` is denied like a bare one); a
  look-alike launcher outside the hub's `tools/` and any argument shape the guard cannot parse are denied. Each launch is recorded in `tmp/_hub/stands/<pid>.txt` - only recorded
  processes are ever reaped. Never a bare `start`, `Start-Process` without
  `-WindowStyle Hidden`, or a console-less database launcher that opens a window per child. From Python use
  `CREATE_NO_WINDOW` and never `DETACHED_PROCESS` (it voids `CREATE_NO_WINDOW`; every grandchild flashes a
  console). If the hidden launcher cannot be spawned, retry once after 2 minutes, else report the stand leg
  NOT RUN — never fall back to a visible or detached-console launch.
- Stop the stands you started (`taskkill /T /F /PID <pid>` / `kill -- -<pid>`) before finishing — only pids
  you started yourself.
- Playwright: `tools/pw-throttle.cjs` is preloaded into every node process (env `NODE_OPTIONS`); it queues
  launches beyond the tier's browser slots. Run probes one at a time, at most 2 pages in parallel, close the
  browser in `finally`, never leave one in the background.

`tools/stand_reaper.py` (SessionStart/Stop hooks, at most every 3 min, hidden) stops only process trees the
hub's launcher started (recorded in `tmp/_hub/stands/`, pid and start time both matching, so a reused pid is
never hit) that have no lease, no slot, are past their startup grace, with no open connection and no file
activity for `stand_idle_min`, plus orphaned Playwright browsers. It never touches the user's apps, browser,
terminals or editors - even one whose working directory is inside `worktrees/` or `tmp/` - processes that
descend from a running Claude process, or anything on disk but its own stale records. `--apply` is the main
session's (the guard denies it from a subagent). When the user asks to keep a stand up to look at it, write
`tmp/_hub/stand-keep/<name>.keep` with first line `until=YYYY-MM-DDTHH:MM <why>`.

**Disk hygiene:** `tools/hub_cleanup.py` (SessionStart/Stop hooks, at most every 6 h, hidden `--apply --auto`)
removes idle children of `worktrees/` and `tmp/` that nothing live names: worktrees whose HEAD is in a base or
a branch (dirty ones only after their diff is archived to `tmp/_hub/cleanup-archive/`), stale stand folders;
then prunes worktrees and drops the local branch of a removed worktree when it is merged. Never follows
junctions or symlinks; never touches protected, checked-out or remote branches. One line per run in
`tmp/_hub/hub-cleanup.log`. Run it by hand (`--apply`, or `--apply --days 0 --only <name>`) after a goal
closes; check the log when the disk looks full.

## 5. Status board — §25

`control/board/<CHAIN>.md`, one per chain, overwritten by the chain's live part at start, at every material
change and at handoff (format in `tools/board.py`). A status session runs `python tools/board.py` instead of
receiving progress messages. Only a real blocker that needs the user goes to the user's own chat.

## 6. Usage guard — §24

When the session-management tools expose usage (`get_usage`):
- At the first turn that launches work: read usage, then create ONE recurring guard every 10 minutes at
  off-minutes (e.g. `3,13,23,33,43,53 * * * *`) that re-reads it — list existing crons first, never two guards.
- Before every agent launch: read usage.
- ≥ 85 % of the 5-hour window: launch nothing new; running agents may finish.
- ≥ 95 %: stop every running agent (their result/progress files and worktrees keep the state), write the
  exact resume step into the goal file, create a one-shot cron at reset + 3 min that resumes the stopped
  Sessions with fresh workers, and tell the user in one line (`⏸ usage 95 % — paused until HH:MM, resuming
  automatically`). After the reset, work continues without asking.
- Weekly limit ≥ 95 %: the same stop, but ask the user — a weekly reset is days away.

## 7. Power-loss safety — §22

- Workers commit after **every** completed step in their own branch/worktree (a focused product-named commit),
  not one commit at the end.
- Every worker and QA overwrites `results/<GOAL>-<SESSION-ID>.progress.md` after every step:
  `base:`, `tip:` (sha), `done:` (steps with sha / evidence paths), `next:` (exact next step), `notes:`. QA writes
  findings there as it goes.
- The orchestrator appends one line to the goal file at every dispatch, verdict and merge (agent, worktree,
  tip sha, result/progress path).
- Resume after a cut: read the goal file's last lines, each live agent's progress file and its `git log` /
  `git status`; dispatch a fresh agent with "continue from <tip>, progress file X" — never redo committed steps.
- Integration merges are committed or aborted one by one; never leave an open merge across steps.

## 8. Batch pipeline — §23

Wave shape: parallel workers (one per independent area or file set; each may carry several related fixes) →
one integration branch → ONE QA on the integrated build (one stand) → ONE repair batch for everything QA
failed → ONE re-QA of only the failed items → merge.
- Workers verify with type-check, the touched tests, the production build and at most one quick look at the
  changed screens (desktop + phone width, light theme). Browser measurement matrices belong to QA only.
- QA measures a fixed sample (changed screens at desktop + phone width, one dark pass, one embedded pass if
  the product has one); the full matrix runs once, at the goal's final sweep.
- Tolerance: a result within 1 percentage point of a numeric visual bar, or a defect that already existed on
  the base, is a note in the final table — never a repair Session of its own.
- Every worker/QA prompt carries a hard deadline and a turn budget; a worker that runs out commits and
  reports PARTIAL. It is continued only when the remaining item matters to the user's goal.
- At most `max_stands` agents with a stand at once; one QA reuses one stand for all its items.
- Changes that touch invariants (auth, tenant, persistence, shared contracts) still get their own full QA.

## 9. Never make the user approve anything — §20

Every main session, worker and QA avoids actions that make the app show the user an approval prompt:
- never stop a process you did not start in this run (never by name or port guess);
- never delete files, folders, worktrees, links or databases — leave leftovers and list them; no removal with
  globs or variables — write each run into a fresh timestamped folder or overwrite files instead;
- never retry an action that was denied or blocked — note it and move on; the orchestrator decides;
- no branch checkout/switch in someone else's tree, no edits outside the hub and registered repositories, no
  new connectors or plugins; only the main session, on the user's word, edits `.claude/settings*.json` and
  `.claude/agents/*`; never request a bypass mode;
- background processes only hidden, through the hub's launcher (§4); never read `.env` or credentials into
  shell variables;
- workers never merge, move branches, push or revert with `git apply -R` — integration is the orchestrator's
  job; nobody pushes a product repository without the user's word;
- write files with the Write/Edit tools — never heredocs, `cat >`, `Set-Content` or `Out-File` for text;
  literal absolute paths, no variables or `$(…)` in a path or redirect target;
- no browser download that opens a native save dialog; build artefacts from files already on disk.

**Explicit exceptions** — allowed because the contract names them, not because they are convenient:
- the Hub Network's own board writes: `python tools/hub.py net init|join|claim|release|ack|publish|takeover`
  push the board clone autonomously (§16; the guard allows only `git push origin <branch>` from that clone);
- setup's user-scope install of this hub's own mods (`05_SETUP_PROTOCOL.md` Step 6c, `tools/install_mods.*`)
  and its merge of the hub hooks into `.claude/settings.local.json` (Step 6b) — the user asked for setup;
- QA's own temporary worktree and evidence files, named by its procedure;
- the main session's `tools/hub_cleanup.py --apply` / `tools/stand_reaper.py --apply` (the guard denies
  `--apply` from a subagent).

A prompt that still reaches the user is a hub defect: find the cause and remove it (a safe allow rule, a new
line here) in the same session. Every task MD and agent prompt carries this list.

## 10. Never break production — §21

For any repository whose `push_policy` or profile marks it as deployed:
- Never add a hard requirement production does not already meet — no boot refusal, no new mandatory env var,
  secret or infrastructure setting, no stricter config check. Hardening keeps the old behaviour (warn +
  previous fallback) until the user confirms the new value is set; only then may a later change tighten it.
- Never delete a route, endpoint, file, export or dependency as "unused" without the user's explicit words —
  load balancers, health checks, webhooks and cron call things the repository cannot show. List it as a
  product question instead.
- A change touching boot, deploy or infrastructure (startup code, middleware, auth routes, container files,
  deploy workflows, env reading, health checks, database connection) gets a QA item: start the production
  build with only the env production is known to have, and show it serves the root page, the auth/session
  endpoint and one real API route.
- A deploy that fails after our change: restore the previous behaviour first (revert the risky part) —
  never ask the user to change infrastructure to accommodate it.
