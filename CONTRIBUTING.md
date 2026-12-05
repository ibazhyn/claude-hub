# Contributing

- Keep the engine project-agnostic: nothing about a specific product, person or machine in `CLAUDE.md`, `.claude/`, `orchestration/`, `tools/`.
- Ship state folders (`project/`, `control/`, `tasks/`, `results/`) as empty templates only.
- Changing the safety guard? Add cases to `tools/guard_cases.json` and run `python tools/guard_test.py` — all must pass.
- Changing the Hub Network? Run `python tools/net_test.py` (local bare repositories only, no network access). Its
  clones must live outside every git repository, so each run writes a timestamped folder
  `claude-hub-net-test-<stamp>` in the system temp directory (printed at the start) and leaves it for inspection;
  set `NET_TEST_DIR` to put the runs elsewhere (outside any repository), and clear that folder yourself.
- Self-tests of the operations tools: `python tools/<tool>.py --selftest` for `stand_reaper`, `stand_slot`,
  `hub_cleanup`, `hub_hooks`, `hub_resources`, `board`, and `.claude/hooks/*.py --selftest`; mods:
  `claude plugin test mods/hub-meter`.
- One focused change per PR, conventional commit subjects (`fix(guard): …`).
- Never commit real tokens, emails or absolute personal paths.
