"""Inverse reinforcement learning of move choice over atomic concepts.

This is the policy-weight view of `docs/explainability-research.md` 7.1. A
player's moves are treated as draws from a conditional logit over the **legal
choice set**:

    P(move | position) = softmax(theta . x(move))

where ``x(move)`` is the atomic concept signature of the position *after* the
candidate move, from the mover's point of view. Fitting ``theta`` by maximum
likelihood gives the player's revealed preferences: how much move choice is
attracted to material, to removing fuses from their own king ring, to activity,
and so on. The same model fitted on the engine's own ``best_uci`` gives the
engine's weights over the identical features, and the difference between the
two is the useful table.

What this is **not**: a utility function, and not a causal claim. The
coefficients are associations under the engine's choice set in the positions
the account actually reached. Correlated features (material and activity, say)
split credit arbitrarily, and position difficulty is not in the model. Read a
large difference as a hypothesis about habit, not as proof that changing the
weight would change the results.

The feature set is deliberately small and cheap. ``latent_after`` is omitted:
`concepts.latent_fuses` scans every enemy reply and costs ~8-40 ms per candidate
here, which puts a 1,000-position choice-set pass above the 60 s budget. The
other after-state concepts cost ~2 ms per candidate and take about 30-60 ms per
position. All concept values come from `trainer.concepts`; nothing here starts
an engine or writes to `positions`.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import chess
import chess.variant
import numpy as np

from lab import config

from . import concepts, store

#: Feature names, in coefficient order. Everything is computed after the
#: candidate move, from the mover's perspective, except the binary move tags.
FEATURES: tuple[str, ...] = (
    "material_delta",
    "blast_see",
    "fuse_after",
    "intruders_after",
    "fuse_pressure_after",
    "activity_after",
    "king_distance",
    "capture",
    "check",
    "castle",
    "promotion",
    "phase_opening",
    "phase_middlegame",
    "phase_endgame",
)

PHASE_CATEGORIES: tuple[str, ...] = ("opening", "middlegame", "endgame")

#: ``blast_see`` in pawns, clipped so a king explosion (1000 pawns) does not
#: dominate the standard deviation. Only the clipped value enters the model.
BLAST_CLIP: float = 30.0

DEFAULT_REPORT: Path = config.ROOT / "overnight" / "reports" / "policy.md"

#: Human-readable feature descriptions for the report.
LABELS: dict[str, str] = {
    "material_delta": "material swing of the move (pawns)",
    "blast_see": "explosion-aware static exchange (pawns, clipped)",
    "fuse_after": "own king-ring fuses left after the move",
    "intruders_after": "enemy units on your king ring after the move",
    "fuse_pressure_after": "enemy ring units you can capture after the move",
    "activity_after": "captures + checks available after the move (/10)",
    "king_distance": "king distance after the move",
    "capture": "the move is a capture",
    "check": "the move gives check",
    "castle": "the move castles",
    "promotion": "the move promotes",
    "phase_opening": "after-position is in the opening",
    "phase_middlegame": "after-position is in the middlegame",
    "phase_endgame": "after-position is in the endgame",
}

#: Features whose sign is a danger direction: more is worse for the mover.
DANGER_FEATURES = frozenset(
    {"fuse_after", "intruders_after", "king_distance"}
)


@dataclass
class PolicyFit:
    """One fitted conditional-logit policy.

    ``theta`` lives on the standardised feature scale: add ``mean`` and multiply
    by ``std`` to read an effect on the raw feature. ``metrics`` holds held-out
    log-loss/top-1, the per-coefficient standard errors and the fit provenance.
    """

    features: list[str]
    theta: np.ndarray
    mean: np.ndarray
    std: np.ndarray
    metrics: dict[str, Any] = field(default_factory=dict)


# -- features --------------------------------------------------------------


def features_for_move(
    board: chess.Board,
    move: chess.Move,
    perspective: chess.Color,
    ply: int | None = None,
) -> dict[str, float]:
    """The concept feature vector for one candidate move.

    ``board`` is the position *before* the move and is never mutated.
    ``perspective`` is the player choosing; usually ``board.turn``, but passing
    it explicitly keeps the player's viewpoint after the push. The expensive
    ``concepts.latent_fuses`` term is deliberately absent (see module docstring).
    """
    before_material = concepts.material(board, perspective)
    after = board.copy(stack=False)
    after.push(move)

    phase = concepts.phase(after, ply)
    phase_one_hot = {
        f"phase_{name}": 1.0 if phase == name else 0.0
        for name in PHASE_CATEGORIES
    }
    blast = max(-BLAST_CLIP, min(BLAST_CLIP, concepts.blast_see(board, move) / 100.0))

    features = {
        "material_delta": (concepts.material(after, perspective) - before_material)
        / 100.0,
        "blast_see": blast,
        "fuse_after": float(len(concepts.fuses(after, perspective))),
        "intruders_after": float(len(concepts.intruders(after, perspective))),
        "fuse_pressure_after": float(concepts.fuse_pressure(after, perspective)),
        "activity_after": concepts.activity(after, perspective) / 10.0,
        "king_distance": float(concepts.king_distance(after, perspective)),
        "capture": 1.0 if board.is_capture(move) else 0.0,
        "check": 1.0 if after.is_check() else 0.0,
        "castle": 1.0 if board.is_castling(move) else 0.0,
        "promotion": 1.0 if move.promotion is not None else 0.0,
    }
    features.update(phase_one_hot)
    return {name: float(features[name]) for name in FEATURES}


# -- dataset ---------------------------------------------------------------

_QUERY = """
SELECT p.game_id, p.ply, p.fen, p.uci, p.best_uci
FROM plies p
JOIN games g ON g.id = p.game_id
WHERE p.mover = g.my_color AND g.account = ?
ORDER BY p.game_id, p.ply
"""


def _default_account(db) -> str | None:
    row = db.execute(
        "SELECT account, COUNT(*) AS n FROM games GROUP BY account "
        "ORDER BY n DESC LIMIT 1"
    ).fetchone()
    return row["account"] if row else None


def build_dataset(
    db,
    account: str,
    *,
    limit: int | None = None,
    progress: bool = True,
) -> list[dict[str, Any]]:
    """Choice sets for the account's analysed moves.

    One dict per usable position: the legal moves, their feature matrix, the
    index of the played move and (when it is legal and stored) the index of the
    engine-best move. Positions with fewer than two legal moves are skipped -
    a one-element choice set carries no revealed preference. ``limit`` caps the
    number of positions, not the number of plies scanned.
    """
    rows = db.execute(_QUERY, (account,)).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        if limit is not None and len(out) >= limit:
            break
        try:
            board = chess.variant.AtomicBoard(row["fen"])
        except ValueError:
            continue
        moves = list(board.legal_moves)
        if len(moves) < 2:
            continue
        ucis = [move.uci() for move in moves]
        if row["uci"] not in ucis:
            continue
        played = ucis.index(row["uci"])
        best = ucis.index(row["best_uci"]) if row["best_uci"] in ucis else None

        vectors = [
            features_for_move(board, move, board.turn, row["ply"]) for move in moves
        ]
        X = np.asarray(
            [[vector[name] for name in FEATURES] for vector in vectors], dtype=float
        )
        out.append(
            {
                "game_id": row["game_id"],
                "ply": row["ply"],
                "fen": row["fen"],
                "ucis": ucis,
                "features": list(FEATURES),
                "X": X,
                "played": played,
                "best": best,
            }
        )
        if progress and len(out) % 500 == 0:
            print(f"policy: {len(out)} positions built", file=sys.stderr, flush=True)
    return out


# -- fitting ---------------------------------------------------------------


def standardize(X: np.ndarray, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    """Standardise a feature matrix with a stored scaler (inverse of the fit)."""
    return (np.asarray(X, dtype=float) - mean) / std


def _valid_rows(rows: Sequence[dict[str, Any]], target: str) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        X = np.asarray(row["X"], dtype=float)
        if X.ndim != 2 or X.shape[0] < 2:
            continue
        index = row.get(target)
        if index is None or not 0 <= int(index) < X.shape[0]:
            continue
        out.append(row)
    return out


def _scaler(
    rows: Sequence[dict[str, Any]], n_features: int
) -> tuple[np.ndarray, np.ndarray]:
    stacked = np.vstack([np.asarray(row["X"], dtype=float) for row in rows])
    mean = stacked.mean(axis=0)
    std = stacked.std(axis=0)
    std = np.where(std < 1e-12, 1.0, std)
    return mean, std


def _pad(
    rows: Sequence[dict[str, Any]],
    target: str,
    mean: np.ndarray,
    std: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(rows)
    width = max(len(row["X"]) for row in rows)
    n_features = mean.size
    X = np.zeros((n, width, n_features), dtype=float)
    mask = np.zeros((n, width), dtype=bool)
    y = np.zeros(n, dtype=int)
    for i, row in enumerate(rows):
        values = standardize(np.asarray(row["X"], dtype=float), mean, std)
        k = values.shape[0]
        X[i, :k] = values
        mask[i, :k] = True
        y[i] = int(row[target])
    return X, y, mask


def _log_softmax(logits: np.ndarray) -> np.ndarray:
    """Row-wise log-softmax that is finite for finite logits and -inf for -inf."""
    shifted = logits - logits.max(axis=1, keepdims=True)
    log_norm = np.log(np.exp(shifted).sum(axis=1, keepdims=True))
    return shifted - log_norm


def softmax(logits: np.ndarray) -> np.ndarray:
    """Numerically stable row-wise softmax; large logits cannot overflow."""
    return np.exp(_log_softmax(np.asarray(logits, dtype=float)))


def _with_mask(logits: np.ndarray, mask: np.ndarray) -> np.ndarray:
    out = np.array(logits, dtype=float, copy=True)
    out[~mask] = -np.inf
    return out


def _metrics(
    X: np.ndarray, y: np.ndarray, mask: np.ndarray, theta: np.ndarray
) -> dict[str, float]:
    logits = _with_mask(X @ theta, mask)
    log_probs = _log_softmax(logits)
    losses = -log_probs[np.arange(y.size), y]
    predicted = np.argmax(logits, axis=1)
    return {
        "log_loss": float(np.mean(losses)) if y.size else float("nan"),
        "top1": float(np.mean(predicted == y)) if y.size else float("nan"),
    }


def _stderr(
    X: np.ndarray, mask: np.ndarray, theta: np.ndarray, l2: float
) -> list[float]:
    """Simple standard errors from the conditional-logit Hessian."""
    n = X.shape[0]
    if n == 0:
        return []
    logits = _with_mask(X @ theta, mask)
    probs = np.exp(_log_softmax(logits))
    probs[~mask] = 0.0
    # H = mean_i [ X_i^T (diag(p) - p p^T) X_i ] + (l2/n) I
    weighted = np.einsum("ncf,nc,ncg->fg", X, probs, X)
    xtp = np.einsum("ncf,nc->nf", X, probs)
    outer = np.einsum("nf,ng->fg", xtp, xtp)
    hessian = (weighted - outer) / n + (l2 / n) * np.eye(X.shape[2])
    covariance = np.linalg.pinv(hessian)
    variance = np.clip(np.diag(covariance), 0.0, None)
    return [float(np.sqrt(v)) for v in variance]


def fit_conditional_logit(
    rows: Sequence[dict[str, Any]],
    *,
    l2: float = 1.0,
    epochs: int = 200,
    lr: float = 0.05,
    target: str = "played",
    validation_fraction: float = 0.2,
    patience: int = 25,
    seed: int = 0,
) -> PolicyFit:
    """Fit ``P(move) = softmax(theta . x)`` by full-batch gradient descent.

    ``target`` names the row key holding the chosen candidate index: ``played``
    for the player, ``best`` for the engine. The validation split is by game id,
    the scaler is fitted on the training rows only, and early stopping restores
    the epoch with the lowest validation log-loss. Everything is deterministic
    for a given ``seed`` and row order.
    """
    rows = _valid_rows(rows, target)
    if not rows:
        raise ValueError(
            "conditional-logit fit needs at least one position with two or more "
            "legal moves and a valid target"
        )

    features = list(rows[0].get("features", FEATURES))
    n_features = len(features)

    game_ids = sorted({str(row["game_id"]) for row in rows})
    rng = np.random.default_rng(seed)
    order = rng.permutation(len(game_ids))
    n_val = int(round(len(game_ids) * validation_fraction)) if len(game_ids) >= 2 else 0
    n_val = min(max(n_val, 1), len(game_ids) - 1) if len(game_ids) >= 2 else 0
    val_games = {game_ids[i] for i in order[:n_val]}

    train_rows = [row for row in rows if str(row["game_id"]) not in val_games]
    val_rows = [row for row in rows if str(row["game_id"]) in val_games]
    if not train_rows:  # only one game id: fit and validate on the same rows
        train_rows, val_rows = list(rows), []

    mean, std = _scaler(train_rows, n_features)
    X_train, y_train, mask_train = _pad(train_rows, target, mean, std)
    if val_rows:
        X_val, y_val, mask_val = _pad(val_rows, target, mean, std)
    else:
        X_val = y_val = mask_val = None

    theta = np.zeros(n_features, dtype=float)
    best_theta = theta.copy()
    best_loss = float("inf")
    best_epoch = 0
    stale = 0
    n_train = max(1, X_train.shape[0])
    rows_index = np.arange(X_train.shape[0])

    for epoch in range(1, epochs + 1):
        logits = _with_mask(X_train @ theta, mask_train)
        log_probs = _log_softmax(logits)
        probs = np.exp(log_probs)
        diff = probs
        diff[rows_index, y_train] -= 1.0
        diff[~mask_train] = 0.0
        gradient = (
            np.einsum("ncf,nc->f", X_train, diff) / n_train
            + (l2 / n_train) * theta
        )
        theta = theta - lr * gradient

        if X_val is not None:
            val_loss = _metrics(X_val, y_val, mask_val, theta)["log_loss"]
        else:
            val_loss = _metrics(X_train, y_train, mask_train, theta)["log_loss"]
        if val_loss < best_loss - 1e-12:
            best_loss = val_loss
            best_theta = theta.copy()
            best_epoch = epoch
            stale = 0
        else:
            stale += 1
            if stale >= patience:
                break

    train_metrics = _metrics(X_train, y_train, mask_train, best_theta)
    val_metrics = (
        _metrics(X_val, y_val, mask_val, best_theta)
        if X_val is not None
        else train_metrics
    )
    metrics = {
        "target": target,
        "features": features,
        "n_rows": len(rows),
        "n_train": int(X_train.shape[0]),
        "n_val": int(0 if X_val is None else X_val.shape[0]),
        "n_games": len(game_ids),
        "n_val_games": len(val_games),
        "train": train_metrics,
        "val": val_metrics,
        "stderr": _stderr(X_train, mask_train, best_theta, l2),
        "epochs_run": epoch,
        "best_epoch": best_epoch,
        "l2": l2,
        "lr": lr,
        "seed": seed,
    }
    return PolicyFit(
        features=features,
        theta=best_theta,
        mean=mean,
        std=std,
        metrics=metrics,
    )


# -- comparison ------------------------------------------------------------


def compare(personal: PolicyFit, engine: PolicyFit) -> list[dict[str, Any]]:
    """One row per personal feature: personal, engine, and their difference."""
    engine_theta = dict(zip(engine.features, engine.theta))
    stderr = personal.metrics.get("stderr") or []
    se_by_name = dict(zip(personal.features, stderr))
    out = []
    for name, theta in zip(personal.features, personal.theta):
        other = float(engine_theta[name]) if name in engine_theta else float("nan")
        out.append(
            {
                "feature": name,
                "personal": float(theta),
                "engine": other,
                "difference": float(theta - other)
                if name in engine_theta
                else float("nan"),
                "stderr": float(se_by_name[name]) if name in se_by_name else None,
            }
        )
    return out


# -- report ----------------------------------------------------------------


def _md_table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def _fmt(value: float, places: int = 4) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return "n/a"
    return f"{value:+.{places}f}"


def _interpretation(table: Sequence[dict[str, Any]]) -> list[str]:
    labelled = [row for row in table if np.isfinite(row["difference"])]
    by_size = sorted(labelled, key=lambda row: abs(row["difference"]), reverse=True)
    out = []
    for row in by_size[:5]:
        name = row["feature"]
        label = LABELS.get(name, name)
        if abs(row["difference"]) < 1e-6:
            continue
        side = "more" if row["difference"] > 0 else "less"
        out.append(
            f"- **{label}** (`{name}`): you {side} weight it than the engine "
            f"(personal {_fmt(row['personal'])}, engine {_fmt(row['engine'])}, "
            f"difference {_fmt(row['difference'])})."
        )
    if not out:
        out.append("- No finite coefficient differences to interpret.")
    danger = [
        row
        for row in by_size
        if row["feature"] in DANGER_FEATURES and row["difference"] > 1e-6
    ]
    if danger:
        names = ", ".join(f"`{row['feature']}`" for row in danger[:3])
        out.append(
            f"- On danger features ({names}) a **positive** difference means the "
            "player is more attracted than the engine to the unsafe side of the "
            "concept - for fuses, to leaving a capturable unit on their own king "
            "ring."
        )
    return out


def _render_report(
    *,
    account: str,
    rows: Sequence[dict[str, Any]],
    personal: PolicyFit,
    engine: PolicyFit | None,
    table: Sequence[dict[str, Any]],
    db_path: str,
) -> str:
    lines = [
        "# Inverse-RL policy weights (atomic concepts)",
        "",
        "> Revealed preference under the engine's choice set, not a utility "
        "function. Correlated features and position difficulty confound it.",
        "",
        "## What was fitted",
        "",
        f"- **Account**: `{account}` from `{db_path}`.",
        f"- **Positions**: {len(rows)} choice sets, {personal.metrics['n_games']} games; "
        f"{personal.metrics['n_train']} train / {personal.metrics['n_val']} validation "
        "positions, split by game id.",
        "- **Choice set**: every legal move in the stored position, from the mover's view.",
        "- **Model**: conditional logit `P(move | position) = softmax(theta . x)`, "
        "full-batch gradient descent on the mean negative log-likelihood with an "
        f"L2 penalty of {personal.metrics['l2']} (gradient adds "
        f"`l2 / n_train * theta`), lr = {personal.metrics['lr']}, up to "
        f"{personal.metrics['epochs_run']} epochs "
        f"(best epoch {personal.metrics['best_epoch']}).",
        "- **Scaler**: training mean/std per feature; all coefficients below are on "
        "the standardised scale.",
        "- **Omitted feature**: `latent_after`. The full choice-set pass with "
        "`concepts.latent_fuses` costs 8-40 ms per candidate (well over the 60 s / "
        "1,000 positions budget), so it was dropped. Every other after-state "
        "concept and `blast_see` are included.",
        "",
        "## Held-out metrics",
        "",
        "Log-loss is per position (lower is better); top-1 is the share of positions "
        "where the most likely move was the target.",
        "",
    ]
    header = ("model", "split", "n", "log-loss", "top-1")
    metric_rows = []
    for label, fit in (("personal", personal), ("engine", engine)):
        if fit is None:
            continue
        for split in ("train", "val"):
            m = fit.metrics[split]
            n = fit.metrics["n_train"] if split == "train" else fit.metrics["n_val"]
            metric_rows.append(
                (label, split, n, f"{m['log_loss']:.4f}", f"{m['top1']:.4f}")
            )
    lines.append(_md_table(header, metric_rows))
    lines += [
        "",
        "Uniform choice would score `log(C)` and `1/C` on average, where `C` is the "
        "choice-set size; the comparison is only as meaningful as the spread of `C`.",
    ]
    if personal.metrics["best_epoch"] >= personal.metrics["epochs_run"]:
        lines += [
            "",
            "The best validation epoch equalled the epoch cap, so early stopping "
            f"never fired: the coefficients are at the {personal.metrics['epochs_run']}"
            "-epoch limit and are plausibly still moving. A longer run (or a Newton "
            "step) is the obvious next check, not a different conclusion.",
        ]
    lines += [
        "",
        "## Coefficients: your weights vs the engine",
        "",
        "A positive coefficient means the move that raises that feature is more "
        "likely to be chosen. Differences are personal minus engine. The standard "
        "error is the diagonal of the inverse conditional-logit Hessian; it is a "
        "local, non-robust approximation, not a confidence interval.",
        "",
    ]
    if table:
        header = ("feature", "personal", "engine", "difference", "SE (personal)")
        body = [
            (
                f"`{row['feature']}`",
                _fmt(row["personal"]),
                _fmt(row["engine"]),
                _fmt(row["difference"]),
                _fmt(row["stderr"]) if row["stderr"] is not None else "n/a",
            )
            for row in table
        ]
        lines.append(_md_table(header, body))
    else:
        lines.append("_Engine model unavailable; no coefficient comparison._")
    lines += [
        "",
        "The three `phase_*` indicators are nearly constant within a position: only "
        "a move that changes the endgame piece-count threshold can move them. They "
        "are therefore weakly identified and carry large standard errors; read them "
        "as noise, not as a phase preference.",
        "",
        "## Interpretation",
        "",
        *_interpretation(table),
        "",
        "## Caveats",
        "",
        "- This is **revealed preference under the engine's choice set**, not a "
        "utility function. A move is 'preferred' only relative to the other legal "
        "moves in positions the account actually reached.",
        "- **Correlated features** split credit arbitrarily: material, activity and "
        "blast exchange all move together on captures, so their individual "
        "coefficients should not be read as independent causal effects.",
        "- **Position difficulty** is absent from the model. A feature can look "
        "under-weighted simply because it fires in positions where every move is "
        "hard, not because the player ignores it.",
        "- The engine target is the stored `best_uci` at the stored node budget; it "
        "is the engine's opinion, not chess truth.",
        "- The fit is correlational. It describes the moves in this database and "
        "does not prove that changing a weight would change results.",
        "",
    ]
    return "\n".join(lines)


# -- CLI -------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.policy",
        description="Fit conditional-logit policy weights over atomic concepts, "
        "for the player and for the engine's best moves.",
    )
    parser.add_argument(
        "--fit",
        action="store_true",
        help="fit the personal and engine models and write the report",
    )
    parser.add_argument("--limit", type=int, default=None, help="max positions")
    parser.add_argument("--account", default=None, help="Lichess account")
    parser.add_argument("--db", default=None, help="trainer.sqlite path")
    parser.add_argument("--out", default=str(DEFAULT_REPORT), help="report path")
    parser.add_argument("--l2", type=float, default=1.0)
    parser.add_argument("--epochs", type=int, default=200)
    parser.add_argument("--lr", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.fit:
        parser.error("--fit is required")

    db_path = Path(args.db) if args.db else store.DB_PATH
    db = store.connect(Path(args.db) if args.db else None)
    try:
        account = args.account or _default_account(db)
        if not account:
            print("policy: no games in the store", file=sys.stderr)
            return 1
        rows = build_dataset(db, account, limit=args.limit)
    finally:
        db.close()

    if not rows:
        print("policy: no usable positions with at least two legal moves", file=sys.stderr)
        return 1

    personal = fit_conditional_logit(
        rows, l2=args.l2, epochs=args.epochs, lr=args.lr, target="played", seed=args.seed
    )
    engine_rows = [row for row in rows if row.get("best") is not None]
    engine = None
    if engine_rows:
        try:
            engine = fit_conditional_logit(
                engine_rows,
                l2=args.l2,
                epochs=args.epochs,
                lr=args.lr,
                target="best",
                seed=args.seed,
            )
        except ValueError as exc:
            print(f"policy: engine model unavailable: {exc}", file=sys.stderr)

    table = compare(personal, engine) if engine is not None else []
    report = _render_report(
        account=account,
        rows=rows,
        personal=personal,
        engine=engine,
        table=table,
        db_path=str(db_path),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")

    pv = personal.metrics["val"]
    print(
        f"policy: {len(rows)} positions, personal val log-loss "
        f"{pv['log_loss']:.4f}, top-1 {pv['top1']:.4f} -> {out}"
    )
    if engine is not None:
        ev = engine.metrics["val"]
        print(
            f"policy: engine val log-loss {ev['log_loss']:.4f}, "
            f"top-1 {ev['top1']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
