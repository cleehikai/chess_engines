# Phase 10 - NNUE concept probes (stretch)

Status: complete. Phase checks pass; no blockers.

## What was built

`atomic/trainer/probe.py` extracts the NNUE feature-transformer accumulator,
fits NumPy ridge probes for atomic concepts, and runs an exploratory
perturbation test of the fuse direction through the dense head. It is a
measurement of decodability, not a claim about causal circuits. No model was
trained or written; `data/nnue.pt` and the trainer store were opened read-only.

## Files

- Added `atomic/trainer/probe.py`
  - `ProbeResult` (`concept`, `half`, `accuracy`, `baseline`, `auc`,
    `n_train`, `n_val`; `gap` property).
  - `extract_accumulators(model, fens)` - `sum(ft.weight[active]) + ft_bias`
    for the side to move and the opponent, float32 NumPy, no gradients;
    invalid FENs / missing kings are skipped, and an empty usable set raises.
  - `fit_probe(X, y, *, l2=1.0)` - ridge least squares on ±1 targets with an
    intercept; features standardised for the solve and the weight mapped back
    to raw accumulator coordinates. Binary labels only; use
    `fit_multiclass_probe` for one-vs-rest.
  - `evaluate_probe(w, b, X, y)` - accuracy, majority baseline, rank AUC, n.
  - `fit_multiclass_probe` / `evaluate_multiclass` - one-vs-rest macro
    accuracy (mean per-class recall), macro one-vs-rest AUC, overall accuracy.
  - `steer_eval(model, acc_stm, acc_nstm, direction, alpha)` - normalises the
    direction, adds it to STM, and re-runs the dense head (clipped ReLU and
    QAT fake quantization when `model.qat`). Also accepts a callable or a
    NumPy fake head so it is testable without torch.
  - `main(argv)` - samples unique FENs deterministically by SHA-1, builds the
    labels, fits `stm` / `nstm` / `both` probes, runs the steering test, and
    writes the markdown report only on success.
- Added `atomic/tests/test_probe.py` (6 tests, no model or torch required):
  planted binary concept, three-cluster one-vs-rest, hand-computed
  accuracy/AUC, fake-head steering, empty-input errors, and the missing
  torch/model blocker writing no report.
- Added `atomic/overnight/reports/probe.md` (real-data report).

## Commands run

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_probe.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.probe; print('ok')"
python -m trainer.probe --fit --limit 2000 --out atomic/overnight/reports/probe.md
```

Results:

- Phase tests: `6 passed`
- Import smoke: `ok`
- Dense-head replication in `steer_eval` matched `NNUE.forward` to <1e-5 on a
  five-position spot check.
- Real probe: 2,000 positions used, 0 skipped, 378 validation positions,
  200 held-out positions used for steering, ~82 s.

## Real-data probe (2,000 positions from `plies`)

Deterministic 80/20 split by SHA-1(FEN): 1,622 train / 378 validation.
Binary probes report accuracy and AUC; multiclass probes report macro accuracy
(mean per-class recall) and macro one-vs-rest AUC.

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

Label prevalence: fuse 167/2000 (8.4%); material behind/level/ahead
24.6% / 50.0% / 25.3%; phase opening/middlegame/endgame
23.4% / 66.0% / 10.5%; king distance 0/1/2+ 5.6% / 1.3% / 93.0%.

Reading:

- **Material and phase are decodable.** Phase is especially strong (macro
  AUC about 0.97 on all halves); material macro AUC is about 0.85. These
  concepts are close to the HalfKP input geometry (the king anchor and the
  piece kinds are explicit), so this is a sanity check more than a surprise.
- **Fuse is partially decodable, but not threshold-separable.** The fuse
  probe ranks held-out positions above chance (AUC 0.734 STM, 0.642 NSTM,
  0.753 concatenated), yet thresholded accuracy stays at the 0.907 majority
  baseline because only 8.4% of positions have a fuse. Read the AUC, not the
  accuracy gap, for this concept.
- **King distance is rank-decodable but macro recall collapses.** One-vs-rest
  AUC is 0.88-0.97, while macro recall is below the majority baseline because
  the 2+ class is 93% of the sample. The probe can rank the rare bands; its
  argmax is dominated by the majority band.
- **The side-to-move half carries more of the fuse signal than the opponent
  half** (AUC 0.734 vs 0.642); concatenation is best at 0.753.

## Causal steering (exploratory)

STM accumulator perturbed by `alpha * w/||w||` using the STM fuse-probe
direction, then the dense head re-run on 200 held-out positions. Deltas are
raw model output units; multiply by 400 for approximate centipawns.

| alpha | mean delta eval (+) | mean delta eval (-) | share delta+ < 0 | share delta- > 0 | sign |
|---:|---:|---:|---:|---:|---|
| 0.050 | +0.0021 | -0.0022 | 0.34 | 0.33 | mixed/opposite |
| 0.100 | +0.0040 | -0.0044 | 0.36 | 0.32 | mixed/opposite |
| 0.200 | +0.0071 | -0.0090 | 0.38 | 0.34 | mixed/opposite |

The expected sign was that adding fuse-ness should not improve the mover's
eval (`delta+ <= 0`, `delta- >= 0`). The measured mean is the opposite sign and
very small (about 3 cp at alpha=0.2, with only ~35-38% of positions moving in
the expected direction). This is reported as measured: it is **not** evidence
that the net uses the concept in the human sense, and it is not strong enough
to claim a causal fuse circuit.

## Caveat: decodability is not causality

A linear probe can decode a concept from the accumulator even if the net's
evaluation does not depend on it the way a human would. The steering test
perturbs the accumulator along a probe direction; it shows that the direction
moves the dense head, not that the direction is a monosemantic causal feature
or that removing it removes the concept. The probes are trained on this
account's game positions, so they inherit that selection bias. Negative and
ambiguous results are kept rather than tuned away.

## Blockers

None. No engine was run, no model was trained or written, `data/nnue*.pt` and
the trainer store were read-only, and no git state was changed.
