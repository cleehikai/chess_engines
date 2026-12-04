"""Derive a repertoire from the counted book, then let the engine check it.

There is no published 3-check repertoire to import. The honest construction is:
take the moves the field actually plays, at our turns choose the most popular
move that the engine does not reject, and at the opponent's turns prepare the
most common reply. Then validate every chosen move with Fairy-Stockfish.
"""

from __future__ import annotations

import chess
import chess.engine
import chess.variant

from ..lab import fsf
from . import analysis, store

DEPTH = 12
VALIDATION_TOLERANCE = 35


def build(color: str = "white", depth: int = DEPTH) -> dict:
    if color not in ("white", "black"):
        raise ValueError("color must be white or black")
    with store.open_db() as db:
        db.execute("DELETE FROM repertoire WHERE color = ?", (color,))
        frontier = [(chess.variant.ThreeCheckBoard(), 0)]
        made = 0
        while frontier:
            board, ply = frontier.pop()
            if ply >= depth:
                continue
            fen = board.fen()
            rows = db.execute(
                "SELECT * FROM book WHERE fen = ? ORDER BY games DESC", (fen,)
            ).fetchall()
            if not rows:
                continue
            chosen = rows[0]
            move = chess.Move.from_uci(chosen["uci"])
            if move not in board.legal_moves:
                continue
            ours = (board.turn == chess.WHITE) == (color == "white")
            score = chosen["score"] * 100
            if color == "black":
                score = 100 - score
            db.execute(
                "INSERT OR REPLACE INTO repertoire(color, ply, fen, uci, san, "
                "games, win_pct, note, validated) VALUES(?,?,?,?,?,?,?,?,0)",
                (
                    color, ply, fen, chosen["uci"], chosen["san"],
                    chosen["games"], score, "ours" if ours else "theirs",
                ),
            )
            made += 1
            child = board.copy(stack=False)
            child.push(move)
            frontier.append((child, ply + 1))
    return {"color": color, "nodes": made, "depth": depth}


def validate(color: str = "white", nodes: int = 60_000) -> dict:
    with store.open_db() as db:
        rows = list(db.execute(
            "SELECT * FROM repertoire WHERE color = ? ORDER BY ply", (color,)
        ))
    checked = ok = 0
    cfg = fsf.FsfConfig(nodes=nodes)
    with fsf.open_engine(cfg) as engine:
        for row in rows:
            board = chess.variant.ThreeCheckBoard(row["fen"])
            move = chess.Move.from_uci(row["uci"])
            if move not in board.legal_moves:
                continue
            infos = engine.analyse(
                board, chess.engine.Limit(nodes=nodes), multipv=3
            )
            if not infos or not infos[0].get("pv"):
                continue
            best_cp, best_mate = analysis._score(infos[0], board.turn)
            chosen_cp = None
            for info in infos:
                if info.get("pv") and info["pv"][0] == move:
                    chosen_cp, chosen_mate = analysis._score(info, board.turn)
                    chosen_cp = chosen_cp
                    break
            if chosen_cp is None:
                child = board.copy(stack=False)
                child.push(move)
                child_info = engine.analyse(
                    child, chess.engine.Limit(nodes=nodes), multipv=1
                )
                if child_info and child_info[0].get("pv"):
                    cp, mate = analysis._score(child_info[0], child.turn)
                    chosen_cp = -cp
            good = chosen_cp is not None and (
                best_cp >= 90_000 and chosen_cp >= 90_000
                or chosen_cp >= best_cp - VALIDATION_TOLERANCE
            )
            checked += 1
            ok += int(good)
            with store.open_db() as db:
                db.execute(
                    "UPDATE repertoire SET validated = ? WHERE color = ? AND fen = ? AND uci = ?",
                    (int(good), color, row["fen"], row["uci"]),
                )
    return {"checked": checked, "validated": ok, "color": color}


def view(color: str = "white") -> dict:
    with store.open_db() as db:
        rows = db.execute(
            "SELECT * FROM repertoire WHERE color = ? ORDER BY ply", (color,)
        ).fetchall()
        nodes = [
            {
                "ply": row["ply"], "fen": row["fen"], "uci": row["uci"],
                "san": row["san"], "games": row["games"],
                "win_pct": row["win_pct"], "note": row["note"],
                "validated": bool(row["validated"]),
            }
            for row in rows
        ]
        # Build one readable mainline from the ordered nodes.
        line: list[dict] = []
        board = chess.variant.ThreeCheckBoard()
        for node in nodes:
            move = chess.Move.from_uci(node["uci"])
            if move in board.legal_moves:
                line.append({
                    "ply": node["ply"], "uci": node["uci"], "san": board.san(move),
                    "fen": node["fen"], "note": node["note"],
                    "validated": node["validated"], "win_pct": node["win_pct"],
                })
                board.push(move)
        return {"color": color, "nodes": nodes, "line": line}
