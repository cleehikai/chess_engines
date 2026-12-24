"""Moves with a character: attacking, defensive, tricky, simplifying.

The engine's first choice is one answer. This module asks a different question:
among moves that do not cost much, which ones go at the king, which shut the
opponent out, which are hardest to answer, which clear the board?

One wide search scores the candidates, and each style then ranks them by facts
about the board (or, for "tricky", by how few good replies there are). A move is
only offered if it really has the quality asked for, so an empty answer is
normal and means the position does not allow that style at a fair price.

`cost` is always win% given up against the best move of the same search.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import chess
import chess.variant

from . import insight
from .insight import Board

STYLES = ("attack", "defend", "tricky", "simplify")

#: Win% a styled move may give up. Beyond this it is a mistake with a theme.
MAX_COST = 15.0
#: How many win% of cost weigh as much as one point of style.
COST_PER_POINT = 5.0
MAX_MOVES = 3
#: A reply this much worse than the best one counts as failing to find it.
TRICK_GAP = 15.0

#: (fen, how many lines) -> reply lines, best first, `win` for the side to move.
Replies = Callable[[str, int], Sequence[dict[str, Any]]]


@dataclass
class Fit:
    score: float
    why: str = ""     # what the line's own sentence does not already say


def _ways(board: Board, attacker: chess.Color) -> int:
    """Quiet moves by which `attacker` could set up a king explosion."""
    return len({
        move for moves in insight._reachable(board, attacker).values() for move in moves
    })


def _plural(n: int) -> str:
    return "1 way" if n == 1 else f"{n} ways"


def _attack(board: Board, after: Board, move: chess.Move) -> Fit | None:
    me = board.turn
    score, why = 0.0, ""
    if insight.king_blasts(after, me):
        score += 4
    else:
        had, have = _ways(board, me), _ways(after, me)
        if have > had:
            score += min(3, have - had)
            why = f"{_plural(have)} to set up a king explosion next, up from {had}"
    if after.is_check():
        score += 2
    if score and board.is_capture(move) and insight._net(board, move) < -insight.EVEN:
        score += 1       # giving material for the attack is the style itself
    return Fit(score, why) if score else None


def _defend(board: Board, after: Board, move: chess.Move) -> Fit | None:
    me, them = board.turn, not board.turn
    if insight.king_blasts(after, them):
        return None
    if insight.king_blasts(board, them):
        # Every sound move stops it; what separates them is what is left.
        left = _ways(after, them)
        why = ("Leaves no quick way to renew the threat" if not left
               else f"Leaves {_plural(left)} to renew the threat")
        return Fit(4 - min(3, left), why)
    score, why = 0.0, ""
    had, have = _ways(board, them), _ways(after, them)
    if have < had:
        score += min(3, had - have)
        why = (f"{insight._name(them)} has {_plural(have) if have else 'no way'}"
               f" to set up a king explosion next, down from {had}")
    risk, left = insight.best_blast(board, them)[1], insight.best_blast(after, them)[1]
    if risk >= insight.WORTHWHILE and left <= risk / 2:
        score += 2
    return Fit(score, why) if score else None


def _simplify(board: Board, after: Board, move: chess.Move) -> Fit | None:
    if not board.is_capture(move) or insight._net(board, move) < -insight.EVEN:
        return None
    theirs, ours = insight._dead(board, move)
    gone = [p for p in theirs + ours if p.piece_type != chess.PAWN]
    if not gone:
        return None
    left = sum(
        1 for piece in after.piece_map().values()
        if piece.piece_type not in (chess.PAWN, chess.KING)
    )
    return Fit(
        sum(map(insight._value, gone)) / 250.0,
        f"Leaves {left} piece{'' if left == 1 else 's'} on the board besides kings and pawns",
    )


def _tricky(board: Board, after: Board, move: chess.Move, replies: Replies) -> Fit | None:
    if after.legal_moves.count() < 4:
        return None       # a forced reply is not a hard one to find
    lines = replies(after.fen(), 3)
    if len(lines) < 3 or lines[0]["win"] < 20:
        return None       # already lost for them: nothing left to go wrong
    best, second, third = (line["win"] for line in lines[:3])
    them = insight._name(after.turn)
    if best - second >= TRICK_GAP:
        return Fit(
            (best - second) / 6.0,
            f"{them} must find {insight._bare(lines[0]['san'])}; "
            f"anything else costs {best - second:.0f}% or more",
        )
    if best - third >= TRICK_GAP:
        first, other = (insight._bare(line["san"]) for line in lines[:2])
        return Fit(
            (best - third) / 12.0,
            f"Only {first} and {other} answer it; the rest cost {best - third:.0f}% or more",
        )
    return None


def pick(
    fen: str, style: str, candidates: Sequence[dict[str, Any]], replies: Replies
) -> list[dict[str, Any]]:
    """The candidates that suit `style`, best fit first, with `cost` and `why`."""
    if style not in STYLES:
        raise ValueError(f"unknown style {style!r}")
    if not candidates:
        return []
    board = Board(fen)
    top = max(line["win"] for line in candidates)
    found = []
    for line in candidates:
        cost = max(0.0, top - line["win"])
        if cost > MAX_COST:
            continue
        move = chess.Move.from_uci(line["uci"])
        after = board.copy(stack=False)
        after.push(move)
        if after.king(not board.turn) is None or after.is_checkmate():
            fit: Fit | None = Fit(100.0)      # winning on the spot suits everyone
        elif style == "tricky":
            fit = _tricky(board, after, move, replies)
        else:
            fit = {"attack": _attack, "defend": _defend, "simplify": _simplify}[style](
                board, after, move)
        if fit is not None:
            found.append((fit.score - cost / COST_PER_POINT,
                          {**line, "cost": cost, "why": fit.why}))
    found.sort(key=lambda item: -item[0])
    return [line for _rank, line in found[:MAX_MOVES]]


__all__ = ["MAX_COST", "STYLES", "Fit", "pick"]
