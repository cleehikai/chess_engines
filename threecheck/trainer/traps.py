"""Book positions where one move holds and the rest lose.

The question is not "where did a game go wrong" but "where in the tree *can* it
go wrong". A trap here is a book position where the best move keeps a real
advantage and the second-best is at least a fixed win% worse — and then the
interesting field number: how much of the imported pool actually walks in.
"""

from __future__ import annotations

import hashlib
import time

import chess
import chess.engine
import chess.variant

from ..lab import fsf
from . import analysis, store

ALT_GAP = 15.0


def _trap_id(fen: str, best: str) -> str:
    return hashlib.sha1(f"{fen}|{best}".encode()).hexdigest()[:12]


def scan(
    *,
    nodes: int = 60_000,
    min_games: int = 3,
    ply_max: int = 16,
    limit: int = 120,
) -> dict:
    with store.open_db() as db:
        rows = db.execute(
            "SELECT fen, ply, SUM(games) AS games FROM book "
            "WHERE ply <= ? GROUP BY fen HAVING games >= ? "
            "ORDER BY games DESC LIMIT ?",
            (ply_max, min_games, limit),
        ).fetchall()
        db.execute("DELETE FROM traps")

    cfg = fsf.FsfConfig(nodes=nodes)
    made = 0
    with fsf.open_engine(cfg) as engine:
        for row in rows:
            fen = row["fen"]
            board = chess.variant.ThreeCheckBoard(fen)
            infos = engine.analyse(
                board, chess.engine.Limit(nodes=nodes), multipv=3
            )
            if len(infos) < 2 or not infos[0].get("pv") or not infos[1].get("pv"):
                continue
            best = infos[0]["pv"][0]
            alt = infos[1]["pv"][0]
            best_cp, best_mate = analysis._score(infos[0], board.turn)
            alt_cp, alt_mate = analysis._score(infos[1], board.turn)
            best_win = analysis.win_pct(best_cp, best_mate)
            alt_win = analysis.win_pct(alt_cp, alt_mate)
            if not (best_win >= 50 and alt_win <= best_win - ALT_GAP and alt_win < 45):
                continue
            with store.open_db() as db:
                total = db.execute(
                    "SELECT SUM(games) AS n FROM book WHERE fen = ?", (fen,)
                ).fetchone()["n"] or 0
                alt_row = db.execute(
                    "SELECT games FROM book WHERE fen = ? AND uci = ?",
                    (fen, alt.uci()),
                ).fetchone()
                if alt_row is None or alt_row["games"] == 0:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO traps(id, fen, ply, best_uci, best_san, "
                    "alt_uci, alt_san, best_win, alt_win, field_games, field_alt, "
                    "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _trap_id(fen, best.uci()), fen, row["ply"],
                        best.uci(), board.san(best), alt.uci(), board.san(alt),
                        best_win, alt_win, total, alt_row["games"], time.time(),
                    ),
                )
                made += 1
    return {"traps": made, "scanned": len(rows)}


def listing(limit: int = 100) -> list[dict]:
    with store.open_db() as db:
        rows = db.execute(
            "SELECT * FROM traps ORDER BY field_alt DESC, alt_win ASC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for row in rows:
            total = row["field_games"] or 1
            out.append({
                "id": row["id"], "fen": row["fen"], "ply": row["ply"],
                "best_uci": row["best_uci"], "best_san": row["best_san"],
                "alt_uci": row["alt_uci"], "alt_san": row["alt_san"],
                "best_win": row["best_win"], "alt_win": row["alt_win"],
                "field_games": row["field_games"],
                "field_alt": row["field_alt"],
                "field_share": row["field_alt"] / total * 100,
            })
        return out


def get(trap_id: str) -> dict | None:
    with store.open_db() as db:
        row = db.execute("SELECT * FROM traps WHERE id = ?", (trap_id,)).fetchone()
        if row is None:
            return None
        total = row["field_games"] or 1
        return {
            "id": row["id"], "fen": row["fen"], "ply": row["ply"],
            "best_uci": row["best_uci"], "best_san": row["best_san"],
            "alt_uci": row["alt_uci"], "alt_san": row["alt_san"],
            "best_win": row["best_win"], "alt_win": row["alt_win"],
            "field_games": row["field_games"], "field_alt": row["field_alt"],
            "field_share": row["field_alt"] / total * 100,
        }
