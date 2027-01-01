"""Head-to-head match between two UCI atomic engines on a real clock.

Every opening is played twice with colours swapped and the error bar is taken
over pairs, because White's edge in atomic is large. Openings are 6-ply human
positions that the --screen engine scores as close to even.

  py -3.13 -m lab.duel --a EXE --a-net NET --b EXE --b-net NET --pairs 100 --tc 3+0.03
"""

from __future__ import annotations

import argparse
import math
import time
from concurrent.futures import ThreadPoolExecutor

import chess
import chess.engine
import chess.variant
import numpy as np

from . import horizon

LAG = 0.05  # seconds forgiven per move for process and Python overhead


def play(white, black, fen, base, inc):
    """Return (White's score, reason)."""
    board = chess.variant.AtomicBoard(fen)
    clock = {chess.WHITE: base, chess.BLACK: base}
    game = object()
    for _ in range(400):
        outcome = board.outcome(claim_draw=True)
        if outcome:
            score = 0.5 if outcome.winner is None else float(outcome.winner)
            return score, outcome.termination.name.lower()
        side = board.turn
        limit = chess.engine.Limit(white_clock=clock[True], black_clock=clock[False],
                                   white_inc=inc, black_inc=inc)
        start = time.perf_counter()
        move = (white if side else black).play(board, limit, game=game).move
        clock[side] -= time.perf_counter() - start
        if clock[side] < -LAG:
            return float(not side), "time"
        clock[side] = max(clock[side], 0.001) + inc
        board.push(move)
    return 0.5, "length"


def elo(score):
    score = min(max(score, 1e-3), 1 - 1e-3)
    return -400 * math.log10(1 / score - 1)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    for side in "ab":
        p.add_argument(f"--{side}", required=True)
        p.add_argument(f"--{side}-net")
    p.add_argument("--pairs", type=int, default=100)
    p.add_argument("--tc", default="3+0.03")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--max-cp", type=int, default=60, help="opening balance, on engine A's scale")
    p.add_argument("--seed", type=int, default=1)
    args = p.parse_args()
    base, inc = map(float, args.tc.split("+"))

    pool_fens = horizon.sample_positions(args.pairs * 8, 1900, args.seed, plies=(6, 6))

    def screen(chunk):
        engine = horizon.open_uci(args.a, args.a_net)
        try:
            return [f for f in chunk
                    if abs(horizon.search(engine, chess.variant.AtomicBoard(f), nodes=30_000)[1]
                           .score(mate_score=10_000)) <= args.max_cp]
        finally:
            engine.quit()

    def worker(chunk):
        a, b = horizon.open_uci(args.a, args.a_net), horizon.open_uci(args.b, args.b_net)
        rows = []
        try:
            for fen in chunk:
                first, why1 = play(a, b, fen, base, inc)
                second, why2 = play(b, a, fen, base, inc)
                rows.append((first, 1 - second, why1, why2))
        finally:
            a.quit()
            b.quit()
        return rows

    with ThreadPoolExecutor(args.workers) as pool:
        w = args.workers
        fens = [f for part in pool.map(screen, [pool_fens[i::w] for i in range(w)]) for f in part]
        fens = fens[: args.pairs]
        rows = [r for part in pool.map(worker, [fens[i::w] for i in range(w)]) for r in part]

    games = [s for r in rows for s in r[:2]]
    pairs = np.array([(r[0] + r[1]) / 2 for r in rows])
    mean, err = pairs.mean(), 1.96 * pairs.std(ddof=1) / math.sqrt(len(pairs))
    reasons: dict[str, int] = {}
    for r in rows:
        for why in r[2:]:
            reasons[why] = reasons.get(why, 0) + 1
    print(f"A vs B, {len(games)} games at {args.tc}: +{games.count(1.0)} ={games.count(0.5)} "
          f"-{games.count(0.0)}  score {100 * mean:.1f}%  Elo {elo(mean):+.0f} "
          f"[{elo(mean - err):+.0f}, {elo(mean + err):+.0f}]  endings {reasons}")


if __name__ == "__main__":
    main()
