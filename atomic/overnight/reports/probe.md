# NNUE concept probes

> **Withdrawn.** This measured `data/nnue.pt`, a home-made *standard-chess* net
> that has since been deleted, not Fairy-Stockfish's `atomic.nnue`. Nothing here
> describes the atomic engine. See [`fsf-probe.md`](fsf-probe.md) for the same
> question asked of the right net.

Status: exploratory. Probe directions show **decodability**, not that the net uses a concept the way a human does.

## Provenance

- Model: `C:\Users\caleb\chess\data\nnue.pt` (read-only; no model was trained or written).
- Positions: `C:\Users\caleb\chess\atomic\data\trainer.sqlite` (read-only), sampled deterministically by SHA-1(FEN). Requested 2000, used 2000, skipped 0 (invalid FEN or missing king).
- Features: the per-perspective feature-transformer accumulator `sum(ft.weight[active]) + ft_bias`, exactly the pre-head state of `NNUE.forward`.
- Probe: ridge least squares on ±1 targets (binary) and one-vs-rest (multiclass), l2=1; deterministic 80/20 validation split by SHA-1(FEN).
- Steering: STM accumulator moved along the fuse-probe direction, dense head re-run on 200 held-out positions.

## Labels

- `fuse`: `fuse_units > 0` (binary).
- `material`: behind / level / ahead at ±200cp.
- `phase`: opening / middlegame / endgame.
- `king_distance`: 0 = adjacent kings, 1 = two squares, 2+ = three or more. `concepts.king_distance` folds Chebyshev distance 1 to 0, so the band is read from that value.

| concept | label | n | share |
|---|---|---:|---:|
| fuse | 0 | 1833 | 0.916 |
| fuse | 1 | 167 | 0.084 |
| material | ahead | 506 | 0.253 |
| material | behind | 493 | 0.246 |
| material | level | 1001 | 0.500 |
| phase | endgame | 210 | 0.105 |
| phase | middlegame | 1321 | 0.660 |
| phase | opening | 469 | 0.234 |
| king_distance | 0 | 112 | 0.056 |
| king_distance | 1 | 27 | 0.013 |
| king_distance | 2+ | 1861 | 0.930 |

## Probe results

Binary concepts report accuracy and AUC. Multiclass concepts (`material`, `phase`, `king_distance`) report macro accuracy (mean per-class recall) and macro one-vs-rest AUC; their baseline is the majority class. `gap` is accuracy minus baseline.

The labels have their natural prevalence in this account's games, so a rare concept can leave thresholded accuracy at the majority baseline even when the ranking is informative. For `fuse` (about 8% positive here), read AUC first: it is the discrimination measure that does not collapse to the majority class. For multiclass rows, macro recall can sit below the majority baseline when one class dominates even though the one-vs-rest AUCs are above chance.

| concept | half | n train | n val | accuracy | baseline | gap | AUC |
|---|---|---:|---:|---:|---:|---:|---:|
| fuse | stm | 1622 | 378 | 0.907 | 0.907 | +0.000 | 0.734 |
| material | stm | 1622 | 378 | 0.680 | 0.556 | +0.125 | 0.852 |
| phase | stm | 1622 | 378 | 0.875 | 0.688 | +0.187 | 0.979 |
| king_distance | stm | 1622 | 378 | 0.487 | 0.947 | -0.460 | 0.970 |
| fuse | nstm | 1622 | 378 | 0.905 | 0.907 | -0.003 | 0.642 |
| material | nstm | 1622 | 378 | 0.671 | 0.556 | +0.116 | 0.834 |
| phase | nstm | 1622 | 378 | 0.890 | 0.688 | +0.202 | 0.971 |
| king_distance | nstm | 1622 | 378 | 0.410 | 0.947 | -0.537 | 0.875 |
| fuse | both | 1622 | 378 | 0.907 | 0.907 | +0.000 | 0.753 |
| material | both | 1622 | 378 | 0.688 | 0.556 | +0.133 | 0.852 |
| phase | both | 1622 | 378 | 0.867 | 0.688 | +0.180 | 0.967 |
| king_distance | both | 1622 | 378 | 0.526 | 0.947 | -0.421 | 0.880 |

## Causal steering (exploratory)

For the `fuse` probe on the STM half, add/subtract `alpha * w/||w||` to `acc_stm` and re-run the dense head. Deltas are in the model's raw output units; multiply by 400 to read approximate centipawns. The expected direction is that more fuse does **not** improve the mover's eval, so `delta+` should be negative and `delta-` positive. A small or opposite-signed mean is reported as measured; it is not evidence of a causal circuit either way.

| alpha | mean delta eval (+) | mean delta eval (-) | share delta+ < 0 | share delta- > 0 | sign |
|---:|---:|---:|---:|---:|---|
| 0.050 | +0.0021 | -0.0022 | 0.34 | 0.33 | mixed/opposite |
| 0.100 | +0.0040 | -0.0044 | 0.36 | 0.32 | mixed/opposite |
| 0.200 | +0.0071 | -0.0090 | 0.38 | 0.34 | mixed/opposite |

## Caveat: decodability is not causality

A linear probe can decode a concept from the accumulator even if the net's own evaluation does not depend on that concept in the same way a human would. The steering result is a perturbation test: it shows that a direction which predicts `fuse` also moves the dense head. It does **not** prove that the net represents fuses as a circuit, that the direction is monosemantic, or that removing it would remove the concept. The probe is trained on the side to move's own concept labels, over positions from this account's games, so it inherits their selection bias. Negative or ambiguous results are reported as such rather than tuned away.
