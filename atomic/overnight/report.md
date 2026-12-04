# Atomic explainability — overnight run report

Date: 2026-11-10. Track: `atomic-explainability`. Phases 01–12 all passed
their checks.

Full write-up: [`atomic/docs/explainability-implementation.md`](../docs/explainability-implementation.md).
Design: [`atomic/docs/explainability-research.md`](../docs/explainability-research.md).
Plan: [`atomic/docs/explainability-phases.md`](../docs/explainability-phases.md).

## What was built

- `trainer/concepts.py` — fuse calculus, explosion SEE, material/activity/pawn/
  king-distance/phase, `ConceptVector`, CLI and idempotent backfill.
- `trainer/store.py` v10 — `ply_concepts` (v9) and `practice_items` (v10).
- `trainer/analysis.py` — concept records per judged ply.
- `trainer/explain.py` — the §5.2 explanation contract and CLI.
- `trainer/diagnose.py` — attributable loss, FMEA, phase/speed/rating/tilt, CLI.
- `trainer/mining.py` — subgroup and sequence mining with held-out validation.
- `trainer/minimal.py` — minimal-pair counterfactual generator.
- `trainer/practice.py` — case retrieval + SM-2-lite practice queue.
- `trainer/server.py` + `atomic/ui/*` — `GET /api/explain` and the "Why?" panel.
- `trainer/surrogate.py`, `trainer/probe.py`, `trainer/policy.py` — optional
  glassbox, NNUE-probe and inverse-RL layers (all present and run).

## What was not built

Human/A-B transfer study, tablebase/cross-engine stability layer, surrogate
interactions and a game-level split, a causal probe claim, FSRS scheduling, and
a longer policy fit. See §4 and §7 of the implementation report.

## Results

- Full suite: **267 passed** in 25.07s.
- `node --check` trainer.js and board.js: both clean.
- Data: schema 10, **742 games**, **27,360 plies**, **37,223 positions**
  (`positions` intact; latest backup matches).
- Leaks: 685 mistakes+ (5.0%) and 435 blunders, 43,498 win% lost; quiet
  refutation is 72.5% of lost share, fuse creation RPN 1,797.
- Mining: fuse-created rule holds out (lift 12.4 train / 16.4 test); most
  conjunctions are `low n`.
- Surrogate: validation R² 0.4158, MAE 18.7 win% points; move agreement not
  measured (cache too sparse).
- Probes: fuse AUC 0.734–0.753; steering mixed/opposite and reported as such.
- Policy: validation log-loss 2.633 personal vs 2.605 engine; epoch cap reached.

## Cost and time

11 measured phase sessions: **≈ $0.495** and **≈ 9,557 s (2.65 h)** of active
work, from `tools/overnight/state.json`.

## Reports

- `atomic/overnight/reports/leaks.md`
- `atomic/overnight/reports/mining.md`
- `atomic/overnight/reports/surrogate.md`
- `atomic/overnight/reports/probe.md`
- `atomic/overnight/reports/policy.md`
- Phase notes: `tools/overnight/done/*.md`

## Next steps

Replicate the fuse-creation leak on newer games, add a game-level surrogate
split and interactions, fit the policy past the epoch cap, add a nodes/depth/
engine stability layer, and run the pre/post study that the track cannot yet
claim.
