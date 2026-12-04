# Explainability track — phase plan

Companion to [`explainability-research.md`](explainability-research.md).
This is the build plan that `python -m tools.overnight` executes, one fresh
`opencode run` session per phase.

## How the overnight harness works

```powershell
python -m tools.overnight --hours 8 --dollars 20
```

- `--hours` is active wall-clock time across the run (resumable; time spent
  sleeping between runs is not counted).
- `--dollars` is API cost, parsed from `opencode run --format json` events
  (`step_finish.part.cost`). The harness stops mid-phase when the limit is hit.
- `--phase-hours` caps a single session (default 1.5 h) so one phase cannot
  eat the whole night.
- Each phase is a **new session** (`opencode run`, no `--continue`), with the
  phase prompt in `tools/overnight/phases/`.
- After a phase exits, the harness runs the phase's **check** commands. Only a
  passing check marks the phase `done`.
- State is in `tools/overnight/state.json`; logs in
  `tools/overnight/logs/`; raw cost ledger in
  `tools/overnight/cost_ledger.jsonl`.
- Re-run the same command to resume. Completed phases are skipped. Failed
  phases are retried unless `--no-retry-failed`.
- Before a phase that touches `atomic/data/trainer.sqlite`, the harness copies
  the DB to `tools/overnight/backup/`. If that phase fails its check or times
  out, the copy is restored automatically.
- The harness never commits, pushes, resets, or deletes user data.

Useful inspection commands:

```powershell
python -m tools.overnight --dry-run --hours 8 --dollars 20
Get-Content tools/overnight/state.json
Get-Content tools/overnight/report.md
Get-ChildItem tools/overnight/logs
```

## Principles

1. **No new dependencies** unless a phase explicitly says so. Use stdlib,
   `python-chess`, `numpy`, and the existing trainer.
2. **Use the cache, not new deep analysis.** The 742-game corpus is already
   analysed. Phases may use small FSF calls for tests or minimal pairs, but
   must not re-analyse the corpus.
3. **Do not weaken tests to pass a check.** The check is the contract.
4. **Every claim carries provenance**: engine id, node budget, concept version,
   date.
5. **Negative results stay in the repo.** If a concept does not fire, say so
   and delete it; do not tune it into existence.
6. **Data safety**: backup before migration; transactions; idempotent
   backfills; never drop `positions`, authored repertoire notes, or attempt
   history.

## Phase table

| # | Id | Deliverable | Check | Depends on | Est. |
|---|---|---|---|---|---|
| 01 | `01-concepts` | `trainer/concepts.py` + tests + CLI | `pytest atomic/tests/test_concepts.py` | — | 1.0 h |
| 02 | `02-integrate` | concepts stored per ply; idempotent backfill | `pytest atomic/tests/test_concepts_store.py` | 01 | 1.0 h |
| 03 | `03-explain` | `trainer/explain.py` + explanation CLI | `pytest atomic/tests/test_explain.py` | 01 | 1.5 h |
| 04 | `04-diagnose` | attributable loss + FMEA + leak report | `pytest atomic/tests/test_diagnose.py` | 02 | 1.5 h |
| 05 | `05-mining` | subgroup rules + error-trajectory mining | `pytest atomic/tests/test_mining.py` | 04 | 1.5 h |
| 06 | `06-minimal` | minimal-pair counterfactual generator | `pytest atomic/tests/test_minimal.py` | 03 | 1.5 h |
| 07 | `07-practice` | case retrieval + FSRS-lite practice queue | `pytest atomic/tests/test_practice.py` | 04 | 1.5 h |
| 08 | `08-ui` | "Why?" panel + explain API route | `pytest atomic/tests/test_explain_api.py`; `node --check` | 03 | 2.0 h |
| 09 | `09-surrogate` | glassbox concept surrogate of FSF | `pytest atomic/tests/test_surrogate.py` | 02 | 2.0 h |
| 10 | `10-probe` | NNUE concept probes (stretch) | `pytest atomic/tests/test_probe.py` | 02 | 2.0 h |
| 11 | `11-policy` | inverse-RL / policy weights (stretch) | `pytest atomic/tests/test_policy.py` | 02 | 2.0 h |
| 12 | `12-final` | full validation + implementation report | full pytest; `node --check`; import smoke | all | 1.0 h |

The harness runs phases in this order and stops at the budget. A failed
dependency skips its dependants; independent branches may still run.

## Phase specifications

Each phase prompt in `tools/overnight/phases/` is the authoritative
instruction; this section is the summary.

### 01 — concepts core

Create `atomic/trainer/concepts.py` with a `ConceptVector` and pure functions:
`king_ring`, `fuse_moves`, `fuses`, `latent_fuses`, `intruders`,
`shared_fuses`, `fuse_pressure`, `blast_see`, `material`, `activity`,
`pawn_structure`, `king_distance`, `concept_vector`. Use
`lab.rules.explosion_squares` and `lab.methods.ATOMIC_PIECE_VALUES`.
Add `atomic/tests/test_concepts.py` covering Nxf7 mate, Bxd2 mate, connected
kings/shared fuse, pawn immunity, en passant, and a no-capture position.
Add `python -m trainer.concepts <fen>`.

### 02 — integrate into analysis and store

Add `ply_concepts` to `_SCHEMA`, bump `SCHEMA_VERSION` to 9, and add a v8→v9
migration comment. Store before/played/best concept vectors, latent fuses,
intruders, fuse pressure, explosion SEE, and the refutation mechanism per ply.
Compute them in `analysis.judge_game` / `write_plies`. Add an idempotent
backfill over existing `plies` (pure Python; no engine). Tests use a temp DB.

### 03 — explain

Create `atomic/trainer/explain.py` implementing the explanation contract:
claim, evidence, mechanism, contrast, counterfactual (best move for now),
principle, prevalence, patch, confidence. Classify the refutation mechanism:
immediate king blast, material win, latent fuse, mate threat, check, quiet
other. Render the `fU9Ys1jg` example style. CLI:
`python -m trainer.explain <game-id> --ply 110`.

### 04 — diagnose

Create `atomic/trainer/diagnose.py`: `attributable_loss`, `fmea`,
`phase_profile`, `speed_profile`, `rating_profile`, `tilt`, `leak_report`.
A leak is ranked by lost win% share, not frequency. Write
`atomic/overnight/reports/leaks.md`. Tests use synthetic data with known
rates.

### 05 — mining

Extend `diagnose.py` with pure-Python subgroup discovery (beam search over
concept conjunctions; support, confidence, lift; held-out validation by game
date) and sequence mining over move/concept tokens (length 2–4; lift versus
non-error windows). Write `atomic/overnight/reports/mining.md`. Plant a
pattern in synthetic sequences and require the miner to find it.

### 06 — minimal pairs

Add `atomic/trainer/minimal.py`: given a flagged ply, generate candidate
counterfactuals (best move; one-square relocations of the fused/attacking
piece or king; add/remove a blocker/pawn; toggle side to move), evaluate with
cached FSF or a small live budget, and return the smallest edit that flips the
verdict by ≥20 win%. Tests use a fake evaluator and the `fU9Ys1jg` shape.

### 07 — practice queue

Add `atomic/trainer/practice.py`: concept-signature retrieval of nearest
personal positions (solved and failed), `practice_items` table, and an
FSRS-lite scheduler (deterministic, documented, no new deps). CLI:
`python -m trainer.practice --due`, `--grade <id> <0-3>`. Tests cover scheduling
and retrieval.

### 08 — UI

Add a progressive-disclosure "Why?" panel to the review view: concept bars,
king-ring/fuse/intruder board overlay, refutation line, minimal-pair toggle,
"train this" button. Add `GET /api/explain?game=...&ply=...` to the trainer
server returning the explanation JSON. Keep the server as referee. Check with
pytest for the route and `node --check` for JS.

### 09 — surrogate

Add `atomic/trainer/surrogate.py`: a numpy-only glassbox GAM (binned/spline
features) predicting FSF win% from atomic concepts. Report R², MAE, and
move-agreement on held-out cached positions; provide per-concept
contributions. Monotonic constraints where obvious. CLI `--fit` and
`--explain <fen>`. Write `reports/surrogate.md`.

### 10 — NNUE probes (stretch)

Add `atomic/trainer/probe.py`: extract the 256-d accumulator from
`engine/nnue`, train linear probes for `fuse_units > 0`, material bucket,
phase, and king distance, and test causal steering by adding/subtracting the
probe direction. Report accuracy/AUC and steering effects honestly. Plant a
concept in synthetic activations in tests.

### 11 — policy weights (stretch)

Add `atomic/trainer/policy.py`: conditional-logit/softmax over legal moves with
concept-delta features, fit by numpy gradient descent with L2. Compare personal
weights to weights fitted on engine best moves. Report held-out log-loss,
accuracy, and the "your weights vs engine" table. Tests recover known synthetic
weights.

### 12 — final

Run the full atomic test suite, `node --check`, and import smoke tests. Write
`atomic/docs/explainability-implementation.md` and
`atomic/overnight/report.md`: what was built, what was not, test results,
costs/times, and next steps. Update `PROGRESS.md` with a short status link.
No data loss, no secrets, no commits.

## Failure policy

- A phase that exits non-zero or fails its check is marked `failed`; its
  dependants are `skipped-dependency`.
- A phase killed by the global time or cost limit is marked `timeout`/`cost`.
  The run stops.
- A phase killed by `--phase-hours` is marked `timeout`; the run continues if
  global budget remains.
- If a phase touches the DB and fails, the harness restores the pre-phase DB
  copy and records the restore in the report.
- A blocker written to `tools/overnight/done/<id>.blocked.md` is surfaced in
  the final report; it is not treated as success.

## What success looks like

- `python -m pytest atomic/tests -q` passes.
- `python -m trainer.concepts`, `trainer.explain`, and `trainer.diagnose`
  all run on real data.
- `atomic/overnight/reports/leaks.md` names the account's top leaks with
  prevalence and lost win%, not just counts.
- At least one explanation for a real blunder satisfies the contract and
  cites the mechanism.
- The UI can show the "Why?" panel for a reviewed game.
- The final report states what was measured, what failed, and what remains.
