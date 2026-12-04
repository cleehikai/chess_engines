"""The `Method` interface — one implementation per engine idea under test.

Same contract as the atomic lab:

    a method receives a position and a compute budget, and returns a move.

The budget is one currency for every method (`Budget`), so a gauntlet at
"64k nodes" means the same thing whether the method is alpha-beta, greedy, or
a future policy net.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import chess
import chess.variant

#: Standard-chess piece values, slightly adjusted for three-check: bishops and
#: queens a touch up (they use the long lines), knights a touch down (they do
#: not give checks from a distance). Mirrors `piece_value` in the Rust core.
PIECE_VALUES: dict[chess.PieceType, int] = {
    chess.PAWN: 100,
    chess.KNIGHT: 310,
    chess.BISHOP: 345,
    chess.ROOK: 500,
    chess.QUEEN: 980,
    chess.KING: 0,
}


@dataclass(frozen=True)
class Budget:
    """A compute budget. Exactly one field should be set."""

    nodes: int | None = None
    depth: int | None = None
    seconds: float | None = None

    def __post_init__(self) -> None:
        given = [f for f in (self.nodes, self.depth, self.seconds) if f is not None]
        if len(given) != 1:
            raise ValueError("Budget takes exactly one of nodes/depth/seconds")

    @property
    def currency(self) -> str:
        if self.nodes is not None:
            return "nodes"
        if self.depth is not None:
            return "depth"
        return "seconds"

    def __str__(self) -> str:
        if self.nodes is not None:
            return f"{self.nodes}n"
        if self.depth is not None:
            return f"d{self.depth}"
        return f"{self.seconds}s"


@runtime_checkable
class Method(Protocol):
    """A three-check move chooser under test."""

    name: str

    def supports(self, budget: Budget) -> bool:
        """Whether this method can honour `budget`'s currency."""

    def choose(self, board: chess.variant.ThreeCheckBoard, budget: Budget) -> chess.Move:
        """Return a legal move for `board`, spending at most `budget`."""

    def reset(self) -> None:
        """Clear per-game state (transposition table, search tree, ...)."""


class BaseMethod:
    """Convenience base: no state, supports every currency."""

    name = "unnamed"

    def supports(self, budget: Budget) -> bool:  # noqa: ARG002
        return True

    def reset(self) -> None:
        return None


# --------------------------------------------------------------------------
# M0 — the floor. Not serious engines; they exercise the harness end to end
# and give every later Elo a known floor to sit above.
# --------------------------------------------------------------------------


class RandomMethod(BaseMethod):
    """Uniformly random legal move."""

    name = "M0-random"

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)

    def choose(self, board: chess.variant.ThreeCheckBoard, budget: Budget) -> chess.Move:  # noqa: ARG002
        return self._rng.choice(list(board.legal_moves))


def material_balance(board: chess.variant.ThreeCheckBoard, color: chess.Color) -> int:
    total = 0
    for piece_type, value in PIECE_VALUES.items():
        if not value:
            continue
        total += value * len(board.pieces(piece_type, color))
        total -= value * len(board.pieces(piece_type, not color))
    return total


class GreedyCheckMethod(BaseMethod):
    """One-ply greedy: win now, else give check, else take material.

    Deliberately shallow, but it is *three-check*-shallow rather than
    chess-shallow: it knows that its last check wins, that any check advances a
    win condition, and that material is only a tiebreaker. A standard-chess
    greedy engine would miss all three.
    """

    name = "M0-greedy"

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)

    def choose(self, board: chess.variant.ThreeCheckBoard, budget: Budget) -> chess.Move:  # noqa: ARG002
        me = board.turn
        remaining = board.remaining_checks[me]
        best_score = None
        best_moves: list[chess.Move] = []
        for move in board.legal_moves:
            gives = board.gives_check(move)
            board.push(move)
            try:
                if board.is_variant_loss():  # the opponent just lost
                    return move
                if board.is_checkmate():
                    return move
                score = material_balance(board, me)
                if gives:
                    # The last check is the win; earlier checks are worth a
                    # queen-ish amount of initiative, more when closer to the
                    # finish.
                    score += 900 if remaining <= 1 else 350 if remaining == 2 else 160
            finally:
                board.pop()
            if best_score is None or score > best_score:
                best_score, best_moves = score, [move]
            elif score == best_score:
                best_moves.append(move)
        return self._rng.choice(best_moves)


# --------------------------------------------------------------------------
# M1 — three-check-native handcrafted eval + alpha-beta on the Rust core.
# --------------------------------------------------------------------------

#: The evaluation terms M1 can switch on. Mirrors `EVAL_TERMS` in the Rust
#: crate; kept here so `lab` can enumerate ablations without importing the
#: extension module (which may not be built yet).
EVAL_TERMS = (
    "material",
    "check_progress",
    "king_pressure",
    "open_lines",
    "pawn_shield",
    "mobility",
    "pst",
)


class AlphaBetaMethod(BaseMethod):
    """Alpha-beta with a three-check-native handcrafted evaluation.

    Delegates everything expensive to `threecheck_core`. The Python side only
    translates between `chess.variant.ThreeCheckBoard` and FENs, which costs
    one FEN round-trip per move — negligible next to a 100k-node search.
    """

    name = "M1-alphabeta"

    def __init__(
        self,
        terms: Sequence[str] | None = None,
        tt_mb: int = 64,
        name: str | None = None,
        quiescence: bool = True,
    ) -> None:
        try:
            import threecheck_core
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise SystemExit(
                "M1 needs the Rust core; run `python -m lab.build_core` "
                "from the threecheck directory"
            ) from exc
        unknown = set(terms or ()) - set(EVAL_TERMS)
        if unknown:
            raise ValueError(
                f"unknown eval term(s) {sorted(unknown)}; known: {', '.join(EVAL_TERMS)}"
            )
        self._terms = tuple(terms) if terms is not None else EVAL_TERMS
        self._quiescence = quiescence
        self._engine = threecheck_core.Engine(
            terms=list(self._terms) if terms is not None else None,
            tt_mb=tt_mb,
            quiescence=quiescence,
        )
        if name is not None:
            self.name = name
        elif terms is not None:
            missing = [t for t in EVAL_TERMS if t not in self._terms]
            if missing:
                self.name = "M1-no-" + "-".join(missing)

    @property
    def terms(self) -> tuple[str, ...]:
        return self._terms

    def supports(self, budget: Budget) -> bool:
        # Seconds are deliberately unsupported: a wall-clock budget would make
        # results depend on what else the machine is doing.
        return budget.nodes is not None or budget.depth is not None

    def choose(self, board: chess.variant.ThreeCheckBoard, budget: Budget) -> chess.Move:
        uci, _score, _depth, _nodes = self._engine.search(
            board.fen(),
            nodes=budget.nodes if budget.nodes is not None else 2**60,
            depth=budget.depth if budget.depth is not None else 64,
        )
        if uci is None:
            raise RuntimeError(f"no move returned for {board.fen()}")
        return chess.Move.from_uci(uci)

    def reset(self) -> None:
        self._engine.clear()


def _ablation(term: str):
    """Build a factory for M1 with exactly one evaluation term removed."""
    remaining = [t for t in EVAL_TERMS if t != term]

    def factory(**kwargs) -> AlphaBetaMethod:
        return AlphaBetaMethod(terms=remaining, **kwargs)

    return factory


REGISTRY: dict[str, object] = {
    RandomMethod.name: RandomMethod,
    GreedyCheckMethod.name: GreedyCheckMethod,
    AlphaBetaMethod.name: AlphaBetaMethod,
    # The material-only control: alpha-beta with no three-check knowledge.
    # Every other M1 number should be read against this.
    "M1-material-only": lambda **kw: AlphaBetaMethod(
        terms=["material"], name="M1-material-only", **kw
    ),
    **{f"M1-no-{term}": _ablation(term) for term in EVAL_TERMS},
    "M1-noqs": lambda **kw: AlphaBetaMethod(quiescence=False, name="M1-noqs", **kw),
    "M1-noqs-no-check_progress": lambda **kw: AlphaBetaMethod(
        terms=[t for t in EVAL_TERMS if t != "check_progress"],
        quiescence=False,
        name="M1-noqs-no-check_progress",
        **kw,
    ),
}


def build(name: str, **kwargs) -> Method:
    """Instantiate a registered method by name."""
    try:
        factory = REGISTRY[name]
    except KeyError:
        raise SystemExit(
            f"unknown method {name!r}; known: {', '.join(sorted(REGISTRY))}"
        ) from None
    return factory(**kwargs)


__all__ = [
    "AlphaBetaMethod",
    "BaseMethod",
    "Budget",
    "EVAL_TERMS",
    "GreedyCheckMethod",
    "Method",
    "PIECE_VALUES",
    "RandomMethod",
    "REGISTRY",
    "build",
]
