"""Atomic concept extraction: the fuse calculus in one dependency-free module.

This is the symbolic layer described in `docs/explainability-research.md` §2–§3.
Everything here is a pure query over a `chess.variant.AtomicBoard`; nothing
searches, evaluates with an engine, or mutates the caller's board.

Units
-----
- ``fuse_value``, ``blast_see``, ``material`` and ``pawn_structure`` are in
  **centipawns**, using Pav's atomic values in
  ``lab.methods.ATOMIC_PIECE_VALUES`` (pawn = 100).
- ``*_units``, ``fuse_pawns``, ``fuse_pieces``, ``intruders``, ``ring_empty``,
  ``shared_fuses``, ``fuse_pressure``, ``activity`` and ``king_distance`` are
  plain counts / Chebyshev distances.
- ``blast_see`` returns ``+100_000`` for a move that explodes the enemy king
  and ``-100_000`` for one that explodes the mover's own king. A legal atomic
  move never explodes its own king, but the function is also useful on
  pseudo-legal moves.

A *fuse* is a friendly unit on the eight squares around your king that the
opponent has a legal capture of; capturing it explodes your king. The victim
square, not the blast centre, is what lies on the ring — except for en passant,
where the captured pawn stands beside the landing square. The blast centre
nevertheless stays the landing square, so king detection always goes through
``explosion_squares``.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from typing import Iterable

import chess
import chess.variant

from lab.methods import ATOMIC_PIECE_VALUES
from lab.rules import explosion_squares

from .themes import phase_of


@dataclass(frozen=True)
class ConceptVector:
    """A position's atomic concept signature, from the side-to-move's view."""

    fuse_units: int
    fuse_pawns: int
    fuse_pieces: int
    fuse_value: float
    latent_fuses: int
    intruders: int
    ring_empty: int
    shared_fuses: int
    fuse_pressure: int
    blast_see: float
    material: float
    activity: int
    pawn_structure: int
    king_distance: int
    phase: str


def _value(piece_type: int) -> int:
    return ATOMIC_PIECE_VALUES.get(piece_type, 0)


def _side_board(board: chess.Board, color: chess.Color) -> chess.Board:
    """A stack-free copy with ``color`` to move.

    The caller's board, its turn, and its move stack are never touched. If the
    board already has the requested turn, the copy is still made so that callers
    can push moves freely.
    """
    out = board.copy(stack=False)
    out.turn = color
    return out


def king_ring(board: chess.Board, color: chess.Color) -> chess.SquareSet:
    """The up-to-eight squares adjacent to ``color``'s king."""
    king = board.king(color)
    if king is None:
        return chess.SquareSet()
    return chess.SquareSet(chess.BB_KING_ATTACKS[king])


def fuse_moves(board: chess.Board, color: chess.Color) -> list[chess.Move]:
    """Enemy legal captures whose explosion destroys ``color``'s king."""
    king = board.king(color)
    if king is None:
        return []
    enemy = _side_board(board, not color)
    return [
        move
        for move in enemy.legal_moves
        if enemy.is_capture(move) and king in explosion_squares(enemy, move)
    ]


def _victim_square(board: chess.Board, move: chess.Move, color: chess.Color) -> int:
    """The square of the unit captured by an enemy move against ``color``."""
    if board.is_en_passant(move):
        return move.to_square - 8 if color == chess.BLACK else move.to_square + 8
    return move.to_square


def fuses(board: chess.Board, color: chess.Color) -> list[int]:
    """Victim squares of ``color``'s units that are live fuses.

    Unique and sorted. The units are on ``color``'s king ring by construction:
    a blast that reaches the king is centred on one of its eight neighbours.
    """
    ring = king_ring(board, color)
    return sorted(
        {
            victim
            for move in fuse_moves(board, color)
            if (victim := _victim_square(board, move, color)) in ring
        }
    )


def latent_fuses(board: chess.Board, color: chess.Color) -> list[chess.Move]:
    """Enemy quiet moves after which at least one fuse exists.

    One ply only: each enemy non-capture is pushed and the resulting position is
    scanned for an immediate enemy capture that explodes ``color``'s king. No
    recursion. Checks and promotions are included; the concept is "a quiet reply
    that creates a fuse", not "a non-checking reply".
    """
    enemy = _side_board(board, not color)
    out: list[chess.Move] = []
    for move in list(enemy.legal_moves):
        if enemy.is_capture(move):
            continue
        enemy.push(move)
        try:
            if fuse_moves(enemy, color):
                out.append(move)
        finally:
            enemy.pop()
    return out


def intruders(board: chess.Board, color: chess.Color) -> list[int]:
    """Enemy units standing on ``color``'s king ring, sorted."""
    out = []
    for square in king_ring(board, color):
        piece = board.piece_at(square)
        if piece is not None and piece.color != color:
            out.append(square)
    return sorted(out)


def shared_fuses(board: chess.Board, color: chess.Color) -> list[int]:
    """``color``'s units on both kings' rings; capturing them kills both kings."""
    if board.king(color) is None or board.king(not color) is None:
        return []
    both = king_ring(board, color) & king_ring(board, not color)
    return sorted(
        square
        for square in both
        if (piece := board.piece_at(square)) is not None and piece.color == color
    )


def fuse_pressure(board: chess.Board, color: chess.Color) -> int:
    """``len(fuses(board, not color))``: enemy ring units ``color`` can capture."""
    return len(fuses(board, not color))


def blast_see(board: chess.Board, move: chess.Move) -> float:
    """Explosion-aware static exchange: material swing for the mover.

    Every destroyed unit is counted, including the capturing piece itself, which
    always dies on the landing square. Pawns beside the blast survive (the board
    handles that in ``explosion_squares``). King explosions short-circuit the
    material sum: losing your own king is ``-100_000`` and wins over everything;
    exploding the enemy king is ``+100_000``. Non-captures score zero. The mover
    is the colour of the piece on ``move.from_square``, so the query also works
    for the side not currently to move.
    """
    if not board.is_capture(move):
        return 0.0
    moving_piece = board.piece_at(move.from_square)
    mover = moving_piece.color if moving_piece is not None else board.turn
    blast = explosion_squares(board, move)
    if board.king(mover) in blast:
        return -100_000.0
    if board.king(not mover) in blast:
        return 100_000.0

    gain = 0.0
    for square in blast:
        piece = board.piece_at(square)
        if piece is None:
            continue
        gain += _value(piece.piece_type) if piece.color != mover else -_value(
            piece.piece_type
        )
    capturer = board.piece_at(move.from_square)
    if capturer is not None and move.from_square not in blast:
        gain -= _value(capturer.piece_type)
    return gain


def material(board: chess.Board, color: chess.Color) -> float:
    """``color``'s material minus the opponent's, in centipawns."""
    total = 0
    for piece_type, value in ATOMIC_PIECE_VALUES.items():
        if not value:
            continue
        total += value * len(board.pieces(piece_type, color))
        total -= value * len(board.pieces(piece_type, not color))
    return float(total)


def activity(board: chess.Board, color: chess.Color) -> int:
    """Legal captures plus legal checks for ``color``, counting a move once."""
    side = _side_board(board, color)
    count = 0
    for move in list(side.legal_moves):
        if side.is_capture(move):
            count += 1
            continue
        side.push(move)
        try:
            if side.is_check():
                count += 1
        finally:
            side.pop()
    return count


def _passed_pawn(board: chess.Board, square: int, color: chess.Color) -> bool:
    file_index = chess.square_file(square)
    rank_index = chess.square_rank(square)
    direction = 1 if color == chess.WHITE else -1
    enemy_pawns = board.pieces(chess.PAWN, not color)
    for file_offset in (-1, 0, 1):
        file = file_index + file_offset
        if not 0 <= file <= 7:
            continue
        for rank in range(rank_index + direction, 8 if direction == 1 else -1, direction):
            if chess.square(file, rank) in enemy_pawns:
                return False
    return True


def _isolated_pawn(board: chess.Board, square: int, color: chess.Color) -> bool:
    file_index = chess.square_file(square)
    own_pawns = board.pieces(chess.PAWN, color)
    for file in (file_index - 1, file_index + 1):
        if not 0 <= file <= 7:
            continue
        if any(chess.square_file(sq) == file for sq in own_pawns):
            return False
    return True


def pawn_structure(board: chess.Board, color: chess.Color) -> int:
    """A deliberately small atomic pawn score, in centipawns.

    Terms, all documented rather than tuned:

    - ``+20`` per passed pawn (no enemy pawn ahead on its or an adjacent file);
    - ``-10`` per isolated pawn (no friendly pawn on an adjacent file);
    - ``-10`` per extra pawn on a file (doubled);
    - ``-15`` per friendly pawn on the king ring — in atomic that pawn is a
      capture point, not a shield.

    The scale is roughly ±100 for ordinary pawn counts.
    """
    pawns = board.pieces(chess.PAWN, color)
    if not pawns:
        return 0

    ring = king_ring(board, color)
    file_counts = [0] * 8
    for square in pawns:
        file_counts[chess.square_file(square)] += 1

    score = 0
    for square in pawns:
        if _passed_pawn(board, square, color):
            score += 20
        if _isolated_pawn(board, square, color):
            score -= 10
        if square in ring:
            score -= 15
    score -= 10 * sum(max(0, count - 1) for count in file_counts)
    return score


def king_distance(board: chess.Board, color: chess.Color) -> int:
    """Chebyshev distance between kings; 0 if adjacent or either king is gone."""
    mine = board.king(color)
    theirs = board.king(not color)
    if mine is None or theirs is None:
        return 0
    distance = max(
        abs(chess.square_file(mine) - chess.square_file(theirs)),
        abs(chess.square_rank(mine) - chess.square_rank(theirs)),
    )
    return 0 if distance <= 1 else distance


def phase(board: chess.Board, ply: int | None = None) -> str:
    """opening / middlegame / endgame, reusing the trainer's own definition."""
    return phase_of(board, ply)


def concept_vector(
    board: chess.Board,
    ply: int | None = None,
    perspective: chess.Color | None = None,
) -> ConceptVector:
    """Every concept for ``perspective`` in one frozen record.

    ``perspective`` defaults to the side to move. Pass it explicitly for a
    position *after* a move, where the side to move has flipped but the vector
    should still describe the player who just moved.
    """
    color = board.turn if perspective is None else perspective
    side = _side_board(board, color)
    fuse_squares = fuses(board, color)
    fuse_pawns = sum(
        1
        for square in fuse_squares
        if (piece := board.piece_at(square)) is not None
        and piece.piece_type == chess.PAWN
    )
    fuse_value = sum(
        _value(piece.piece_type)
        for square in fuse_squares
        if (piece := board.piece_at(square)) is not None
    )
    ring = king_ring(board, color)
    ring_empty = sum(1 for square in ring if board.piece_at(square) is None)

    best_blast = [
        blast_see(side, move)
        for move in side.legal_moves
        if side.is_capture(move)
    ]

    return ConceptVector(
        fuse_units=len(fuse_squares),
        fuse_pawns=fuse_pawns,
        fuse_pieces=len(fuse_squares) - fuse_pawns,
        fuse_value=float(fuse_value),
        latent_fuses=len(latent_fuses(board, color)),
        intruders=len(intruders(board, color)),
        ring_empty=ring_empty,
        shared_fuses=len(shared_fuses(board, color)),
        fuse_pressure=fuse_pressure(board, color),
        blast_see=max(best_blast) if best_blast else 0.0,
        material=material(board, color),
        activity=activity(board, color),
        pawn_structure=pawn_structure(board, color),
        king_distance=king_distance(board, color),
        phase=phase(board, ply),
    )


def concept_dict(
    board: chess.Board,
    ply: int | None = None,
    perspective: chess.Color | None = None,
) -> dict:
    """JSON-ready form of :func:`concept_vector`."""
    return asdict(concept_vector(board, ply, perspective))


def after_concepts(
    board: chess.Board,
    move: chess.Move,
    ply: int | None = None,
    perspective: chess.Color | None = None,
) -> ConceptVector:
    """Concept vector after ``move``, from the mover's point of view.

    The board is copied and the move pushed on the copy; the caller's board is
    not touched. ``perspective`` defaults to the colour that was to move before
    the push, which is what makes the vector comparable with the before/after
    pair of a judged ply.
    """
    color = board.turn if perspective is None else perspective
    after = board.copy(stack=False)
    after.push(move)
    return concept_vector(after, ply, color)


#: How a refutation move punishes the played move.
REF_TYPES = ("capture", "check", "quiet", "unknown")


def _parse_move(board: chess.Board, uci: str | None) -> chess.Move | None:
    """A legal move from ``uci``, or None when the data is absent or malformed."""
    if not uci:
        return None
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    return move if move in board.legal_moves else None


def refutation_type(board_after: chess.Board, ref_uci: str | None) -> str:
    """Classify the opponent's best reply in the position after the played move.

    - ``capture`` — the reply captures something (in atomic, possibly a blast);
    - ``check`` — it is a quiet move that gives check;
    - ``quiet`` — neither;
    - ``unknown`` — no refutation is stored, or it is not legal here.

    En passant is a capture; its blast geometry is already handled by
    :func:`blast_see` and :func:`explosion_squares`.
    """
    move = _parse_move(board_after, ref_uci)
    if move is None:
        return "unknown"
    if board_after.is_capture(move):
        return "capture"
    board_after.push(move)
    try:
        return "check" if board_after.is_check() else "quiet"
    finally:
        board_after.pop()


def _numeric_delta(played: ConceptVector, best: ConceptVector) -> dict[str, float | int]:
    """``played - best`` for every numeric concept; ``phase`` is not a number."""
    before = asdict(played)
    after = asdict(best)
    return {
        key: before[key] - after[key]
        for key in before
        if isinstance(before[key], (int, float)) and not isinstance(before[key], bool)
    }


def concept_record(
    fen: str,
    uci: str,
    best_uci: str | None = None,
    ref_uci: str | None = None,
    ply: int | None = None,
) -> dict | None:
    """One `ply_concepts` row (without `game_id`) for a judged ply.

    Pure Python: reconstructs the position from ``fen``, pushes the played and
    the engine-best moves on copies, and stores the three concept vectors plus
    the refutation mechanism. Returns ``None`` when the FEN or either move is
    malformed, so a single bad row can never abort a whole analysis.
    """
    try:
        board = chess.variant.AtomicBoard(fen)
    except ValueError:
        return None
    played_move = _parse_move(board, uci)
    if played_move is None:
        return None

    before = concept_vector(board, ply)
    after = board.copy(stack=False)
    after.push(played_move)
    played = concept_vector(after, ply, perspective=board.turn)

    best_move = _parse_move(board, best_uci)
    if best_move is None:
        best = None
        best_blast = None
    else:
        best_after = board.copy(stack=False)
        best_after.push(best_move)
        best = concept_vector(best_after, ply, perspective=board.turn)
        best_blast = blast_see(board, best_move)

    payload = {
        "before": asdict(before),
        "played": asdict(played),
        "best": asdict(best) if best is not None else None,
        "delta": _numeric_delta(played, best) if best is not None else None,
    }

    return {
        "fuse_before": before.fuse_units,
        "fuse_after": played.fuse_units,
        "fuse_best": best.fuse_units if best is not None else None,
        "latent_before": before.latent_fuses,
        "latent_after": played.latent_fuses,
        "intruders": before.intruders,
        "shared_fuses": before.shared_fuses,
        "fuse_pressure": before.fuse_pressure,
        "blast_see_played": blast_see(board, played_move),
        "blast_see_best": best_blast,
        "material_before": before.material,
        "material_after": played.material,
        "material_best": best.material if best is not None else None,
        "ref_uci": ref_uci or None,
        "ref_type": refutation_type(after, ref_uci),
        "concepts_json": json.dumps(payload, sort_keys=True),
    }


def backfill_ply_concepts(db, limit: int | None = None) -> int:
    """Recompute and upsert ``ply_concepts`` for every stored ply.

    Pure Python and idempotent: no engine is started and no `plies` or
    `positions` row is touched. The refutation is the next ply's stored
    ``best_uci`` in the same game (``LEAD`` over the game's plies), not a new
    search. Returns the number of rows written; ``limit`` caps the plies
    processed for smoke runs and tests.
    """
    from . import store

    rows = db.execute(
        "SELECT game_id, ply, fen, uci, best_uci, "
        "LEAD(best_uci) OVER (PARTITION BY game_id ORDER BY ply) AS ref_uci "
        "FROM plies ORDER BY game_id, ply"
    ).fetchall()

    written = 0
    processed = 0
    current_game: str | None = None
    pending: list[dict] = []

    def flush() -> None:
        nonlocal pending
        if current_game is not None and pending:
            store.write_ply_concepts(db, current_game, pending)
            pending = []

    for row in rows:
        if limit is not None and processed >= limit:
            break
        game_id = row["game_id"]
        if current_game is not None and game_id != current_game:
            flush()
        current_game = game_id
        processed += 1

        try:
            record = concept_record(
                row["fen"], row["uci"], row["best_uci"], row["ref_uci"], row["ply"]
            )
        except Exception:  # noqa: BLE001 - one bad row must not abort the corpus
            record = None
        if record is not None:
            record["ply"] = row["ply"]
            pending.append(record)
            written += 1

        if processed % 1_000 == 0:
            print(
                f"ply_concepts: {processed} plies processed, {written} written",
                flush=True,
            )

    flush()
    return written


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.concepts",
        description="Print an atomic concept vector for a FEN as JSON, or "
        "backfill `ply_concepts` from the stored analysis.",
    )
    parser.add_argument("fen", nargs="?", help="atomic FEN")
    parser.add_argument("--ply", type=int, default=None, help="ply for phase")
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="recompute ply_concepts for stored plies (no engine)",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="max plies to backfill (smoke run)"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.backfill:
        from . import store

        db = store.connect()
        try:
            written = backfill_ply_concepts(db, args.limit)
        finally:
            db.close()
        print(f"ply_concepts: wrote {written} rows")
        return 0

    if not args.fen:
        parser.error("a FEN is required unless --backfill is given")
    board = chess.variant.AtomicBoard(args.fen)
    print(json.dumps(concept_dict(board, args.ply), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
