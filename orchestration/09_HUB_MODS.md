# 09 — Hub mods (the meter inside Claude)

A **mod** is a function-hook plugin: TypeScript that runs inside Claude Code itself — the Claude desktop
app, the terminal, the IDE extensions — and draws a pane, a status line or a row above the prompt. It adds
**nothing** to the model's context: zero tokens per turn, unlike skills, MCP servers or hooks that print.

`mods/` is a folder marketplace named `claude-hub-mods` (`mods/.claude-plugin/marketplace.json`); each mod
is a subfolder. Setup installs every mod listed there (below); nothing else in the hub depends on them, so
a hub without the mods works exactly the same, only without the at-a-glance view.

## hub-meter

One look tells how much room is left — in the plan, in this session, on this machine.

### Status line (under the prompt, every session)

`5h 34% ↻17:40 · wk 61% ↻Fri 09:00 · ctx 142k/350k · ▶2`

- **5h / wk** — percent of the 5-hour and the weekly plan limit used, with the local reset time (a weekday
  when the reset is not today). A per-model weekly window (`wk·Opus`, …) joins the line once it reaches
  85 %. 🟡 from 85 % (the usage guard launches nothing new), 🔴 from 95 % (the guard pauses agents).
- **ctx** — this session's context against the hub's *handoff* threshold (`control/hub-config.json` →
  `context_budget`; on a model whose window is larger than the config's, the context-budget hook's own 1M
  calibration: warn 150k, refresh 200k, early handoff 250k, handoff 350k, stop 400k). 🟡 in the early
  handoff window, 🔴 past handoff.
- **▶N** — agents of this session running now.

Plan limits are reported only on a subscription plan and only after the first reply; until then the line
shows what is known, or nothing.

### The pane ("Hub meter")

Opens on its own once per session in a hub folder (`/meter` opens it anywhere; `/meter text` answers with
the same figures as plain text; `/meter refresh` re-reads everything). Sections, top to bottom:

| section | what it shows | where it comes from |
|---|---|---|
| Alerts | only when something needs you: a limit at 85 / 95 %, the context past the early handoff, free RAM under the tier's floor, broadcasts waiting for this hub's ACK | all of the below |
| Gauges | rings for the 5-hour limit, the week and the context (with tick marks at warn, refresh and early handoff); a slim bar per extra window (per-model weekly limits, a spend limit) with reset times and a countdown. The terminal draws the same as text bars | the engine's usage figures; `control/hub-config.json` |
| This session | its 🟢 / 🔵 marker and title, *now* / *next* from its status-board line, model, prompts sent, running time, the spend estimate (API list price — not a bill; on a subscription nothing is billed per call), context fill of the model's window and what that zone means | `control/board/<CHAIN>.md` whose `session:` is this session; the engine |
| Agents | agents in flight vs `max_parallel_agents` of the RAM tier, with their descriptions | the engine's agent list; `tmp/_hub/resources.json` |
| Machine | RAM tier, total and free RAM (as of the last profile write), stands up vs `max_stands` | `tmp/_hub/resources.json` (`tools/hub_resources.py --write`, run by setup and SessionStart), `tmp/_hub/stand-slots/` |
| Chains | how many chains on the status board are working (🟢), waiting for you, stalled, paused or done, and the ones that need you with what they need | `control/board/*.md` |
| Hub network | only when `network.enabled`: hub name, last pull (overdue after twice the interval), ACKs pending, reviews and requests to this hub, its claims, merge-queue position, red WIP, stale items | `control/hub-config.json` → `network`, `control/network/cursor.json` |

Every figure that is missing shows `—`; nothing ever stops the session. The pane follows the app's light
or dark theme (theme colours in the text, a light and a dark palette inside the gauges).

### Attention row (above the prompt)

Appears only while an alert stands (the first one, plus `+N` for the rest) and disappears by itself.

### What it reads, writes and runs

It **reads** only the files named above, under the session's project root, every 30 s (agents every 5 s;
the engine's usage figures as they change). It **writes nothing** to disk, **runs no process**, makes no
network call and sends nothing to the model. Its own state lives in the session (`$.state`).

### Options

`claude plugin configure hub-meter@claude-hub-mods` (or the plugin's row in the app's config menu):

| option | default | values |
|---|---|---|
| `openOnStart` | `hub` | `hub` — open the pane in hub sessions; `always`; `never` (only `/meter`) |
| `band` | `true` | the attention row above the prompt |
| `statusLine` | `true` | the status line under the prompt |

## How setup installs the mods

Setup runs the installer once the machine settings are written (and it is safe to run again at any time):

```
Windows   powershell -ExecutionPolicy Bypass -File tools\install_mods.ps1
macOS     bash tools/install_mods.sh
Linux     bash tools/install_mods.sh
```

The installer finds the newest Claude Code engine the desktop app keeps (else `claude` on PATH), validates
the marketplace and every mod (`claude plugin validate`, read-only — a failure stops it before anything is
installed), adds `mods/` as the folder marketplace `claude-hub-mods` (or refreshes it), installs each mod
for the user scope, and prints what it did. It never removes, disables or changes any other plugin or
marketplace; a mod you disabled stays disabled. If the marketplace is already added from **another**
existing hub folder it is left alone (use `-Force` / `--force` to take it over); a stale entry whose folder
is gone is re-pointed here.

- **Dry run** (changes nothing): `-WhatIf` / `--dry-run`.
- **Skip at setup:** set `HUB_SKIP_MODS=1` (or say so when setup asks about optional parts).
- **Exit codes:** 0 done or skipped, 1 error, 3 Claude Code not found (setup then notes it and goes on; run
  the installer later).
- Requirements: Claude Code 2.1.289 or newer (older engines get a warning); the shell script also needs
  Python 3 to read JSON.

A folder-marketplace mod is read from the folder itself: after editing it, `/reload-plugins` in an open
session is enough — no reinstall. New sessions load the mods by themselves.

## How to disable or remove

- One mod, for now: `claude plugin disable hub-meter@claude-hub-mods` (`enable` turns it back on; the
  installer leaves a disabled mod disabled).
- Only parts of it: the options above (`band false`, `statusLine false`, `openOnStart never`).
- For good: `claude plugin uninstall hub-meter@claude-hub-mods`, then
  `claude plugin marketplace remove claude-hub-mods`. The hub never does this on its own.

## Changing or adding a mod

- Files: `mods/<mod>/.claude-plugin/plugin.json`, `hooks/hooks.json` (`{ "modules": ["./register.tsx"] }`),
  `hooks/*.ts(x)`, `types/index.d.ts` (the `$.state` contract), `tests/*.test.ts(x)`; a new mod also gets a
  row in `mods/.claude-plugin/marketplace.json`, then the installer runs again.
- Functions handed `$` are declared at the top level of the module; the drawing code takes plain data.
- Stay project-agnostic: no product names, paths or URLs in a mod; read anything project-specific from
  `control/hub-config.json`.
- Check before committing (the engine of the desktop app, or `claude` on PATH):

```
claude plugin validate mods              # the marketplace
claude plugin validate mods/hub-meter    # manifest + module, as the engine will load them
claude plugin test mods/hub-meter        # tests/*.test.ts(x), run against the engine itself
```

  Types: once the engine has loaded a mod it writes `.claude-plugin/types/` and a `tsconfig.json` into the
  mod folder (generated, git-ignored by `mods/.gitignore`); then `tsc -p mods/hub-meter` type-checks it.
