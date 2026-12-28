"""Estimate how hard each 3-check puzzle is, so results can be rated.

    python -m threecheck.trainer.difficulty

Not a measurement. The 3-check engine ladder was never calibrated in Elo, so
the weakest node budget that solves a puzzle only ranks it. The numbers on the
rungs are chosen, and so is the step for each extra move to find. They are
starting points in the same range as the atomic puzzles.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import chess

from variants import puzzles, server

OUT = Path(__file__).resolve().parents[1] / "data" / "puzzle_ratings.json"
RUNGS = ((500, 1250), (2_000, 1400), (16_000, 1600), (64_000, 1750))
UNSOLVED = 1900
PER_EXTRA_MOVE = 125
WINS_AT_ONCE = -150


def _solves(puzzle: puzzles.Puzzle, nodes: int) -> bool:
    board = puzzles.board_for("3check", puzzle.fen)
    engine = server.holder("3check")
    engine.reset()
    for i, uci in enumerate(puzzle.solution):
        if i % 2 == 0:
            try:
                move = engine.choose(board, nodes).uci()
            except RuntimeError:    # too few nodes to finish one iteration
                return False
            played = (*puzzle.solution[:i], move)
            if not any(line[: i + 1] == played for line in puzzle.lines):
                return False
        board.push(chess.Move.from_uci(uci))
    return True


def estimate(puzzle: puzzles.Puzzle) -> int:
    base = next((elo for nodes, elo in RUNGS if _solves(puzzle, nodes)), UNSOLVED)
    board = puzzles.board_for("3check", puzzle.fen)
    for uci in puzzle.solution:
        board.push(chess.Move.from_uci(uci))
    at_once = len(puzzle.solution) == 1 and board.is_game_over()
    extra = (len(puzzle.solution) - 1) // 2
    return base + extra * PER_EXTRA_MOVE + (WINS_AT_ONCE if at_once else 0)


def main() -> None:
    found = {p.id: estimate(p) for p in puzzles.CORPUS.all("3check")}
    OUT.write_text(json.dumps({"kind": "estimated", "elo": found}, indent=1) + "\n",
                   encoding="utf-8")
    print(len(found), sorted(Counter(found.values()).items()))


if __name__ == "__main__":
    main()
