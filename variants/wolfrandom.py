"""WolfRandom openings for atomic chess.

WolfRandom is Atomic 960's cousin: instead of shuffling the back rank, it plays
three random legal moves for each side and then hands over a normal atomic game.
The point is not a new rule set. It is a position generator that removes the
first three moves of theory and asks both players to solve the position in front
of them.

The public generator (https://honey-motel.bnr.la/wolfrandom/) rejects lines that
are too one-sided. This module does the same locally, using the atomic
Fairy-Stockfish NNUE that the rest of the lab already treats as the gold
standard:

* the six plies are chosen uniformly from the perft-checked `AtomicBoard`;
* a line that ends early (king exploded, mate, stalemate) is discarded;
* the final position is evaluated from White's point of view, and a line is
  accepted only when its score is inside the requested pawn window;
* if no line fits, the least one-sided line found is returned with a warning
  rather than making the page wait forever.

The server owns the board, exactly as it does for every other move. Nothing in
this module accepts a FEN from the browser; a pasted line is replayed move by
move through `chess.variant.AtomicBoard`.
"""

from __future__ import annotations

import io
import random
import threading
import time
from dataclasses import dataclass

import chess
import chess.engine
import chess.pgn
import chess.variant

from . import puzzles

#: Three moves for each side.
PLIES = 6

#: A tight, human-scale default. The public generator defaults to +/-8; a
#: window that wide is useful for finding unusual positions, but it is not what
#: "balanced" means when the aim is positional practice.
DEFAULT_WINDOW = 1.0
MAX_WINDOW = 20.0

#: Search budget for the acceptance test. 20k atomic-NNUE nodes is enough to
#: separate "roughly equal" from "one side is already winning" and cheap enough
#: that a rejected line costs a fraction of a second.
EVAL_NODES = 20_000

#: Generation limits. A +/-1.0 window accepts roughly a quarter of random
#: lines, so 240 attempts is generous; the deadline keeps a pathological
#: request from occupying the hub indefinitely.
MAX_ATTEMPTS = 240
TIME_LIMIT = 25.0

#: Only one generation at a time. Each one owns a Fairy-Stockfish process, and
#: the server is single-user by construction.
_GENERATE_LOCK = threading.Lock()


class WolfRandomError(ValueError):
    """A line could not be generated, replayed, or understood."""


@dataclass(frozen=True)
class Evaluation:
    """A position score from White's point of view."""

    cp: int | None = None
    mate: int | None = None

    @property
    def pawns(self) -> float | None:
        return None if self.cp is None else self.cp / 100.0

    @property
    def text(self) -> str:
        if self.mate is not None:
            return f"{'+' if self.mate > 0 else '-'}M{abs(self.mate)}"
        if self.cp is None:
            return "unrated"
        return f"{self.cp / 100.0:+.2f}"


@dataclass(frozen=True)
class _Line:
    board: chess.variant.AtomicBoard
    moves: tuple[str, ...]
    sans: tuple[str, ...]
    captures: tuple[bool, ...]
    blasts: tuple[tuple[str, ...], ...]


def _pgn(sans: tuple[str, ...]) -> str:
    """A compact WolfRandom line, e.g. ``1. a4 b6 2. Ra3 e5 3. d3 Ba6``."""
    parts: list[str] = []
    for index in range(0, len(sans), 2):
        parts.append(f"{index // 2 + 1}.")
        parts.append(sans[index])
        if index + 1 < len(sans):
            parts.append(sans[index + 1])
    return " ".join(parts)


def _random_line(rng: random.Random) -> _Line | None:
    board = chess.variant.AtomicBoard()
    moves: list[str] = []
    sans: list[str] = []
    captures: list[bool] = []
    blasts: list[tuple[str, ...]] = []

    for _ in range(PLIES):
        if board.is_game_over(claim_draw=True):
            return None
        move = rng.choice(tuple(board.legal_moves))
        captures.append(board.is_capture(move))
        blasts.append(tuple(puzzles.blast_squares(board, move)))
        sans.append(board.san(move))
        moves.append(move.uci())
        board.push(move)

    # An opening that has already exploded a king is not an opening. Neither is
    # one where the side to move is mated or stalemated.
    if board.is_game_over(claim_draw=True):
        return None
    return _Line(board, tuple(moves), tuple(sans), tuple(captures), tuple(blasts))


def _evaluation_from_info(info: chess.engine.InfoDict) -> Evaluation | None:
    pov = info.get("score")
    if pov is None:
        return None
    white = pov.white()
    if white.is_mate():
        return Evaluation(mate=white.mate())
    return Evaluation(cp=white.score())


def _fsf_evaluate(engine: chess.engine.SimpleEngine, board: chess.Board,
                  nodes: int) -> Evaluation | None:
    return _evaluation_from_info(
        engine.analyse(board, chess.engine.Limit(nodes=nodes))
    )


def _core_evaluate(board: chess.Board, nodes: int) -> Evaluation | None:
    """Fallback when Fairy-Stockfish is not installed.

    The lab's own Rust engine is weaker, but it knows atomic material and king
    safety, which is enough to keep the generator useful before the FSF files
    are downloaded.
    """
    try:
        import atomic_core
    except ImportError:
        return None
    try:
        engine = atomic_core.Engine(tt_mb=32, quiescence=True)
        _uci, score, _depth, _nodes = engine.search(
            board.fen(), nodes=nodes, depth=64
        )
    except Exception:
        return None
    if abs(score) >= 29_000:
        mate = (30_000 - abs(score)) // 2
        if score < 0:
            mate = -mate
        if board.turn == chess.BLACK:
            mate = -mate
        return Evaluation(mate=mate)
    if board.turn == chess.BLACK:
        score = -score
    return Evaluation(cp=score)


def _payload(
    line: _Line,
    evaluation: Evaluation | None,
    *,
    attempts: int,
    lower: float,
    upper: float,
    warning: str | None = None,
) -> dict:
    last = chess.Move.from_uci(line.moves[-1])
    state = puzzles.state_for(
        line.board,
        "atomic",
        last=last,
        last_blast=list(line.blasts[-1]),
    )
    state["san"] = line.sans[-1]
    return {
        "variant": "atomic",
        "plies": PLIES,
        "moves": list(line.moves),
        "san": list(line.sans),
        "pgn": _pgn(line.sans),
        "fen": line.board.fen(),
        "eval": (round(evaluation.pawns, 2)
                 if evaluation and evaluation.pawns is not None else None),
        "eval_text": evaluation.text if evaluation else "unrated",
        "mate": evaluation.mate if evaluation else None,
        "attempts": attempts,
        "window": [lower, upper],
        "warning": warning,
        "history": [
            {
                "uci": uci,
                "san": san,
                "tag": "✹" if capture else "",
            }
            for uci, san, capture in zip(line.moves, line.sans, line.captures)
        ],
        "state": state,
    }


def _generate_with(evaluate, lower: float, upper: float, *,
                   seed: int | None, attempts: int) -> dict:
    rng = random.Random(seed)
    deadline = time.monotonic() + TIME_LIMIT
    best: tuple[float, _Line, Evaluation] | None = None
    tested = 0

    for attempt in range(1, attempts + 1):
        line = _random_line(rng)
        if line is None:
            continue
        tested += 1
        evaluation = evaluate(line.board)
        if evaluation is None:
            # No evaluator at all. Return the first complete legal line rather
            # than leaving the page empty; the warning says what happened.
            return _payload(
                line, None, attempts=attempt, lower=lower, upper=upper,
                warning="No evaluator was available, so this line was not "
                        "checked for balance.",
            )
        if evaluation.mate is not None:
            continue
        pawns = evaluation.pawns or 0.0
        if lower <= pawns <= upper:
            return _payload(line, evaluation, attempts=attempt,
                            lower=lower, upper=upper)
        distance = abs(pawns)
        if best is None or distance < best[0]:
            best = (distance, line, evaluation)
        if time.monotonic() >= deadline:
            break

    if best is None:
        raise WolfRandomError(
            "Could not generate a WolfRandom opening; every random line ended "
            "before move four."
        )
    _, line, evaluation = best
    return _payload(
        line, evaluation, attempts=tested, lower=lower, upper=upper,
        warning=(
            f"No line landed inside {lower:+.1f} to {upper:+.1f}; showing the "
            f"closest one ({evaluation.text})."
        ),
    )


def generate(
    lower: float = -DEFAULT_WINDOW,
    upper: float = DEFAULT_WINDOW,
    *,
    seed: int | None = None,
    attempts: int = MAX_ATTEMPTS,
) -> dict:
    """Generate one balanced WolfRandom opening.

    `lower` and `upper` are pawn units from White's point of view, matching the
    public generator's bounds. A symmetric window of +/-1.0 is the default.
    """
    try:
        lower = float(lower)
        upper = float(upper)
    except (TypeError, ValueError):
        raise WolfRandomError("bounds must be numbers") from None
    if lower > upper:
        raise WolfRandomError("the lower bound must not exceed the upper bound")
    lower = max(-MAX_WINDOW, min(MAX_WINDOW, lower))
    upper = max(-MAX_WINDOW, min(MAX_WINDOW, upper))
    attempts = max(1, min(int(attempts), MAX_ATTEMPTS))

    with _GENERATE_LOCK:
        try:
            from atomic.lab import fsf
        except ImportError:
            fsf = None
        fallback = lambda: _generate_with(  # noqa: E731 - one expression, used twice
            lambda board: _core_evaluate(board, EVAL_NODES),
            lower, upper, seed=seed, attempts=attempts,
        )
        if fsf is None:
            return fallback()
        try:
            with fsf.open_engine(fsf.FsfConfig(nodes=EVAL_NODES)) as engine:
                return _generate_with(
                    lambda board: _fsf_evaluate(engine, board, EVAL_NODES),
                    lower, upper, seed=seed, attempts=attempts,
                )
        except (fsf.FsfUnavailable, chess.engine.EngineError, OSError):
            # A broken FSF install should not make the whole feature disappear.
            return fallback()


def from_pgn(text: str, *, evaluate: bool = True) -> dict:
    """Replay a WolfRandom line pasted from the public generator.

    The line must be exactly three moves per side from the normal atomic start.
    `evaluate=False` exists for tests and for the no-engine path; the default
    annotates the position with the same atomic-NNUE score the generator uses.
    """
    if not isinstance(text, str) or not text.strip():
        raise WolfRandomError("paste a WolfRandom line first")
    try:
        game = chess.pgn.read_game(io.StringIO(text.strip()))
    except (ValueError, KeyError) as exc:
        raise WolfRandomError(f"could not read that PGN: {exc}") from None
    if game is None:
        raise WolfRandomError("could not read that PGN")

    board = chess.variant.AtomicBoard()
    moves: list[str] = []
    sans: list[str] = []
    captures: list[bool] = []
    blasts: list[tuple[str, ...]] = []

    for move in game.mainline_moves():
        if len(moves) >= PLIES:
            raise WolfRandomError("a WolfRandom opening has exactly 6 plies")
        if move not in board.legal_moves:
            raise WolfRandomError(
                f"illegal atomic move {move.uci()} in {board.fen()}"
            )
        captures.append(board.is_capture(move))
        blasts.append(tuple(puzzles.blast_squares(board, move)))
        sans.append(board.san(move))
        moves.append(move.uci())
        board.push(move)

    if len(moves) != PLIES:
        raise WolfRandomError(
            f"need 3 moves for each side (6 plies), got {len(moves)}"
        )
    if board.is_game_over(claim_draw=True):
        raise WolfRandomError("that line already ends the game")

    line = _Line(board, tuple(moves), tuple(sans), tuple(captures), tuple(blasts))
    evaluation = None
    warning = None
    if evaluate:
        with _GENERATE_LOCK:
            try:
                from atomic.lab import fsf
            except ImportError:
                fsf = None
            if fsf is None:
                evaluation = _core_evaluate(board, EVAL_NODES)
            else:
                try:
                    with fsf.open_engine(
                        fsf.FsfConfig(nodes=EVAL_NODES)
                    ) as engine:
                        evaluation = _fsf_evaluate(engine, board, EVAL_NODES)
                except (fsf.FsfUnavailable, chess.engine.EngineError, OSError):
                    evaluation = _core_evaluate(board, EVAL_NODES)
        if evaluation is None:
            warning = "No evaluator was available, so this line was not scored."
        elif evaluation.mate is not None or (
            evaluation.pawns is not None
            and abs(evaluation.pawns) > DEFAULT_WINDOW
        ):
            warning = (
                "This line is outside the balanced window "
                f"(engine: {evaluation.text})."
            )
    return _payload(
        line, evaluation, attempts=0,
        lower=-DEFAULT_WINDOW, upper=DEFAULT_WINDOW, warning=warning,
    )


__all__ = [
    "DEFAULT_WINDOW",
    "EVAL_NODES",
    "Evaluation",
    "MAX_ATTEMPTS",
    "MAX_WINDOW",
    "PLIES",
    "WolfRandomError",
    "from_pgn",
    "generate",
]
