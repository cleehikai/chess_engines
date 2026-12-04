"""Minimal-pair counterfactuals: the smallest board edit that flips a verdict.

The counterfactual layer of the explanation contract
(``docs/explainability-research.md`` 5.2, item 5). Given a judged ply, the
question is not "what should you have played" - that is the engine's move and
it is already stored - but "what single fact about the position, if it were
different, would make the move fine?". The answer is a *minimal pair*: the
played position and a near-identical one whose evaluation differs by at least
the threshold.

The search is deliberately shallow. Candidates are the legal best move plus
one-edit board variants: relocations of the fused units, the enemy attackers,
and the two kings; adding or removing a pawn/blocker on the key squares; and a
labelled side-to-move toggle. Every candidate is one edit at most, so "smallest"
means "fewest squares touched", not "cheapest engine search".

Two honesty constraints matter:

- The engine's own move is always the first counterfactual and it always has
  zero edits. If it clears the threshold it wins by construction. The edit
  search explains *why* the move works; it is not a proof that no other
  explanation exists.
- A live search is never deeper than ``nodes`` (default 50k) and cached
  positions are always reused. No corpus re-analysis happens here.

The evaluation function is injectable so tests (and other callers) can use a
fake scorer and make no engine calls at all.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import textwrap
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable

import chess
import chess.variant

from . import analysis, concepts, store, winrate

#: One edit per candidate is the contract; the parameter exists so a caller can
#: ask for the zero-edit best move only, not so this module can go deeper.
DEFAULT_MAX_EDITS = 1

#: Relocations are ordered by distance from the piece's original square and
#: capped. The explanatory relocations are local (Qe2-f1 is one square); an
#: exhaustive sweep of a 60-square board would cost an engine search per empty
#: square for no extra explanation. This is a cost bound, not a claim of
#: completeness - see the module caveat.
MAX_DESTINATIONS = 24

#: How many alternatives the UI gets after the best edit.
MAX_ALTERNATIVES = 5

#: Default live budget per candidate position, in engine nodes.
DEFAULT_NODES = 50_000

_PIECE_NAME = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}

_COLOR_NAME = {chess.WHITE: "white", chess.BLACK: "black"}


@dataclass(frozen=True)
class Edit:
    """One evaluated counterfactual position.

    ``kind`` is one of ``best_move`` / ``relocate`` / ``add`` / ``remove`` /
    ``turn``. ``edits`` counts squares touched: 0 for the legal best move and 1
    for every board edit. ``win_before`` is the played move's win% and
    ``win_after`` the candidate's, both from the original mover's perspective;
    ``improvement`` is their difference. ``concepts`` is the concept vector of
    the candidate position, again from the original mover's view.
    """

    kind: str
    description: str
    fen: str
    move_uci: str | None
    edits: int
    win_before: float
    win_after: float
    improvement: float
    concepts: dict


@dataclass(frozen=True)
class Candidate:
    """An unevaluated board edit produced by :func:`generate_edits`.

    Kept separate from :class:`Edit` because ``generate_edits`` is pure Python
    and must not evaluate anything. ``move_uci`` is set only for the legal best
    move; board edits have no move attached.
    """

    kind: str
    description: str
    fen: str
    move_uci: str | None
    edits: int


@dataclass(frozen=True)
class MinimalPair:
    """The played position, its best counterfactual, and the reason it flips."""

    game_id: str
    ply: int
    played_san: str
    best_san: str | None
    played_fen: str
    best: Edit | None
    alternatives: tuple[Edit, ...]
    threshold: float
    note: str


def _as_color(perspective: chess.Color | str | None, default: chess.Color) -> chess.Color:
    """Accept ``chess.WHITE`` / ``"white"`` (and the black equivalents)."""
    if perspective is None:
        return default
    if isinstance(perspective, str):
        return chess.WHITE if perspective.lower() == "white" else chess.BLACK
    return perspective


def _usable_board(board: chess.Board) -> bool:
    """True when ``board`` is valid and the side to move still has a king.

    ``AtomicBoard.is_valid()`` alone is not enough: a position whose king has
    just been exploded is a legitimate *terminal* atomic position and reports
    valid with ``status() == 0``, but it is useless as a counterfactual here
    because there is no move to evaluate. The explicit king check is the
    contract this module advertises.
    """
    if not board.is_valid():
        return False
    return board.king(board.turn) is not None


def is_usable(fen: str) -> bool:
    """Public form of :func:`_usable_board` for a FEN string."""
    try:
        board = chess.variant.AtomicBoard(fen)
    except (ValueError, TypeError):
        return False
    return _usable_board(board)


def _clean(board: chess.Board) -> chess.Board:
    """A stack-free copy with move-history-dependent fields cleared.

    Manual board edits do not come with a history, so the en-passant square and
    castling rights are meaningless and would make ``is_valid`` reject an
    otherwise fine position.
    """
    clone = board.copy(stack=False)
    clone.ep_square = None
    clone.castling_rights = 0
    clone.halfmove_clock = 0
    return clone


def _piece_label(piece: chess.Piece) -> str:
    return f"{_COLOR_NAME[piece.color]} {_PIECE_NAME.get(piece.piece_type, 'piece')}"


def _relocation_suffix(
    board: chess.Board, piece: chess.Piece, source: int, target: int, color: chess.Color
) -> str:
    """``" off the king ring"`` / ``" onto the king ring"`` when relevant."""
    if piece.color != color:
        return ""
    ring = concepts.king_ring(board, color)
    if source in ring and target not in ring:
        return " off the king ring"
    if target in ring:
        return " onto the king ring"
    return ""


def _destinations(board: chess.Board, source: int) -> list[int]:
    """Empty squares ordered by distance from ``source``, capped for cost."""
    empty = [square for square in chess.SQUARES if board.piece_at(square) is None]
    empty.sort(key=lambda square: chess.square_distance(source, square))
    return empty[:MAX_DESTINATIONS]


def generate_edits(
    board: chess.Board,
    played_move: chess.Move,
    best_move: chess.Move | None,
    perspective: chess.Color | str | None,
    *,
    max_edits: int = DEFAULT_MAX_EDITS,
) -> list[Candidate]:
    """Every one-edit counterfactual worth evaluating, best move first.

    The candidates, in order:

    1. the legal engine best move (0 edits) - always first when it is legal;
    2. one-square relocations, to empty squares, of the fused friendly units on
       the mover's king ring, the enemy attackers whose capture explodes the
       king, the mover's king, and the enemy king;
    3. adding a friendly pawn blocker, or removing a non-king unit, on a key
       square (a fuse square, an attacker's line, or a king-ring square);
    4. the side-to-move toggle, labelled as a thought experiment.

    Candidates are deduplicated by FEN and filtered through :func:`is_usable`,
    so a malformed or kingless edit never reaches the evaluator. The function
    is pure Python and starts no engine.
    """
    color = _as_color(perspective, board.turn)
    out: list[Candidate] = []
    seen: set[str] = set()

    def emit(
        kind: str,
        description: str,
        candidate: chess.Board,
        move_uci: str | None,
        edits: int,
    ) -> None:
        if edits > max_edits or not _usable_board(candidate):
            return
        fen = candidate.fen()
        if fen == board.fen() or fen in seen:
            return
        seen.add(fen)
        out.append(Candidate(kind, description, fen, move_uci, edits))

    if best_move is not None and best_move in board.legal_moves:
        after = board.copy(stack=False)
        after.push(best_move)
        try:
            best_san = board.san(best_move)
            played_san = board.san(played_move)
        except ValueError:
            best_san = best_move.uci()
            played_san = played_move.uci()
        emit(
            "best_move",
            f"Play {best_san} instead of {played_san} (engine best).",
            after,
            best_move.uci(),
            0,
        )

    if max_edits < 1:
        return out

    sources: list[int] = []

    def remember(square: int | None) -> None:
        if square is not None and square not in sources:
            sources.append(square)

    for square in concepts.fuses(board, color):
        remember(square)
    for move in concepts.fuse_moves(board, color):
        remember(move.from_square)
    remember(board.king(color))
    remember(board.king(not color))

    for source in sources:
        piece = board.piece_at(source)
        if piece is None:
            continue
        label = _piece_label(piece)
        for target in _destinations(board, source):
            clone = _clean(board)
            clone.remove_piece_at(source)
            clone.set_piece_at(target, piece)
            suffix = _relocation_suffix(board, piece, source, target, color)
            emit(
                "relocate",
                f"Move the {label} from {chess.square_name(source)} to "
                f"{chess.square_name(target)}{suffix}.",
                clone,
                None,
                1,
            )

    key_squares: set[int] = set(concepts.fuses(board, color))
    key_squares |= set(concepts.king_ring(board, color))
    for move in concepts.fuse_moves(board, color):
        key_squares.add(move.from_square)
        try:
            key_squares |= set(
                chess.SquareSet.between(move.from_square, move.to_square)
            )
        except ValueError:
            pass

    for square in sorted(key_squares):
        piece = board.piece_at(square)
        if piece is None:
            clone = _clean(board)
            clone.set_piece_at(square, chess.Piece(chess.PAWN, color))
            emit(
                "add",
                f"Add a {_COLOR_NAME[color]} pawn on {chess.square_name(square)} "
                "as a blocker.",
                clone,
                None,
                1,
            )
        elif piece.piece_type != chess.KING:
            clone = _clean(board)
            clone.remove_piece_at(square)
            emit(
                "remove",
                f"Remove the {_piece_label(piece)} from "
                f"{chess.square_name(square)}.",
                clone,
                None,
                1,
            )

    clone = _clean(board)
    clone.turn = not clone.turn
    emit(
        "turn",
        f"Thought experiment: give the move to {_COLOR_NAME[not color]} "
        "(not a legal continuation of the game).",
        clone,
        None,
        1,
    )
    return out


def evaluate_fen(
    db: sqlite3.Connection,
    fen: str,
    nodes: int = DEFAULT_NODES,
    *,
    perspective: chess.Color | str | None = None,
    multipv: int = 1,
    model: winrate.WinModel | None = None,
) -> tuple[float, list]:
    """Win% and engine lines for ``fen``, cached-first.

    The returned win% is for ``perspective`` - by default the side to move in
    ``fen``, but callers evaluating a position *after* a move pass the mover's
    colour so the number stays comparable with the played move's win%.
    ``analysis.evaluate_now`` is only called when the exact cache key is absent;
    otherwise the stored lines are read.

    The function is the default evaluator for :func:`find_minimal_pair`; passing
    a different callable there keeps the module engine-free.
    """
    board = chess.variant.AtomicBoard(fen)
    target = _as_color(perspective, board.turn)
    lines = analysis.cached_lines(db, fen, nodes, multipv)
    if not lines:
        lines = analysis.evaluate_now(db, fen, nodes=nodes, multipv=multipv)
    if not lines:
        return 50.0, []
    score_model = model or winrate.load()
    win = float(lines[0].win_pct(score_model))
    if target != board.turn:
        win = 100.0 - win
    return win, lines


def _score(result: Any) -> float:
    """Accept ``float`` or ``(float, lines)`` from an injected evaluator."""
    if isinstance(result, tuple):
        result = result[0]
    return float(result)


def _fuse_count(fen: str, color: chess.Color) -> int:
    try:
        board = chess.variant.AtomicBoard(fen)
    except ValueError:
        return 0
    return len(concepts.fuses(board, color))


def _note(
    *,
    best: Edit | None,
    played_fen: str,
    best_san: str | None,
    color: chess.Color,
    threshold: float,
    max_edits: int,
    top_improvement: float | None,
) -> str:
    """The concept-level sentence that explains the smallest counterfactual."""
    if best is None:
        if top_improvement is None:
            return (
                "no flip found: no candidate position could be evaluated at this "
                "budget."
            )
        return (
            f"no flip found: no edit within {max_edits} square(s) clears "
            f"{threshold:.0f} win%; best improvement was "
            f"{top_improvement:+.1f} win%."
        )

    before = _fuse_count(played_fen, color)
    after = _fuse_count(best.fen, color)
    fuse_text = f"fuse {before} -> {after}"
    if best.kind == "best_move":
        lead = (
            f"the engine's move {best_san or best.move_uci} is the smallest "
            f"counterfactual ({fuse_text})"
        )
    else:
        lead = (
            f"the smallest counterfactual is one {best.kind} edit: "
            f"{best.description.rstrip('.')} ({fuse_text})"
        )
    return (
        f"{lead}; improvement {best.improvement:+.1f} win% clears the "
        f"{threshold:.0f} win% threshold."
    )


def find_minimal_pair(
    db: sqlite3.Connection,
    game_id: str,
    ply: int,
    *,
    evaluator: Callable[[str], Any] | None = None,
    nodes: int = DEFAULT_NODES,
    threshold: float = 20.0,
    max_edits: int = DEFAULT_MAX_EDITS,
) -> MinimalPair:
    """Find the smallest board edit that raises the played move's win% enough.

    ``evaluator`` is ``callable(fen) -> win%`` (or ``(win%, lines)``), where the
    number is from the original mover's perspective. The default is
    :func:`evaluate_fen` at ``nodes``; tests inject a fake. Candidates below
    ``threshold`` are dropped, and the survivors are sorted by
    ``(edits, -improvement)``: a one-square edit never beats the legal best
    move, and among equal edit counts the biggest improvement wins.

    Raises ``KeyError`` when the ply is not in the store, and ``ValueError``
    when its stored played move is not legal in its stored FEN.
    """
    row = db.execute(
        "SELECT * FROM plies WHERE game_id = ? AND ply = ?", (game_id, ply)
    ).fetchone()
    if row is None:
        raise KeyError(f"no ply {ply} for game {game_id!r} in the store")

    try:
        board = chess.variant.AtomicBoard(row["fen"])
    except ValueError as exc:
        raise ValueError(f"malformed stored FEN for {game_id!r} ply {ply}: {exc}") from exc
    played_move = None
    if row["uci"]:
        try:
            move = chess.Move.from_uci(row["uci"])
        except ValueError:
            move = None
        if move is not None and move in board.legal_moves:
            played_move = move
    if played_move is None:
        raise ValueError(
            f"stored played move {row['uci']!r} is not legal for {game_id!r} "
            f"ply {ply}"
        )

    best_move = None
    if row["best_uci"]:
        try:
            candidate = chess.Move.from_uci(row["best_uci"])
        except ValueError:
            candidate = None
        if candidate is not None and candidate in board.legal_moves:
            best_move = candidate
    best_san = row["best_san"]
    if best_san is None and best_move is not None:
        try:
            best_san = board.san(best_move)
        except ValueError:
            best_san = best_move.uci()

    color = board.turn
    if evaluator is None:
        def evaluate(fen: str) -> Any:
            return evaluate_fen(db, fen, nodes, perspective=color)
    else:
        evaluate = evaluator

    if row["win_after"] is not None:
        played_win = float(row["win_after"])
    else:
        after = board.copy(stack=False)
        after.push(played_move)
        played_win = _score(evaluate(after.fen()))

    candidates = generate_edits(
        board, played_move, best_move, color, max_edits=max_edits
    )

    evaluated: list[tuple[Candidate, float, float]] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate.fen in seen:
            continue
        seen.add(candidate.fen)
        try:
            win = _score(evaluate(candidate.fen))
        except Exception:  # noqa: BLE001 - one bad candidate must not stop the rest
            continue
        evaluated.append((candidate, win, win - played_win))

    clearing = [item for item in evaluated if item[2] >= threshold]
    clearing.sort(key=lambda item: (item[0].edits, -item[2]))

    def to_edit(item: tuple[Candidate, float, float]) -> Edit:
        candidate, win, improvement = item
        try:
            vector = concepts.concept_dict(
                chess.variant.AtomicBoard(candidate.fen), ply, color
            )
        except ValueError:
            vector = {}
        return Edit(
            kind=candidate.kind,
            description=candidate.description,
            fen=candidate.fen,
            move_uci=candidate.move_uci,
            edits=candidate.edits,
            win_before=played_win,
            win_after=win,
            improvement=improvement,
            concepts=vector,
        )

    best = to_edit(clearing[0]) if clearing else None
    alternatives = tuple(
        to_edit(item) for item in clearing[1 : 1 + MAX_ALTERNATIVES]
    )
    top_improvement = max((item[2] for item in evaluated), default=None)

    return MinimalPair(
        game_id=game_id,
        ply=ply,
        played_san=row["san"],
        best_san=best_san,
        played_fen=row["fen"],
        best=best,
        alternatives=alternatives,
        threshold=float(threshold),
        note=_note(
            best=best,
            played_fen=row["fen"],
            best_san=best_san,
            color=color,
            threshold=threshold,
            max_edits=max_edits,
            top_improvement=top_improvement,
        ),
    )


def render(pair: MinimalPair, *, width: int = 88) -> str:
    """Human-readable minimal pair, with alternatives for the UI."""
    width = max(40, width)
    lines = [
        f"{pair.game_id}  ply {pair.ply}  played {pair.played_san}"
        f"  best {pair.best_san or 'not stored'}"
    ]
    if pair.best is None:
        lines.append(textwrap.fill(pair.note, width=width, subsequent_indent="  "))
        return "\n".join(lines)

    lines.append(
        f"best counterfactual: {pair.best.kind} ({pair.best.edits} edit"
        f"{'' if pair.best.edits == 1 else 's'})  win "
        f"{pair.best.win_before:.1f} -> {pair.best.win_after:.1f} "
        f"({pair.best.improvement:+.1f})"
    )
    lines.append("  " + textwrap.fill(pair.best.description, width=width - 2))
    lines.append("  " + pair.best.fen)
    if pair.alternatives:
        lines.append("alternatives:")
        for edit in pair.alternatives:
            lines.append(
                f"  {edit.kind} ({edit.edits} edit): {edit.description} "
                f"win {edit.win_after:.1f} ({edit.improvement:+.1f})"
            )
            lines.append("    " + edit.fen)
    lines.append("")
    lines.append(textwrap.fill(pair.note, width=width, subsequent_indent="  "))
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.minimal",
        description="Find the smallest board edit that flips a flagged move.",
    )
    parser.add_argument("game_id", help="lichess game id")
    parser.add_argument("--ply", type=int, required=True, help="0-based ply")
    parser.add_argument(
        "--nodes",
        type=int,
        default=DEFAULT_NODES,
        help=f"live node budget per uncached position (default {DEFAULT_NODES:,})",
    )
    parser.add_argument("--json", action="store_true", help="print the dataclass as JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        with store.open_db() as db:
            pair = find_minimal_pair(
                db, args.game_id, args.ply, nodes=args.nodes
            )
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        # evaluate_now() uses the module-level warm sessions, whose engine
        # threads are non-daemon; leaving them open hangs interpreter shutdown.
        analysis.LIVE.close()

    if args.json:
        print(json.dumps(asdict(pair), indent=2, sort_keys=True))
    else:
        print(render(pair))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
