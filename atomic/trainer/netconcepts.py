"""What the atomic net has learned to notice, with and without our words for it.

    python -m trainer.netconcepts      # a minute or two; needs torch

Two experiments on `atomic.nnue` (not on `data/nnue.pt`, which `probe.py` used
and which was a standard-chess net):

**Probes** ask whether a concept we can name is readable from the accumulator.
Any wide enough layer lets a probe read a good deal, because the pieces are all
in there, so each result sits beside the same probe on *random* weights. Only
the difference is something the net learned.

**A sparse autoencoder** goes the other way. It rewrites the accumulator as a
few active features out of many, without being told any chess. Each feature is
then put through three tests before it is shown:

- *stable*: a second run from another seed finds it too;
- *causal*: deleting it changes the evaluation, by more than deleting a random
  direction of the same size;
- *described*: the one input or known concept it follows most closely, or
  "unnamed" when nothing follows it. Unnamed features are the interesting ones,
  and the honest thing to say about them is that they have no name yet.

The autoencoder trains on one half of the games and everything reported is
measured on the other.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import chess
import chess.variant
import numpy as np

from lab import config

from . import fsfnet, store
from .atlas import half_of
from .probe import _auc

PATH = config.DATA / "net_concepts.json"
REPORT = config.ROOT / "overnight" / "reports" / "fsf-probe.md"
VERSION = 1

LATENTS = 1024
ACTIVE = 24
STEPS = 2500
BATCH = 1024
#: Decoder cosine at which two seeds are said to have found the same feature.
SAME = 0.7
#: Correlation at which a known concept is allowed to name a feature.
NAMED = 0.5
SHOW = 60
EXAMPLES = 6
RIDGE = 3000.0

CONCEPT_NAMES = {
    "fuse": "your king has a fuse beside it",
    "pressure": "the enemy king has a fuse beside it",
    "intruder": "an enemy piece is beside your king",
    "shared": "a piece touches both kings",
    "endgame": "it is an endgame",
    "opening": "it is the opening",
    "ahead": "you are ahead in material",
    "behind": "you are behind in material",
    "kings_near": "the kings are close",
}


# -- data ------------------------------------------------------------------


def _rows(db, limit: int | None) -> list[tuple]:
    rows = db.execute(
        "SELECT p.fen, p.game_id, p.ply, c.fuse_before, c.fuse_pressure, c.intruders,"
        " c.shared_fuses, c.concepts_json FROM plies p"
        " LEFT JOIN ply_concepts c ON c.game_id = p.game_id AND c.ply = p.ply"
        " WHERE p.ply >= 6 GROUP BY p.fen"
    ).fetchall()
    rows = [tuple(row) for row in rows]
    if limit and len(rows) > limit:
        pick = np.random.default_rng(0).permutation(len(rows))[:limit]
        rows = [rows[i] for i in sorted(pick)]
    return rows


def _labels(row: tuple) -> dict[str, bool] | None:
    if row[7] is None:
        return None
    before = json.loads(row[7]).get("before") or {}
    material = before.get("material", 0)
    return {
        "fuse": row[3] > 0, "pressure": row[4] > 0, "intruder": row[5] > 0,
        "shared": row[6] > 0, "endgame": before.get("phase") == "endgame",
        "opening": before.get("phase") == "opening",
        "ahead": material >= 200, "behind": material <= -200,
        "kings_near": before.get("king_distance", 9) <= 2,
    }


def _boards(rows: list[tuple]) -> tuple[list[chess.Board], list[tuple]]:
    boards, kept = [], []
    for row in rows:
        board = chess.variant.AtomicBoard(row[0])
        if None in (board.king(True), board.king(False)) or board.is_check():
            continue
        boards.append(board)
        kept.append(row)
    return boards, kept


# -- probes ----------------------------------------------------------------


def ridge_auc(x: np.ndarray, y: np.ndarray, test: np.ndarray) -> float | None:
    """Held-out AUC of a ridge probe for one yes/no concept."""
    train = ~test
    if min(y[train].sum(), (~y[train]).sum(), y[test].sum(), (~y[test]).sum()) < 20:
        return None
    a = x[train].astype(np.float64)
    mean, std = a.mean(0), a.std(0) + 1e-6
    a = (a - mean) / std
    target = np.where(y[train], 1.0, -1.0)
    gram = a.T @ a + RIDGE * np.eye(a.shape[1])
    w = np.linalg.solve(gram, a.T @ (target - target.mean()))
    return _auc(((x[test] - mean) / std) @ w, y[test])


def probe_table(
    net: fsfnet.Net, boards: list[chess.Board], x: np.ndarray,
    labels: list[dict[str, bool] | None], test: np.ndarray, limit: int = 14_000,
) -> list[dict[str, Any]]:
    have = np.array([i for i, label in enumerate(labels) if label])
    if len(have) < 500:
        return []
    have = np.random.default_rng(1).permutation(have)[:limit]
    rng = np.random.default_rng(2)
    weights = rng.normal(0, net.weights.std(), net.weights.shape).astype(np.float32)
    control = np.empty((len(have), 2 * fsfnet.HALF), dtype=np.float32)
    for row, i in enumerate(have):
        board = boards[i]
        for side, view in enumerate((board.turn, not board.turn)):
            control[row, side * fsfnet.HALF:(side + 1) * fsfnet.HALF] = (
                net.bias + weights[net.features(board, view)].sum(0))
    control = np.clip(control, 0, 127)
    out = []
    for name, words in CONCEPT_NAMES.items():
        y = np.array([labels[i][name] for i in have])
        real = ridge_auc(x[have], y, test[have])
        fake = ridge_auc(control, y, test[have])
        if real is not None and fake is not None:
            out.append({"concept": name, "text": words, "share": float(y.mean()),
                        "auc": round(real, 3), "control": round(fake, 3)})
    return out


# -- the autoencoder -------------------------------------------------------


def train_sae(
    x: np.ndarray, seed: int, latents: int = LATENTS, active: int = ACTIVE,
    steps: int = STEPS, threads: int = 3,
) -> dict[str, np.ndarray]:
    """A TopK autoencoder: exactly `active` features may explain each sample.

    TopK rather than an L1 penalty, so sparsity is a setting and not something
    to tune until the picture looks nice.
    """
    import torch

    torch.set_num_threads(threads)
    torch.manual_seed(seed)
    data = torch.from_numpy(x.astype(np.float32))
    centre = data.mean(0)
    scale = float((data - centre).norm(dim=1).mean())
    decoder = torch.nn.functional.normalize(torch.randn(latents, x.shape[1]), dim=1)
    encoder = decoder.clone().requires_grad_(True)
    decoder.requires_grad_(True)
    offset = torch.zeros(latents, requires_grad=True)
    optimiser = torch.optim.Adam([encoder, decoder, offset], lr=1e-3)
    silent = torch.zeros(latents)
    for step in range(steps):
        batch = (data[torch.randint(len(data), (BATCH,))] - centre) / scale
        raw = torch.relu(batch @ encoder.T + offset)
        top = raw.topk(active, dim=1)
        code = torch.zeros_like(raw).scatter(1, top.indices, top.values)
        missing = batch - code @ decoder
        loss = missing.pow(2).sum(1).mean()
        # Features that have stopped firing are asked to explain what is left
        # over; otherwise most of the dictionary dies early and stays dead.
        dead = silent > 200
        if dead.sum() >= active:
            spare = torch.relu(batch @ encoder.T + offset) * dead
            pick = spare.topk(active, dim=1)
            aux = torch.zeros_like(raw).scatter(1, pick.indices, pick.values) @ decoder
            loss = loss + (missing.detach() - aux).pow(2).sum(1).mean() / 32
        optimiser.zero_grad()
        loss.backward()
        for group in optimiser.param_groups:
            group["lr"] = 1e-3 * min(1.0, (steps - step) / (0.2 * steps))
        optimiser.step()
        with torch.no_grad():
            decoder /= decoder.norm(dim=1, keepdim=True).clamp_min(1e-8)
            silent += 1
            silent[(code > 0).any(0)] = 0
    return {
        "encoder": encoder.detach().numpy(), "decoder": decoder.detach().numpy(),
        "offset": offset.detach().numpy(), "centre": centre.numpy(),
        "scale": np.float32(scale), "active": np.int64(active),
    }


def encode(sae: dict[str, np.ndarray], x: np.ndarray) -> np.ndarray:
    raw = np.maximum(
        ((x - sae["centre"]) / sae["scale"]) @ sae["encoder"].T + sae["offset"], 0
    ).astype(np.float32)
    k = int(sae["active"])
    if k < raw.shape[1]:
        floor = np.partition(raw, -k, axis=1)[:, -k][:, None]
        raw[raw < floor] = 0
    return raw


def decode(sae: dict[str, np.ndarray], code: np.ndarray) -> np.ndarray:
    return (code @ sae["decoder"]) * sae["scale"] + sae["centre"]


def matches(one: np.ndarray, other: np.ndarray) -> np.ndarray:
    """For each decoder row of `one`, its closest cosine in `other`."""
    return (one @ other.T).max(1)


# -- describing a feature --------------------------------------------------

_PLANES = [
    f"{who} {chess.piece_name(kind)}"
    for kind in chess.PIECE_TYPES[:5] for who in ("own", "enemy")
]


def _input_name(index: int) -> str:
    """A column of `_simple_inputs`, in words. Squares are from the viewer's side."""
    if index >= 640 + 64 + 64:
        return f"no {_PLANES[index - 768]} on the board"
    square = chess.square_name(index % 64)
    if index >= 704:
        return f"own king on {square}"
    if index >= 640:
        return f"enemy king on {square}"
    return f"{_PLANES[index // 64]} on {square}"


def _simple_inputs(boards: list[chess.Board], views: list[bool]) -> np.ndarray:
    """One column per piece-on-square, king square, and missing piece type."""
    out = np.zeros((len(boards), 778), dtype=np.float32)
    for row, (board, view) in enumerate(zip(boards, views, strict=True)):
        flip = 0 if view else 56
        for kind in chess.PIECE_TYPES[:5]:
            for color in chess.COLORS:
                plane = 2 * (kind - 1) + (color != view)
                mask = board.pieces_mask(kind, color)
                if not mask:
                    out[row, 768 + plane] = 1
                for square in chess.scan_forward(mask):
                    out[row, 64 * plane + (square ^ flip)] = 1
        out[row, 640 + (board.king(not view) ^ flip)] = 1
        out[row, 704 + (board.king(view) ^ flip)] = 1
    return out


def _correlate(code: np.ndarray, inputs: np.ndarray) -> np.ndarray:
    a = code - code.mean(0)
    b = inputs - inputs.mean(0)
    scale = np.sqrt((a**2).sum(0))[:, None] * np.sqrt((b**2).sum(0))[None]
    return np.where(scale > 1e-6, (a.T @ b) / np.maximum(scale, 1e-6), 0.0)


def _drivers(
    net: fsfnet.Net, sae: dict[str, np.ndarray], feature: int, board: chess.Board, view: bool
) -> list[str]:
    """The pieces on this board that push the feature up most."""
    flip = 0 if view else 56
    pushes = []
    for index in net.features(board, view):
        push = float(net.weights[index].astype(np.float32) @ sae["encoder"][feature])
        square = (index % fsfnet.KING_STRIDE) % 64
        pushes.append((push, chess.square_name(square ^ flip)))
    pushes.sort(reverse=True)
    return [square for push, square in pushes[:3] if push > 0]


# -- everything ------------------------------------------------------------


def build(db, limit: int | None = 45_000, steps: int = STEPS) -> dict[str, Any]:
    net = fsfnet.load()
    boards, rows = _boards(_rows(db, limit))
    labels = [_labels(row) for row in rows]
    test = np.array([half_of(row[1]) == 1 for row in rows])
    x, _material, bucket = net.accumulate(boards)
    x = x.astype(np.float32)
    n = len(boards)
    half = fsfnet.HALF

    # The two halves of the layer are the same function seen from each king, so
    # they are two samples of one thing, not one sample of two.
    train = np.concatenate([x[~test, :half], x[~test, half:]])
    with ProcessPoolExecutor(2) as pool:
        first, second = pool.map(train_sae, [train] * 2, [0, 1], [LATENTS] * 2,
                                 [ACTIVE] * 2, [steps] * 2)
    probes = probe_table(net, boards, x, labels, test)

    held = np.flatnonzero(test)
    codes = [encode(first, x[held, :half]), encode(first, x[held, half:])]
    rebuilt = np.concatenate([decode(first, code) for code in codes], axis=1)
    flat = np.concatenate([x[~test, :half].mean(0), x[~test, half:].mean(0)])
    real = net.head(x[held], bucket[held])
    fit = {
        "variance": 1 - float(((x[held] - rebuilt) ** 2).sum()
                              / ((x[held] - np.r_[first["centre"], first["centre"]]) ** 2).sum()),
        "evaluation": 1 - float(
            ((net.head(rebuilt, bucket[held]) - real) ** 2).mean()
            / ((net.head(np.repeat(flat[None], len(held), 0), bucket[held]) - real) ** 2).mean()),
    }

    code = np.concatenate(codes)
    fires = (code > 0).mean(0)
    alive = fires > 0
    twin = matches(first["decoder"], second["decoder"])
    stable = twin >= SAME

    views = [boards[i].turn for i in held] + [not boards[i].turn for i in held]
    doubled = [boards[i] for i in held] * 2
    simple = _correlate(code, _simple_inputs(doubled, views))
    known_rows = np.array([row for row, i in enumerate(held) if labels[i]], dtype=int)
    known = (
        _correlate(code[known_rows], np.array(
            [[labels[held[row]][name] for name in CONCEPT_NAMES] for row in known_rows],
            dtype=np.float32))
        if len(known_rows) >= 500 else np.zeros((code.shape[1], len(CONCEPT_NAMES)))
    )

    rng = np.random.default_rng(3)
    features = []
    for f in np.flatnonzero(stable & (fires >= 0.002) & (fires <= 0.4)):
        on = np.flatnonzero(code[:, f] > 0)
        sample = rng.permutation(on)[:200]
        if len(sample) < 40:
            continue
        where = held[sample % len(held)]
        side = sample // len(held)
        amount = code[sample, f][:, None] * first["scale"]
        stray = rng.normal(size=(len(sample), half)).astype(np.float32)
        stray /= np.linalg.norm(stray, axis=1, keepdims=True)
        effects = []
        for direction in (first["decoder"][f][None], stray):
            edited = x[where].copy()
            for s in (0, 1):
                pick = side == s
                step = np.broadcast_to(direction, (len(sample), half))[pick]
                edited[pick, s * half:(s + 1) * half] -= amount[pick] * step
            # What having the feature is worth to the side whose view it is.
            effects.append((net.head(x[where], bucket[where]) - net.head(edited, bucket[where]))
                           * np.where(side == 0, 1, -1))
        effect, noise = effects
        j, c = int(np.abs(simple[f]).argmax()), int(np.abs(known[f]).argmax())
        options = [(abs(simple[f, j]), _input_name(j), simple[f, j]),
                   (abs(known[f, c]), list(CONCEPT_NAMES.values())[c], known[f, c])]
        r, words, signed = max(options)
        games: set[str] = set()
        examples = []
        for row in on[np.argsort(-code[on, f])]:
            i = held[row % len(held)]
            if rows[i][1] in games:
                continue
            games.add(rows[i][1])
            view = views[row]
            examples.append({
                "fen": rows[i][0], "game": rows[i][1], "ply": rows[i][2],
                "view": "white" if view else "black",
                "squares": _drivers(net, first, int(f), boards[i], view),
            })
            if len(examples) == EXAMPLES:
                break
        features.append({
            "id": int(f), "fires": round(float(fires[f]), 4), "twin": round(float(twin[f]), 2),
            "effect": round(float(effect.mean()), 3),
            "size": round(float(np.abs(effect).mean()), 3),
            "control": round(float(np.abs(noise).mean()), 3),
            "same_sign": round(float(max((effect > 0).mean(), (effect < 0).mean())), 2),
            "closest": words, "r": round(float(signed), 2), "named": bool(r >= NAMED),
            "examples": examples,
        })
    causal = [f for f in features if f["size"] > 1.5 * f["control"]]
    causal.sort(key=lambda f: -f["size"])
    return {
        "version": VERSION, "built_at": time.time(), "positions": n,
        "held_out": len(held), "fit": {k: round(v, 3) for k, v in fit.items()},
        "latents": LATENTS, "active": ACTIVE, "alive": int(alive.sum()),
        "stable": int((stable & alive).sum()), "causal": len(causal),
        "named": sum(f["named"] for f in causal),
        "probes": probes, "features": causal[:SHOW],
    }


def report(result: dict[str, Any]) -> str:
    fit = result["fit"]
    lines = [
        "# What the atomic net represents", "",
        "Measured on `atomic.nnue` by `python -m trainer.netconcepts`. Replaces "
        "`probe.md`, which measured a standard-chess net by mistake.", "",
        f"{result['positions']:,} positions; the {result['held_out']:,} from held-out games "
        "give every number below.", "",
        "## Can a concept be read from the first layer?", "",
        "`control` is the same probe on random weights: what you get just from the pieces "
        "being present. The gap is what training added.", "",
        "| concept | share | AUC | control | gap |", "|---|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {p['text']} | {p['share']:.1%} | {p['auc']:.3f} | {p['control']:.3f} | "
        f"{p['auc'] - p['control']:+.3f} |" for p in result["probes"]
    ]
    lines += [
        "", "## Sparse autoencoder", "",
        f"- {result['latents']} features, {result['active']} active at a time.",
        f"- Rebuilds {fit['variance']:.1%} of the layer's variance and {fit['evaluation']:.1%} "
        "of the variation in the net's evaluation.",
        f"- {result['alive']} features ever fire; {result['stable']} of them turn up again "
        f"under a second seed (cosine {SAME} or more).",
        f"- {result['causal']} are stable, fire on 0.2-40% of positions, and move the "
        "evaluation at least 1.5x as much as a random edit of the same size.",
        f"- {result['named']} of those follow one input or known concept "
        f"(|r| of {NAMED} or more). The rest are unnamed.", "",
        "| feature | fires | worth (pawns) | average size | random edit | closest match | r |",
        "|---:|---:|---:|---:|---:|---|---:|",
    ]
    lines += [
        f"| {f['id']} | {f['fires']:.1%} | {f['effect']:+.2f} | {f['size']:.2f} | "
        f"{f['control']:.2f} | {f['closest'] if f['named'] else 'unnamed; nearest: ' + f['closest']}"
        f" | {f['r']:+.2f} |" for f in result["features"][:25]
    ]
    lines += [
        "", "## Limits", "",
        "- A probe shows a concept can be read, not that the net uses it.",
        "- Worth is the effect of deleting one feature with everything else held still, on "
        "the static evaluation only. Search is not involved.",
        "- Stability is measured between two seeds of one autoencoder size. Another size "
        "would cut the layer up differently.",
        "- The positions come from one account's games.", "",
    ]
    return "\n".join(lines)


def save(result: dict[str, Any], path: Path = PATH) -> None:
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(result), encoding="utf-8")
    partial.replace(path)


def load(path: Path = PATH) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if data.get("version") == VERSION else None


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trainer.netconcepts")
    parser.add_argument("--limit", type=int, default=45_000)
    parser.add_argument("--steps", type=int, default=STEPS)
    parser.add_argument("--out", type=Path, default=PATH)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args(list(argv) if argv is not None else None)
    started = time.time()
    with store.open_db() as db:
        result = build(db, args.limit, args.steps)
    save(result, args.out)
    args.report.write_text(report(result), encoding="utf-8")
    print(f"concepts: {time.time() - started:.0f}s -> {args.out}")
    print({k: v for k, v in result.items() if k not in ("features", "probes")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
