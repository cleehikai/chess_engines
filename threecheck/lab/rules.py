"""Three-check board helpers, and the rule facts they encode.

The rules that matter for engine design (Lichess ruleset, which is what
Fairy-Stockfish, python-chess and shakmaty all implement):

1. A move that leaves the opponent in check decrements **the mover's** counter
   from 3. A double check still counts as **one** check.
2. A player wins the moment their counter reaches zero — that is, when they
   have delivered three checks. Checkmate and stalemate still end the game in
   the ordinary way.
3. The counters are part of the position: they are in the FEN (`w+b`), the
   Zobrist key, and therefore the transposition table.
4. A check can be answered by a check ("cross-check"), because the game does
   not stop for check unless it is the third one.

The consequences that drive everything downstream:

- **Checks are score.** A check permanently advances a win condition. Unlike
  standard chess, a check that costs material can be the best move.
- **Lines are the resource.** Diagonals and files to the king are the fastest
  route to three checks. Keeping your own king's lines closed is the first
  defensive principle; opening the opponent's is the first attacking one.
- **Consecutive checks are devastating.** "Never allow consecutive checks" is
  the practical form of the line principle, and it is why check extensions in
  the search matter so much.
- **A queen gets her two.** With few exceptions a queen that gives one check
  can give a second, so queen sacrifices for checks are real.
"""

from __future__ import annotations

import chess
import chess.variant


def remaining_checks(board: chess.variant.ThreeCheckBoard, color: chess.Color) -> int:
    """Checks `color` still needs to deliver (3 at the start)."""
    return board.remaining_checks[color]


def checks_given(board: chess.variant.ThreeCheckBoard, color: chess.Color) -> int:
    """Checks `color` has already delivered."""
    return 3 - remaining_checks(board, color)


def gives_check(board: chess.variant.ThreeCheckBoard, move: chess.Move) -> bool:
    """Whether `move` leaves the opponent in check."""
    return board.gives_check(move)


def checking_moves(board: chess.variant.ThreeCheckBoard) -> list[chess.Move]:
    """Legal moves that give check, in the current position."""
    return [m for m in board.legal_moves if board.gives_check(m)]


def game_result(board: chess.variant.ThreeCheckBoard) -> str | None:
    """`"1-0"`, `"0-1"`, `"1/2-1/2"`, or None if the game is still running."""
    if not board.is_game_over(claim_draw=True):
        return None
    return board.result(claim_draw=True)


def termination(board: chess.variant.ThreeCheckBoard) -> str:
    """A short human label for why the game ended."""
    if board.is_variant_end():
        # The counter that reaches zero belongs to the player who delivered
        # the third check, so that player is the winner.
        winner = "black" if board.remaining_checks[chess.BLACK] <= 0 else "white"
        return f"three-check ({winner})"
    if board.is_checkmate():
        return "checkmate"
    if board.is_stalemate():
        return "stalemate"
    if board.is_insufficient_material():
        return "insufficient material"
    if board.is_seventyfive_moves() or board.is_fivefold_repetition():
        return "draw"
    return "draw"


def is_quiet(board: chess.variant.ThreeCheckBoard) -> bool:
    """No captures and no checks available.

    Stricter than the standard-chess notion on purpose: an available check is
    a forcing move in this variant, so a position with a check on the board is
    never safe to evaluate statically.
    """
    return not any(board.is_capture(m) or board.gives_check(m) for m in board.legal_moves)
