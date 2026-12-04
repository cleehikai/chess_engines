# Glassbox concept surrogate of Fairy-Stockfish

> This explains Fairy-Stockfish's opinion, not chess truth. The model is a translator, not the measuring instrument.

## What was fitted

- **Rows**: 20000 usable of 20000 requested; skipped `{}`.
- **Target**: best cached MultiPV line (cp/mate), side-to-move POV.
- **Win% model**: win% model: a=-0.14876 k=0.00129653 (even at +115cp, fitted on 12000 positions).
- **Node budgets** in the fit: 150000, 200000, 400000, 600000, 1000000, 2000000, 4000000; engines: fsf14-nnue-atomic.
- **Model**: additive GAM, 8 quantile bins per feature (bins under 2% merged), one-hot phase, ridge L2=1.0. Interactions: **none** in v1.
- **Monotone constraints**: PAVA on `fuse_units`, `latent_fuses` and `intruders`, so more danger never predicts a higher win%.
- **Intercept**: 52.67 win% (the average prediction; each feature curve is centred on its training average).

## Fidelity

| split | n | R² | MAE (win% points) |
|---|---:|---:|---:|
| train | 16034 | 0.4377 | 18.590 |
| validation | 3966 | 0.4158 | 18.727 |

Validation is a deterministic 20% hash split of the FEN, so positions from the same game can fall on both sides; treat these numbers as within-corpus fidelity, not held-out-game generalisation.

## Calibration by decile (validation)

| decile | n | mean predicted | mean actual | gap |
|---:|---:|---:|---:|---:|
| 1 | 397 | 15.98 | 14.92 | +1.06 |
| 2 | 397 | 31.37 | 30.76 | +0.61 |
| 3 | 397 | 38.69 | 42.19 | -3.50 |
| 4 | 397 | 44.83 | 47.11 | -2.28 |
| 5 | 397 | 49.98 | 49.20 | +0.78 |
| 6 | 397 | 54.41 | 53.48 | +0.93 |
| 7 | 396 | 58.87 | 56.10 | +2.78 |
| 8 | 396 | 64.47 | 64.87 | -0.40 |
| 9 | 396 | 73.26 | 72.10 | +1.17 |
| 10 | 396 | 90.49 | 90.57 | -0.09 |

## Move agreement with FSF

**Not measured.** not measured: too few positions had every MultiPV after-FEN cached at the same node budget (2 usable, need 10).

## Fitted curves

Weights are win% points relative to the feature's training average; the intercept is the average prediction. `n` is training rows in the bin.

### king-ring fuse (`fuse_units`)

| bin | range | n | weight (win%) |
|---:|---|---:|---:|
| 0 | [-inf, 0.5) | 13824 | +0.27 |
| 1 | [0.5, +inf) | 2210 | -1.67 |

### material (pawns) (`material`)

| bin | range | n | weight (win%) |
|---:|---|---:|---:|
| 0 | [-inf, -4.38) | 2029 | -26.38 |
| 1 | [-4.38, -1.31) | 1981 | -13.26 |
| 2 | [-1.31, -0.04) | 1598 | -4.78 |
| 3 | [-0.04, 0.98) | 6174 | +0.51 |
| 4 | [0.98, 3.88) | 2233 | +12.60 |
| 5 | [3.88, +inf) | 2019 | +27.80 |

## Monotonicity

| feature | applied | bins | violations before | violations after |
|---|---|---:|---:|---:|
| `fuse_units` | True | 2 | 0 | 0 |
| `intruders` | True | 2 | 0 | 0 |
| `latent_fuses` | True | 5 | 0 | 0 |

## Abstention and caveats

- `explain` reports `abstain: true` when validation R² < 0.25 or a feature is outside the fitted range.
- This model reconstructs FSF's cached verdict at the cached node budget. It says nothing about positions FSF has not scored, and its curves are associations, not causal effects.
- No interactions means a concept that only matters in combination with another is invisible here. Treat a surprising smooth curve as a hypothesis to test, not a rule.
- Rows are recent cached positions, not a random sample of atomic games.
