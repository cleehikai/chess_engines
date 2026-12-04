"""Fairy-Stockfish adapter for three-check — the gold standard.

FSF with the 3check NNUE net (`3check-cb5f517c228b.nnue`, +200 Elo over its own
handcrafted eval) is the strongest publicly available three-check engine. As in
the atomic lab we never try to beat it at full strength; we *throttle* it to a
ladder of node limits and read off where each method lands on that ladder.

Why node limits rather than `Skill Level` or `UCI_LimitStrength`:
  - Node limits are deterministic and hardware-independent.
  - `UCI_LimitStrength`/`UCI_Elo` is calibrated for standard chess and means
    nothing in three-check.
  - `Skill Level` injects random move-picking noise, which inflates variance.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Iterator

import chess
import chess.engine

from . import config

#: Throttle ladder, in nodes/move. Each rung is roughly a fixed Elo step apart
#: because strength is ~logarithmic in nodes.
LADDER = (1_000, 4_000, 16_000, 64_000, 256_000, 1_024_000)


class FsfUnavailable(RuntimeError):
    """Raised when the Fairy-Stockfish binary or its NNUE net is missing."""


def check_available() -> None:
    if not config.FSF_EXE.exists():
        raise FsfUnavailable(
            f"Fairy-Stockfish not found at {config.FSF_EXE}. "
            "Copy it into threecheck/bin or set THREECHECK_FSF."
        )


@dataclass(frozen=True)
class FsfConfig:
    """One rung of the ladder, i.e. one concrete opponent."""

    nodes: int = 64_000
    threads: int = 1
    hash_mb: int = 64
    use_nnue: bool = True

    @property
    def name(self) -> str:
        tag = "nnue" if self.use_nnue else "hce"
        return f"fsf-{tag}-{self.nodes // 1000}kn"

    @property
    def limit(self) -> chess.engine.Limit:
        return chess.engine.Limit(nodes=self.nodes)


@contextlib.contextmanager
def open_engine(cfg: FsfConfig) -> Iterator[chess.engine.SimpleEngine]:
    """Open a configured Fairy-Stockfish session for three-check play.

    `UCI_Variant` is deliberately *not* set here: python-chess manages it and
    derives it from `board.uci_variant`, sending "3check" on every position
    that is a `ThreeCheckBoard`. Setting it manually raises EngineError.
    """
    check_available()
    engine = chess.engine.SimpleEngine.popen_uci(str(config.FSF_EXE))
    try:
        options: dict[str, object] = {
            "Threads": cfg.threads,
            "Hash": cfg.hash_mb,
            "Use NNUE": cfg.use_nnue,
        }
        if cfg.use_nnue:
            if not config.FSF_NNUE.exists():
                raise FsfUnavailable(
                    f"3check NNUE net not found at {config.FSF_NNUE}. "
                    "Download it from the Fairy-Stockfish NNUE page."
                )
            options["EvalFile"] = str(config.FSF_NNUE)
        engine.configure(options)
        yield engine
    finally:
        engine.quit()


def analyse(board: chess.Board, cfg: FsfConfig) -> chess.engine.InfoDict:
    """One-shot analysis. Convenience only — reuse a session for many calls."""
    with open_engine(cfg) as engine:
        return engine.analyse(board, cfg.limit)
