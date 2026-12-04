"""The counted opening book, built from imported 3-check games.

Atomic's book was built from 12 months of Lichess dumps; this one is built from
the games the user imported, which is the right scope for a personal trainer:
"what does the field play against me, and how does it score?" is only useful if
the field is the pool you actually meet.
"""

from __future__ import annotations

import sqlite3
import time

from . import store

BOOK_DEPTH = 16


def build(depth: int = BOOK_DEPTH) -> dict:
    with store.open_db() as db:
        db.execute("DELETE FROM book")
        rows = db.execute(
            "SELECT p.fen, p.ply, p.uci, p.san, g.result, COUNT(*) AS games "
            "FROM plies p JOIN games g ON g.id = p.game_id "
            "WHERE p.ply < ? GROUP BY p.fen, p.uci",
            (depth,),
        ).fetchall()
        # SQLite cannot SUM a CASE over the grouped rows once result is in the
        # GROUP BY, so count each result separately and merge.
        detail = db.execute(
            "SELECT p.fen, p.uci, g.result, COUNT(*) AS n "
            "FROM plies p JOIN games g ON g.id = p.game_id "
            "WHERE p.ply < ? GROUP BY p.fen, p.uci, g.result",
            (depth,),
        ).fetchall()
        counts: dict[tuple[str, str], dict[str, int]] = {}
        for row in detail:
            bucket = counts.setdefault((row["fen"], row["uci"]), {})
            bucket[row["result"]] = row["n"]
        for row in rows:
            bucket = counts.get((row["fen"], row["uci"]), {})
            white = bucket.get("1-0", 0)
            draws = bucket.get("1/2-1/2", 0)
            black = bucket.get("0-1", 0)
            games = white + draws + black
            score = (white + 0.5 * draws) / games if games else 0.0
            db.execute(
                "INSERT OR REPLACE INTO book(fen, ply, uci, san, games, "
                "white_wins, draws, black_wins, score) VALUES(?,?,?,?,?,?,?,?,?)",
                (row["fen"], row["ply"], row["uci"], row["san"], games,
                 white, draws, black, score),
            )
        store.set_meta(db, "book_built", str(time.time()))
        store.set_meta(db, "book_depth", str(depth))
        total = db.execute("SELECT COUNT(*) AS n FROM book").fetchone()["n"]
    return {"moves": total, "depth": depth}


def line(fen: str) -> dict:
    with store.open_db() as db:
        rows = db.execute(
            "SELECT * FROM book WHERE fen = ? ORDER BY games DESC", (fen,)
        ).fetchall()
        total = sum(row["games"] for row in rows)
        moves = [
            {
                "uci": row["uci"],
                "san": row["san"],
                "games": row["games"],
                "share": (row["games"] / total * 100) if total else 0.0,
                "white": row["white_wins"],
                "draws": row["draws"],
                "black": row["black_wins"],
                "score": row["score"] * 100,
            }
            for row in rows
        ]
        return {"fen": fen, "total": total, "moves": moves}


def top_openings(limit: int = 20) -> list[dict]:
    """The most common first moves and second moves, for an index."""
    with store.open_db() as db:
        rows = db.execute(
            "SELECT fen, ply, uci, san, games, white_wins, draws, black_wins, score "
            "FROM book WHERE ply <= 3 ORDER BY games DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "fen": row["fen"], "ply": row["ply"], "uci": row["uci"],
                "san": row["san"], "games": row["games"],
                "score": row["score"] * 100,
            }
            for row in rows
        ]


def in_book(fen: str) -> bool:
    with store.open_db() as db:
        return db.execute(
            "SELECT 1 FROM book WHERE fen = ? LIMIT 1", (fen,)
        ).fetchone() is not None
