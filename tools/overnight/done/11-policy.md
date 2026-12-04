# Phase 11 — inverse-RL policy weights

## Files

- `atomic/trainer/policy.py` — conditional-logit policy model, feature extraction,
  dataset builder, comparison, report and CLI.
- `atomic/tests/test_policy.py` — 9 synthetic tests (no engine, no database).
- `atomic/overnight/reports/policy.md` — generated real-data report.
- `atomic/overnight/reports/policy.md` coefficient table is reproduced below.

## Commands

```powershell
python -m pytest atomic/tests/test_policy.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.policy; print('ok')"
python -m trainer.policy --fit --limit 5000 --out atomic/overnight/reports/policy.md
```

The real-data fit took about 8 minutes, almost all of it in feature extraction
(~10 s per 100 positions); the numpy fit itself took under a second.

## What was fitted

- Conditional logit `P(move | position) = softmax(theta . x)` over every legal
  move in the stored position.
- Features: `material_delta`, `blast_see` (clipped ±30 pawns), `fuse_after`,
  `intruders_after`, `fuse_pressure_after`, `activity_after`, `king_distance`,
  binary `capture` / `check` / `castle` / `promotion`, and one-hot `phase`.
- Training mean/std scaler stored in `PolicyFit.mean` / `.std`.
- Full-batch gradient descent, lr 0.05, L2 1.0 on mean NLL, 200-epoch cap,
  deterministic 80/20 split by game id, early stopping with the best epoch
  restored.
- Personal target = the played `uci`; engine target = `best_uci` from the same
  row.
- `latent_after` was **omitted**: `concepts.latent_fuses` costs 8–40 ms per
  candidate, far over the 60 s / 1,000 positions budget. All other after-state
  concepts and `blast_see` are included.

## Held-out metrics (5,000 positions, 294 games)

| model | split | n | log-loss | top-1 |
|---|---|---:|---:|---:|
| personal | train | 3896 | 2.6224 | 0.2598 |
| personal | val | 1104 | 2.6332 | 0.2482 |
| engine | train | 3896 | 2.5751 | 0.2970 |
| engine | val | 1104 | 2.6054 | 0.2717 |

The engine model is only modestly better than the personal model on held-out
log-loss and top-1. Both are far from uniform but neither is a strong model of
move choice, which is expected for a 14-feature linear-in-concepts softmax.

## Coefficient table (standardised scale, personal minus engine)

| feature | personal | engine | difference | SE (personal) |
|---|---:|---:|---:|---:|
| `material_delta` | +0.1177 | +0.0434 | +0.0743 | +1.2724 |
| `blast_see` | +0.2795 | +0.4090 | -0.1295 | +1.2529 |
| `fuse_after` | -1.1137 | -1.2249 | +0.1111 | +2.8705 |
| `intruders_after` | +0.1499 | +0.1558 | -0.0058 | +2.4900 |
| `fuse_pressure_after` | +0.3784 | +0.4330 | -0.0546 | +0.9923 |
| `activity_after` | +0.2844 | +0.3610 | -0.0766 | +2.3316 |
| `king_distance` | +0.1102 | +0.0705 | +0.0397 | +5.1082 |
| `capture` | +0.3221 | +0.2538 | +0.0683 | +0.8813 |
| `check` | +0.1255 | +0.0587 | +0.0668 | +1.9529 |
| `castle` | +0.1163 | +0.1105 | +0.0059 | +0.6759 |
| `promotion` | +0.0460 | +0.0320 | +0.0139 | +1.0995 |
| `phase_opening` | -0.0000 | -0.0000 | +0.0000 | +62.4179 |
| `phase_middlegame` | -0.0111 | -0.0228 | +0.0116 | +58.5055 |
| `phase_endgame` | +0.0298 | +0.0609 | -0.0311 | +22.4196 |

## Interpretation

- The largest difference is **`blast_see`**: the player under-weights
  explosion-aware exchange value relative to the engine (personal +0.2795,
  engine +0.4090). The player also under-weights post-move activity and
  fuse pressure slightly.
- The player over-weights raw material swing and the bare `capture` tag relative
  to the engine. That is the familiar "material first" tilt, measured here on
  the engine's own choice sets.
- `fuse_after` is negative for both models, so both prefer moves that remove
  their own king-ring fuses; the player's weight is slightly *less* negative
  than the engine's, i.e. a small under-weighting of king-ring safety.
- Every standard error is large relative to the corresponding coefficient, and
  the best validation epoch was the 200-epoch cap (early stopping never fired),
  so these are weak, not settled, estimates. The phase coefficients are nearly
  unidentifiable (large SE) and should be read as noise.

## Caveat

This is **revealed preference under the engine's choice set**, not a utility
function and not a causal claim. The coefficients say which move-level features
co-occur with the moves actually chosen in positions this account reached.
Correlated features (material, activity and blast exchange all move together on
captures) split credit arbitrarily, and position difficulty is absent from the
model, so a feature can look under-weighted merely because it fires in hard
positions. A large difference is a hypothesis about habit, not proof that
changing the weight would change results.

## Tests

`python -m pytest atomic/tests/test_policy.py -q` → **9 passed**.

Covered: recovery of a known synthetic theta (cosine > 0.95 and held-out top-1
above uniform), stable softmax on huge logits, `compare` row count and
difference signs, clear `ValueError` on empty/single-choice data, scaler
round-trip, and determinism across identical seed/data.

## Acceptance

```powershell
python -m pytest atomic/tests/test_policy.py -q   # 9 passed
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.policy; print('ok')"  # ok
```
