# Overnight phase 09 — glassbox concept surrogate

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/09-surrogate.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §5 (concept-bottleneck surrogate)
- `atomic/docs/explainability-phases.md` phase 09
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`,
  `atomic/trainer/winrate.py`, `atomic/trainer/analysis.py`
- `atomic/lab/methods.py` (`ATOMIC_PIECE_VALUES`)

## Goal

Create `atomic/trainer/surrogate.py`: a **glassbox additive model** that
predicts Fairy-Stockfish's win% from atomic concepts. It is a translator, not a
stronger engine. Report fidelity honestly and abstain where it is poor.

Use only `numpy` (already a dependency). No sklearn, no new packages.

## Data

- Read up to `--limit` (default 20,000) cached positions from `positions`
  (`nodes` >= 100,000, `multipv` >= 1). Prefer the most recent rows; use a
  deterministic sample if the table is huge.
- For each position: parse FEN with `chess.variant.AtomicBoard`; compute
  `concept_vector(board)` for the side to move; target = `winrate.WinModel`
  applied to the best cached line's `cp`/`mate` (POV for the side to move).
- Skip rows with no score or an invalid FEN. Record skips.

## Model

A GAM with binned main effects:

- For each numeric feature, use quantile bins (default 8, but merge bins with
  < 2% of rows). One-hot encode the bin.
- Features: `fuse_units`, `latent_fuses`, `intruders`, `shared_fuses`,
  `fuse_pressure`, `material/100`, `activity`, `king_distance`, `ring_empty`,
  plus one-hot `phase`.
- Fit `y ≈ intercept + sum_f sum_b w[f,b] * x[f,b]` by ridge regression with a
  tiny L2 (e.g. 1.0) using `numpy.linalg.solve`. No interactions in v1; say so.
- Optional: pool-adjacent-violators (PAVA) on the `fuse_units`, `latent_fuses`
  and `intruders` contributions so more danger never predicts a higher win%.
  If implemented, test it; if not, report the fitted monotonicity violations
  instead of claiming monotonicity.
- Train/validation split: deterministic hash of the FEN (e.g. first 80% train).
  Report train and validation R², MAE, and calibration by decile.
- Move agreement: on a small sample (default 200) of **cached** positions,
  evaluate each MultiPV candidate by pushing the move and looking up the
  after-FEN in the cache at the same node budget. If the after-FEN is missing,
  skip that position. Compare the surrogate's argmax with FSF's best. If too
  few are available, report "not measured" rather than a misleading number.

## API

```python
@dataclass
class Surrogate:
    feature_names: list[str]
    bin_edges: dict[str, list[float]]
    weights: dict[str, np.ndarray]
    intercept: float
    metrics: dict

    def predict_win(self, fen: str) -> float
    def contributions(self, fen: str) -> dict[str, float]  # sum + intercept == predict
```

- `fit(rows, *, l2=1.0) -> Surrogate`
- `load(path)` / `save(path)` — use `numpy.savez` or JSON; keep it portable and
  deterministic.
- `explain(fen) -> dict` — prediction plus the top 5 contributions as
  human-readable sentences, e.g. "king-ring fuse +1: -7.2 win%".
- `main(argv=None)`:
  - `python -m trainer.surrogate --fit --limit 20000 --out atomic/overnight/reports/surrogate.md`
  - `python -m trainer.surrogate --explain "<fen>"`
  - `--json`.

## Tests — `atomic/tests/test_surrogate.py`

No engine calls. Synthetic data only:

1. Generate positions? You cannot invent FENs cheaply. Instead, expose a
   `fit_arrays(X, y, feature_names, bin_edges)` helper that the test can call
   with synthetic feature matrices. The production `fit` builds X from FENs and
   calls it.
2. Synthetic target = 50 - 5*fuse_units + 0.2*material/100 + noise; assert
   validation R² > 0.9 and the fitted `fuse_units` contribution is decreasing.
3. Contribution sum + intercept equals `predict` within 1e-6.
4. `explain` returns the expected sign for a high-fuse synthetic row.
5. Save/load round-trips predictions exactly.
6. Empty/short data returns a clear error, not a crash.
7. If `positions` is empty in a temp DB, `main --fit` prints a clear message and
   exits non-zero without writing a report.

## Real-data fit

After tests pass, fit on the real cache with a modest limit (e.g. 20,000 rows):

```powershell
python -m trainer.surrogate --fit --limit 20000 --out atomic/overnight/reports/surrogate.md
```

Do not run FSF. Do not modify `positions`. The report must include R², MAE,
calibration, move agreement (or "not measured"), the fitted curves for fuse and
material, and a caveat that this explains FSF's opinion, not truth.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_surrogate.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.surrogate; print('ok')"
```

## Completion note

Write `tools/overnight/done/09-surrogate.md` with files, commands, the real
metrics, the fuse/material curves, and the fidelity caveat.
