"""Tests for the inverse-RL conditional-logit policy model.

No engine is called and no database is read: every choice set here is synthetic,
with a known data-generating theta. The real-data path is exercised only by the
CLI smoke test in the nightly run.

Run: python -m pytest atomic/tests/test_policy.py -q   (from the repo root)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import policy  # noqa: E402

FEATURES = ["material_delta", "fuse_after"]


def synthetic_rows(
    n_positions: int = 3000,
    n_moves: int = 6,
    theta_true: np.ndarray | None = None,
    n_games: int = 40,
    seed: int = 3,
):
    """Choice sets drawn from a known softmax; features are standard normal."""
    theta_true = np.array([1.5, -1.0]) if theta_true is None else np.asarray(
        theta_true, dtype=float
    )
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_positions):
        X = rng.normal(size=(n_moves, theta_true.size))
        logits = X @ theta_true
        probs = np.exp(logits - logits.max())
        probs /= probs.sum()
        played = int(rng.choice(n_moves, p=probs))
        rows.append(
            {
                "game_id": f"g{i % n_games:03d}",
                "features": list(FEATURES),
                "X": X,
                "played": played,
                "best": int(np.argmax(logits)),
            }
        )
    return rows, theta_true


class TestRecovery:
    def test_recovers_the_synthetic_direction_and_beats_uniform(self):
        rows, theta_true = synthetic_rows()
        fit = policy.fit_conditional_logit(rows, l2=1.0, epochs=200, lr=0.05)

        # Fitted coefficients live on the standardised scale; divide by the
        # training std to recover the raw-feature direction.
        recovered = fit.theta / fit.std
        cosine = float(
            recovered @ theta_true / (np.linalg.norm(recovered) * np.linalg.norm(theta_true))
        )
        uniform = 1.0 / 6.0

        assert cosine > 0.95
        assert fit.metrics["val"]["top1"] > uniform
        assert fit.metrics["train"]["top1"] > uniform
        assert np.isfinite(fit.metrics["val"]["log_loss"])


class TestSoftmax:
    def test_large_logits_do_not_overflow(self):
        logits = np.array([[1e4, 0.0, -1e4], [1000.0, 999.0, 998.0]])
        probs = policy.softmax(logits)

        assert np.all(np.isfinite(probs))
        assert np.allclose(probs.sum(axis=1), 1.0)
        assert probs[0, 0] == pytest.approx(1.0)
        assert np.all(np.diff(probs[1]) < 0)

    def test_log_softmax_is_finite_for_finite_inputs(self):
        logits = np.array([[1e6, -1e6], [0.0, 0.0]])
        assert np.all(np.isfinite(policy._log_softmax(logits)))


class TestCompare:
    def test_one_row_per_feature_and_difference_sign(self):
        personal = policy.PolicyFit(
            features=list(FEATURES),
            theta=np.array([1.5, -0.2]),
            mean=np.zeros(2),
            std=np.ones(2),
            metrics={"stderr": [0.1, 0.2]},
        )
        engine = policy.PolicyFit(
            features=list(FEATURES),
            theta=np.array([0.5, 0.3]),
            mean=np.zeros(2),
            std=np.ones(2),
            metrics={},
        )

        table = policy.compare(personal, engine)

        assert len(table) == len(FEATURES)
        assert [row["feature"] for row in table] == FEATURES
        assert table[0]["difference"] == pytest.approx(1.0)  # personal > engine
        assert table[1]["difference"] == pytest.approx(-0.5)  # personal < engine
        assert table[0]["stderr"] == pytest.approx(0.1)


class TestBadInput:
    def test_empty_rows_raise_a_clear_error(self):
        with pytest.raises(ValueError, match="at least one position"):
            policy.fit_conditional_logit([])

    def test_single_choice_data_raises_a_clear_error(self):
        rows = [
            {
                "game_id": "only",
                "features": list(FEATURES),
                "X": np.zeros((1, 2)),
                "played": 0,
            }
        ]
        with pytest.raises(ValueError, match="at least one position"):
            policy.fit_conditional_logit(rows)

    def test_invalid_target_is_skipped_and_reported(self):
        rows = [
            {
                "game_id": "g",
                "features": list(FEATURES),
                "X": np.zeros((2, 2)),
                "played": 5,
            }
        ]
        with pytest.raises(ValueError, match="valid target"):
            policy.fit_conditional_logit(rows)


class TestStandardisation:
    def test_scaler_round_trips_and_stays_finite(self):
        rows, _ = synthetic_rows(n_positions=200)
        fit = policy.fit_conditional_logit(rows, epochs=10)

        assert np.all(np.isfinite(fit.mean))
        assert np.all(np.isfinite(fit.std))
        assert np.all(fit.std > 0)
        assert np.all(np.isfinite(fit.theta))

        raw = np.array([[0.3, -2.0], [5.0, 1.0]])
        scaled = policy.standardize(raw, fit.mean, fit.std)
        restored = scaled * fit.std + fit.mean

        assert np.all(np.isfinite(scaled))
        assert np.allclose(restored, raw)


class TestDeterminism:
    def test_same_seed_and_data_give_the_same_theta(self):
        rows, _ = synthetic_rows(n_positions=400)
        first = policy.fit_conditional_logit(rows, epochs=50, seed=7)
        second = policy.fit_conditional_logit(rows, epochs=50, seed=7)

        assert np.array_equal(first.theta, second.theta)
        assert first.metrics["best_epoch"] == second.metrics["best_epoch"]
