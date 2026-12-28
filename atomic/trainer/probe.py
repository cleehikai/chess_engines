"""Linear probes on the NNUE accumulator for atomic concepts.

Retired: its `--fit` run needs `data/nnue.pt`, a standard-chess net that is no
longer in the repo and never described the atomic engine. `netconcepts.py` asks
these questions of `atomic.nnue`. The NumPy helpers here are still used.

This is the exploratory P3.2 layer of `docs/explainability-research.md` §5: does
the net's 256-wide per-perspective feature-transformer state *encode* atomic
concepts, and can a probe direction move the evaluation? It answers only those
two questions. It is not a claim that the net reasons with the concept, and a
controllable direction is not a causal circuit.

Method
------
1. For each sampled position, sum the active feature rows of the feature
   transformer and add the bias. That is exactly the pre-head accumulator used
   by `engine.nnue.model.NNUE.forward`.
2. Compute `trainer.concepts.concept_vector` for the side to move and turn the
   concepts into labels: `fuse` (binary), `material` (behind/level/ahead),
   `phase` (opening/middlegame/endgame) and `king_distance` (0/1/2+ bands).
3. Fit ridge-regularised least squares probes in NumPy. Binary labels use
   ±1 targets; multiclass labels use one-vs-rest. Features are standardised
   inside the fit and the returned weight is mapped back to raw accumulator
   coordinates, so callers can use `w` directly.
4. Report validation accuracy, majority-class baseline, the gap, and AUC for
   binary probes on `stm`, `nstm` and `[stm, nstm]`.
5. Perturb the STM accumulator along the fuse-probe direction and re-run the
   dense head. This is a perturbation test, not proof of a causal circuit.

No model is trained or written. `data/nnue*.pt` is opened read-only.
"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import chess
import chess.variant
import numpy as np

from lab import config

from . import concepts

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MODEL = _REPO_ROOT / "data" / "nnue.pt"
_DEFAULT_OUT = _REPO_ROOT / "atomic" / "overnight" / "reports" / "probe.md"

#: Activation quantization scale used by `engine.nnue.model._fake_quant` and
#: the inference kernels. Only applied when the loaded model has `qat=True`.
_QA = 255


@dataclass
class ProbeResult:
    """One validation result for a (concept, accumulator half) probe."""

    concept: str
    half: str
    accuracy: float
    baseline: float
    auc: float | None
    n_train: int
    n_val: int

    @property
    def gap(self) -> float:
        """Accuracy minus majority-class baseline."""
        return self.accuracy - self.baseline


# -- model and accumulator access ------------------------------------------


def _import_torch():
    """Import torch lazily so this module imports without it.

    `main --fit` reports a clear blocker when torch is missing; the pure-NumPy
    probe tests never need it.
    """
    import torch

    return torch


def _load_model(path: Path):
    """Load an NNUE checkpoint for inference only."""
    torch = _import_torch()
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from engine.nnue.model import NNUE

    model = NNUE()
    state = torch.load(str(path), map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()
    return model


def _valid_board(fen: str) -> chess.Board | None:
    """An AtomicBoard, or None for an unparseable FEN or a missing king."""
    if not isinstance(fen, str) or not fen.strip():
        return None
    try:
        board = chess.variant.AtomicBoard(fen)
    except (ValueError, TypeError):
        return None
    if board.king(chess.WHITE) is None or board.king(chess.BLACK) is None:
        return None
    return board


def extract_accumulators(
    model, fens: Iterable[str]
) -> tuple[np.ndarray, np.ndarray]:
    """Feature-transformer accumulators for the side to move and the opponent.

    Returns two ``(n, hl)`` float32 arrays in the order of the usable FENs.
    Positions with an invalid FEN or a missing king are skipped; if none are
    usable a ``ValueError`` is raised rather than returning an ambiguous empty
    pair.
    """
    torch = _import_torch()
    from engine.nnue.features import active_features

    if not hasattr(model, "ft") or not hasattr(model, "ft_bias"):
        raise TypeError("extract_accumulators: model has no ft / ft_bias")
    weight = model.ft.weight
    bias = model.ft_bias
    hl = int(bias.shape[0])
    device = weight.device

    stm_rows: list[np.ndarray] = []
    nstm_rows: list[np.ndarray] = []
    with torch.no_grad():
        for fen in fens:
            board = _valid_board(fen)
            if board is None:
                continue
            stm = active_features(board, board.turn)
            nstm = active_features(board, not board.turn)
            stm_idx = torch.as_tensor(stm, dtype=torch.long, device=device)
            nstm_idx = torch.as_tensor(nstm, dtype=torch.long, device=device)
            acc_stm = weight[stm_idx].sum(dim=0) + bias
            acc_nstm = weight[nstm_idx].sum(dim=0) + bias
            stm_rows.append(
                acc_stm.detach().cpu().numpy().astype(np.float32, copy=False)
            )
            nstm_rows.append(
                acc_nstm.detach().cpu().numpy().astype(np.float32, copy=False)
            )

    if not stm_rows:
        raise ValueError(
            "extract_accumulators: empty input or no usable positions "
            "(invalid FEN or missing king)"
        )
    return np.stack(stm_rows), np.stack(nstm_rows)


# -- probes ----------------------------------------------------------------


def _as_xy(X, y) -> tuple[np.ndarray, np.ndarray]:
    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y)
    if X.ndim != 2:
        raise ValueError("expected X to be 2-D (n_samples, n_features)")
    if y.ndim == 2 and y.shape[1] == 1:
        y = y[:, 0]
    if y.ndim != 1:
        raise ValueError("expected y to be 1-D")
    if X.shape[0] != y.shape[0]:
        raise ValueError("X and y have different row counts")
    if X.shape[0] == 0:
        raise ValueError("empty input: no samples to fit or evaluate")
    return X, y


def fit_probe(X, y, *, l2: float = 1.0) -> tuple[np.ndarray, float]:
    """Ridge least squares on ±1 targets, with an intercept.

    The two classes are ordered with ``numpy.unique``: the larger label is the
    positive class. Features are standardised for the solve and the weight is
    divided back out, so the returned ``(w, b)`` is in the original accumulator
    coordinates. ``l2`` is an absolute ridge penalty on the standardised
    features; ``l2=1.0`` is the default used by the report.
    """
    X, y = _as_xy(X, y)
    if X.shape[1] == 0:
        raise ValueError("empty input: X has no features")
    classes = np.unique(y)
    if classes.size != 2:
        raise ValueError(
            f"fit_probe: expected exactly two classes, got {classes.size}"
        )

    target = np.where(y == classes[1], 1.0, -1.0)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-12] = 1.0
    Xs = (X - mean) / std
    centred = target - target.mean()

    gram = Xs.T @ Xs
    gram.flat[:: gram.shape[0] + 1] += float(l2)
    w_scaled = np.linalg.solve(gram, Xs.T @ centred)
    w = w_scaled / std
    b = float(target.mean() - mean @ w)
    return w.astype(np.float32), b


def _auc(scores: np.ndarray, positive: np.ndarray) -> float | None:
    """Rank (Mann-Whitney) AUC with average ranks for ties."""
    positive = np.asarray(positive, dtype=bool)
    n_pos = int(positive.sum())
    n_neg = int(positive.size - n_pos)
    if n_pos == 0 or n_neg == 0:
        return None

    order = np.argsort(scores, kind="mergesort")
    ordered = scores[order]
    ranks = np.empty(scores.size, dtype=np.float64)
    i = 0
    while i < ordered.size:
        j = i + 1
        while j < ordered.size and ordered[j] == ordered[i]:
            j += 1
        ranks[order[i:j]] = ((i + 1) + j) / 2.0
        i = j
    rank_sum = float(ranks[positive].sum())
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def evaluate_probe(w, b, X, y) -> dict[str, Any]:
    """Accuracy, AUC and majority baseline for a binary probe.

    The positive class is ``numpy.unique(y)[-1]``, matching :func:`fit_probe`.
    A one-class validation set is allowed (AUC is then ``None``); use
    :func:`evaluate_multiclass` for one-vs-rest reporting.
    """
    X, y = _as_xy(X, y)
    w = np.asarray(w, dtype=np.float64).reshape(-1)
    if w.shape[0] != X.shape[1]:
        raise ValueError("evaluate_probe: w and X have different feature counts")

    classes = np.unique(y)
    scores = X @ w + float(b)
    pred = np.where(scores >= 0.0, classes[-1], classes[0])
    accuracy = float(np.mean(pred == y))
    baseline = float(np.max(np.unique(y, return_counts=True)[1]) / y.size)
    auc = _auc(scores, y == classes[-1]) if classes.size == 2 else None
    return {
        "accuracy": accuracy,
        "auc": auc,
        "baseline": baseline,
        "n": int(y.size),
    }


def fit_multiclass_probe(
    X, y, *, l2: float = 1.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One-vs-rest ridge probes: returns ``(W, b, classes)``.

    ``W`` is ``(n_classes, n_features)`` and ``b`` is ``(n_classes,)``.
    """
    X, y = _as_xy(X, y)
    classes = np.unique(y)
    if classes.size < 2:
        raise ValueError("fit_multiclass_probe: need at least two classes")
    weights: list[np.ndarray] = []
    biases: list[float] = []
    for label in classes:
        w, b = fit_probe(X, (y == label).astype(np.int8), l2=l2)
        weights.append(w)
        biases.append(b)
    return np.stack(weights), np.asarray(biases), classes


def evaluate_multiclass(W, b, classes, X, y) -> dict[str, Any]:
    """Macro accuracy (mean per-class recall), macro AUC, overall and baseline."""
    X, y = _as_xy(X, y)
    W = np.asarray(W, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64).reshape(-1)
    classes = np.asarray(classes)
    if W.shape[0] != b.shape[0] or W.shape[0] != classes.shape[0]:
        raise ValueError("evaluate_multiclass: W, b and classes disagree")
    if W.shape[1] != X.shape[1]:
        raise ValueError("evaluate_multiclass: W and X disagree")

    scores = X @ W.T + b
    pred = classes[np.argmax(scores, axis=1)]
    overall = float(np.mean(pred == y))
    recalls = [
        float(np.mean(pred[y == label] == label)) for label in np.unique(y)
    ]
    macro = float(np.mean(recalls))
    aucs = [
        _auc(scores[:, index], y == label)
        for index, label in enumerate(classes)
    ]
    aucs = [value for value in aucs if value is not None]
    macro_auc = float(np.mean(aucs)) if aucs else None
    counts = np.unique(y, return_counts=True)[1]
    baseline = float(counts.max() / y.size)
    return {
        "accuracy": macro,
        "overall": overall,
        "baseline": baseline,
        "auc": macro_auc,
        "n": int(y.size),
    }


# -- steering --------------------------------------------------------------


def _is_torch_module(model) -> bool:
    try:
        torch = _import_torch()
    except ImportError:
        return False
    return isinstance(model, torch.nn.Module)


def _qat(x, model, torch):
    if not getattr(model, "qat", False):
        return x
    return torch.round(x * _QA) / _QA


def _torch_head_eval(model, acc_stm: np.ndarray, acc_nstm: np.ndarray) -> float:
    """Replicate `NNUE.forward` after the feature transformer."""
    torch = _import_torch()
    with torch.no_grad():
        stm = torch.as_tensor(acc_stm, dtype=torch.float32).reshape(1, -1)
        nstm = torch.as_tensor(acc_nstm, dtype=torch.float32).reshape(1, -1)
        x = torch.clamp(torch.cat([stm, nstm], dim=1), 0.0, 1.0)
        x = _qat(x, model, torch)
        x = torch.clamp(model.l1(x), 0.0, 1.0)
        x = _qat(x, model, torch)
        x = torch.clamp(model.l2(x), 0.0, 1.0)
        x = _qat(x, model, torch)
        return float(model.out(x).item())


def _np_values(value) -> np.ndarray:
    if hasattr(value, "detach"):
        value = value.detach().cpu().numpy()
    return np.asarray(value, dtype=np.float64)


def _numpy_head_eval(model, acc_stm: np.ndarray, acc_nstm: np.ndarray) -> float:
    """Dense-head fallback for a fake head whose layers are NumPy arrays."""
    x = np.clip(np.concatenate([acc_stm, acc_nstm]), 0.0, 1.0)
    for name in ("l1", "l2"):
        layer = getattr(model, name)
        x = np.clip(_np_values(layer.weight) @ x + _np_values(layer.bias), 0.0, 1.0)
    out = model.out
    raw = _np_values(out.weight) @ x + _np_values(out.bias)
    return float(np.asarray(raw).reshape(-1)[0])


def steer_eval(model, acc_stm, acc_nstm, direction, alpha) -> float:
    """Evaluate a dense head after moving the STM accumulator along `direction`.

    ``direction`` is normalised first, then ``alpha`` units are added to the STM
    accumulator. The opponent half is unchanged. A torch NNUE runs its real
    clipped-ReLU / QAT head; a callable ``model(acc_stm, acc_nstm)`` and a fake
    head with ``l1``/``l2``/``out`` layers are accepted so the behaviour can be
    tested without torch.
    """
    stm = np.asarray(acc_stm, dtype=np.float64).reshape(-1)
    nstm = np.asarray(acc_nstm, dtype=np.float64).reshape(-1)
    direction = np.asarray(direction, dtype=np.float64).reshape(-1)
    if stm.shape != nstm.shape or stm.shape != direction.shape:
        raise ValueError(
            "steer_eval: acc_stm, acc_nstm and direction must have one shape"
        )

    norm = float(np.linalg.norm(direction))
    if norm > 0.0:
        direction = direction / norm
    steered = stm + float(alpha) * direction

    if _is_torch_module(model):
        return _torch_head_eval(model, steered, nstm)
    if callable(model) and not hasattr(model, "l1"):
        return float(model(steered, nstm))
    return _numpy_head_eval(model, steered, nstm)


# -- data sampling and labels ----------------------------------------------


def _fen_hash(fen: str) -> str:
    return hashlib.sha1(fen.encode("utf-8")).hexdigest()


def _load_samples(db_path: Path, limit: int) -> list[tuple[str, int | None]]:
    """Sample unique FENs from `plies`, topped up from `positions`.

    Sampling is deterministic: every candidate is sorted by SHA-1(FEN) and the
    first `limit` are kept. The database is opened read-only.
    """
    path = Path(db_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"database not found: {path}")
    db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        samples: list[tuple[str, int | None]] = []
        seen: set[str] = set()
        for fen, ply in db.execute("SELECT fen, ply FROM plies"):
            if fen in seen:
                continue
            seen.add(fen)
            samples.append((fen, int(ply)))
        if len(samples) < limit:
            for (fen,) in db.execute("SELECT fen FROM positions"):
                if fen in seen:
                    continue
                seen.add(fen)
                samples.append((fen, None))
    finally:
        db.close()

    samples.sort(key=lambda item: _fen_hash(item[0]))
    return samples[: max(0, int(limit))]


def _material_bucket(value: float) -> str:
    if value <= -200:
        return "behind"
    if value >= 200:
        return "ahead"
    return "level"


def _king_distance_bucket(value: int) -> str:
    """0 = adjacent, 1 = two squares, 2+ = three or more.

    `concepts.king_distance` folds Chebyshev distance 1 (adjacent) to 0, so the
    bands are read from its value rather than a fresh distance calculation.
    """
    if value <= 0:
        return "0"
    if value <= 2:
        return "1"
    return "2+"


def _prepare(
    samples: Sequence[tuple[str, int | None]],
) -> tuple[list[tuple[str, chess.Board, Any]], int]:
    records: list[tuple[str, chess.Board, Any]] = []
    skipped = 0
    for fen, ply in samples:
        board = _valid_board(fen)
        if board is None:
            skipped += 1
            continue
        try:
            vector = concepts.concept_vector(board, ply)
        except Exception:  # noqa: BLE001 - one bad position must not abort
            skipped += 1
            continue
        records.append((fen, board, vector))
    return records, skipped


def _split_mask(fens: Sequence[str]) -> np.ndarray:
    """Deterministic 20% validation split by SHA-1(FEN)."""
    mask = np.asarray(
        [int(_fen_hash(fen)[:8], 16) % 5 == 0 for fen in fens], dtype=bool
    )
    if mask.size and (mask.sum() == 0 or (~mask).sum() == 0):
        mask = np.zeros(mask.size, dtype=bool)
        mask[int(0.8 * mask.size):] = True
    return mask


def _binary_result(
    X: np.ndarray,
    y: np.ndarray,
    val: np.ndarray,
    *,
    concept: str,
    half: str,
    l2: float,
) -> tuple[ProbeResult, np.ndarray, float]:
    train = ~val
    y_train = y[train]
    if np.unique(y_train).size < 2:
        w = np.zeros(X.shape[1], dtype=np.float32)
        b = 0.0
    else:
        w, b = fit_probe(X[train], y_train, l2=l2)
    metrics = evaluate_probe(w, b, X[val], y[val])
    result = ProbeResult(
        concept=concept,
        half=half,
        accuracy=float(metrics["accuracy"]),
        baseline=float(metrics["baseline"]),
        auc=metrics["auc"],
        n_train=int(train.sum()),
        n_val=int(val.sum()),
    )
    return result, w, b


def _multiclass_result(
    X: np.ndarray,
    y: np.ndarray,
    val: np.ndarray,
    *,
    concept: str,
    half: str,
    l2: float,
) -> ProbeResult:
    train = ~val
    y_train = y[train]
    if np.unique(y_train).size < 2:
        metrics = {
            "accuracy": 0.0,
            "baseline": float(
                np.max(np.unique(y[val], return_counts=True)[1]) / val.sum()
            ),
            "auc": None,
        }
    else:
        W, b, classes = fit_multiclass_probe(X[train], y_train, l2=l2)
        metrics = evaluate_multiclass(W, b, classes, X[val], y[val])
    return ProbeResult(
        concept=concept,
        half=half,
        accuracy=float(metrics["accuracy"]),
        baseline=float(metrics["baseline"]),
        auc=metrics["auc"],
        n_train=int(train.sum()),
        n_val=int(val.sum()),
    )


# -- report ----------------------------------------------------------------


def _probe_table(results: Sequence[ProbeResult]) -> str:
    lines = [
        "| concept | half | n train | n val | accuracy | baseline | gap | AUC |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for item in results:
        auc = "n/a" if item.auc is None else f"{item.auc:.3f}"
        lines.append(
            f"| {item.concept} | {item.half} | {item.n_train} | {item.n_val} | "
            f"{item.accuracy:.3f} | {item.baseline:.3f} | {item.gap:+.3f} | "
            f"{auc} |"
        )
    return "\n".join(lines)


def _steering_table(rows: Sequence[dict[str, Any]]) -> str:
    lines = [
        "| alpha | mean delta eval (+) | mean delta eval (-) | share delta+ < 0 | "
        "share delta- > 0 | sign |",
        "|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['alpha']:.3f} | {row['mean_plus']:+.4f} | "
            f"{row['mean_minus']:+.4f} | {row['share_plus_neg']:.2f} | "
            f"{row['share_minus_pos']:.2f} | {row['sign']} |"
        )
    return "\n".join(lines)


def _counts_table(labels: dict[str, np.ndarray]) -> str:
    lines = ["| concept | label | n | share |", "|---|---|---:|---:|"]
    for concept, values in labels.items():
        unique, counts = np.unique(values, return_counts=True)
        total = int(values.size)
        for label, count in zip(unique, counts):
            lines.append(
                f"| {concept} | {label} | {int(count)} | {int(count) / total:.3f} |"
            )
    return "\n".join(lines)


def _render_report(
    *,
    model_path: Path,
    db_path: Path,
    limit: int,
    n_used: int,
    skipped: int,
    l2: float,
    results: Sequence[ProbeResult],
    steering: Sequence[dict[str, Any]],
    label_counts: dict[str, np.ndarray],
    steering_n: int,
) -> str:
    return "\n".join(
        [
            "# NNUE concept probes",
            "",
            "Status: exploratory. Probe directions show **decodability**, not "
            "that the net uses a concept the way a human does.",
            "",
            "## Provenance",
            "",
            f"- Model: `{model_path}` (read-only; no model was trained or written).",
            f"- Positions: `{db_path}` (read-only), sampled deterministically by "
            f"SHA-1(FEN). Requested {limit}, used {n_used}, skipped {skipped} "
            "(invalid FEN or missing king).",
            "- Features: the per-perspective feature-transformer accumulator "
            "`sum(ft.weight[active]) + ft_bias`, exactly the pre-head state of "
            "`NNUE.forward`.",
            f"- Probe: ridge least squares on ±1 targets (binary) and one-vs-rest "
            f"(multiclass), l2={l2:g}; deterministic 80/20 validation split by "
            "SHA-1(FEN).",
            f"- Steering: STM accumulator moved along the fuse-probe direction, "
            f"dense head re-run on {steering_n} held-out positions.",
            "",
            "## Labels",
            "",
            "- `fuse`: `fuse_units > 0` (binary).",
            "- `material`: behind / level / ahead at ±200cp.",
            "- `phase`: opening / middlegame / endgame.",
            "- `king_distance`: 0 = adjacent kings, 1 = two squares, 2+ = three "
            "or more. `concepts.king_distance` folds Chebyshev distance 1 to 0, "
            "so the band is read from that value.",
            "",
            _counts_table(label_counts),
            "",
            "## Probe results",
            "",
            "Binary concepts report accuracy and AUC. Multiclass concepts "
            "(`material`, `phase`, `king_distance`) report macro accuracy (mean "
            "per-class recall) and macro one-vs-rest AUC; their baseline is the "
            "majority class. `gap` is accuracy minus baseline.",
            "",
            "The labels have their natural prevalence in this account's games, "
            "so a rare concept can leave thresholded accuracy at the majority "
            "baseline even when the ranking is informative. For `fuse` (about "
            "8% positive here), read AUC first: it is the discrimination measure "
            "that does not collapse to the majority class. For multiclass rows, "
            "macro recall can sit below the majority baseline when one class "
            "dominates even though the one-vs-rest AUCs are above chance.",
            "",
            _probe_table(results),
            "",
            "## Causal steering (exploratory)",
            "",
            "For the `fuse` probe on the STM half, add/subtract `alpha * w/||w||` "
            "to `acc_stm` and re-run the dense head. Deltas are in the model's "
            "raw output units; multiply by 400 to read approximate centipawns. "
            "The expected direction is that more fuse does **not** improve the "
            "mover's eval, so `delta+` should be negative and `delta-` positive. "
            "A small or opposite-signed mean is reported as measured; it is not "
            "evidence of a causal circuit either way.",
            "",
            _steering_table(steering),
            "",
            "## Caveat: decodability is not causality",
            "",
            "A linear probe can decode a concept from the accumulator even if the "
            "net's own evaluation does not depend on that concept in the same way "
            "a human would. The steering result is a perturbation test: it shows "
            "that a direction which predicts `fuse` also moves the dense head. It "
            "does **not** prove that the net represents fuses as a circuit, that "
            "the direction is monosemantic, or that removing it would remove the "
            "concept. The probe is trained on the side to move's own concept "
            "labels, over positions from this account's games, so it inherits "
            "their selection bias. Negative or ambiguous results are reported "
            "as such rather than tuned away.",
            "",
        ]
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.probe",
        description="Fit linear probes for atomic concepts on the NNUE "
        "accumulator and run an exploratory steering test.",
    )
    parser.add_argument(
        "--fit", action="store_true", help="fit probes and write the report"
    )
    parser.add_argument(
        "--limit", type=int, default=2000, help="number of sampled positions"
    )
    parser.add_argument(
        "--out", type=Path, default=_DEFAULT_OUT, help="markdown report path"
    )
    parser.add_argument(
        "--model", type=Path, default=_DEFAULT_MODEL, help="NNUE checkpoint"
    )
    parser.add_argument(
        "--db", type=Path, default=config.DATA / "trainer.sqlite",
        help="trainer SQLite store (read-only)",
    )
    parser.add_argument("--l2", type=float, default=1.0, help="ridge penalty")
    parser.add_argument(
        "--steer-alpha",
        type=float,
        nargs="+",
        default=[0.05, 0.1, 0.2],
        help="steering magnitudes in raw accumulator units",
    )
    parser.add_argument(
        "--steer-sample",
        type=int,
        default=200,
        help="held-out positions used for the steering test",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.fit:
        parser.error("--fit is required")

    try:
        model = _load_model(args.model)
    except Exception as exc:  # noqa: BLE001 - surface a clear blocker
        print(
            f"probe: cannot load NNUE model {args.model}: {exc}",
            file=sys.stderr,
        )
        return 2

    try:
        samples = _load_samples(args.db, args.limit)
    except Exception as exc:  # noqa: BLE001
        print(f"probe: cannot read positions from {args.db}: {exc}", file=sys.stderr)
        return 2
    if not samples:
        print(f"probe: no positions found in {args.db}", file=sys.stderr)
        return 2

    records, skipped = _prepare(samples)
    if not records:
        print(
            "probe: no usable positions (invalid FEN or missing king)",
            file=sys.stderr,
        )
        return 2

    fens = [fen for fen, _board_obj, _vector in records]
    try:
        X_stm, X_nstm = extract_accumulators(model, fens)
    except Exception as exc:  # noqa: BLE001
        print(f"probe: could not extract accumulators: {exc}", file=sys.stderr)
        return 2
    if X_stm.shape[0] != len(records):
        print(
            "probe: accumulator extraction lost positions after filtering",
            file=sys.stderr,
        )
        return 2

    fuse = np.asarray(
        [1 if vector.fuse_units > 0 else 0 for _fn, _b, vector in records],
        dtype=np.int8,
    )
    material = np.asarray(
        [_material_bucket(vector.material) for _fn, _b, vector in records]
    )
    phase = np.asarray([vector.phase for _fn, _b, vector in records])
    king_distance = np.asarray(
        [_king_distance_bucket(vector.king_distance) for _fn, _b, vector in records]
    )

    arrays = {
        "stm": X_stm,
        "nstm": X_nstm,
        "both": np.concatenate([X_stm, X_nstm], axis=1),
    }
    val = _split_mask(fens)
    if not val.any() or (~val).all():
        print("probe: validation split is empty", file=sys.stderr)
        return 2

    results: list[ProbeResult] = []
    fuse_stm_w: np.ndarray | None = None
    for half, X in arrays.items():
        result, w, _b = _binary_result(
            X, fuse, val, concept="fuse", half=half, l2=args.l2
        )
        results.append(result)
        if half == "stm":
            fuse_stm_w = w
        for concept, labels in (
            ("material", material),
            ("phase", phase),
            ("king_distance", king_distance),
        ):
            results.append(
                _multiclass_result(
                    X, labels, val, concept=concept, half=half, l2=args.l2
                )
            )

    steering: list[dict[str, Any]] = []
    held_out = np.flatnonzero(val)[: max(0, int(args.steer_sample))]
    if fuse_stm_w is not None and held_out.size:
        zero = np.zeros_like(fuse_stm_w)
        bases = [
            steer_eval(model, X_stm[i], X_nstm[i], zero, 0.0) for i in held_out
        ]
        for alpha in args.steer_alpha:
            plus: list[float] = []
            minus: list[float] = []
            for base, i in zip(bases, held_out):
                plus.append(
                    steer_eval(model, X_stm[i], X_nstm[i], fuse_stm_w, alpha)
                    - base
                )
                minus.append(
                    steer_eval(model, X_stm[i], X_nstm[i], fuse_stm_w, -alpha)
                    - base
                )
            mean_plus = float(np.mean(plus))
            mean_minus = float(np.mean(minus))
            consistent = mean_plus <= 0.0 and mean_minus >= 0.0
            steering.append(
                {
                    "alpha": float(alpha),
                    "mean_plus": mean_plus,
                    "mean_minus": mean_minus,
                    "share_plus_neg": float(np.mean(np.asarray(plus) < 0.0)),
                    "share_minus_pos": float(np.mean(np.asarray(minus) > 0.0)),
                    "sign": "consistent" if consistent else "mixed/opposite",
                }
            )

    label_counts = {
        "fuse": fuse,
        "material": material,
        "phase": phase,
        "king_distance": king_distance,
    }
    text = _render_report(
        model_path=args.model,
        db_path=args.db,
        limit=args.limit,
        n_used=len(records),
        skipped=skipped,
        l2=args.l2,
        results=results,
        steering=steering,
        label_counts=label_counts,
        steering_n=int(held_out.size),
    )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(
        f"probe: wrote {out} ({len(records)} positions, {skipped} skipped, "
        f"{len(steering)} steering settings)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
