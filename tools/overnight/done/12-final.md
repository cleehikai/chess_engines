# Phase 12 — final validation and write-up

Status: complete. No blockers, no commits, no data deleted or rebuilt.

## Full test result

```powershell
python -m pytest atomic/tests -q
```

**267 passed in 25.07s.** No failures, no skips reported.

UI syntax:

```powershell
node --check atomic/ui/trainer.js   # exit 0
node --check atomic/ui/board.js     # exit 0
```

Import smoke (all modules, including the optional layers):

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts, trainer.explain, trainer.diagnose, trainer.mining, trainer.minimal, trainer.practice, trainer.surrogate, trainer.probe, trainer.policy; print('ok')"
# ok
```

`trainer.concepts`, `trainer.explain`, `trainer.diagnose`, `trainer.mining`,
`trainer.minimal`, `trainer.practice`, `trainer.surrogate`, `trainer.probe`
and `trainer.policy` all respond to `--help`. Real-data runs:

- `python -m trainer.explain fU9Ys1jg --ply 110` renders the full contract
  (Qxe2# refutation, Qf1 contrast, high confidence).
- `python -m trainer.concepts "<fen>" --ply 10` returns the 15-field vector.
- `python -m trainer.diagnose --top 2` reproduces the leak headline.

## Data-integrity numbers

| Item | Value |
|---|---|
| schema version | **10** |
| games | **742** |
| plies | **27,360** |
| positions | **37,223** |

The latest backup (`tools/overnight/backup/07-practice-20261110-015830.sqlite`)
has the same 742 games / 27,360 plies / 37,223 positions. `positions` was not
dropped or rebuilt. The older 02 backup shows 37,119 positions because it
predates a normal positions backfill. `ply_concepts` holds 27,360 rows;
`practice_items` holds 154 items.

## Modules and CLIs

| Module | CLI |
|---|---|
| `atomic/trainer/concepts.py` | `python -m trainer.concepts <fen> --ply N`; `--backfill [--limit N]` |
| `atomic/trainer/explain.py` | `python -m trainer.explain <game-id> --ply N [--json]` |
| `atomic/trainer/diagnose.py` | `python -m trainer.diagnose [--account N] [--out P] [--json] [--top N]` |
| `atomic/trainer/mining.py` | `python -m trainer.mining [--account N] [--out P] [--json]` |
| `atomic/trainer/minimal.py` | `python -m trainer.minimal <game-id> --ply N [--nodes N] [--json]` |
| `atomic/trainer/practice.py` | `--build`, `--due`, `--grade ID 0-3`, `--stats` |
| `atomic/trainer/surrogate.py` | `--fit`, `--explain <fen>` |
| `atomic/trainer/probe.py` | `--fit` |
| `atomic/trainer/policy.py` | `--fit` |

Integration and support files: `atomic/trainer/store.py` (schema 10),
`atomic/trainer/analysis.py` (per-ply concept records),
`atomic/trainer/server.py` (`GET /api/explain`), `atomic/ui/trainer.js`,
`atomic/ui/board.js`, `atomic/ui/app.css`, `atomic/ui/index.html`,
`atomic/ui/trainer.html`, and `atomic/data/surrogate.json`.

## Reports and links

- Implementation report: `atomic/docs/explainability-implementation.md`
- Run report: `atomic/overnight/report.md`
- Research: `atomic/docs/explainability-research.md`
- Phase plan: `atomic/docs/explainability-phases.md`
- Leaks: `atomic/overnight/reports/leaks.md`
- Mining: `atomic/overnight/reports/mining.md`
- Surrogate: `atomic/overnight/reports/surrogate.md`
- Probes: `atomic/overnight/reports/probe.md`
- Policy: `atomic/overnight/reports/policy.md`
- Phase notes 01-11: `tools/overnight/done/*.md`
- `PROGRESS.md`: added the "Explainability track (overnight, 2026-11-10)" section.

## Hygiene

- `git diff --check`: clean (only Git's LF-to-CRLF notices).
- No secrets, tokens or credentials added.
- Logs/backups are ignored by `tools/overnight/.gitignore`; no large generated
  files were added. `atomic/data/surrogate.json` is 7.2 KB.
- No `git commit`, `git push`, `git reset` or `git checkout` was run.

## Known limitations and next steps

1. Surrogate fidelity is coarse: validation R² 0.4158, MAE 18.7 win% points,
   no interactions, split by FEN rather than by game; move agreement was not
   measurable from the cache.
2. Probe steering was mixed/opposite at all alphas; decodability is not
   causality. Report it as exploratory.
3. Policy is still at the 200-epoch cap, omits `latent_after` for cost, and has
   correlated features and no position-difficulty control.
4. Most mined conjunctions are `low n`; only the fuse-created rule replicates
   with confidence (train lift 12.4, test lift 16.4).
5. No human/A-B transfer study and no nodes/depth/engine/tablebase stability
   layer. Both are the obvious next evaluations.
6. No clock data, so tilt remains a sequence proxy.

Recommended next: replicate the fuse-creation leak on newer games; add a
game-level split and interactions to the surrogate; fit the policy to
convergence; add the stability layer; then run the pre/post study.
