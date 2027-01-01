"""What does an atomic engine get wrong when it is not given time to think?

Two measurements, both on positions from strong human games:

  depth  Compare the move chosen at small node budgets with the verdict of a
         much larger search, and say what kind of position the misses are:
         forced wins/losses (a solver could fix them) or ordinary evaluation
         differences (only a better net or search could).

  blast  Ask whether king-blast relations explain the error that is left in a
         depth-1 (quiescence-resolved) score. Cross-validated, so "no" shows.

  py -3.13 -m lab.horizon depth --positions 300
  py -3.13 -m lab.horizon blast --positions 3000

Node limits, not time, so the result does not depend on machine load. Another
UCI engine can be measured with --engine PATH --net PATH. Engines print scores on
different scales, so give --k (cp -> win% slope) with it, and to compare engines
grade them all with one --judge. `scale` estimates that slope against the
Fairy-Stockfish one the project's curve was fitted to.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import chess
import chess.engine
import chess.pgn
import chess.variant
import numpy as np

from . import config

DUMP = Path(config.FSF_NNUE).parent / "dumps" / "lichess_db_atomic_rated_2026-10.pgn.zst"
K, A = 0.0012965, -0.1488  # data/winrate_atomic.json, human conversion curve


def win_pct(score: chess.engine.Score, k: float = K) -> float:
    """Expected score for the side to move, 0-100. Mates map to the ends."""
    if score.is_mate():
        return 100.0 if score > chess.engine.Cp(0) else 0.0
    return 100 / (1 + math.exp(-k * score.score()))


def sample_positions(count: int, min_elo: int, seed: int, plies=(6, 50)) -> list[str]:
    """One position per game, ply within `plies`, both players at least min_elo."""
    import zstandard

    rng = random.Random(seed)
    fens: list[str] = []
    seen: set[str] = set()
    with open(DUMP, "rb") as fh:
        text = io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(fh), "utf-8")
        while len(fens) < count:
            # Headers first: parsing every game's moves would dominate the run.
            lines, elos = [], []
            for line in text:
                lines.append(line)
                if line.startswith(("[WhiteElo", "[BlackElo")):
                    value = line.split('"')[1]
                    elos.append(int(value) if value.isdigit() else 0)
                if line.startswith("1."):
                    break
            else:
                break
            if len(elos) < 2 or min(elos) < min_elo or rng.random() > 0.5:
                continue
            game = chess.pgn.read_game(io.StringIO("".join(lines)))
            moves = list(game.mainline_moves()) if game else []
            if len(moves) < 8:
                continue
            board = game.board()
            for move in moves[: rng.randint(plies[0], min(plies[1], len(moves) - 1))]:
                board.push(move)
            key = board.epd()
            if key in seen or board.is_game_over() or board.legal_moves.count() < 2:
                continue
            seen.add(key)
            fens.append(board.fen())
    return fens


def open_uci(exe, net):
    engine = chess.engine.SimpleEngine.popen_uci(str(exe))
    options = {"Threads": 1, "Hash": 64}
    if net:
        options["EvalFile"] = str(net)
    engine.configure(options)
    return engine


def run_pool(fens, job, args):
    """Split fens over engines; each worker owns one single-threaded engine."""

    def worker(chunk):
        engine = open_uci(args.engine, args.net)
        judge = open_uci(args.judge, args.judge_net) if args.judge else engine
        try:
            return [job(engine, judge, chess.variant.AtomicBoard(f)) for f in chunk]
        finally:
            engine.quit()
            if judge is not engine:
                judge.quit()

    chunks = [fens[i :: args.workers] for i in range(args.workers)]
    with ThreadPoolExecutor(args.workers) as pool:
        return [row for part in pool.map(worker, chunks) for row in part]


def search(engine, board, nodes=None, depth=None, root=None):
    # A fresh `game` object clears the hash, so budgets cannot help each other.
    info = engine.analyse(
        board, chess.engine.Limit(nodes=nodes, depth=depth), game=object(), root_moves=root
    )
    return info["pv"][0], info["score"].pov(board.turn)


def depth_job(budgets, reference, k, judge_k):
    def job(engine, judge, board):
        best, ref = search(judge, board, nodes=reference)
        row = {"fen": board.fen(), "best": best.uci(), "ref": str(ref),
               "ref_win": win_pct(ref, judge_k), "ref_mate": ref.is_mate(),
               "best_capture": board.is_capture(best), "tries": {}}
        checked = {best: (win_pct(ref, judge_k), ref.is_mate())}
        for nodes in budgets:
            move, score = search(engine, board, nodes=nodes)
            if move not in checked:
                _, verdict = search(judge, board, nodes=reference, root=[move])
                checked[move] = (win_pct(verdict, judge_k), verdict.is_mate())
            win, mate = checked[move]
            row["tries"][nodes] = {"move": move.uci(), "regret": max(0.0, row["ref_win"] - win),
                                   "forced": row["ref_mate"] or mate,
                                   "eval_err": abs(win_pct(score, k) - row["ref_win"])}
        return row

    return job


def boot(values, fn=np.mean, n=2000):
    rng = np.random.default_rng(0)
    values = np.asarray(values, float)
    draws = [fn(values[rng.integers(0, len(values), len(values))]) for _ in range(n)]
    return fn(values), *np.percentile(draws, [2.5, 97.5])


def cmd_depth(args, fens):
    rows = run_pool(fens, depth_job(args.budgets, args.reference, args.k, args.judge_k or args.k), args)
    print(f"{len(rows)} positions, reference {args.reference:,} nodes")
    for n in args.budgets:
        tries = [r["tries"][n] for r in rows]
        bad = [(r, t) for r, t in zip(rows, tries) if t["regret"] >= 10]
        mean, lo, hi = boot([t["regret"] for t in tries])
        rate, rlo, rhi = boot([t["regret"] >= 10 for t in tries])
        total = sum(t["regret"] for t in tries) or 1
        forced = sum(t["regret"] for t in tries if t["forced"]) / total
        quiet = sum(not r["best_capture"] for r, _ in bad)
        print(f"{n:>8,} nodes: mean regret {mean:.2f} [{lo:.2f},{hi:.2f}] win%  "
              f"blunders>=10 {100*rate:.1f}% [{100*rlo:.1f},{100*rhi:.1f}] (n={len(bad)})  "
              f"regret in forced-result lines {100*forced:.0f}%  best move quiet {quiet}/{len(bad)}")
        worst = sorted((t["regret"] for t in tries), reverse=True)[: max(1, len(tries) // 20)]
        print(f"{'':>14} same move {100*np.mean([t['move'] == r['best'] for r, t in zip(rows, tries)]):.0f}%  "
              f"worst 5% of positions hold {100*sum(worst)/total:.0f}% of the loss  "
              f"blunders in forced-result lines {sum(t['forced'] for _, t in bad)}/{len(bad)}")
    return rows


FEATURES = ("fuses", "lit", "soon", "ring_empty", "ring_pawns")


def blast_features(board, attacker):
    """King-blast relations for `attacker` against the other king.

    fuse: a defender piece next to its own king (capturing it wins outright).
    lit:  fuses attacked by a capturer now. soon: non-king moves that attack a fuse
    not already attacked by that piece, i.e. quiet moves that create the threat.
    """
    king = board.king(not attacker)
    ring = chess.SquareSet(chess.BB_KING_ATTACKS[king])
    own_king = board.king(attacker)
    fuses = [s for s in ring if board.color_at(s) == (not attacker)
             and chess.square_distance(s, own_king) > 1]
    lit = sum(any(board.piece_type_at(a) != chess.KING for a in board.attackers(attacker, s))
              for s in fuses)
    soon = 0
    probe = board.copy(stack=False)
    probe.turn = attacker
    probe.ep_square = None
    fuse_mask = chess.BB_EMPTY
    for s in fuses:
        fuse_mask |= chess.BB_SQUARES[s]
    for move in probe.pseudo_legal_moves:
        piece = probe.piece_at(move.from_square)
        if piece.piece_type == chess.KING or probe.is_capture(move):
            continue
        before = probe.attacks_mask(move.from_square)
        probe.remove_piece_at(move.from_square)
        probe.set_piece_at(move.to_square, piece)
        after = probe.attacks_mask(move.to_square)
        probe.remove_piece_at(move.to_square)
        probe.set_piece_at(move.from_square, piece)
        soon += bool(after & fuse_mask & ~before)
    return [len(fuses), lit, soon, sum(board.piece_at(s) is None for s in ring),
            sum(board.piece_type_at(s) == chess.PAWN for s in ring)]


def blast_job(target_nodes, k):
    def job(engine, judge, board):
        _, shallow = search(engine, board, depth=1)
        _, deep = search(judge, board, nodes=target_nodes)
        us, them = blast_features(board, board.turn), blast_features(board, not board.turn)
        material = [len(board.pieces(p, board.turn)) - len(board.pieces(p, not board.turn))
                    for p in range(1, 6)]
        s = win_pct(shallow, k)
        return {"s": s, "d": win_pct(deep, k),
                "base": [s, s * s / 100, board.ply(), len(board.piece_map()), *material],
                "blast": us + them}

    return job


def ridge_oof(x, y, folds=10, lam=10.0):
    x = (x - x.mean(0)) / (x.std(0) + 1e-9)
    x = np.c_[np.ones(len(x)), x]
    order = np.random.default_rng(1).permutation(len(y))
    out = np.empty(len(y))
    reg = lam * np.eye(x.shape[1])
    reg[0, 0] = 0
    for f in range(folds):
        test = order[f::folds]
        train = np.setdiff1d(order, test)
        w = np.linalg.solve(x[train].T @ x[train] + reg, x[train].T @ y[train])
        out[test] = x[test] @ w
    return out


def cmd_blast(args, fens):
    rows = run_pool(fens, blast_job(args.target, args.k), args)
    y = np.array([r["d"] - r["s"] for r in rows])
    base = np.array([r["base"] for r in rows], float)
    blast = np.array([r["blast"] for r in rows], float)
    e0 = (y - ridge_oof(base, y)) ** 2
    e1 = (y - ridge_oof(np.c_[base, blast], y)) ** 2
    print(f"{len(y)} positions; depth-1 score vs {args.target:,} nodes: "
          f"RMS error {np.sqrt(np.mean(y**2)):.1f} win%")
    print(f"out-of-sample RMS with generic features {np.sqrt(e0.mean()):.2f}, "
          f"+ blast relations {np.sqrt(e1.mean()):.2f}")
    gain = boot(np.stack([e0, e1], 1), lambda v: 100 * (1 - v[:, 1].mean() / v[:, 0].mean())
                if v.ndim == 2 else 0)
    print("error variance removed by blast relations: %.1f%% [%.1f, %.1f]" % gain)
    for name, col in zip([f"us_{f}" for f in FEATURES] + [f"them_{f}" for f in FEATURES], blast.T):
        resid = y - ridge_oof(base, y)
        corr = np.corrcoef(col, resid)[0, 1] if col.std() else 0.0
        print(f"  {name:<16} corr with leftover error {corr:+.3f}")
    forced = np.array([r["d"] in (0.0, 100.0) for r in rows])
    print(f"forced results: {100*forced.mean():.0f}% of positions, "
          f"{100*(y[forced]**2).sum()/(y**2).sum():.0f}% of squared error")
    # Is the score less reliable where quiet blast threats exist? (volatility idea)
    open_game = np.array([r["s"] not in (0.0, 100.0) for r in rows])
    for side, column in (("us", 2), ("them", 7)):
        for low, high in ((0, 0), (1, 2), (3, 5), (6, 99)):
            pick = (blast[:, column] >= low) & (blast[:, column] <= high) & open_game
            if pick.sum() >= 20:
                print(f"  {side} quiet blast threats {low}-{high}: n={pick.sum()} "
                      f"RMS error {np.sqrt(np.mean(y[pick]**2)):.1f}  bias {y[pick].mean():+.1f} "
                      f"+-{1.96*y[pick].std()/np.sqrt(pick.sum()):.1f}")
    return rows


def cmd_scale(args, fens):
    """--engine against --judge (default Fairy-Stockfish): ratio of their centipawns."""
    def job(engine, judge, board):
        a = search(engine, board, nodes=args.target)[1].score()
        b = search(judge, board, nodes=args.target)[1].score()
        return None if a is None or b is None or max(abs(a), abs(b)) > 1500 else (a, b)

    args.judge, args.judge_net = args.judge or config.FSF_EXE, args.judge_net or config.FSF_NNUE
    rows = [r for r in run_pool(fens, job, args) if r]
    a, b = np.array(rows, float).T
    # Ratio of spreads, not a regression slope: noise would shrink a slope.
    ratio, lo, hi = boot(np.array(rows, float), lambda v: v[:, 1].std() / v[:, 0].std() if v.ndim == 2 else 0)
    print(f"{len(a)} positions, correlation {np.corrcoef(a, b)[0, 1]:.3f}, "
          f"scale ratio {ratio:.3f} [{lo:.3f}, {hi:.3f}] -> --k {K * ratio:.6f}")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("what", choices=["depth", "blast", "scale"])
    p.add_argument("--positions", type=int, default=300)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--budgets", type=int, nargs="+", default=[4_000, 16_000, 64_000])
    p.add_argument("--reference", type=int, default=1_000_000)
    p.add_argument("--target", type=int, default=100_000)
    p.add_argument("--min-elo", type=int, default=1900)
    p.add_argument("--seed", type=int, default=20270101)
    p.add_argument("--engine", default=config.FSF_EXE)
    p.add_argument("--net", default=config.FSF_NNUE)
    p.add_argument("--k", type=float, default=K)
    p.add_argument("--judge")
    p.add_argument("--judge-net")
    p.add_argument("--judge-k", type=float)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    fens = sample_positions(args.positions, args.min_elo, args.seed)
    rows = {"depth": cmd_depth, "blast": cmd_blast, "scale": cmd_scale}[args.what](args, fens)
    if args.out:
        args.out.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
