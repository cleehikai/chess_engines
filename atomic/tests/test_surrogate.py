"""Tests for the glassbox concept surrogate.

No engine is called. The production `fit` is thin; the testable core is
`fit_arrays`, fed synthetic feature matrices. The one FEN used is the atomic
starting position, which is pure Python to parse.

Run: python -m pytest atomic/tests/test_surrogate.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import store, surrogate  # noqa: E402

START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def two_feature_problem(n: int = 4000, seed: int = 7):
    """The prompt's synthetic target: 50 - 5*fuse + 0.2*material/100 + noise."""
    rng = np.random.default_rng(seed)
    fuse = rng.integers(0, 6, n).astype(float)
    material = rng.uniform(-10.0, 10.0, n)
    y = 50.0 - 5.0 * fuse + 0.2 * material + rng.normal(0.0, 0.3, n)
    X = np.column_stack([fuse, material])
    names = ["fuse_units", "material"]
    edges = {
        name: surrogate.quantile_bin_edges(X[:, j], 8)
        for j, name in enumerate(names)
    }
    return X, y, names, edges


def full_problem(n: int = 3000, seed: int = 11):
    """A synthetic matrix covering the production feature set and phase."""
    rng = np.random.default_rng(seed)
    columns = []
    for name in surrogate.NUMERIC_FEATURES:
        if name in ("fuse_units", "latent_fuses", "intruders", "shared_fuses",
                    "fuse_pressure", "activity", "ring_empty"):
            columns.append(rng.integers(0, 5, n).astype(float))
        elif name == "material":
            columns.append(rng.uniform(-12.0, 12.0, n))
        elif name == "king_distance":
            columns.append(rng.integers(0, 8, n).astype(float))
        else:  # pragma: no cover - every name above is covered
            columns.append(rng.normal(0.0, 1.0, n))
    X = np.column_stack(columns)
    phase = rng.choice(list(surrogate.PHASE_CATEGORIES), n)
    y = (
        50.0
        - 3.0 * X[:, 0]
        - 1.5 * X[:, 1]
        - 2.0 * X[:, 2]
        + 0.4 * X[:, 5]
        + 0.3 * X[:, 6]
        + np.where(phase == "endgame", 3.0, 0.0)
        + rng.normal(0.0, 0.5, n)
    )
    edges = {
        name: surrogate.quantile_bin_edges(X[:, j], 8)
        for j, name in enumerate(surrogate.NUMERIC_FEATURES)
    }
    return X, y, list(surrogate.NUMERIC_FEATURES), edges, phase


class TestSyntheticFit:
    def test_recovers_the_synthetic_effect_with_high_validation_r2(self):
        X, y, names, edges = two_feature_problem()
        model = surrogate.fit_arrays(X, y, names, edges)

        assert model.metrics["val"]["r2"] > 0.9
        assert model.metrics["train"]["r2"] > 0.9
        assert model.metrics["val"]["mae"] < 1.0

    def test_fuse_contribution_is_decreasing(self):
        X, y, names, edges = two_feature_problem()
        model = surrogate.fit_arrays(X, y, names, edges)

        fuse = np.asarray(model.weights["fuse_units"])
        assert fuse.size > 1
        assert np.all(np.diff(fuse) <= 1e-9)
        assert fuse[-1] < fuse[0]

    def test_monotonicity_is_reported_for_all_danger_features(self):
        X, y, names, edges, phase = full_problem()
        model = surrogate.fit_arrays(X, y, names, edges, phase=phase)

        for name in surrogate.MONOTONE_FEATURES:
            info = model.metrics["monotonicity"][name]
            assert info["applied"] is True
            assert info["violations_after"] == 0


class TestContributions:
    def test_sum_of_contributions_plus_intercept_equals_prediction(self):
        X, y, names, edges, phase = full_problem()
        model = surrogate.fit_arrays(X, y, names, edges, phase=phase)

        contributions = model.contributions(START_FEN)
        prediction = model.predict_win(START_FEN)

        assert abs(sum(contributions.values()) + model.intercept - prediction) < 1e-6
        assert "phase" in contributions

    def test_explain_reports_a_negative_contribution_for_a_high_fuse_row(self):
        X, y, names, edges = two_feature_problem()
        model = surrogate.fit_arrays(X, y, names, edges)

        high = model.explain({"fuse_units": 5.0, "material": 0.0})
        low = model.explain({"fuse_units": 0.0, "material": 0.0})

        assert high["contributions"]["fuse_units"] < 0
        assert high["prediction"] < low["prediction"]
        assert any("king-ring fuse" in sentence for sentence in high["sentences"])
        assert len(high["sentences"]) <= 5

    def test_explain_on_the_start_position_is_internally_consistent(self):
        X, y, names, edges, phase = full_problem()
        model = surrogate.fit_arrays(X, y, names, edges, phase=phase)

        result = model.explain(START_FEN)

        assert abs(
            sum(result["contributions"].values())
            + result["intercept"]
            - result["prediction"]
        ) < 1e-6
        assert result["caveat"]


class TestPersistence:
    def test_save_load_round_trips_predictions_exactly(self, tmp_path):
        X, y, names, edges, phase = full_problem()
        model = surrogate.fit_arrays(X, y, names, edges, phase=phase)
        path = tmp_path / "model.json"
        model.save(path)

        loaded = surrogate.load(path)

        assert loaded.predict_win(START_FEN) == model.predict_win(START_FEN)
        assert loaded.contributions(START_FEN) == model.contributions(START_FEN)
        assert loaded.feature_names == model.feature_names
        assert json.loads(path.read_text())["version"] == 1


class TestBadInput:
    def test_empty_arrays_raise_a_clear_value_error(self):
        with pytest.raises(ValueError, match="at least"):
            surrogate.fit_arrays(
                np.empty((0, 2)), np.empty(0), ["a", "b"], {}
            )

    def test_short_arrays_raise_a_clear_value_error(self):
        X = np.arange(10, dtype=float).reshape(5, 2)
        y = np.arange(5, dtype=float)
        with pytest.raises(ValueError, match="at least"):
            surrogate.fit_arrays(X, y, ["a", "b"], {})

    def test_fit_with_no_rows_raises_a_clear_value_error(self):
        with pytest.raises(ValueError, match="at least"):
            surrogate.fit([])


class TestEmptyDatabase:
    def test_main_fit_reports_no_positions_and_writes_no_report(
        self, tmp_path, capsys
    ):
        db_path = tmp_path / "empty.sqlite"
        store.connect(db_path).close()
        report = tmp_path / "surrogate.md"

        code = surrogate.main(
            ["--fit", "--db", str(db_path), "--out", str(report)]
        )
        captured = capsys.readouterr()
        text = (captured.out + captured.err).lower()

        assert code != 0
        assert not report.exists()
        assert "no cached positions" in text
