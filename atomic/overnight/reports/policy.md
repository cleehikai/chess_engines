# Inverse-RL policy weights (atomic concepts)

> Revealed preference under the engine's choice set, not a utility function. Correlated features and position difficulty confound it.

## What was fitted

- **Account**: `cbub96326` from `C:\Users\caleb\chess\atomic\data\trainer.sqlite`.
- **Positions**: 5000 choice sets, 294 games; 3896 train / 1104 validation positions, split by game id.
- **Choice set**: every legal move in the stored position, from the mover's view.
- **Model**: conditional logit `P(move | position) = softmax(theta . x)`, full-batch gradient descent on the mean negative log-likelihood with an L2 penalty of 1.0 (gradient adds `l2 / n_train * theta`), lr = 0.05, up to 200 epochs (best epoch 200).
- **Scaler**: training mean/std per feature; all coefficients below are on the standardised scale.
- **Omitted feature**: `latent_after`. The full choice-set pass with `concepts.latent_fuses` costs 8-40 ms per candidate (well over the 60 s / 1,000 positions budget), so it was dropped. Every other after-state concept and `blast_see` are included.

## Held-out metrics

Log-loss is per position (lower is better); top-1 is the share of positions where the most likely move was the target.

| model | split | n | log-loss | top-1 |
|---|---|---|---|---|
| personal | train | 3896 | 2.6224 | 0.2598 |
| personal | val | 1104 | 2.6332 | 0.2482 |
| engine | train | 3896 | 2.5751 | 0.2970 |
| engine | val | 1104 | 2.6054 | 0.2717 |

Uniform choice would score `log(C)` and `1/C` on average, where `C` is the choice-set size; the comparison is only as meaningful as the spread of `C`.

The best validation epoch equalled the epoch cap, so early stopping never fired: the coefficients are at the 200-epoch limit and are plausibly still moving. A longer run (or a Newton step) is the obvious next check, not a different conclusion.

## Coefficients: your weights vs the engine

A positive coefficient means the move that raises that feature is more likely to be chosen. Differences are personal minus engine. The standard error is the diagonal of the inverse conditional-logit Hessian; it is a local, non-robust approximation, not a confidence interval.

| feature | personal | engine | difference | SE (personal) |
|---|---|---|---|---|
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

The three `phase_*` indicators are nearly constant within a position: only a move that changes the endgame piece-count threshold can move them. They are therefore weakly identified and carry large standard errors; read them as noise, not as a phase preference.

## Interpretation

- **explosion-aware static exchange (pawns, clipped)** (`blast_see`): you less weight it than the engine (personal +0.2795, engine +0.4090, difference -0.1295).
- **own king-ring fuses left after the move** (`fuse_after`): you more weight it than the engine (personal -1.1137, engine -1.2249, difference +0.1111).
- **captures + checks available after the move (/10)** (`activity_after`): you less weight it than the engine (personal +0.2844, engine +0.3610, difference -0.0766).
- **material swing of the move (pawns)** (`material_delta`): you more weight it than the engine (personal +0.1177, engine +0.0434, difference +0.0743).
- **the move is a capture** (`capture`): you more weight it than the engine (personal +0.3221, engine +0.2538, difference +0.0683).
- On danger features (`fuse_after`, `king_distance`) a **positive** difference means the player is more attracted than the engine to the unsafe side of the concept - for fuses, to leaving a capturable unit on their own king ring.

## Caveats

- This is **revealed preference under the engine's choice set**, not a utility function. A move is 'preferred' only relative to the other legal moves in positions the account actually reached.
- **Correlated features** split credit arbitrarily: material, activity and blast exchange all move together on captures, so their individual coefficients should not be read as independent causal effects.
- **Position difficulty** is absent from the model. A feature can look under-weighted simply because it fires in positions where every move is hard, not because the player ignores it.
- The engine target is the stored `best_uci` at the stored node budget; it is the engine's opinion, not chess truth.
- The fit is correlational. It describes the moves in this database and does not prove that changing a weight would change results.
