# AtomicDB integration harness

Runs the AtomicDB integration track as a sequence of resumable phases. It is the
same shape as [`tools/overnight`](../overnight/README.md) — manifest, state,
per-phase timeout, logs, post-phase checks, morning report — with one deliberate
difference: **it does not spawn LLM sessions.** Every phase is a command that
does real work, so a run produces the reports without spending API money.

The only external budget is the AtomicDB request rate. The client caps itself at
4 requests/second, below the API's 5, and caches everything it fetches.

## The command

```powershell
python -m tools.atomicdb --hours 2
```

Resumable: run the same command again and completed phases are skipped.

Useful variants:

```powershell
# See the plan and the exact commands without running anything
python -m tools.atomicdb --dry-run

# Test the harness itself (no network)
python -m tools.atomicdb --self-test

# Run only the first half
python -m tools.atomicdb --hours 1 --only 01-client,02-seed,03-calibrate,04-join

# Re-run one completed phase
python -m tools.atomicdb --hours 1 --only 03-calibrate --force

# Read only the cache; never touch the network
python -m tools.atomicdb --hours 1 --offline

# Start over
python -m tools.atomicdb --hours 2 --fresh
```

`--hours` is **active wall-clock time**, not time since the first launch, and is
required for a real run. `--phase-hours` can lower a phase cap. `--quiet`
suppresses the command output; the logs still contain it.

## What each phase does

| Phase | Command behind it | Produces |
|---|---|---|
| `01-client` | `trainer.atomicdb status` | verifies the cached client + offline tests |
| `02-seed` | `trainer.atomicdb seed` | fills the cache from book, repertoire, traps, puzzles, review cache, and AtomicDB's named roots |
| `03-calibrate` | `trainer.atomicdb calibrate` | `atomicdb-calibration.md`: best-move agreement, cp bias/MAE, win% MAE |
| `04-join` | `trainer.atomicdb join` | `atomicdb-join.md`: per-position AtomicDB vs FSF vs book popularity |
| `05-openings` | `trainer.atomicdb openings` | `atomicdb-openings.md` + `atomic/data/atomicdb_openings.json` |
| `06-sites` | `trainer.atomicdb sites` | `atomicdb-sites.md`: nodes per backed ply, joined to book |
| `07-verdicts` | `trainer.atomicdb verdicts` | `atomicdb-verdicts.md` + `atomic/data/atomicdb_verdicts.json` |
| `08-summary` | `trainer.atomicdb summary` | `atomicdb-summary.md` and the final checks |

## Where things land

| Path | What |
|---|---|
| `tools/atomicdb/state.json` | phase status and active time |
| `tools/atomicdb/logs/` | command output and check logs |
| `tools/atomicdb/patches/` | `git diff` / `git status` before and after each phase |
| `tools/atomicdb/report.md` | the morning summary |
| `atomic/data/atomicdb_cache.sqlite` | the AtomicDB cache (positions + roots) |
| `atomic/data/atomicdb_openings.json` | community names, statuses and FENs |
| `atomic/data/atomicdb_verdicts.json` | FEN-keyed verdicts for puzzles and traps |
| `atomic/overnight/reports/atomicdb-*.md` | the six reports |

## The honesty rule

AtomicDB is a community **practical** solving effort, not a tablebase. It
ignores repetition history in position identity, and engine centipawns never
close a position — only TERMINAL, MATE_PV, MINIMAX or a verified SOLVE
certificate do.

So:

- **status and provenance are safe to use immediately**;
- **cp and win% are not** until `atomicdb-calibration.md` shows the agreement
  and bias on this repo's own cached positions;
- a disagreement between AtomicDB and Fairy-Stockfish is a *question*, not a
  verdict. The engine remains the measurement instrument.

The 4M-node confirming pass in `generate.py` and the 2M-node pass in `traps.py`
stay the judges for a puzzle or a trap. AtomicDB labels trust; it does not
replace the local confirmation.

## If something goes wrong

- **`02-seed` fails with "need at least 1"**: the network is unreachable or you
  ran `--offline` with an empty cache. Run online once, then use `--offline`.
- **A phase times out**: raise `--phase-hours` or `--hours`, or run just that
  phase with `--only <id> --force`.
- **The calibration report is empty**: the seeded positions do not overlap the
  review cache. Seed more (`--limit` in the phase command, or run
  `python -m trainer.atomicdb seed --limit 2000 --book-limit 500 --analysis-limit 500`).
- **Rate limited**: the client retries 429 with `Retry-After`; if the site is
  busy, lower `--rate` by editing the phase command and re-running with
  `--force`.
- **Checks fail but the report exists**: read
  `tools/atomicdb/logs/<phase>-*-check-*.txt`.

## Safety

The trainer database is only read by these phases. Writes go to the separate
`atomicdb_cache.sqlite` and the two JSON sidecars. `touch_db` is therefore
`false` everywhere; the runner still supports SQLite backup/restore if a future
phase needs it. The harness never commits, pushes, resets, or deletes user
files.
