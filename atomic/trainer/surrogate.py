"""A glassbox additive surrogate for Fairy-Stockfish's win% in atomic.

This is the concept-bottleneck layer of `docs/explainability-research.md` §5. It
is deliberately *not* a stronger engine and not a claim about truth. It fits a
small, auditable GAM

    win% ≈ intercept + Σ_feature Σ_bin w[feature, bin] · 1[value in bin]

over the atomic concepts from `trainer.concepts`, with one-hot binned numeric
features and a one-hot phase term. There are **no interactions in v1**; that is
a modelling choice, not an oversight, and it is the reason each contribution can
be read as a sentence.

What the model can answer:

- **Fidelity** — how much of FSF's win% the concepts reconstruct (train and
  hashed validation R², MAE, decile calibration).
- **Mechanism** — which concept moves the verdict and by how much, via exact
  additive contributions (`sum(contributions) + intercept == prediction`).
- **Abstention** — the explanation says so when validation fidelity is poor or
  the position lies outside the fitted data's range. A translator that keeps
  quiet when it cannot translate is more useful than a confident paraphrase.

The target is FSF's *opinion*: the best cached MultiPV line's `cp`/`mate`, read
through `trainer.winrate.WinModel` from the side to move's point of view. The
engine remains the measuring instrument. Nothing here starts an engine or
writes to `positions`.

Numpy only. Bins use quantile edges with small bins merged (< 2% of rows), the
ridge fit is a normal-equation solve, and the danger features (`fuse_units`,
`latent_fuses`, `intruders`) get pool-adjacent-violators so that more danger
never raises the predicted win%.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import chess
import chess.variant
import numpy as np

from lab import config

from . import concepts, store, winrate

#: Numeric features, in fitting order. ``material`` is material / 100, i.e.
#: pawns, so its coefficient is readable on the same scale as the win%.
NUMERIC_FEATURES: tuple[str, ...] = (
    "fuse_units",
    "latent_fuses",
    "intruders",
    "shared_fuses",
    "fuse_pressure",
    "material",
    "activity",
    "king_distance",
    "ring_empty",
)

#: Features constrained to be non-increasing in their bin index. More of each
#: is more danger to the side to move, so it must not raise their win%.
MONOTONE_FEATURES: tuple[str, ...] = ("fuse_units", "latent_fuses", "intruders")

PHASE_CATEGORIES: tuple[str, ...] = ("opening", "middlegame", "endgame")

#: Below this validation R² the explanation reports ``abstain``.
ABSTAIN_R2 = 0.25

#: A ridge needs a few rows and a hashed split needs both halves non-empty.
MIN_FIT_ROWS = 20

#: Move agreement over fewer than this many cached after-positions is reported
#: as "not measured" rather than as a number.
MIN_MOVE_AGREEMENT = 10

DEFAULT_LIMIT = 20_000
DEFAULT_BINS = 8
DEFAULT_L2 = 1.0
DEFAULT_AGREEMENT_SAMPLE = 200
MIN_NODES = 100_000

DEFAULT_MODEL_PATH: Path = config.DATA / "surrogate.json"
DEFAULT_REPORT_PATH: Path = config.ROOT / "overnight" / "reports" / "surrogate.md"

#: Human-readable feature names for `explain`.
FEATURE_LABELS: dict[str, str] = {
    "fuse_units": "king-ring fuse",
    "latent_fuses": "latent fuse",
    "intruders": "king-ring intruder",
    "shared_fuses": "shared fuse",
    "fuse_pressure": "fuse pressure",
    "material": "material (pawns)",
    "activity": "activity",
    "king_distance": "king distance",
    "ring_empty": "empty king-ring square",
    "phase": "phase",
}

CAVEAT = (
    "This explains Fairy-Stockfish's cached opinion, not chess truth. "
    "It is additive with no interactions, so it cannot represent a concept "
    "that only matters in combination."
)


# -- binning -----------------------------------------------------------------


def quantile_bin_edges(
    values: Iterable[float], n_bins: int = DEFAULT_BINS, min_share: float = 0.02
) -> list[float]:
    """Quantile bin edges, with bins below ``min_share`` of the rows merged.

    Edges are the interior quantiles. Bins that would contain fewer than
    ``min_share * n`` rows are merged into a neighbour repeatedly, smallest
    first, so a rare extreme cannot become its own high-variance parameter.
    Deterministic: the same values and arguments always give the same edges.
    """
    v = np.asarray(list(values), dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return []
    unique = np.unique(v)
    if unique.size == 1:
        return []

    if unique.size <= max(2, int(n_bins)):
        # A discrete feature with no more levels than allowed bins gets one bin
        # per level. Quantiles of a count would otherwise interpolate onto the
        # observed integers and silently pool the top level with the next one.
        edges = [
            float(unique[i] + unique[i + 1]) / 2.0
            for i in range(unique.size - 1)
        ]
    else:
        quantiles = np.linspace(0.0, 1.0, max(2, int(n_bins)) + 1)[1:-1]
        edges = []
        for quantile in quantiles:
            position = int(np.searchsorted(unique, np.quantile(v, quantile), side="left"))
            position = min(max(position, 1), unique.size - 1)
            edges.append(float(unique[position - 1] + unique[position]) / 2.0)
        edges = sorted(set(edges))

    threshold = max(1, int(math.ceil(min_share * v.size)))
    while edges:
        index = np.searchsorted(np.asarray(edges), v, side="right")
        counts = np.bincount(index, minlength=len(edges) + 1)
        small = np.flatnonzero(counts < threshold)
        if small.size == 0:
            break
        block = int(small[np.argmin(counts[small])])
        if block == 0:
            edges.pop(0)
        elif block == len(edges):
            edges.pop()
        else:
            edges.pop(block)
    return edges


def bin_index(edges: Sequence[float], value: float) -> int:
    """The bin index for ``value``; clamped to the fitted range of bins."""
    if not edges:
        return 0
    index = bisect.bisect_right(edges, value)
    return min(index, len(edges))


# -- fitting helpers ---------------------------------------------------------


def train_mask_for_fens(fens: Sequence[str], train_share: float = 0.8) -> np.ndarray:
    """Deterministic 80/20 split by SHA-1 of the FEN.

    Hashing the position rather than the row means a transposition or a cache
    entry reached at a different node budget still lands on the same side of
    the split.
    """
    cutoff = int(round(train_share * 1000))
    mask = np.empty(len(fens), dtype=bool)
    for i, fen in enumerate(fens):
        digest = hashlib.sha1(str(fen).encode("utf-8")).digest()
        mask[i] = int.from_bytes(digest[:8], "big") % 1000 < cutoff
    return mask


def _default_train_mask(X: np.ndarray, train_share: float = 0.8) -> np.ndarray:
    """Hash split for callers without FENs (the array-level tests)."""
    cutoff = int(round(train_share * 1000))
    mask = np.empty(X.shape[0], dtype=bool)
    for i in range(X.shape[0]):
        row = np.ascontiguousarray(np.round(X[i], 6)).tobytes()
        digest = hashlib.sha1(row).digest()
        mask[i] = int.from_bytes(digest[:8], "big") % 1000 < cutoff
    if mask.sum() < 2 or (~mask).sum() < 2:
        mask = np.arange(X.shape[0]) % 5 != 0
    return mask


def _pava_nonincreasing(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Weighted pool-adjacent-violators, forcing a non-increasing curve.

    Negating turns it into the usual increasing problem. Zero-weight bins are
    given an epsilon weight so a bin that no training row hit cannot divide by
    zero or block the pooling of its neighbours.
    """
    v = -np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float).copy()
    w[w <= 0] = 1e-12

    blocks: list[list[float]] = []
    for value, weight in zip(v, w):
        block = [float(value), float(weight), 1]
        while blocks and blocks[-1][0] > block[0] + 1e-12:
            previous = blocks.pop()
            total = previous[1] + block[1]
            block = [
                (previous[0] * previous[1] + block[0] * block[1]) / total,
                total,
                previous[2] + block[2],
            ]
        blocks.append(block)

    pooled: list[float] = []
    for value, _weight, length in blocks:
        pooled.extend([value] * int(length))
    return -np.asarray(pooled, dtype=float)


def _violations_nonincreasing(values: np.ndarray) -> tuple[int, float]:
    if values.size < 2:
        return 0, 0.0
    diffs = np.diff(values)
    positive = diffs[diffs > 1e-9]
    return int(positive.size), float(positive.max()) if positive.size else 0.0


def _r2(actual: np.ndarray, predicted: np.ndarray) -> float:
    residual = float(np.sum((actual - predicted) ** 2))
    total = float(np.sum((actual - actual.mean()) ** 2))
    return 1.0 - residual / total if total > 0 else 0.0


def _mae(actual: np.ndarray, predicted: np.ndarray) -> float:
    return float(np.mean(np.abs(actual - predicted)))


def _calibration(
    actual: np.ndarray, predicted: np.ndarray, n_bins: int = 10
) -> list[dict[str, float | int]]:
    """Predicted vs actual win% per decile of the prediction."""
    if actual.size == 0:
        return []
    order = np.argsort(predicted, kind="stable")
    chunks = np.array_split(order, min(n_bins, actual.size))
    rows: list[dict[str, float | int]] = []
    for number, index in enumerate(chunks, start=1):
        if index.size == 0:
            continue
        mean_pred = float(predicted[index].mean())
        mean_actual = float(actual[index].mean())
        rows.append(
            {
                "decile": number,
                "n": int(index.size),
                "predicted": mean_pred,
                "actual": mean_actual,
                "gap": mean_pred - mean_actual,
            }
        )
    return rows


def _jsonable(value: Any) -> Any:
    """Recursively turn numpy scalars/arrays into JSON-safe Python values."""
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# -- the model ---------------------------------------------------------------


@dataclass
class Surrogate:
    """A fitted binned additive win% model over atomic concepts."""

    feature_names: list[str]
    bin_edges: dict[str, list[float]]
    weights: dict[str, np.ndarray]
    intercept: float
    metrics: dict = field(default_factory=dict)

    # -- prediction --------------------------------------------------------

    def _row_contributions(
        self, values: Mapping[str, float], phase: str | None
    ) -> dict[str, float]:
        contributions: dict[str, float] = {}
        for name in self.feature_names:
            edges = self.bin_edges.get(name, [])
            weight = self.weights[name]
            index = min(bin_index(edges, float(values.get(name, 0.0))), weight.size - 1)
            contributions[name] = float(weight[index])

        categories = self.metrics.get("phase_categories") or []
        if categories and "phase" in self.weights:
            weight = self.weights["phase"]
            label = phase if phase in categories else None
            if label is None:
                label = "middlegame" if "middlegame" in categories else categories[0]
            index = min(categories.index(label), weight.size - 1)
            contributions["phase"] = float(weight[index])
        return contributions

    def contributions(self, fen: str) -> dict[str, float]:
        """Per-feature additive contributions for an atomic FEN.

        ``sum(contributions.values()) + intercept`` equals :meth:`predict_win`
        exactly (to floating-point summation order, ~1e-12).
        """
        board = chess.variant.AtomicBoard(fen)
        vector = concepts.concept_vector(board, ply_from_fen(fen))
        return self._row_contributions(raw_values(vector), vector.phase)

    def predict_win(self, fen: str) -> float:
        """Predicted win% for the side to move in ``fen``."""
        board = chess.variant.AtomicBoard(fen)
        vector = concepts.concept_vector(board, ply_from_fen(fen))
        contributions = self._row_contributions(raw_values(vector), vector.phase)
        return float(self.intercept + sum(contributions.values()))

    # -- explanation -------------------------------------------------------

    def _out_of_range(self, values: Mapping[str, float]) -> list[str]:
        outside: list[str] = []
        for name, bounds in (self.metrics.get("ranges") or {}).items():
            if name not in values or len(bounds) != 2:
                continue
            value = float(values[name])
            if value < float(bounds[0]) - 1e-9 or value > float(bounds[1]) + 1e-9:
                outside.append(name)
        return outside

    def explain(self, fen: str | Mapping[str, float]) -> dict:
        """Prediction plus the top five contributions as sentences.

        ``fen`` may also be a mapping of raw feature values, which is how the
        tests exercise a synthetic row without inventing a FEN. A mapping may
        carry ``phase``; missing features default to zero and are reported as
        such by being inside the model's own bins.
        """
        if isinstance(fen, Mapping):
            supplied = {str(key): value for key, value in fen.items()}
            phase = supplied.pop("phase", None)
            values = {name: float(supplied.get(name, 0.0)) for name in self.feature_names}
            subject: Any = dict(fen)
        else:
            board = chess.variant.AtomicBoard(fen)
            vector = concepts.concept_vector(board, ply_from_fen(fen))
            values = raw_values(vector)
            phase = vector.phase
            subject = fen

        contributions = self._row_contributions(values, phase)
        prediction = float(self.intercept + sum(contributions.values()))

        ranked = sorted(contributions.items(), key=lambda item: abs(item[1]), reverse=True)
        top: list[dict[str, Any]] = []
        sentences: list[str] = []
        for name, contribution in ranked[:5]:
            label = FEATURE_LABELS.get(name, name)
            shown = phase if name == "phase" else values.get(name, 0.0)
            sentence = f"{label} {_format_value(shown)}: {contribution:+.1f} win%"
            top.append(
                {
                    "feature": name,
                    "label": label,
                    "value": shown,
                    "contribution": contribution,
                    "sentence": sentence,
                }
            )
            sentences.append(sentence)

        outside = self._out_of_range(values)
        validation_r2 = float((self.metrics.get("val") or {}).get("r2", 1.0))
        abstain = validation_r2 < ABSTAIN_R2 or bool(outside)
        notes = []
        if validation_r2 < ABSTAIN_R2:
            notes.append(
                f"abstain: validation R² is {validation_r2:.3f}, below {ABSTAIN_R2:.2f}"
            )
        if outside:
            notes.append("abstain: outside the fitted range of " + ", ".join(outside))

        return {
            "fen": subject,
            "prediction": prediction,
            "intercept": float(self.intercept),
            "contributions": contributions,
            "top": top,
            "sentences": sentences,
            "abstain": abstain,
            "notes": notes,
            "caveat": CAVEAT,
        }

    # -- persistence -------------------------------------------------------

    def save(self, path: str | Path) -> Path:
        """Write a deterministic JSON model; floats round-trip exactly."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "feature_names": list(self.feature_names),
            "bin_edges": {
                name: [float(edge) for edge in self.bin_edges.get(name, [])]
                for name in self.feature_names
            },
            "weights": {
                name: [float(value) for value in np.asarray(values, dtype=float)]
                for name, values in self.weights.items()
            },
            "intercept": float(self.intercept),
            "metrics": _jsonable(self.metrics),
        }
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        return path

    @classmethod
    def load(cls, path: str | Path) -> "Surrogate":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        feature_names = list(raw["feature_names"])
        return cls(
            feature_names=feature_names,
            bin_edges={
                name: [float(edge) for edge in raw.get("bin_edges", {}).get(name, [])]
                for name in feature_names
            },
            weights={
                name: np.asarray(values, dtype=float)
                for name, values in raw["weights"].items()
            },
            intercept=float(raw["intercept"]),
            metrics=raw.get("metrics", {}),
        )


def save(surrogate: Surrogate, path: str | Path) -> Path:
    return surrogate.save(path)


def load(path: str | Path) -> Surrogate:
    return Surrogate.load(path)


# -- array-level fitting -----------------------------------------------------


def fit_arrays(
    X: Any,
    y: Any,
    feature_names: Sequence[str],
    bin_edges: Mapping[str, Sequence[float]],
    *,
    phase: Sequence[str] | None = None,
    l2: float = DEFAULT_L2,
    train_mask: Sequence[bool] | None = None,
    monotone: Sequence[str] = MONOTONE_FEATURES,
) -> Surrogate:
    """Fit the additive model from a raw numeric matrix.

    This is the testable core: production :func:`fit` builds ``X`` from FENs and
    calls this. ``bin_edges`` must contain an entry per numeric feature (an
    empty list means one bin). ``phase`` is an optional per-row label array;
    ``train_mask`` an optional boolean split. Both default deterministically.
    """
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float).reshape(-1)
    names = [str(name) for name in feature_names]

    if X.ndim != 2 or X.shape[1] != len(names):
        raise ValueError(
            f"X must be 2-D with {len(names)} columns, got shape {X.shape}"
        )
    if X.shape[0] != y.size:
        raise ValueError(f"X has {X.shape[0]} rows but y has {y.size}")
    if X.shape[0] < MIN_FIT_ROWS:
        raise ValueError(
            f"surrogate needs at least {MIN_FIT_ROWS} usable rows, got {X.shape[0]}"
        )
    if not np.all(np.isfinite(y)):
        raise ValueError("the target contains NaN or infinite values")

    edges = {name: [float(edge) for edge in bin_edges.get(name, [])] for name in names}

    phase_labels: list[str] | None = None
    categories: list[str] = []
    if phase is not None:
        phase_labels = [str(label) for label in phase]
        if len(phase_labels) != X.shape[0]:
            raise ValueError("phase must have one label per row")
        seen = set(phase_labels)
        categories = [p for p in PHASE_CATEGORIES if p in seen]
        categories.extend(sorted(seen - set(categories)))

    if train_mask is None:
        mask = _default_train_mask(X)
    else:
        mask = np.asarray(train_mask, dtype=bool)
        if mask.size != X.shape[0]:
            raise ValueError("train_mask must have one entry per row")
        if mask.sum() < 2 or (~mask).sum() < 2:
            raise ValueError("train_mask leaves too few rows in one split")

    blocks: list[np.ndarray] = [np.ones((X.shape[0], 1))]
    slices: dict[str, slice] = {}
    counts: dict[str, list[int]] = {}
    column = 1
    for j, name in enumerate(names):
        index = np.searchsorted(np.asarray(edges[name]), X[:, j], side="right")
        k = len(edges[name]) + 1
        block = np.zeros((X.shape[0], k))
        block[np.arange(X.shape[0]), np.clip(index, 0, k - 1)] = 1.0
        blocks.append(block)
        slices[name] = slice(column, column + k)
        counts[name] = np.bincount(index[mask], minlength=k).tolist()
        column += k

    if phase_labels is not None and categories:
        positions = {label: i for i, label in enumerate(categories)}
        k = len(categories)
        block = np.zeros((X.shape[0], k))
        for i, label in enumerate(phase_labels):
            block[i, positions[label]] = 1.0
        blocks.append(block)
        slices["phase"] = slice(column, column + k)
        counts["phase"] = block[mask].sum(axis=0).astype(int).tolist()
        column += k

    Z = np.column_stack(blocks)

    ZtZ = Z[mask].T @ Z[mask]
    Zty = Z[mask].T @ y[mask]
    penalty = float(l2) * np.eye(Z.shape[1])
    penalty[0, 0] = 0.0
    try:
        beta = np.linalg.solve(ZtZ + penalty, Zty)
    except np.linalg.LinAlgError:  # pragma: no cover - l2=0 on collinear dummies
        beta = np.linalg.lstsq(ZtZ + penalty, Zty, rcond=None)[0]

    intercept = float(beta[0])
    weights = {name: beta[slices[name]].copy() for name in names}
    if "phase" in slices:
        weights["phase"] = beta[slices["phase"]].copy()

    monotonicity: dict[str, dict[str, Any]] = {}
    train_counts = {name: np.asarray(values, dtype=float) for name, values in counts.items()}
    for name in names:
        if name not in monotone or weights[name].size < 2:
            if name in monotone:
                monotonicity[name] = {"applied": False, "bins": int(weights[name].size)}
            continue
        before, before_max = _violations_nonincreasing(weights[name])
        weights[name] = _pava_nonincreasing(weights[name], train_counts[name])
        after, after_max = _violations_nonincreasing(weights[name])
        monotonicity[name] = {
            "applied": True,
            "bins": int(weights[name].size),
            "violations_before": before,
            "max_violation_before": before_max,
            "violations_after": after,
            "max_violation_after": after_max,
        }

    # Centre each feature's curve on the training distribution: a feature that
    # is at its average value contributes ~0, and the intercept is the average
    # prediction. Constant shifts per feature leave every prediction unchanged.
    for name in list(weights):
        values = train_counts.get(name)
        weight = weights[name]
        if values is None or values.size != weight.size or values.sum() == 0:
            continue
        shift = float(np.dot(values, weight) / values.sum())
        weights[name] = weight - shift
        intercept += shift

    final = np.zeros(Z.shape[1])
    final[0] = intercept
    for name, index in slices.items():
        final[index] = weights[name]

    predicted = Z @ final
    train_pred = predicted[mask]
    val_pred = predicted[~mask]
    y_train = y[mask]
    y_val = y[~mask]

    metrics: dict[str, Any] = {
        "n": int(y.size),
        "n_train": int(mask.sum()),
        "n_val": int((~mask).sum()),
        "train": {"r2": _r2(y_train, train_pred), "mae": _mae(y_train, train_pred)},
        "val": {"r2": _r2(y_val, val_pred), "mae": _mae(y_val, val_pred)},
        "calibration": _calibration(y_val, val_pred),
        "monotonicity": monotonicity,
        "bin_counts": {name: [int(v) for v in values] for name, values in counts.items()},
        "phase_categories": categories,
        "l2": float(l2),
        "ranges": {
            name: [float(np.min(X[:, j])), float(np.max(X[:, j]))]
            for j, name in enumerate(names)
        },
        "abstain_r2": ABSTAIN_R2,
    }

    return Surrogate(
        feature_names=names,
        bin_edges=edges,
        weights=weights,
        intercept=intercept,
        metrics=metrics,
    )


# -- production fitting ------------------------------------------------------


def ply_from_fen(fen: str) -> int | None:
    """Estimate the game ply from a FEN's move counters, for the phase term.

    The cache is keyed by position, not by ply, so the fullmove number and the
    side to move are the only honest evidence available.
    """
    fields = fen.split()
    if len(fields) < 6:
        return None
    try:
        fullmove = int(fields[5])
    except ValueError:
        return None
    return max(0, 2 * (fullmove - 1) + (0 if fields[1] == "w" else 1))


def raw_values(vector: concepts.ConceptVector) -> dict[str, float]:
    """The model's numeric features from a concept vector."""
    return {
        "fuse_units": float(vector.fuse_units),
        "latent_fuses": float(vector.latent_fuses),
        "intruders": float(vector.intruders),
        "shared_fuses": float(vector.shared_fuses),
        "fuse_pressure": float(vector.fuse_pressure),
        "material": float(vector.material) / 100.0,
        "activity": float(vector.activity),
        "king_distance": float(vector.king_distance),
        "ring_empty": float(vector.ring_empty),
    }


def _line_rank(line: Mapping[str, Any]) -> tuple[int, int]:
    """Best-first sort key: mates beat evaluations, shorter mates first."""
    mate = line.get("mate")
    if mate is not None:
        return (2, -int(mate)) if int(mate) > 0 else (0, -int(mate))
    return (1, int(line.get("cp") or 0))


def _field(row: Any, name: str) -> Any:
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None


def fit(
    rows: Iterable[Any],
    *,
    l2: float = DEFAULT_L2,
    n_bins: int = DEFAULT_BINS,
    win_model: winrate.WinModel | None = None,
    train_mask: Sequence[bool] | None = None,
) -> Surrogate:
    """Fit the surrogate from cached-position rows.

    Each row needs ``fen`` and ``lines`` (the stored MultiPV JSON). The target
    is the best line's ``cp``/``mate`` read through ``WinModel``, from the side
    to move's point of view. Rows with an invalid FEN, unreadable lines, or no
    score are skipped and counted in ``metrics['skipped']``.
    """
    model = win_model or winrate.load()
    rows = list(rows)
    if len(rows) < MIN_FIT_ROWS:
        raise ValueError(
            f"surrogate needs at least {MIN_FIT_ROWS} cached rows, got {len(rows)}"
        )

    skipped: Counter[str] = Counter()
    fens: list[str] = []
    values: list[list[float]] = []
    phases: list[str] = []
    targets: list[float] = []
    node_budgets: set[int] = set()
    engines: set[str] = set()

    for row in rows:
        fen = _field(row, "fen")
        if not fen:
            skipped["missing_fen"] += 1
            continue
        try:
            board = chess.variant.AtomicBoard(fen)
        except (ValueError, TypeError):
            skipped["invalid_fen"] += 1
            continue
        raw_lines = _field(row, "lines")
        try:
            lines = json.loads(raw_lines) if raw_lines else []
        except (ValueError, TypeError):
            skipped["bad_lines"] += 1
            continue
        if not lines:
            skipped["no_lines"] += 1
            continue
        best = max(lines, key=_line_rank)
        cp, mate = best.get("cp"), best.get("mate")
        if cp is None and mate is None:
            skipped["no_score"] += 1
            continue
        try:
            target = model.score_win_pct(cp, mate)
        except ValueError:
            skipped["no_score"] += 1
            continue
        try:
            vector = concepts.concept_vector(board, ply_from_fen(str(fen)))
        except Exception:  # noqa: BLE001 - one bad position must not abort the fit
            skipped["concept_error"] += 1
            continue

        fens.append(str(fen))
        values.append([raw_values(vector)[name] for name in NUMERIC_FEATURES])
        phases.append(vector.phase)
        targets.append(float(target))
        nodes = _field(row, "nodes")
        if nodes is not None:
            node_budgets.add(int(nodes))
        engine = _field(row, "engine")
        if engine:
            engines.add(str(engine))

    if len(values) < MIN_FIT_ROWS:
        raise ValueError(
            f"surrogate has only {len(values)} usable rows after skipping "
            f"({dict(skipped)}); needs at least {MIN_FIT_ROWS}"
        )

    X = np.asarray(values, dtype=float)
    y = np.asarray(targets, dtype=float)
    edges = {
        name: quantile_bin_edges(X[:, j], n_bins=n_bins)
        for j, name in enumerate(NUMERIC_FEATURES)
    }
    mask = (
        np.asarray(train_mask, dtype=bool)
        if train_mask is not None
        else train_mask_for_fens(fens)
    )

    surrogate = fit_arrays(
        X,
        y,
        NUMERIC_FEATURES,
        edges,
        phase=phases,
        l2=l2,
        train_mask=mask,
    )
    surrogate.metrics.update(
        {
            "rows_requested": int(len(rows)),
            "rows_used": int(len(values)),
            "skipped": dict(skipped),
            "win_model": model.describe(),
            "win_model_fitted": bool(model.fitted),
            "target": "best cached MultiPV line (cp/mate), side-to-move POV",
            "node_budgets": sorted(node_budgets),
            "engines": sorted(engines),
            "n_bins_requested": int(n_bins),
            "interactions": "none (v1 additive main effects only)",
        }
    )
    return surrogate


# -- move agreement ----------------------------------------------------------


def _lookup_after_lines(
    db: Any, fen: str, nodes: int, engine: str
) -> list[dict[str, Any]]:
    row = db.execute(
        "SELECT lines FROM positions WHERE fen = ? AND nodes = ? AND engine = ? "
        "AND multipv >= 1 ORDER BY multipv DESC LIMIT 1",
        (fen, nodes, engine),
    ).fetchone()
    if row is None:
        return []
    try:
        return json.loads(row["lines"])
    except (ValueError, TypeError):
        return []


def measure_move_agreement(
    db: Any,
    rows: Sequence[Any],
    surrogate: Surrogate,
    *,
    sample: int = DEFAULT_AGREEMENT_SAMPLE,
    win_model: winrate.WinModel | None = None,
) -> dict[str, Any]:
    """Compare the surrogate's best MultiPV candidate with FSF's best.

    A position is usable only when *every* cached MultiPV candidate has an
    after-FEN cached at the same node budget, so both choosers see the same
    candidate set. Terminal after-positions are skipped (they are normally not
    cached). Too few usable positions yields ``not measured``, never a rate
    computed over a handful of convenient ones.
    """
    model = win_model or winrate.load()
    ordered = sorted(
        rows, key=lambda row: hashlib.sha1(str(_field(row, "fen")).encode()).hexdigest()
    )[: max(0, int(sample))]

    measured = 0
    agreed = 0
    considered = 0
    for row in ordered:
        fen = _field(row, "fen")
        nodes = _field(row, "nodes")
        engine = _field(row, "engine")
        if not fen or nodes is None or not engine:
            continue
        considered += 1
        try:
            board = chess.variant.AtomicBoard(fen)
            lines = json.loads(_field(row, "lines") or "[]")
        except (ValueError, TypeError):
            continue
        candidates = [str(line["uci"]) for line in lines if line.get("uci")]
        if len(candidates) < 2:
            continue

        values: dict[str, tuple[float, float]] = {}
        usable = True
        for uci in candidates:
            try:
                move = chess.Move.from_uci(uci)
            except ValueError:
                usable = False
                break
            if move not in board.legal_moves:
                usable = False
                break
            after = board.copy(stack=False)
            after.push(move)
            if after.is_game_over(claim_draw=True):
                usable = False
                break
            after_fen = after.fen()
            after_lines = _lookup_after_lines(db, after_fen, int(nodes), str(engine))
            if not after_lines:
                usable = False
                break
            best_after = max(after_lines, key=_line_rank)
            cp, mate = best_after.get("cp"), best_after.get("mate")
            if cp is None and mate is None:
                usable = False
                break
            opponent_win = model.score_win_pct(cp, mate)
            fsf_value = 100.0 - opponent_win
            predicted = 100.0 - surrogate.predict_win(after_fen)
            values[uci] = (fsf_value, predicted)
        if not usable or not values:
            continue

        fsf_best = str(lines[0].get("uci"))
        if fsf_best not in values:
            continue
        surrogate_best = max(values, key=lambda uci: values[uci][1])
        measured += 1
        agreed += int(surrogate_best == fsf_best)

    if measured < MIN_MOVE_AGREEMENT:
        return {
            "measured": measured,
            "considered": considered,
            "agreement": None,
            "note": (
                "not measured: too few positions had every MultiPV after-FEN "
                f"cached at the same node budget ({measured} usable, need "
                f"{MIN_MOVE_AGREEMENT})"
            ),
        }
    return {
        "measured": measured,
        "considered": considered,
        "agreed": agreed,
        "agreement": agreed / measured,
        "note": f"{agreed}/{measured} cached positions",
    }


# -- data loading ------------------------------------------------------------


def load_positions(db: Any, limit: int = DEFAULT_LIMIT) -> list[Any]:
    """Up to ``limit`` recent cached positions with a real MultiPV search.

    Rows are ordered newest-first with a FEN tie-break, so the selection is
    deterministic. If the qualifying table is more than four times the limit, a
    fixed stride over the ordered set is used instead of taking only the newest
    slice, which would concentrate the fit on one period.
    """
    where = "WHERE nodes >= ? AND multipv >= 1"
    total = db.execute(f"SELECT COUNT(*) FROM positions {where}", (MIN_NODES,)).fetchone()[0]
    if total <= 0:
        return []
    if total <= limit * 4:
        return list(
            db.execute(
                f"SELECT fen, nodes, multipv, engine, lines, created_at FROM positions "
                f"{where} ORDER BY created_at DESC, fen LIMIT ?",
                (MIN_NODES, int(limit)),
            )
        )

    stride = max(1, int(total // max(1, limit)))
    return list(
        db.execute(
            "SELECT fen, nodes, multipv, engine, lines, created_at FROM ("
            "  SELECT fen, nodes, multipv, engine, lines, created_at, "
            "         ROW_NUMBER() OVER (ORDER BY created_at DESC, fen) AS rn "
            f"  FROM positions {where}"
            ") WHERE (rn - 1) % ? = 0 ORDER BY rn LIMIT ?",
            (MIN_NODES, stride, int(limit)),
        )
    )


# -- rendering ---------------------------------------------------------------


def _format_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number - round(number)) < 1e-9:
        return f"{int(round(number)):+d}"
    return f"{number:+.1f}"


def _bin_range(edges: Sequence[float], index: int) -> str:
    low = f"{edges[index - 1]:g}" if index > 0 else "-inf"
    high = f"{edges[index]:g}" if index < len(edges) else "+inf"
    return f"[{low}, {high})"


def curve_rows(surrogate: Surrogate, name: str) -> list[dict[str, Any]]:
    """Rows describing one fitted binned curve, for the report."""
    edges = surrogate.bin_edges.get(name, [])
    weights = np.asarray(surrogate.weights.get(name, []), dtype=float)
    counts = (surrogate.metrics.get("bin_counts") or {}).get(name, [])
    rows: list[dict[str, Any]] = []
    for index in range(weights.size):
        rows.append(
            {
                "bin": index,
                "range": _bin_range(edges, index),
                "weight": float(weights[index]),
                "n": int(counts[index]) if index < len(counts) else 0,
            }
        )
    return rows


def render_report(surrogate: Surrogate) -> str:
    metrics = surrogate.metrics
    train = metrics.get("train", {})
    val = metrics.get("val", {})
    lines: list[str] = []
    add = lines.append

    add("# Glassbox concept surrogate of Fairy-Stockfish")
    add("")
    add(
        "> This explains Fairy-Stockfish's opinion, not chess truth. The model is "
        "a translator, not the measuring instrument."
    )
    add("")
    add("## What was fitted")
    add("")
    add(
        f"- **Rows**: {metrics.get('rows_used', '?')} usable of "
        f"{metrics.get('rows_requested', '?')} requested; skipped "
        f"`{json.dumps(metrics.get('skipped', {}), sort_keys=True)}`."
    )
    add(
        f"- **Target**: {metrics.get('target', 'best cached MultiPV line, side-to-move POV')}."
    )
    add(f"- **Win% model**: {metrics.get('win_model', '?')}.")
    add(
        f"- **Node budgets** in the fit: "
        f"{', '.join(str(n) for n in metrics.get('node_budgets', [])) or '?'}; "
        f"engines: {', '.join(metrics.get('engines', [])) or '?'}."
    )
    add(
        f"- **Model**: additive GAM, {metrics.get('n_bins_requested', '?')} quantile "
        f"bins per feature (bins under 2% merged), one-hot phase, ridge L2="
        f"{metrics.get('l2', '?')}. Interactions: **none** in v1."
    )
    add(
        "- **Monotone constraints**: PAVA on `fuse_units`, `latent_fuses` and "
        "`intruders`, so more danger never predicts a higher win%."
    )
    add(
        f"- **Intercept**: {float(metrics.get('intercept', surrogate.intercept)):.2f} "
        "win% (the average prediction; each feature curve is centred on its "
        "training average)."
    )
    add("")
    add("## Fidelity")
    add("")
    add("| split | n | R² | MAE (win% points) |")
    add("|---|---:|---:|---:|")
    add(
        f"| train | {metrics.get('n_train', '?')} | "
        f"{float(train.get('r2', float('nan'))):.4f} | "
        f"{float(train.get('mae', float('nan'))):.3f} |"
    )
    add(
        f"| validation | {metrics.get('n_val', '?')} | "
        f"{float(val.get('r2', float('nan'))):.4f} | "
        f"{float(val.get('mae', float('nan'))):.3f} |"
    )
    add("")
    add(
        "Validation is a deterministic 20% hash split of the FEN, so positions "
        "from the same game can fall on both sides; treat these numbers as "
        "within-corpus fidelity, not held-out-game generalisation."
    )
    add("")
    add("## Calibration by decile (validation)")
    add("")
    add("| decile | n | mean predicted | mean actual | gap |")
    add("|---:|---:|---:|---:|---:|")
    for row in metrics.get("calibration", []):
        add(
            f"| {row['decile']} | {row['n']} | {row['predicted']:.2f} | "
            f"{row['actual']:.2f} | {row['gap']:+.2f} |"
        )
    add("")
    add("## Move agreement with FSF")
    add("")
    agreement = metrics.get("move_agreement") or {}
    if agreement.get("agreement") is None:
        add(f"**Not measured.** {agreement.get('note', 'no cached after-positions')}.")
    else:
        add(
            f"Surrogate argmax agrees with FSF's best MultiPV move in "
            f"**{agreement['agreed']}/{agreement['measured']} = "
            f"{100.0 * agreement['agreement']:.1f}%** of usable cached positions "
            f"({agreement.get('considered', '?')} considered)."
        )
    add("")
    add("## Fitted curves")
    add("")
    add(
        "Weights are win% points relative to the feature's training average; "
        "the intercept is the average prediction. `n` is training rows in the bin."
    )
    for name in ("fuse_units", "material"):
        if name not in surrogate.weights:
            continue
        add("")
        add(f"### {FEATURE_LABELS.get(name, name)} (`{name}`)")
        add("")
        add("| bin | range | n | weight (win%) |")
        add("|---:|---|---:|---:|")
        for row in curve_rows(surrogate, name):
            add(
                f"| {row['bin']} | {row['range']} | {row['n']} | "
                f"{row['weight']:+.2f} |"
            )
    add("")
    add("## Monotonicity")
    add("")
    add("| feature | applied | bins | violations before | violations after |")
    add("|---|---|---:|---:|---:|")
    for name, info in metrics.get("monotonicity", {}).items():
        add(
            f"| `{name}` | {info.get('applied')} | {info.get('bins', '?')} | "
            f"{info.get('violations_before', '-')} | "
            f"{info.get('violations_after', '-')} |"
        )
    add("")
    add("## Abstention and caveats")
    add("")
    add(
        f"- `explain` reports `abstain: true` when validation R² < "
        f"{ABSTAIN_R2:.2f} or a feature is outside the fitted range."
    )
    add(
        "- This model reconstructs FSF's cached verdict at the cached node "
        "budget. It says nothing about positions FSF has not scored, and its "
        "curves are associations, not causal effects."
    )
    add(
        "- No interactions means a concept that only matters in combination "
        "with another is invisible here. Treat a surprising smooth curve as a "
        "hypothesis to test, not a rule."
    )
    add("- Rows are recent cached positions, not a random sample of atomic games.")
    add("")
    return "\n".join(lines)


# -- CLI ---------------------------------------------------------------------


def _print_explanation(result: Mapping[str, Any]) -> None:
    status = "ABSTAIN" if result.get("abstain") else "predict"
    print(f"surrogate {status}: {result['prediction']:.1f} win% for the side to move")
    print(f"  intercept {result['intercept']:+.2f}")
    for item in result.get("top", []):
        print(f"  {item['sentence']}")
    for note in result.get("notes", []):
        print(f"  {note}")
    print(f"  caveat: {result['caveat']}")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.surrogate",
        description="Fit or query a glassbox additive win% surrogate over atomic "
        "concepts. No engine is run.",
    )
    parser.add_argument("--fit", action="store_true", help="fit on the cached positions")
    parser.add_argument("--explain", metavar="FEN", help="explain one atomic FEN")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--bins", type=int, default=DEFAULT_BINS)
    parser.add_argument("--l2", type=float, default=DEFAULT_L2)
    parser.add_argument(
        "--out",
        default=str(DEFAULT_REPORT_PATH),
        help="markdown report written by --fit",
    )
    parser.add_argument(
        "--model",
        default=str(DEFAULT_MODEL_PATH),
        help="model JSON path for --fit (written) and --explain (read)",
    )
    parser.add_argument(
        "--db", default=None, help="trainer SQLite path (default: the real store)"
    )
    parser.add_argument(
        "--agreement-sample",
        type=int,
        default=DEFAULT_AGREEMENT_SAMPLE,
        help="cached positions to check move agreement on",
    )
    parser.add_argument(
        "--no-agreement",
        action="store_true",
        help="skip the (cache-only) move-agreement measurement",
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.fit and not args.explain:
        parser.error("one of --fit or --explain is required")

    path = Path(args.model)

    if args.explain:
        if not path.exists():
            print(f"surrogate: no model at {path}; run --fit first")
            return 1
        try:
            model = load(path)
        except (OSError, ValueError, KeyError) as exc:
            print(f"surrogate: could not read {path}: {exc}")
            return 1
        try:
            result = model.explain(args.explain)
        except (ValueError, TypeError) as exc:
            print(f"surrogate: invalid FEN or feature values: {exc}")
            return 1
        if args.json:
            print(json.dumps(_jsonable(result), indent=2, sort_keys=True))
        else:
            _print_explanation(result)
        return 0

    db = store.connect(Path(args.db) if args.db else None)
    try:
        rows = load_positions(db, args.limit)
        if not rows:
            print(
                "surrogate: no cached positions with nodes >= "
                f"{MIN_NODES} and multipv >= 1; nothing to fit. "
                "Run the analysis pass first."
            )
            return 1

        print(f"surrogate: fitting on {len(rows)} cached positions")
        win_model = winrate.load()
        try:
            model = fit(
                rows, l2=args.l2, n_bins=args.bins, win_model=win_model
            )
        except ValueError as exc:
            print(f"surrogate: cannot fit: {exc}")
            return 1

        if not args.no_agreement:
            print(
                f"surrogate: checking move agreement on up to "
                f"{args.agreement_sample} positions (cache lookups only)"
            )
            model.metrics["move_agreement"] = measure_move_agreement(
                db, rows, model, sample=args.agreement_sample, win_model=win_model
            )
    finally:
        db.close()

    saved = model.save(path)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_report(model), encoding="utf-8")

    val = model.metrics.get("val", {})
    if args.json:
        print(json.dumps(_jsonable(model.metrics), indent=2, sort_keys=True))
    else:
        print(
            f"surrogate: validation R²={float(val.get('r2', float('nan'))):.4f} "
            f"MAE={float(val.get('mae', float('nan'))):.3f} win% "
            f"({model.metrics.get('n_val')} rows)"
        )
        agreement = model.metrics.get("move_agreement") or {}
        if args.no_agreement:
            print("surrogate: move agreement skipped (--no-agreement)")
        elif agreement.get("agreement") is None:
            print(f"surrogate: move agreement not measured ({agreement.get('note', '')})")
        else:
            print(
                f"surrogate: move agreement {agreement['agreed']}/"
                f"{agreement['measured']} = {100.0 * agreement['agreement']:.1f}%"
            )
        print(f"surrogate: model -> {saved}")
        print(f"surrogate: report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
