"""Judge a solver's alternative move instead of rejecting it by rote.

The stored puzzle line is the engine's first choice, but "first choice" is not
the only solution. A move is accepted when it is within a small win% tolerance
of the engine's best; the judge then returns a fresh legal continuation so the
server can play it out.

Fairy-Stockfish is used for the judgement (not the fast search core) because
the puzzle was authored by FSF and the answer should be measured on the same
scale. Engines are lazy and pooled per variant; the trainer is single-user.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import atexit
from pathlib import Path

import chess
import chess.engine
import chess.variant

ROOT = Path(__file__).resolve().parent.parent
TOLERANCE_WIN = 5.0
NODES = 120_000
MATE_SCORE = 100_000

_LOCK = threading.Lock()
_HOLDERS: dict[str, tuple[chess.engine.SimpleEngine, threading.Lock]] = {}
_MODELS: dict[str, tuple[float, float]] = {}


def _atomic_model() -> tuple[float, float]:
    if "atomic" in _MODELS:
        return _MODELS["atomic"]
    path = ROOT / "atomic" / "data" / "winrate_atomic.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        model = (float(raw["a"]), float(raw["k"]))
    except (OSError, ValueError, KeyError):
        model = (0.0, 0.00368208)
    _MODELS["atomic"] = model
    return model


def _win_pct(variant: str, cp: int, mate: int | None = None) -> float:
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    if cp >= 90_000:
        return 100.0
    if cp <= -90_000:
        return 0.0
    a, k = _atomic_model() if variant == "atomic" else (0.0, 0.00368208)
    return 100.0 / (1.0 + math.exp(-(a + k * cp)))


def _score(info: dict, turn: chess.Color) -> tuple[int, int | None]:
    pov = info["score"].pov(turn)
    if pov.is_mate():
        mate = pov.mate()
        return (MATE_SCORE if mate and mate > 0 else -MATE_SCORE), mate
    return int(pov.score()), None


def _holder(variant: str) -> tuple[chess.engine.SimpleEngine, threading.Lock]:
    with _LOCK:
        found = _HOLDERS.get(variant)
        if found is not None:
            return found
        if variant == "atomic":
            if str(ROOT / "atomic") not in sys.path:
                sys.path.insert(0, str(ROOT / "atomic"))
            from atomic.lab import config as lab_config

            exe, nnue = lab_config.FSF_EXE, lab_config.FSF_NNUE
        else:
            from threecheck.lab import config as lab_config

            exe, nnue = lab_config.FSF_EXE, lab_config.FSF_NNUE
        engine = chess.engine.SimpleEngine.popen_uci(str(exe))
        engine.configure({
            "Threads": 1,
            "Hash": 128,
            "Use NNUE": True,
            "EvalFile": str(nnue),
        })
        holder = (engine, threading.Lock())
        _HOLDERS[variant] = holder
        return holder


def _analyse(variant: str, board: chess.Board, multipv: int = 6) -> list[dict]:
    engine, lock = _holder(variant)
    with lock:
        return engine.analyse(
            board, chess.engine.Limit(nodes=NODES), multipv=multipv
        )


def _legal_line(board: chess.Board, pv: list[chess.Move], max_plies: int = 3) -> list[chess.Move]:
    replay = board.copy(stack=False)
    out: list[chess.Move] = []
    for move in pv[:max_plies]:
        if move not in replay.legal_moves:
            break
        out.append(move)
        replay.push(move)
    return out


def _san(board: chess.Board, line: list[chess.Move]) -> list[str]:
    replay = board.copy(stack=False)
    out: list[str] = []
    for move in line:
        if move not in replay.legal_moves:
            break
        out.append(replay.san(move))
        replay.push(move)
    return out


def accept(variant: str, board: chess.Board, uci: str) -> tuple[bool, list[str], list[str]]:
    """Whether `uci` is within tolerance of the best move, plus a continuation."""
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return False, [], []
    if move not in board.legal_moves:
        return False, [], []

    infos = _analyse(variant, board, multipv=6)
    if not infos or not infos[0].get("pv"):
        return False, [], []
    best_cp, best_mate = _score(infos[0], board.turn)
    best_win = _win_pct(variant, best_cp, best_mate)

    actual_win = None
    actual_pv: list[chess.Move] = []
    for info in infos[1:]:
        if info.get("pv") and info["pv"][0] == move:
            cp, mate = _score(info, board.turn)
            actual_win = _win_pct(variant, cp, mate)
            actual_pv = info["pv"]
            break
    if actual_win is None:
        child = board.copy(stack=False)
        child.push(move)
        if child.is_game_over(claim_draw=True):
            result = child.result(claim_draw=True)
            if result == "1/2-1/2":
                actual_win = 50.0
            elif result == ("1-0" if board.turn == chess.WHITE else "0-1"):
                actual_win = 100.0
            else:
                actual_win = 0.0
        else:
            child_info = _analyse(variant, child, multipv=1)
            if child_info and child_info[0].get("pv"):
                cp, mate = _score(child_info[0], child.turn)
                actual_win = 100.0 - _win_pct(variant, cp, mate)
            else:
                return False, [], []

    if actual_win < best_win - TOLERANCE_WIN:
        return False, [], []

    if actual_pv:
        line = _legal_line(board, actual_pv, 3)
        if line and line[0] == move:
            return True, [m.uci() for m in line], _san(board, line)

    # No usable PV: build [move, reply, solver] with two short searches.
    line = [move]
    replay = board.copy(stack=False)
    replay.push(move)
    for _ in range(2):
        if replay.is_game_over(claim_draw=True):
            break
        child_infos = _analyse(variant, replay, multipv=1)
        if not child_infos or not child_infos[0].get("pv"):
            break
        reply = child_infos[0]["pv"][0]
        if reply not in replay.legal_moves:
            break
        line.append(reply)
        replay.push(reply)
    return True, [m.uci() for m in line], _san(board, line)


@atexit.register
def _close_engines() -> None:
    for engine, _lock in list(_HOLDERS.values()):
        try:
            engine.quit(timeout=2)
        except TypeError:
            try:
                engine.close()
            except Exception:
                pass
        except Exception:
            pass
