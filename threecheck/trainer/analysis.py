"""Deep Fairy-Stockfish analysis for 3-check games.

One pass per game, one engine session reused across games. Each ply stores the
win% before the move (best play), the win% after the move actually played, and
the loss in win% points. That is the input to review, patterns, and the
puzzle/quality filters.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

import chess
import chess.engine
import chess.variant

from ..lab import fsf
from . import store

#: Lichess's standard-chess cp->win% curve. Three-check has no fitted curve in
#: this repo yet; the *differences* between moves are what judgements use, so a
#: monotone conversion is enough. Replace with a fit when one exists.
K = 0.00368208

INACCURACY = 10.0
MISTAKE = 20.0
BLUNDER = 30.0


def win_pct(cp: int | None, mate: int | None = None) -> float:
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    if cp is None:
        return 50.0
    if cp >= 90_000:
        return 100.0
    if cp <= -90_000:
        return 0.0
    return 100.0 / (1.0 + math.exp(-K * cp))


def _score(info: dict, turn: chess.Color) -> tuple[int, int | None]:
    pov = info["score"].pov(turn)
    if pov.is_mate():
        mate = pov.mate()
        return (100_000 if mate and mate > 0 else -100_000), mate
    return int(pov.score()), None


def _judgement(loss: float) -> str:
    if loss >= BLUNDER:
        return "blunder"
    if loss >= MISTAKE:
        return "mistake"
    if loss >= INACCURACY:
        return "inaccuracy"
    return "ok"


def _phase(ply: int, checks_white: int, checks_black: int) -> str:
    if ply < 16:
        return "opening"
    if checks_white <= 1 or checks_black <= 1:
        return "endgame"
    return "middlegame"


def analyse_game(
    engine: chess.engine.SimpleEngine,
    game_id: str,
    *,
    nodes: int = 120_000,
) -> int:
    with store.open_db() as db:
        plies = list(db.execute(
            "SELECT * FROM plies WHERE game_id = ? ORDER BY ply", (game_id,)
        ))
        if not plies:
            return 0
        for row in plies:
            board = chess.variant.ThreeCheckBoard(row["fen"])
            turn = board.turn
            infos = engine.analyse(
                board, chess.engine.Limit(nodes=nodes), multipv=5
            )
            if not infos or not infos[0].get("pv"):
                continue
            best_move = infos[0]["pv"][0]
            best_cp, best_mate = _score(infos[0], turn)
            win_best = win_pct(best_cp, best_mate)
            best_san = board.san(best_move)

            actual = chess.Move.from_uci(row["uci"])
            win_after = None
            if actual == best_move:
                win_after = win_best
            # If the played move is in the top lines, read its score directly.
            for info in infos[1:]:
                if win_after is not None:
                    break
                if info.get("pv") and info["pv"][0] == actual:
                    cp, mate = _score(info, turn)
                    win_after = win_pct(cp, mate)
                    break
            if win_after is None:
                child = board.copy(stack=False)
                child.push(actual)
                if child.is_game_over(claim_draw=True):
                    result = child.result(claim_draw=True)
                    if result == "1/2-1/2":
                        win_after = 50.0
                    elif result == ("1-0" if turn == chess.WHITE else "0-1"):
                        win_after = 100.0
                    else:
                        win_after = 0.0
                else:
                    child_info = engine.analyse(
                        child, chess.engine.Limit(nodes=nodes), multipv=1
                    )
                    if child_info and child_info[0].get("pv"):
                        cp, mate = _score(child_info[0], child.turn)
                        win_after = 100.0 - win_pct(cp, mate)
                    else:
                        win_after = win_best
            loss = max(0.0, win_best - win_after)
            win_second = None
            if len(infos) > 1 and infos[1].get("pv"):
                cp, mate = _score(infos[1], turn)
                win_second = win_pct(cp, mate)
            db.execute(
                "UPDATE plies SET win_before=?, win_after=?, loss=?, judgement=?, "
                "best_uci=?, best_san=?, win_best=?, win_second=? "
                "WHERE game_id=? AND ply=?",
                (
                    win_best, win_after, loss, _judgement(loss),
                    best_move.uci(), best_san, win_best, win_second,
                    game_id, row["ply"],
                ),
            )
        db.execute(
            "UPDATE games SET analysed_nodes=? WHERE id=?", (nodes, game_id)
        )
        store.set_meta(db, "last_analysis", str(time.time()))
    return len(plies)


def analyse_pending(
    *,
    nodes: int = 120_000,
    limit: int | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict:
    with store.open_db() as db:
        rows = list(db.execute(
            "SELECT id, white, black FROM games WHERE analysed_nodes IS NULL "
            "ORDER BY imported_at LIMIT ?",
            (limit if limit is not None else -1,),
        ))
    total = len(rows)
    done = 0
    cfg = fsf.FsfConfig(nodes=nodes)
    with fsf.open_engine(cfg) as engine:
        for row in rows:
            if progress:
                progress(done, total, f"{row['white']} - {row['black']}")
            try:
                analyse_game(engine, row["id"], nodes=nodes)
                done += 1
            except Exception:
                continue
    if progress:
        progress(done, total, "done")
    return {"analysed": done, "total": total}


def analysed_games() -> int:
    with store.open_db() as db:
        return db.execute(
            "SELECT COUNT(*) AS n FROM games WHERE analysed_nodes IS NOT NULL"
        ).fetchone()["n"]
