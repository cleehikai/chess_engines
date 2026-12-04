# Overnight phase 11 — inverse RL / policy weights (stretch)

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/11-policy.blocked.md` and exit non-zero.

This is a stretch phase. Prefer a small, honest model over a big, slow one.

## Read first

- `atomic/docs/explainability-research.md` §7.1
- `atomic/docs/explainability-phases.md` phase 11
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`,
  `atomic/trainer/analysis.py`, `atomic/trainer/review.py`
- `atomic/trainer/winrate.py`

## Goal

Create `atomic/trainer/policy.py`: fit a conditional-logit/softmax model of
**move choice** over atomic concept features. The coefficients are the player's
revealed preferences. Compare personal weights with weights fitted on the
engine's best moves. This is correlational, not a causal proof; say so.

## Data

- Use the account's analysed moves (`games.my_color == mover`) with a stored
  `fen` and `uci`; skip positions with fewer than 2 legal moves.
- Choice set: all legal moves in the position.
- For each candidate move, compute cheap after-state features with
  `concepts.after_concepts` plus `blast_see`:
  - `material_delta` (after material minus before, /100)
  - `fuse_after` (king-ring fuses after the move)
  - `intruders_after`
  - `fuse_pressure_after`
  - `activity_after` (/10)
  - `king_distance`
  - binary: `capture`, `check`, `castle`, `promotion`
  - one-hot: `phase`
  - optional, if fast enough: `latent_after`; skip it if the full choice-set
    pass is slow (>60 s for 1,000 positions), and document the omission.
- Normalise continuous features with the training mean/std; store the scaler.
- For the engine model, target = the move whose UCI equals `best_uci` (from the
  same row). For the personal model, target = the played `uci`.

## Model

Conditional logit:

```
P(move | position) = softmax(theta · x(move))
```

Fit by maximum likelihood with L2 using numpy gradient descent (or a stable
Newton step if you prefer). Use a small learning rate, early stopping on a
validation split by game id (80/20), and standardise features. Keep it
deterministic.

Report:

- held-out log-loss and top-1 accuracy for personal and engine models,
- coefficient table with feature name, personal theta, engine theta, difference,
  and a bootstrap or simple standard error if cheap,
- a short interpretation: which concepts the player under/over-weights relative
  to the engine,
- a caveat: this is revealed preference under the engine's choice set, not a
  utility function; correlated features and position difficulty confound it.

## API

```python
@dataclass
class PolicyFit:
    features: list[str]
    theta: np.ndarray
    mean: np.ndarray
    std: np.ndarray
    metrics: dict

def features_for_move(board, move, perspective) -> dict[str, float]
def build_dataset(db, account, *, limit=None) -> list[dict]
def fit_conditional_logit(rows, *, l2=1.0, epochs=200, lr=0.05) -> PolicyFit
def compare(personal: PolicyFit, engine: PolicyFit) -> list[dict]
def main(argv=None)
```

CLI:

```powershell
python -m trainer.policy --fit --limit 5000 --out atomic/overnight/reports/policy.md
```

## Tests — `atomic/tests/test_policy.py`

No engine calls. Synthetic choice data only:

1. Generate 2-feature choice sets with a known theta; `fit_conditional_logit`
   recovers the direction (cosine similarity > 0.95) and a higher held-out
   top-1 accuracy than uniform.
2. Softmax is stable for large logits (no overflow).
3. `compare` returns one row per feature and the sign of the difference matches
   the synthetic setup.
4. Empty or single-choice data returns a clear error, not a crash.
5. Standardisation round-trips: features are finite and scaled.
6. Determinism: same seed/data -> same theta.

## Real-data fit

After tests pass, fit on a modest slice (limit 5,000 positions) to keep it
under a few minutes:

```powershell
python -m trainer.policy --fit --limit 5000 --out atomic/overnight/reports/policy.md
```

Do not run FSF. Do not modify `positions`. If feature computation is too slow,
reduce the feature set and say so in the report.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_policy.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.policy; print('ok')"
```

## Completion note

Write `tools/overnight/done/11-policy.md` with files, commands, the coefficient
table, held-out metrics, and the correlational caveat.
