"""Live engine analysis for the shared hub.

The Play view owns the game; this module only answers "what does the engine
think of this position?" for the review/analysis panel. It is deliberately
separate from `EngineHolder`:

* Play uses the lab's own M1 engine at the difficulty selected in the UI.
* Review uses Fairy-Stockfish with the variant's NNUE, the same reference the
  rest of the repository measures against.

Sessions are kept open and warmed by a lock. Arrowing through a game asks for
one position after another, and paying the process launch on every ply would
make the panel feel worse than the engine actually is.
"""

from __future__ import annotations

import json
import math
import threading
from functools import lru_cache
from pathlib import Path

import chess
import chess.engine
import chess.variant

from . import puzzles

ROOT = Path(__file__).resolve().parent.parent
ATOMIC_WINRATE = ROOT / "atomic" / "data" / "winrate_atomic.json"

DEFAULT_NODES = 120_000
DEFAULT_MULTIPV = 3
MAX_NODES = 2_000_000


class AnalysisError(ValueError):
    """The position could not be analysed."""


@lru_cache(maxsize=2)
def _win_model(variant: str) -> tuple[float, float]:
    """`(a, k)` for win% = 100 / (1 + exp(-(a + k*cp))).

    Atomic uses the fitted model in `atomic/data/winrate_atomic.json`. There is
    no fitted 3-check model in the repository, so that variant falls back to
    Lichess's standard-chess slope and the panel says "win%" without pretending
    it is a different calibration.
    """
    if variant == "atomic":
        try:
            raw = json.loads(ATOMIC_WINRATE.read_text(encoding="utf-8"))
            return float(raw["a"]), float(raw["k"])
        except (OSError, ValueError, KeyError):
            pass
    return 0.0, 0.00368208


def _win_pct(cp: int | None, mate: int | None, model: tuple[float, float]) -> float:
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    if cp is None:
        return 50.0
    a, k = model
    cp = max(-2_000, min(2_000, cp))
    return 100.0 / (1.0 + math.exp(-(a + k * cp)))


def _engine_paths(variant: str):
    if variant == "atomic":
        from atomic.lab import config
    elif variant == "3check":
        from threecheck.lab import config
    else:
        raise AnalysisError(f"unknown variant {variant!r}")
    return config.FSF_EXE, config.FSF_NNUE


class _Analyzer:
    """One warm Fairy-Stockfish session per variant."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._engines: dict[str, chess.engine.SimpleEngine] = {}

    def _open(self, variant: str) -> chess.engine.SimpleEngine:
        exe, net = _engine_paths(variant)
        if not exe.exists():
            raise AnalysisError(f"Fairy-Stockfish not found at {exe}")
        engine = chess.engine.SimpleEngine.popen_uci(str(exe))
        options: dict[str, object] = {"Threads": 1, "Hash": 128}
        if net.exists():
            options["Use NNUE"] = True
            options["EvalFile"] = str(net)
        else:
            options["Use NNUE"] = False
        try:
            engine.configure(options)
        except Exception:
            engine.quit()
            raise
        return engine

    def _engine(self, variant: str) -> chess.engine.SimpleEngine:
        engine = self._engines.get(variant)
        if engine is None:
            engine = self._open(variant)
            self._engines[variant] = engine
        return engine

    def _drop(self, variant: str) -> None:
        engine = self._engines.pop(variant, None)
        if engine is not None:
            try:
                engine.quit()
            except Exception:
                pass

    def analyse(self, variant: str, fen: str, nodes: int, multipv: int) -> dict:
        board = puzzles.board_for(variant, fen)
        turn = "white" if board.turn == chess.WHITE else "black"
        if board.is_game_over(claim_draw=True):
            return {
                "variant": variant,
                "fen": fen,
                "turn": turn,
                "over": True,
                "result": board.result(claim_draw=True),
                "lines": [],
                "nodes": 0,
            }

        nodes = max(1_000, min(int(nodes), MAX_NODES))
        multipv = max(1, min(int(multipv), 4))
        with self._lock:
            for attempt in range(2):
                engine = self._engine(variant)
                try:
                    infos = engine.analyse(
                        board,
                        chess.engine.Limit(nodes=nodes),
                        multipv=multipv,
                    )
                    break
                except chess.engine.EngineError:
                    self._drop(variant)
                    if attempt:
                        raise AnalysisError("the analysis engine stopped responding")
                except OSError as exc:
                    self._drop(variant)
                    raise AnalysisError(f"could not run the analysis engine: {exc}") from exc

        if isinstance(infos, dict):
            infos = [infos]

        model = _win_model(variant)
        lines = []
        depth = 0
        for info in infos:
            score = info.get("score")
            pv = info.get("pv") or []
            if score is None or not pv:
                continue
            pov = score.pov(board.turn)
            cp = None if pov.is_mate() else pov.score()
            mate = pov.mate() if pov.is_mate() else None
            sans, ucis = _variation(board, pv)
            if not ucis:
                continue
            depth = max(depth, int(info.get("depth") or 0))
            lines.append({
                "uci": ucis[0],
                "san": sans[0],
                "cp": cp,
                "mate": mate,
                "win": round(_win_pct(cp, mate, model), 1),
                "depth": info.get("depth"),
                "pv": sans,
                "pv_uci": ucis,
            })

        return {
            "variant": variant,
            "fen": fen,
            "turn": turn,
            "over": False,
            "lines": lines,
            "nodes": nodes,
            "depth": depth,
        }

    def close(self) -> None:
        with self._lock:
            for variant in list(self._engines):
                self._drop(variant)


def _variation(
    board: chess.Board, pv: list[chess.Move]
) -> tuple[list[str], list[str]]:
    replay = board.copy(stack=False)
    sans: list[str] = []
    ucis: list[str] = []
    for move in pv:
        if move not in replay.legal_moves:
            break
        sans.append(replay.san(move))
        ucis.append(move.uci())
        replay.push(move)
    return sans, ucis


_ANALYZER = _Analyzer()


def analyse(
    variant: str,
    fen: str,
    *,
    nodes: int = DEFAULT_NODES,
    multipv: int = DEFAULT_MULTIPV,
) -> dict:
    if variant not in ("atomic", "3check"):
        raise AnalysisError(f"unknown variant {variant!r}")
    try:
        return _ANALYZER.analyse(variant, fen, nodes, multipv)
    except AnalysisError:
        raise
    except Exception as exc:  # pragma: no cover - surfaced to the page
        raise AnalysisError(f"{type(exc).__name__}: {exc}") from exc


def close() -> None:
    _ANALYZER.close()


__all__ = [
    "AnalysisError",
    "DEFAULT_MULTIPV",
    "DEFAULT_NODES",
    "MAX_NODES",
    "analyse",
    "close",
]
