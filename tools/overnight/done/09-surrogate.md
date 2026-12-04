# Phase 09 — glassbox concept surrogate

Status: complete. Phase checks pass; no blockers.

## What was built

An additive (GAM) glassbox surrogate that translates Fairy-Stockfish's cached
win% into atomic concept contributions. It is a translator, not an engine: no
FSF process was started, `positions` was only read, and the report states its
fidelity and abstains where it is poor.

## Files

- Added `atomic/trainer/surrogate.py`
  - `Surrogate` dataclass with `predict_win`, `contributions`, `explain`,
    `save`/`load`; module-level `fit`, `fit_arrays`, `load`, `save`.
  - Binned main effects: quantile edges (8 by default, bins < 2% merged,
    discrete features get one bin per level), one-hot bin dummies, one-hot
    phase, ridge L2=1.0 via `numpy.linalg.solve`, **no interactions in v1**.
  - PAVA on `fuse_units`, `latent_fuses`, `intruders` so more danger never
    predicts a higher win%; violations before/after are recorded.
  - Deterministic 80/20 hash split by FEN; train/validation R², MAE, and
    decile calibration.
  - Move agreement over cached MultiPV after-FENs at the same node budget, or
    "not measured" when too few are available.
  - CLI: `--fit`, `--explain <fen>`, `--json`, `--limit`, `--bins`, `--l2`,
    `--out`, `--model`, `--db`, `--agreement-sample`, `--no-agreement`.
- Added `atomic/tests/test_surrogate.py` (11 tests, no engine calls).
- Added `atomic/data/surrogate.json` (fitted model, JSON; derived artifact).
- Added `atomic/overnight/reports/surrogate.md` (real-data report).

## Commands run

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_surrogate.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.surrogate; print('ok')"
python -m trainer.surrogate --fit --limit 20000 --out atomic/overnight/reports/surrogate.md
python -m trainer.surrogate --explain "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
```

Results:

- Phase tests: `11 passed`
- Import smoke: `ok`
- Real fit: 20,000 usable rows of 20,000 requested; 0 skipped.

## Real-data fit (20,000 cached positions)

- Target: best cached MultiPV line's `cp`/`mate`, side-to-move POV, through
  `winrate.WinModel` (fitted atomic model, even at +115cp).
- Node budgets present: 150k, 200k, 400k, 600k, 1M, 2M, 4M; engine
  `fsf14-nnue-atomic`.
- Split: 16,034 train / 3,966 validation, deterministic 20% SHA-1(FEN) hash.

| split | n | R² | MAE (win% points) |
|---|---:|---:|---:|
| train | 16,034 | 0.4377 | 18.590 |
| validation | 3,966 | 0.4158 | 18.727 |

Intercept: **52.674** win% (average prediction; each curve is centred on its
training average).

Calibration by decile (validation), mean predicted -> mean actual:

| decile | n | predicted | actual | gap |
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

Move agreement: **not measured**. Of 200 sampled cached positions only 2 had
every MultiPV candidate's after-FEN cached at the same node budget (need 10).
The report says so rather than quoting a rate from a biased handful.

## Fitted curves (weights in win% points, relative to the training average)

`fuse_units` — 2 bins after the <2% merge; PAVA-enforced non-increasing.

| bin | range | n | weight |
|---:|---|---:|---:|
| 0 | [-inf, 0.5) | 13,824 | +0.27 |
| 1 | [0.5, +inf) | 2,210 | -1.67 |

`material` (pawns, i.e. centipawns/100) — 6 bins.

| bin | range | n | weight |
|---:|---|---:|---:|
| 0 | [-inf, -4.38) | 2,029 | -26.38 |
| 1 | [-4.38, -1.31) | 1,981 | -13.26 |
| 2 | [-1.31, -0.04) | 1,598 | -4.78 |
| 3 | [-0.04, 0.98) | 6,174 | +0.51 |
| 4 | [0.98, 3.88) | 2,233 | +12.60 |
| 5 | [3.88, +inf) | 2,019 | +27.80 |

Monotone danger features: `fuse_units` 2 bins, `latent_fuses` 5 bins,
`intruders` 2 bins; 0 violations before and after PAVA.

## Honest reading

- R² ≈ 0.42 and MAE ≈ 18.7 win% points are **coarse**. The target is the
  engine's cached verdict, not truth, and the additive concept set does not
  capture tactics. Decile means are calibrated within a few points, so the
  model is usable as a translator of broad concept effects, not as a precise
  score.
- This explains FSF's opinion at the cached node budget. It says nothing about
  positions FSF has not scored.
- No interactions in v1: a concept that matters only in combination with
  another is invisible here.
- `explain` reports `abstain: true` when validation R² < 0.25 or a feature is
  outside the fitted range. The current validation R² (0.4158) is above that
  threshold, so it does not abstain on ordinary cached positions.
- The fit uses recent cached positions, not a random sample of atomic games.

## Blockers

None. No engine was run, `positions` was not modified, and no git state was
changed.
