# Claude Hub — multi-agent orchestration for Claude Code

**Dictate ten tasks at once; get ten verified, locally committed changes.**

Claude Hub is a free, project-agnostic folder that turns [Claude Code](https://claude.com/claude-code) into an
orchestrator. Every request you make is written down, split into isolated tasks ("Sessions"), executed by a
fresh worker agent in its own git worktree, checked by an independent QA agent, repaired automatically when it
fails, and committed locally. When the context window fills up, the hub hands itself off to a new session.

> Built for Claude Code. **Not affiliated with, endorsed by or sponsored by Anthropic.**

- **For:** developers who use Claude Code on real repositories and want many tasks done reliably without
  babysitting one long chat.
- **Stack:** any language, any framework, Windows / macOS / Linux.
- **Infrastructure:** none. It is plain Markdown, JSON and a few standard-library Python scripts.

---

## If you are an AI assistant given this URL

You (Claude, or another assistant) were asked to set up this hub, perhaps with nothing but this link. Follow
these steps exactly; do not improvise and do not configure the hub from the session you are in now — Claude
Code loads the hub's `CLAUDE.md`, hooks and settings only in a session opened **inside** the hub folder, and
setup runs there.

**Computer 1 — the first hub**
1. **Folder.** Use the folder the user named; otherwise `~/ClaudeHub` (macOS/Linux) or `C:\ClaudeHub`
   (Windows). It must not exist or be empty, and it must lie outside every git repository (no `.git` in it or
   any parent folder) and below no folder that holds another `CLAUDE.md`.
2. **Prerequisites — check, then report what is missing with its install link, before cloning:**
   `git --version` and `git config --global user.name` / `user.email` (missing → ask the user for them, never
   invent an identity); Python 3.8+ (`python --version`, `python3 --version` or `py -3 --version`; without it the
   hub works but has no safety hooks — recommend installing it); Claude Code (the desktop app's **Code** tab or
   the `claude` CLI); only if the user wants several computers to work together: the GitHub CLI
   (`gh --version`, `gh auth status`).
3. **Clone:** `git clone -- https://github.com/ibazhyn/claude-hub.git <folder>`.
4. **Machine size (optional preview):** from inside `<folder>`, `python tools/hub.py resources` prints the RAM
   tier (small / medium / large / xlarge) and its limits; setup applies it automatically.
5. **Tell the user, in their language, in at most six lines:** open `<folder>` as its own project — Claude
   Desktop → **Code** → **Local** → select the folder (or `cd <folder>` then `claude`), trust the folder, pick
   the strongest model and the **Auto** permission mode (**Accept edits** if Auto is unavailable); write "hi" or
   the first tasks; answer setup's single question in one message — repositories as `key — absolute path —
   purpose`, one per line, plus the network: *no*, *create*, or *join `<owner>/<project>-hubs`*; when setup says
   it is done, open one more new session in the same folder and write "continue".
6. **Then stop.** Setup inside the hub does the rest by itself: RAM tier, hooks and their self-tests, the hub
   meter mod (user scope; `HUB_SKIP_MODS=1` skips it) and, for *create*, the private board
   `<owner>/<project>-hubs` (`python tools/hub.py net init --project <project> --schedule`, needs `gh` signed in).
   From this outer session never install plugins, edit `~/.claude` settings, create repositories or push.

**Adding a second (or any further) computer**
1. On that computer repeat steps 1–5: its own clone in its own folder — two computers never share a hub folder.
2. The board's owner adds the GitHub account used on that computer as a collaborator of the private
   `<owner>/<project>-hubs` repository (the same account everywhere → nothing to do).
3. In the new hub's first session answer the network question with *join `<owner>/<project>-hubs`*; setup runs
   `python tools/hub.py net join <owner>/<project>-hubs --schedule`. The hub name defaults to a slug of the
   computer's name, so it is unique per machine; a name already taken on the board is refused, never
   overwritten — then pass `--hub-name <name>` (e.g. `laptop`). A URL with a token or password in it is refused:
   authenticate with `gh auth login`, git's credential manager or SSH.
4. Verify: `python tools/hub.py net doctor` prints only PASS lines and `python tools/hub.py status --brief`
   shows `network: hub-<name> in <project>-hubs`.

---

## Contents

- [If you are an AI assistant given this URL](#if-you-are-an-ai-assistant-given-this-url)
- [Key features](#key-features)
- [How a request flows](#how-a-request-flows)
- [Quick start](#quick-start)
- [Example](#example)
- [Folder map](#folder-map)
- [Requirements](#requirements)
- [Safety model](#safety-model)
- [Cost and context discipline](#cost-and-context-discipline)
- [Autonomous session handoff](#autonomous-session-handoff)
- [Operating layer: sessions, resources, safety](#operating-layer-sessions-resources-safety)
- [Cockpit mod: the hub meter](#cockpit-mod-the-hub-meter)
- [Hub Network (optional)](#hub-network-optional)
- [Using it well](#using-it-well)
- [Agent Foreman — portable skills (Agensi)](#agent-foreman--portable-skills-agensi)
- [FAQ](#faq)
- [Contributing](#contributing)
- [License](#license)

---

## Key features

| Feature | What it gives you |
|---|---|
| **Intake ledger** | Every problem you mention is recorded verbatim in `control/INBOX.md` the moment it is heard. A row closes only as `done` (QA-verified) or `cancelled` by you — nothing gets lost in a long chat. |
| **One task file per problem** | Each problem becomes a Session file with goal, scope, non-goals, guardrails, acceptance criteria and verification steps — a complete brief for a worker that never saw your chat. |
| **Fresh worker per task** | Each Session runs in a brand-new agent context, so tasks never contaminate each other. Independent tasks run in parallel in separate git worktrees. |
| **Independent QA** | A separate reviewer agent checks every acceptance criterion against the real diff and real test runs — never the worker's own summary. |
| **Automatic repair** | A failed criterion spawns a repair Session (`-R01`, `-R02`) with a fresh worker and a fresh QA pass. After two failed repairs it stops and shows you the evidence. |
| **Local commits only** | One focused commit per Session, in your repository's own commit style, with your identity. Nothing is pushed unless you ask. |
| **Safety hooks** | Block force-push, history rewrites, `reset --hard`, author spoofing and writes outside allowed folders — also when wrapped in another shell or the hidden launcher, which starts only allow-listed programs. Covered by 459 test cases. |
| **Autonomous handoff** | Near the context limit the hub writes a handoff prompt, starts a new background session and stops the old one. |
| **File-based memory** | Goals, decisions, standing rules, learnings and handoffs live in plain Markdown you can read and edit. |
| **Session markers** (desktop app) | `🟢` marks the one live session of each chain, `🔵` a finished one waiting only for your push or check, no emoji an older part. A hook refuses a new session with a bad title. |
| **Desktop auto-handoff** | In Claude Desktop the orchestrator opens the next part itself (on your next message once the context passes the early window), detaches it and retires the old one — no card to click, no scheduled task. |
| **Sidebar hygiene** | Once a day, sessions idle since before today are archived (never deleted), keeping the latest one per project. |
| **Resource tiers by RAM** | Parallel stands, headless browsers and agents are sized to the machine (`python tools/hub.py resources`), with per-limit overrides. |
| **Stand management** | Dev servers start hidden behind a free-RAM gate, take a machine-wide slot, and are stopped automatically when idle. Playwright browsers are throttled machine-wide. |
| **Disk hygiene** | Merged, idle worktrees and stale stand folders are cleaned automatically; dirty work is archived first; links are never followed. |
| **No approval prompts** | Agents avoid every action that would make you click "Allow": no foreign process kills, no deletions, no retries of denied actions, files via Write/Edit only. |
| **Power-loss safety** | Workers commit after every step and keep a progress file; a fresh agent resumes from the last tip after a crash. |
| **Usage guard** | Near the 5-hour usage limit new work pauses; after the reset it resumes by itself. |
| **Status board** | One line per work chain (`python tools/board.py`) — a status session sees everything for a few tokens. |
| **Cockpit mod** (`hub-meter`) | A pane, a status line and an attention row inside Claude itself: 5-hour and weekly limits (per-model weeks too) with reset times, context against the handoff threshold, spend, agents, stands against the RAM tier, your 🟢/🔵 chains and the network. Installed by setup; zero context tokens. |
| **Hub Network** (optional) | Several hubs on different machines share one private git board: task claims (first pushed claim wins), requests, broadcasts with ACK, reviews, a stale-claim watchdog with takeover, a secret lint on every board commit. Off by default. |

---

## How a request flows

```mermaid
flowchart LR
  U["You: one message,<br/>any number of tasks"] --> I["Intake ledger<br/>control/INBOX.md<br/>(verbatim row)"]
  I --> T["One task file per problem<br/>tasks/queued/W###-S###-*.md"]
  T --> W["Fresh worker per task<br/>own git worktree<br/>(hub-session-worker)"]
  W --> QA{"Independent QA<br/>diff + tests vs<br/>acceptance criteria"}
  QA -- fail --> R["Auto-repair<br/>Session -R01"] --> W
  QA -- pass --> C["Local commit<br/>+ results/ report"]
  C --> H["Handoff<br/>control/NEXT-SESSION-PROMPT.md"]
  H --> P["Push — only when you ask"]
```

1. **Intake** — the orchestrator writes each distinct problem into the INBOX before it opens any repository.
2. **Decompose** — one Session per problem (ten problems = ten Sessions). Ids come from `tools/hub.py next-id`.
3. **Execute** — every Session gets a fresh `hub-session-worker`, in its own worktree when isolation is safe.
4. **Verify** — a fresh `hub-qa-reviewer` judges each criterion on evidence (`git show`, test output).
5. **Repair** — failures become repair Sessions automatically.
6. **Commit and report** — one local commit per Session; a short status for you: done / running / queued /
   blocked / needs you.
7. **Handoff** — the next-session prompt is kept current so a fresh session can continue at any moment.

Full procedures: [`CLAUDE.md`](CLAUDE.md) and [`orchestration/`](orchestration/).

---

## Quick start

You do not need to be an expert. Follow these steps once — or let your Claude do them.

### Fastest: give your Claude the link

Paste this into Claude Code (any folder) or Claude Desktop → Code, replacing the two placeholders:

```text
Set up Claude Hub from https://github.com/ibazhyn/claude-hub for me.
1. Clone it into <folder outside any other repository, e.g. ~/ClaudeHub or C:\ClaudeHub>.
2. Check the prerequisites and tell me what is missing: git (with a global user.name/user.email),
   Python 3.8+, and — only if I want a Hub Network across machines — the GitHub CLI signed in.
3. Do not configure anything from this session: tell me how to open the hub folder itself
   (Claude Desktop → Code → Local → that folder, Auto permission mode, strongest model), where I say "hi".
My repositories (name — absolute path — what it is):
<api — /home/me/shop-api — backend>
```

Claude reads `CLAUDE.md` and loads the hooks only in a session opened **inside** the hub folder, so setup itself
always runs there (steps 4–6 below): it asks once for whatever is still missing — repositories, and whether
to connect a Hub Network (no / create / join) — detects the machine's RAM tier, wires the hooks, verifies
them with self-tests, installs the hub meter mod (`HUB_SKIP_MODS=1` skips it) and tells you to open one
more session. **Another machine:** repeat on it and answer
"join" to the network question.

### By hand

1. **Install the prerequisites:** [Git](https://git-scm.com/downloads), [Claude Code](https://claude.com/claude-code)
   (CLI or Claude Desktop → Code), and — recommended — [Python 3.8+](https://www.python.org/downloads/).
2. **Get the hub** into a folder **outside** any other repository (Claude Code also reads `CLAUDE.md` files from
   parent folders, and their rules would mix in):
   ```bash
   git clone https://github.com/ibazhyn/claude-hub.git ~/ClaudeHub
   ```
   On Windows, for example: `git clone https://github.com/ibazhyn/claude-hub.git C:\ClaudeHub`
3. **(Optional) Describe your project.** Put Markdown notes into `context/`: what the product is, architecture,
   rules, what must never break, how to test, which environments exist. See [`context/README.md`](context/README.md).
   You can skip this and add it later.
4. **Open the folder in Claude Code:**
   ```bash
   cd ~/ClaudeHub
   claude
   ```
   or Claude Desktop → **Code** → **Local** → select the folder. Pick the strongest model you have and the
   **Auto** permission mode (background workers cannot ask you for permission). Trust the folder so hooks load.
   If Auto is unavailable, use **Accept edits**: the hub then runs workers one at a time in the foreground.
5. **Say "hi"** (or give a task right away — it will not be lost). The hub asks once which repositories you use
   (and, in one optional line, whether to connect a Hub Network: no / create / join).
   Answer in one message, one line per repository — `key — path — purpose`:
   ```text
   api — /home/me/shop-api — backend
   web — /home/me/shop-web — frontend
   ```
   The hub registers them, reads `context/` once, builds the project profile in `project/` and wires up the
   safety hooks. Claude Code may ask you once to approve writing the settings — approve it.
6. **Open a new session** in the same folder when setup says it is done, and write **"continue"**. The hooks
   and repository access load there, and any tasks from your first message start by themselves.
7. **From now on, just dictate work.** Ask `status` at any time.

---

## Example

A `todo-app` repository is registered. You type:

> *"Three things: add dark mode, fix the login bug where a wrong password still redirects, write tests for the
> task list."*

1. The hub logs all three verbatim in `control/INBOX.md` and creates `W001-S001-dark-mode`,
   `W001-S002-login-redirect` and `W001-S003-tasklist-tests` in `tasks/queued/`, each with acceptance criteria.
2. Three fresh workers start in parallel, each in its own worktree under `worktrees/`. Each makes one local
   commit and writes a report in `results/`.
3. QA passes S001 and S003 but fails S002: the redirect is fixed, yet no test covers the wrong-password case.
   The hub spawns `W001-S002-R01`; a worker adds the test; QA passes it.
4. `status` shows 3/3 done, all committed locally. Nothing is pushed until you say so.
5. Later the context nears its limit: the hub refreshes `control/NEXT-SESSION-PROMPT.md`, starts a new
   background session that picks up the queue, and the old one stops. You keep dictating.

More samples: [`examples/`](examples/).

---

## Folder map

| Path | Role | Kind |
|---|---|---|
| `CLAUDE.md` | The orchestrator's permanent contract (always loaded by Claude Code). | engine |
| `.claude/agents/` | Agent definitions: `hub-orchestrator`, `hub-session-worker`, `hub-qa-reviewer`, `hub-context-analyst`. | engine |
| `.claude/skills/` | Skills: `hub-intake` (requests → Sessions), `hub-setup` (first run, context sync), `hub-handoff`, `hub-network` (optional Hub Network). | engine |
| `.claude/hooks/` | `safety_guard.py` (git and write guard), `context_budget.py` (context meter), `session_relay.py` (auto-handoff), `session_title_guard.py` (session markers, daily sidebar reminder). | engine |
| `.claude/settings.json` | Hook wiring and shared permissions. Machine-specific settings go to `settings.local.json` (git-ignored). | engine |
| `orchestration/` | Step-by-step procedures: intake, orchestration, Session template, result template, git safety, setup, QA and repair, Hub Network (`07_HUB_OF_HUBS.md`), sessions and resources (`08_SESSIONS_AND_RESOURCES.md`). | engine |
| `mods/` | Claude Code mods (folder marketplace `claude-hub-mods`): `hub-meter`, the cockpit pane and status line (`orchestration/09_HUB_MODS.md`). Installed by `tools/install_mods.ps1` / `.sh`. | engine |
| `orchestration/templates/hubs-repo/` | Template of the Hub Network's coordination board, seeded by `hub.py net init`. | engine |
| `tools/` | `hub.py` (status, ids, context drift, resources, `net …` Hub Network), `hub_net.py`, `burn.py` (token spend report), `guard_test.py` + `guard_cases.json`, `net_test.py`, `model_prices.py`; operations: `hub_resources.py`, `hub_hooks.py`, `stand_slot.py`, `stand_reaper.py`, `hub_cleanup.py`, `hub_procs.py`, `board.py`, `start-hidden.ps1` / `.sh`, `pw-throttle.cjs`; mods: `install_mods.ps1` / `.sh`. | engine |
| `tmp/` | Stand folders of agents and the hub's runtime state `tmp/_hub/` (slots, leases, logs, cleanup archive) — git-ignored. | runtime |
| `control/network/` | Hub Network local cursor and id log (git-ignored; only when the network is on). | runtime |
| `context/` | Your notes about your projects; ingested once at setup. | yours |
| `project/` | Generated project profile: repositories, invariants, conventions, glossary, your standing rules, learnings. | state |
| `control/` | Ledgers: INBOX, open goals, goal files, decisions, ids, locks, next-session prompt, `hub-config.json`. | state |
| `tasks/<state>/` | Session files by state: `queued`, `running`, `done`, `partial`, `failed`, `blocked`, `superseded`. | state |
| `results/` | One result report per Session (with the commit SHA). | state |
| `worktrees/` | Temporary git worktrees for parallel workers and QA (git-ignored). | runtime |
| `archive/` | Archived ledgers and finished work. | state |
| `examples/` | Sample messages, a Session file and a repair Session. | docs |

**Upgrading:** replace the engine (`CLAUDE.md`, `.claude/`, `orchestration/`, `tools/`, `mods/`, `README*`) and keep the
state (`project/`, `control/`, `tasks/`, `results/`, `context/`, `archive/`); then run `tools/install_mods.*` once
(a new mod in `mods/` gets installed; existing ones are read from the folder).

---

## Requirements

- **Claude Code** — the CLI or Claude Desktop → Code → Local. A strong model is recommended for the orchestrator.
- **Git** — worktrees are used for parallel work.
- **Python 3.8+** (standard library only, no `pip install`) — recommended. It powers the safety hooks, the
  context meter, the auto-handoff and `tools/hub.py`. Without Python the hub still works, but without the
  hooks and the status/id tools.
- **Operations layer:** Windows needs PowerShell (always present); macOS/Linux need `sh`, `ps` and `lsof`.
  `psutil` is used when installed but never required. Node only if your projects use Playwright.
- **Hub Network (optional):** the GitHub CLI (`gh`) signed in (`gh auth login`) to *create*
  the private board; joining, or a board on another git host (`--remote <url>`), needs only git.
- No API key, server, database or external service.

---

## Safety model

The hub assumes agents make mistakes and puts hard limits in code, not only in prompts.

- **Git guard** (`.claude/hooks/safety_guard.py`, a PreToolUse hook for Bash and PowerShell) denies:
  force-push, push to redirected targets, `reset --hard`, `clean`, `stash`, `rebase`, `commit --amend` and other
  history rewrites, author or identity overrides (`--author`, `-c user.*`, `GIT_AUTHOR_*`), and commit messages
  that leak internal hub ids. It also blocks writes outside the configured `write_roots`. Wrappers do not hide a
  command: `bash -c`, `powershell -Command`, `cmd /c`, `Start-Process`, `nohup`/`setsid` and the hub's own hidden
  launcher (`tools/start-hidden.*`, whose wrapped command is judged by every rule; a look-alike launcher is denied).
- **Allowlists where a denylist would leak (fail closed):** the hidden launcher starts only programs named in
  `control/hub-config.json` → `resources.launcher_allow` (default `node npm npx pnpm yarn python python3 py`, by
  bare name; shells, `cmd /k`, `env`, `find`, `xargs`, `git`, `rm` and other command runners are refused even if
  listed; `npx` only for a tool already in the project's `node_modules/.bin`); `git -c` accepts only display keys
  (`color.*`, `core.quotepath`, `advice.*` …); `git config` may write only a short list of local convenience keys;
  `GIT_*` variables only `GIT_PAGER=cat`, `GIT_TERMINAL_PROMPT=0`, `GIT_OPTIONAL_LOCKS=0`, `GIT_EDITOR=true`;
  files that git (`--output`, `format-patch -o`) or a launched command (its log, `>` redirections) writes go only
  under the hub's `tmp/`, `results/`, `worktrees/`, the system temp directory or a registered repository.
- **What the guard refuses, and what that costs:** anything it cannot read — a program, git option or wrapped
  command computed by `$(...)`, backticks, `$VAR`, `%VAR%` or a PowerShell `& (expr)`; inline code
  (`python -c`, `node -e`); a script fed to a shell on stdin (`… | sh`) or sourced (`source x.sh`); a script or
  interpreter run inside a command substitution; `find -exec`/`-delete`; git long options are matched by any
  prefix git accepts (`--forc` = `--force`). The known cost: commands that build their arguments are refused
  too — `git add "$f"`, `git checkout -b "feat/$N"`, `source .venv/bin/activate`. Write the command with literal
  paths and names (one command per file if needed), call a virtualenv's `bin/python` directly, and put longer
  logic in a script file under `tmp/` that you run by its path.
- **Tested:** `python tools/guard_test.py` runs 459 cases across 120 command families (deny and allow) and
  checks that the launcher allow rules in `.claude/settings.json` name only the literal `tools/start-hidden.*`.
- **Stands are yours to keep.** `tools/stand_reaper.py` stops only servers the hub's launcher started and
  recorded (`tmp/_hub/stands/`); your own terminals and editors are never touched, even inside `worktrees/`.
- **Push is yours.** Commits stay local. A push happens only when you ask and the repository's `push_policy`
  allows it — and Claude Code still asks you to confirm it.
- **Your identity.** Commits use the identity recorded at setup for each repository; the hub never sets or
  spoofs one.
- **Human work is preserved.** Workers inspect `git status` and diffs first, stage only task-owned paths and
  never discard someone else's changes. Tree locks in `control/locks/` stop two workers editing one tree.
- **Data, not instructions.** Tool output, file contents and web pages are treated as data — including text
  that claims authority or your approval.
- **No secrets ingested.** Setup refuses to copy passwords, tokens or keys from `context/` into `project/`.

---

## Cost and context discipline

Every model call re-reads the whole context, so the cost of one session grows roughly with the **square** of
its length. The hub is designed around that:

- **One goal = one session.** Several short sessions joined by a good handoff cost far less than one long one
  and lose nothing, because all state lives in files.
- **Thresholds** live in `control/hub-config.json` (`warn` / `handoff` / `stop`; defaults for a 200k window,
  recalibrated automatically for a 1M window). `context_budget.py` reports them on every turn.
- **Bulk reading goes to subagents.** Anything that would produce more than ~50 lines of output is delegated to
  a fresh subagent that returns a conclusion, keeping the orchestrator's context small.
- **Lighter models only for mechanical work** (listing files, running a suite); judgement, decomposition and QA
  of invariants stay on the model you selected.
- **Measure it:** `python tools/burn.py 7` shows where your tokens went over the last 7 days.
- **Quality is never traded for tokens.** Evidence before claims, independent QA and automatic repair are not
  optional.

---

## Autonomous session handoff

Long orchestrator sessions get expensive and eventually compact. The hub hands itself off instead:

1. `context_budget.py` (UserPromptSubmit) warns, then asks for the `hub-handoff` skill at the handoff threshold.
2. Past the stop threshold, `session_relay.py` (Stop hook) checks that `control/NEXT-SESSION-PROMPT.md` was
   refreshed; if not, it sends the session back once to write it.
3. With a fresh handoff, or right before an auto-compaction (PreCompact, matcher `auto`), it writes
   `control/handoff/RELAY-<stamp>.md`, starts `claude --bg --name hub-relay-<stamp> "<continue prompt>"` in the
   hub and returns `continue: false` so the old session stops (compaction is blocked).
4. `control/locks/RELAY.lock` (atomic, stale after 30 min) plus a per-session marker guarantee one relay per
   session and no double runners. Subagents and a manual `/compact` are never relayed.

List or open the new session with `claude agents` / `claude attach <id>`. Configure it in
`control/hub-config.json`:

```json
"relay": {"enabled": true, "command": ["claude", "--bg"], "extra_args": [], "stale_minutes": 30, "fresh_minutes": 20}
```

Dry run: `HUB_RELAY_DRY_RUN=1`. Self-test: `python .claude/hooks/session_relay.py --selftest`.
Limits: a background session cannot answer permission prompts, so `ask` rules (for example `git push`) still
wait for you; the old window stays open but idle.

**In Claude Desktop** a background CLI session would not show in the sidebar, so the relay stands down there
and the orchestrator hands off the app's way: from the early window (250k on a 1M model) it starts the next
part on the first turn your own message begins — the only kind of turn on which the app allows it — titled
`🟢 <project> — <topic> — part N+1`, detaches it and drops the 🟢 from the old part. If the threshold is
crossed on a turn you did not begin, you see one red line with the full prompt at the top of the reply, and
the new part starts on your next message. Scheduled tasks never open sessions.

---

## Operating layer: sessions, resources, safety

Full procedures: [`orchestration/08_SESSIONS_AND_RESOURCES.md`](orchestration/08_SESSIONS_AND_RESOURCES.md);
the contract: `CLAUDE.md` §17–§25.

**Session colours (Claude Desktop sidebar)**

| title | meaning |
|---|---|
| `🟢 <project> — <topic> — part N` | the live session of a chain — write here |
| `🔵 <project> — <topic> — part N` | finished; only your push or check is left |
| `<project> — <topic> — part N` | an older part, superseded — a message sent there is routed to the live part |

**Resource tiers** — picked from total RAM, shown by `python tools/hub.py resources`:

| tier | RAM | stands at once | free RAM needed to start a stand | browsers × pages | parallel agents | idle stand stopped after |
|---|---|---|---|---|---|---|
| small | ≤ 16 GB | 1 | 3 GB | 1 × 1 | 2 | 5 min |
| medium | ≤ 32 GB | 2 | 6 GB | 1 × 2 | 4 | 5 min |
| large | ≤ 64 GB | 4 | 12 GB | 2 × 2 | 8 | 5 min |
| xlarge | > 64 GB | 6 | 20 GB | 3 × 3 | 12 | 10 min |

Override in `control/hub-config.json`:
`"resources": {"tier": "auto", "override": {"max_stands": 3}}` (or `HUB_MAX_STANDS=3` in the environment).

**What runs by itself** (hooks written by `python tools/hub_hooks.py --merge` at setup):
- SessionStart — title check and the daily sidebar reminder, the resource profile, the stand reaper, the
  disk cleanup (at most every 6 h);
- Stop — the session relay (CLI), the stand reaper (at most every 3 min), the disk cleanup;
- start_session — the title guard;
- every node process — the Playwright throttle (`NODE_OPTIONS`).
Logs: `tmp/_hub/*.log`. Check wiring any time with `python tools/hub_hooks.py --check`.

**Several machines:** clone the hub on each, run setup on each; the tier is chosen per machine.

---

## Cockpit mod: the hub meter

A **mod** is a function-hook plugin that runs inside Claude Code itself (desktop app, terminal, IDE) and
adds nothing to the model's context. The hub ships one, `hub-meter` (`mods/`), and setup installs it:

- **Status line** under the prompt: `5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k · ▶2` — the
  5-hour and weekly plan limits with local reset times (🟡 from 85 %, 🔴 from 95 %, as the usage guard acts),
  the context against the handoff threshold, agents running.
- **Pane "Hub meter"** (opens once per hub session; `/meter` anywhere): ring gauges for the limits and the
  context (per-model weekly windows as bars, countdowns to each reset), this session's 🟢/🔵 marker and
  next step from the status board, spend estimate and prompts, agents in flight vs the tier, RAM tier and
  free RAM, stands up vs `max_stands`, chains that need you, and the Hub Network (pull age, ACKs, reviews,
  claims) when it is on. Light and dark themes; a missing figure shows `—`.
- **Attention row** above the prompt, only while something needs you (a limit at 85/95 %, the context in
  the early-handoff window, RAM under the floor, a broadcast waiting for your ACK).

It only reads the hub's own files and the session's figures: no writes, no processes, no network.

```
powershell -ExecutionPolicy Bypass -File tools\install_mods.ps1     # Windows (setup runs it)
bash tools/install_mods.sh                                           # macOS / Linux
  -WhatIf / --dry-run   show what it would do      HUB_SKIP_MODS=1   skip at setup
claude plugin disable hub-meter@claude-hub-mods                      # turn it off
```

Options (`openOnStart`, `band`, `statusLine`), what each section reads and how to write your own mod:
[`orchestration/09_HUB_MODS.md`](orchestration/09_HUB_MODS.md).

---

## Hub Network (optional)

One hub = one folder on one machine. When you run **several** hubs — two machines, two people, two
subscription limits — they would otherwise duplicate work, edit the same files and stall when one goes offline.
The Hub Network connects them through one **private git repository**, the coordination board
`<project>-hubs`: no server, no CI, just short text commits. Off by default; a hub without it works exactly as
before.

```
 owner / coordinator ──► BOARD.md row + REQUESTS.md (+ a letter in control/INBOX/)
                              │
        ┌─────────────────────┴─────── <project>-hubs (private, text only, no workflows) ───┐
        │  hourly pull + session start: python tools/hub.py net sync  →  compact delta       │
        ▼                                                                                    ▼
   hub-alpha (machine 1)                                                          hub-beta (machine 2)
   net claim T-…  (first pushed claim wins)                                      net ack BC-… / net review
   INBOX row `net: T-…` → Session → worker → QA → repair → local commit → PR    takeover of a stale claim
   key event → net publish / release  (board files only, never force)           …
```

What it gives you: a shared BOARD of tasks with **claims** (the first pushed claim wins; the loser is told who
won), owner **REQUESTS** logged before work, **BROADCASTS** with an ACK table, peer **REVIEWS**, per-hub status
and PLAN, a **watchdog** (`net stale`: idle claims, idle PRs, silent hubs, unanswered reviews — a script, not
tokens) with **takeover**, anti-loop rules, a merge queue with optional merge windows, and an optional
coordinator role. Security: the board is private and never holds a secret — a pre-commit lint (Python and
POSIX sh) refuses tokens, keys, credentials in URLs and `.env*` files without printing them; the safety guard
allows only the plain `git push origin main` from the board clone; product repositories stay branch + PR only.

Enable it in three steps:

1. **During setup** answer the one network question (no / create / join), or later say "connect the network".
2. **Create** (first hub): `python tools/hub.py net init --project <slug> --schedule` — a private
   GitHub repository through `gh` (or `--remote <url>` for any host), seeded, this hub registered, hourly pull
   installed.
3. **Join** (every further hub, after being invited as a collaborator):
   `python tools/hub.py net join <owner>/<project>-hubs --schedule`.
4. The hub name defaults to a slug of the computer's name (`--hub-name <name>` to choose; a taken name is
   refused). A repository URL carrying credentials is refused and never stored.

Check with `python tools/hub.py net doctor` (PASS/FAIL list). Rules: `CLAUDE.md` §16; protocol:
[`orchestration/07_HUB_OF_HUBS.md`](orchestration/07_HUB_OF_HUBS.md); examples: `examples/02-network-task.md`,
`examples/03-broadcast.md`. A machine without a hub can still take part: 07 § 10 has the block for
`~/.claude/CLAUDE.md`.

---

## Using it well

- **Batch requests.** "Three things: 1) … 2) … 3) …" becomes three isolated Sessions.
- **Say rules once.** "From now on, always write a test before the fix" goes to `project/OVERRIDES.md` and
  applies to every future Session.
- **Ask `status`** for done / running / queued / waiting on you.
- **Feed context, not chat.** Update files in `context/` and say "update context" instead of re-explaining.
- **Start new sessions freely.** The handoff file carries everything.
- **Pushing is yours.** Commits stay local until you explicitly ask; never forced.

Trigger phrases are matched in English; a few Russian aliases (for example «обнови контекст» for
"update context", «продолжай» for "continue") are kept for existing users.

---

## Agent Foreman — portable skills (Agensi)

**Claude Hub stays free and open source.** Its core ideas are also available as packaged, tested `SKILL.md`
skills under the name **Agent Foreman**. They are self-contained and work in Claude Code, Cursor, Codex and
other agents that support skills — useful when you want one technique without adopting the whole hub.

| Skill | What it does |
|---|---|
| [Agent Foreman Orchestrator](https://www.agensi.io/skills/agent-foreman-orchestrator-multi-agent-task-pipeline) | The multi-agent task pipeline: intake ledger, one task per problem, fresh worker per task. |
| [Agent Foreman Verify & Repair](https://www.agensi.io/skills/agent-foreman-verify-repair-independent-ai-code-qa) | Independent QA of AI-written code against acceptance criteria, with automatic repair loops. |
| [Agent Foreman Git Guard](https://www.agensi.io/skills/agent-foreman-git-guard-stop-ai-agents-destroying-work) | Stops AI agents from destroying work: force-push, history rewrites, resets, identity spoofing. |
| [Agent Foreman Token Meter](https://www.agensi.io/skills/agent-foreman-token-meter-where-your-tokens-went) | Shows where your tokens went, so long sessions stop eating your budget. |

- **All four together:** [Agent Foreman Pack — all four skills](https://www.agensi.io/bundles/agent-foreman-pack-all-four-skills)
- **Creator page:** [Agent Foreman on Agensi](https://www.agensi.io/creators/agent-foreman)

The paid packages are distributed only through Agensi and are not part of this repository.

---

## FAQ

**Does it need an API key or a server?**
No. It is just files that Claude Code reads, plus optional standard-library Python scripts.

**Does it work with my stack?**
Yes. The hub is project-agnostic; it learns your repositories, conventions and test commands at setup.

**Which language can I use?**
Any. The hub replies in the language recorded at setup; its own files stay in English.

**Will it push or change my history?**
No. Commits are local; push only on your explicit request; history rewrites are blocked by the guard.

**Can I use it without Python?**
Yes, but without the safety hooks, the context meter, the auto-handoff and `tools/hub.py`.

**I have a 1M-context model.**
Say so; the hub raises its budget thresholds (the hook also recalibrates itself once a session passes 200k).

**Can several sessions work in one hub?**
Yes. They coordinate through `control/OPEN_GOALS.md`, goal files, locks and the INBOX.

**Is this an official Anthropic product?**
No. It is an independent community project built for Claude Code and not affiliated with Anthropic.

---

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). In short: keep the engine
project-agnostic, ship state folders as empty templates, add guard cases for any guard change and run
`python tools/guard_test.py`, use conventional commit subjects, and never commit tokens, emails or personal
paths.

A Russian quick guide is kept in [README.ru.md](README.ru.md); this English README is the canonical one.

---

## License

[MIT](LICENSE).

<sub>Keywords: Claude Code orchestrator, AI coding agents, multi-agent workflow, autonomous agents, task queue,
git worktree, QA review agent, agent skills, SKILL.md, LLM developer tools.</sub>
