"""Mistake patterns from the analysed games.

The atomic trainer's "patterns" view asks which mistakes you repeat. The same
question only needs the analysed plies: group by phase, by the move you should
have played, and by whether the position had a check available.
"""

from __future__ import annotations

import chess
import chess.variant

from . import store

PHASES = ("opening", "middlegame", "endgame")


def _phase(ply: int, checks_white: int, checks_black: int) -> str:
    if ply < 16:
        return "opening"
    if checks_white <= 1 or checks_black <= 1:
        return "endgame"
    return "middlegame"


def summary() -> dict:
    with store.open_db() as db:
        games = db.execute("SELECT COUNT(*) AS n FROM games").fetchone()["n"]
        analysed = db.execute(
            "SELECT COUNT(*) AS n FROM games WHERE analysed_nodes IS NOT NULL"
        ).fetchone()["n"]
        plies = db.execute(
            "SELECT p.*, g.white, g.black FROM plies p JOIN games g ON g.id = p.game_id "
            "WHERE p.judgement != 'unknown'"
        ).fetchall()
        worst = db.execute(
            "SELECT p.*, g.white, g.black FROM plies p JOIN games g ON g.id = p.game_id "
            "WHERE p.judgement != 'unknown' ORDER BY p.loss DESC LIMIT 40"
        ).fetchall()

    def bucket(rows, key):
        out: dict[str, dict] = {}
        for row in rows:
            label = key(row)
            entry = out.setdefault(label, {"key": label, "count": 0, "loss": 0.0})
            entry["count"] += 1
            entry["loss"] += row["loss"]
        for entry in out.values():
            entry["avg_loss"] = entry["loss"] / entry["count"] if entry["count"] else 0.0
        return sorted(out.values(), key=lambda e: (-e["count"], e["key"]))

    def move_kind(row):
        try:
            board = chess.variant.ThreeCheckBoard(row["fen"])
            move = chess.Move.from_uci(row["best_uci"]) if row["best_uci"] else None
            if move is None:
                return "unknown"
            if board.gives_check(move):
                return "check"
            if board.is_capture(move):
                return "capture"
            return "quiet"
        except (ValueError, KeyError):
            return "unknown"

    return {
        "games": games,
        "analysed": analysed,
        "plies": len(plies),
        "mistakes": sum(1 for row in plies if row["judgement"] in ("mistake", "blunder")),
        "blunders": sum(1 for row in plies if row["judgement"] == "blunder"),
        "by_phase": bucket(plies, lambda r: _phase(r["ply"], r["checks_white"], r["checks_black"])),
        "by_mover": bucket(plies, lambda r: r["mover"]),
        "by_judgement": bucket(plies, lambda r: r["judgement"]),
        "by_best_kind": bucket(plies, move_kind),
        "worst": [
            {
                "game_id": row["game_id"], "ply": row["ply"],
                "white": row["white"], "black": row["black"],
                "san": row["san"], "best_san": row["best_san"],
                "loss": row["loss"], "judgement": row["judgement"],
                "fen": row["fen"], "best_uci": row["best_uci"],
            }
            for row in worst
        ],
    }
