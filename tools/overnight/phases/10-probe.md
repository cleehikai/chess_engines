# Overnight phase 10 — NNUE concept probes (stretch)

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/10-probe.blocked.md` and exit non-zero.

This is a stretch phase. If the model or torch is unavailable, write a clear
blocker and exit non-zero; do not fake results.

## Read first

- `atomic/docs/explainability-research.md` §5 (NNUE probing)
- `atomic/docs/explainability-phases.md` phase 10
- `engine/nnue/model.py`, `engine/nnue/features.py`,
  `engine/nnue/infer.py`, `engine/nnue/fast_infer.py`
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`

## Goal

Create `atomic/trainer/probe.py`: test whether the repo's NNUE internally
represents atomic concepts, and whether those representations can steer the
evaluation. This is exploratory; report honestly and do not overclaim.

## 1. Extract accumulators

- Load a model (`data/nnue.pt` by default; allow `--model`).
- For a sample of positions (from `positions` and/or `plies`; default 2,000,
  `--limit`), compute the feature-transformer accumulator per perspective:
  - `active_features(board, perspective)` -> indices.
  - `acc = model.ft.weight[indices].sum(0) + model.ft_bias`.
  - Use torch, no gradients. Store `acc_stm` and `acc_nstm` as float32 numpy.
- Skip positions with a missing king or invalid FEN. Record skips.

## 2. Concept labels

For each position, compute `concept_vector` for the side to move. Build labels:

- `fuse`: `fuse_units > 0` (binary)
- `material`: `material` bucket (behind/level/ahead, ±200 cp)
- `phase`: opening/middlegame/endgame (multiclass, one-vs-rest)
- `king_distance`: 0/1/2+ (ordinal; one-vs-rest if easier)

## 3. Linear probes

Implement ridge-regularised least squares / logistic regression in numpy (no
sklearn). For binary labels, use ridge least squares on ±1 targets or a simple
gradient descent; document the choice. For multiclass, one-vs-rest.

- Train/validation split by deterministic FEN hash (80/20).
- Report accuracy and AUC (binary) or macro accuracy (multiclass) on validation.
- Baseline: majority class. A probe is only interesting if it beats the
  baseline clearly; report the gap.
- Also probe the concatenated `[acc_stm, acc_nstm]` and each half separately;
  report which half carries the concept.

## 4. Causal steering (exploratory)

- For the `fuse` probe, take the weight direction `w` and add/subtract
  `alpha * w / ||w||` to the STM accumulator.
- Run the dense head from the accumulator (replicate `NNUE.forward` after the
  feature transformer, including the clipped ReLU and QAT quantization if the
  model uses it) to get the eval.
- Report the mean eval change for +/− steering on a held-out sample, and
  whether the sign matches the concept (more fuse should not improve the
  mover's eval). State clearly that a linear probe direction is not proof of a
  causal circuit; it is a perturbation test.
- Do not modify the model on disk.

## API

```python
@dataclass
class ProbeResult:
    concept: str
    half: str            # stm / nstm / both
    accuracy: float
    baseline: float
    auc: float | None
    n_train: int
    n_val: int

def extract_accumulators(model, fens) -> tuple[np.ndarray, np.ndarray]
def fit_probe(X, y, *, l2=1.0) -> tuple[np.ndarray, float]
def evaluate_probe(w, b, X, y) -> dict
def steer_eval(model, acc_stm, acc_nstm, direction, alpha) -> float
def main(argv=None)
```

CLI:

```powershell
python -m trainer.probe --fit --limit 2000 --out atomic/overnight/reports/probe.md
```

The report includes the probe table, the steering table, and a strong caveat:
probes show decodability, not that the net uses the concept in the same way a
human does.

## Tests — `atomic/tests/test_probe.py`

No model needed for the core tests:

1. Synthetic `X` with a planted binary concept; `fit_probe` recovers a direction
   with validation accuracy > 0.9; baseline is reported.
2. Synthetic multiclass with two separable clusters; one-vs-rest works.
3. `evaluate_probe` returns accuracy/AUC consistent with a hand-computed case.
4. `steer_eval` on a fake head (a simple linear function) changes the output in
   the expected direction; no torch model required.
5. Empty input returns a clear error.
6. If torch/model is unavailable, `main --fit` exits non-zero with a clear
   message and writes no report.

## Real-data probe

After tests pass, run on a small sample:

```powershell
python -m trainer.probe --fit --limit 2000 --out atomic/overnight/reports/probe.md
```

Keep it under a few minutes. Do not train a new model. Do not modify
`data/nnue*.pt`.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_probe.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.probe; print('ok')"
```

## Completion note

Write `tools/overnight/done/10-probe.md` with files, commands, the probe table,
the steering result, and the decodability-vs-causality caveat.
