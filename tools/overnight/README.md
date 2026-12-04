# Overnight explainability runner

Runs the phases in [`atomic/docs/explainability-phases.md`](../../atomic/docs/explainability-phases.md),
one fresh `opencode run` session per phase, until the work is done, the
wall-clock limit is reached, or the API-cost limit is reached.

## The command

```powershell
python -m tools.overnight --hours 8 --dollars 20 --phase-hours 1.5 --model deepseek/deepseek-flash
```

Change `--hours` and `--dollars` to whatever you are willing to spend. The
command is resumable: run the same command again and it will skip completed
phases and continue from the state file.

Useful variants:

```powershell
# Show the plan and the exact checks without starting a session
python -m tools.overnight --dry-run --hours 8 --dollars 20

# Run only the foundation phases
python -m tools.overnight --hours 3 --dollars 5 --only 01-concepts,02-integrate,03-explain

# Re-run a completed phase
python -m tools.overnight --hours 2 --dollars 3 --only 01-concepts --force

# Start over (archives the old state and cost ledger)
python -m tools.overnight --hours 8 --dollars 20 --fresh

# Test the harness itself (no API spend)
python -m tools.overnight --self-test
```

## What the limits mean

- `--hours H` — **active wall-clock time** across runs, not time since the
  first launch. Sleeping between runs does not count. The harness kills the
  current session when the budget is exhausted.
- `--dollars D` — API cost, read from opencode's `--format json` events
  (`step_finish.part.cost`). The harness appends every step's cost to
  `cost_ledger.jsonl`, so a killed session still counts. It stops **mid-phase**
  when the limit is crossed.
- `--phase-hours P` — a per-session cap (default 1.5 h). If a phase times out,
  the run continues to the next phase if global budget remains.
- `--max-phase-cost C` — optional per-session cost cap.

At least one of `--hours` / `--dollars` is required for a real run. Use both
for an overnight run.

## One session per phase

Each phase is a new `opencode run` process. The harness passes:

- the phase prompt from `phases/<id>.md`,
- a harness context block with the remaining budget and the checks,
- `--agent build --auto` so it does not wait for permission prompts,
- `--dir` the repo root.

It does **not** use `--continue`, so context does not leak between phases.

## Checks, not vibes

After a session exits, the harness runs the phase's `check` commands from
`manifest.json`. A phase is `done` only if every check exits 0. The check
output is saved under `logs/`.

This means a session cannot make a phase pass by writing a nice summary. It
has to make the tests/CLI/UI checks actually pass.

## Safety

- Before a phase that touches `atomic/data/trainer.sqlite`, the harness makes a
  consistent SQLite backup in `backup/`.
- If that phase fails, times out, or is interrupted, the backup is restored
  automatically and the restore is recorded in `report.md`.
- The harness never `git commit`s, pushes, resets, or deletes user files.
- It captures `git diff` / `git status` snapshots before and after each phase
  under `patches/`.
- `.gitignore` excludes logs, backups, state, and the cost ledger.

## Where things land

| Path | What |
|---|---|
| `state.json` | phase status, time, per-phase cost, session ids |
| `cost_ledger.jsonl` | append-only cost record |
| `logs/<phase>-<stamp>.jsonl` | raw opencode events |
| `logs/<phase>-<stamp>.md` | extracted text + cost lines |
| `logs/<phase>-<stamp>-check-N.txt` | check output |
| `patches/<phase>-<stamp>-pre.patch` | `git diff` before a phase |
| `patches/<phase>-<stamp>-post.patch` | `git diff` after a phase |
| `backup/<phase>-<stamp>.sqlite` | pre-phase DB backup |
| `done/<phase>.md` | the agent's completion note |
| `report.md` | the morning summary |

Reports produced by the trainer (leaks, mining, surrogate, probes, policy) go
to `atomic/overnight/reports/` as described in the phase prompts.

## What to check in the morning

1. `tools/overnight/report.md` — phase table, costs, failures, restore notes.
2. `tools/overnight/state.json` — exact per-phase status.
3. `tools/overnight/logs/` — the phase transcript and check output.
4. `atomic/overnight/reports/leaks.md` — the personal leak report, if phase 04
   ran.
5. `atomic/docs/explainability-implementation.md` — the final write-up, if
   phase 12 ran.
6. `git status` — review the working tree; nothing was committed.

## If something goes wrong

- **The run stops immediately with a usage/flag error**: there is more than one
  `opencode` executable with different flags. The harness preflights
  `opencode run --help` and refuses to start if the required flags are missing.
  It deliberately does **not** pass `--dir`; it sets the working directory
  instead. If your shell uses a different executable, set `OPENCODE_BIN` to the
  path of the one you normally run.
- **A phase failed its check**: read `logs/<phase>-*-check-*.txt`. The session
  may have run out of ideas or the check may be too strict. Fix the code or
  adjust the phase prompt, then rerun with `--only <id> --force`.
- **A phase was skipped for a missing dependency**: its dependency failed or
  was skipped. Fix the dependency first.
- **The DB was restored**: the phase touched it and failed. The pre-phase
  backup is in `backup/`; the restore is logged in `report.md`.
- **Cost is higher than expected**: opencode's event format may have changed,
  or the model is expensive. Check `cost_ledger.jsonl`; use `--max-phase-cost`
  and a cheaper `--model`.
- **`opencode` not found**: set `OPENCODE_BIN` to the executable path, or
  install opencode and authenticate first.
- **A session hangs**: `--phase-hours` kills it. Ctrl-C also saves state and
  restores a DB backup if needed.

## Design notes

- The harness is intentionally not an agent. It does not judge code quality;
  it enforces budget, captures evidence, runs checks, and records failures.
- A failed phase is not retried forever. On resume, failed phases are retried
  unless `--no-retry-failed`; completed phases are skipped.
- The phase prompts forbid modifying the harness, manifest, or prompt to make
  checks pass, and forbid weakening tests. This is not a security boundary; it
  is a norm. Review the diffs in the morning.
- The research brief's honesty rules still apply: engine opinion is not truth,
  explanations must carry provenance, and negative results stay in the repo.
