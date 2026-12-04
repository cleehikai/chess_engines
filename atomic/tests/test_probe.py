"""NNUE concept probes: pure-NumPy tests, no model or torch required.

Run: python -m pytest atomic/tests/test_probe.py -q   (from the repo root)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import probe  # noqa: E402


def _split(n: int, seed: int = 0, fraction: float = 0.8):
    rng = np.random.default_rng(seed)
    order = np.arange(n)
    rng.shuffle(order)
    cut = int(n * fraction)
    return order[:cut], order[cut:]


def test_fit_probe_recovers_planted_binary_concept():
    rng = np.random.default_rng(1)
    n, d = 600, 12
    X = rng.normal(size=(n, d))
    direction = rng.normal(size=d)
    direction /= np.linalg.norm(direction)
    logits = X @ direction + rng.normal(scale=0.2, size=n)
    y = (logits > 0).astype(np.int8)

    train, val = _split(n, seed=1)
    w, b = probe.fit_probe(X[train], y[train], l2=1.0)
    metrics = probe.evaluate_probe(w, b, X[val], y[val])

    assert metrics["accuracy"] > 0.9
    assert metrics["auc"] is not None and metrics["auc"] > 0.9
    y_val = y[val]
    assert metrics["baseline"] == pytest.approx(
        max(y_val.mean(), 1.0 - y_val.mean())
    )
    assert metrics["accuracy"] - metrics["baseline"] > 0.3


def test_multiclass_one_vs_rest_separates_clusters():
    rng = np.random.default_rng(2)
    centres = np.asarray([[0.0, 0.0], [6.0, 0.0], [0.0, 6.0]])
    X_parts = []
    y_parts = []
    for label, centre in enumerate(centres):
        X_parts.append(centre + rng.normal(scale=0.5, size=(80, 2)))
        y_parts.append(np.full(80, label, dtype=np.int8))
    X = np.concatenate(X_parts)
    y = np.concatenate(y_parts)

    train, val = _split(len(y), seed=2)
    W, b, classes = probe.fit_multiclass_probe(X[train], y[train], l2=1.0)
    metrics = probe.evaluate_multiclass(W, b, classes, X[val], y[val])

    assert metrics["accuracy"] > 0.95
    assert metrics["overall"] > 0.95
    assert metrics["baseline"] == pytest.approx(1.0 / 3.0, abs=0.02)


def test_evaluate_probe_matches_hand_computation():
    X = np.asarray([[-2.0], [-1.0], [1.0], [2.0]])
    y = np.asarray([0, 0, 1, 1])
    w = np.asarray([1.0])
    b = -1.5

    metrics = probe.evaluate_probe(w, b, X, y)

    assert metrics["accuracy"] == pytest.approx(0.75)
    assert metrics["baseline"] == pytest.approx(0.5)
    assert metrics["auc"] == pytest.approx(1.0)


def test_steer_eval_moves_a_fake_head_in_the_expected_direction():
    weights = np.asarray([1.0, -2.0, 0.5])
    nstm_weights = np.asarray([0.1, 0.2, 0.3])

    def head(acc_stm, acc_nstm):
        return float(acc_stm @ weights + acc_nstm @ nstm_weights + 0.25)

    acc_stm = np.asarray([0.2, 0.1, -0.05])
    acc_nstm = np.asarray([0.0, 0.05, 0.0])
    base = head(acc_stm, acc_nstm)

    plus = probe.steer_eval(head, acc_stm, acc_nstm, weights, 1.0)
    minus = probe.steer_eval(head, acc_stm, acc_nstm, weights, -1.0)

    assert plus > base
    assert minus < base
    assert plus == pytest.approx(base + np.linalg.norm(weights))
    assert minus == pytest.approx(base - np.linalg.norm(weights))


def test_empty_input_raises_a_clear_error():
    with pytest.raises(ValueError, match="empty"):
        probe.fit_probe(np.empty((0, 3)), np.asarray([]))
    with pytest.raises(ValueError, match="empty"):
        probe.evaluate_probe(np.ones(3), 0.0, np.empty((0, 3)), np.asarray([]))


def test_main_without_torch_or_model_writes_no_report(tmp_path, monkeypatch):
    out = tmp_path / "probe.md"

    def fail_import():
        raise ImportError("torch is not installed")

    monkeypatch.setattr(probe, "_import_torch", fail_import)

    code = probe.main(
        [
            "--fit",
            "--limit",
            "5",
            "--model",
            str(tmp_path / "missing.pt"),
            "--out",
            str(out),
        ]
    )

    assert code != 0
    assert not out.exists()
