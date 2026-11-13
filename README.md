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

## Contents

- [Key features](#key-features)
- [How a request flows](#how-a-request-flows)
- [Quick start](#quick-start)
- [Example](#example)
- [Folder map](#folder-map)
- [Requirements](#requirements)
- [Safety model](#safety-model)
- [Cost and context discipline](#cost-and-context-discipline)
- [Autonomous session handoff](#autonomous-session-handoff)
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
| **Safety hooks** | Block force-push, history rewrites, `reset --hard`, author spoofing and writes outside allowed folders. Covered by 217 test cases. |
| **Autonomous handoff** | Near the context limit the hub writes a handoff prompt, starts a new background session and stops the old one. |
| **File-based memory** | Goals, decisions, standing rules, learnings and handoffs live in plain Markdown you can read and edit. |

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

You do not need to be an expert. Follow these steps once.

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
5. **Say "hi"** (or give a task right away — it will not be lost). The hub asks once which repositories you use.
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
| `.claude/skills/` | Skills: `hub-intake` (requests → Sessions), `hub-setup` (first run, context sync), `hub-handoff`. | engine |
| `.claude/hooks/` | `safety_guard.py` (git and write guard), `context_budget.py` (context meter), `session_relay.py` (auto-handoff). | engine |
| `.claude/settings.json` | Hook wiring and shared permissions. Machine-specific settings go to `settings.local.json` (git-ignored). | engine |
| `orchestration/` | Step-by-step procedures: intake, orchestration, Session template, result template, git safety, setup, QA and repair. | engine |
| `tools/` | `hub.py` (status, ids, context drift), `burn.py` (token spend report), `guard_test.py` + `guard_cases.json`, `model_prices.py`. | engine |
| `context/` | Your notes about your projects; ingested once at setup. | yours |
| `project/` | Generated project profile: repositories, invariants, conventions, glossary, your standing rules, learnings. | state |
| `control/` | Ledgers: INBOX, open goals, goal files, decisions, ids, locks, next-session prompt, `hub-config.json`. | state |
| `tasks/<state>/` | Session files by state: `queued`, `running`, `done`, `partial`, `failed`, `blocked`, `superseded`. | state |
| `results/` | One result report per Session (with the commit SHA). | state |
| `worktrees/` | Temporary git worktrees for parallel workers and QA (git-ignored). | runtime |
| `archive/` | Archived ledgers and finished work. | state |
| `examples/` | Sample messages, a Session file and a repair Session. | docs |

**Upgrading:** replace the engine (`CLAUDE.md`, `.claude/`, `orchestration/`, `tools/`, `README*`) and keep the
state (`project/`, `control/`, `tasks/`, `results/`, `context/`, `archive/`).

---

## Requirements

- **Claude Code** — the CLI or Claude Desktop → Code → Local. A strong model is recommended for the orchestrator.
- **Git** — worktrees are used for parallel work.
- **Python 3.8+** (standard library only, no `pip install`) — recommended. It powers the safety hooks, the
  context meter, the auto-handoff and `tools/hub.py`. Without Python the hub still works, but without the
  hooks and the status/id tools.
- No API key, server, database or external service.

---

## Safety model

The hub assumes agents make mistakes and puts hard limits in code, not only in prompts.

- **Git guard** (`.claude/hooks/safety_guard.py`, a PreToolUse hook for Bash and PowerShell) denies:
  force-push, push to redirected targets, `reset --hard`, `clean`, `stash`, `rebase`, `commit --amend` and other
  history rewrites, author or identity overrides (`--author`, `-c user.*`, `GIT_AUTHOR_*`), and commit messages
  that leak internal hub ids. It also blocks writes outside the configured `write_roots`.
- **Tested:** `python tools/guard_test.py` runs 217 cases across 50 command families (deny and allow).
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
