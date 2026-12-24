"""Positions marked for improvement.

A drilled pattern is one move you keep getting wrong. An *improvement*
position is wider than that: a position you aren't comfortable playing from,
whatever the right move is. Marking one puts it in the Improve tab, where you
can explore lines from it (engine, your own games, the opening book), play the
engine from it, and keep a record of how those games went.

Keyed on the 4-field FEN (no move counters), like `book` and `repertoire`, so
the same position reached by transposition or at a different move number is
one entry, and your past games from it are found however they got there.

Authored, like `pattern_marks`: a later migration must never drop it.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

import chess
import chess.variant

from . import book

STATUSES = ("working", "comfortable")
OUTCOMES = ("win", "draw", "loss")


def _now_ms() -> float:
    return time.time() * 1000.0


def key_of(fen: str) -> str:
    return " ".join(fen.split(" ")[:4])


def _public(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return None if row is None else dict(row)


def get(db: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    return _public(db.execute(
        "SELECT * FROM focus_positions WHERE key = ?", (key,)
    ).fetchone())


def all_positions(db: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        dict(row) for row in db.execute(
            "SELECT * FROM focus_positions ORDER BY status = 'comfortable', added_at DESC"
        )
    ]


def add(
    db: sqlite3.Connection, fen: str, *, label: str | None = None,
    source: str | None = None, side: str | None = None, ply: int | None = None,
) -> dict[str, Any]:
    """Mark a position for improvement. Marking it again keeps its record."""
    board = chess.variant.AtomicBoard(fen)   # rejects a malformed FEN
    turn = "white" if board.turn == chess.WHITE else "black"
    side = side if side in ("white", "black") else turn
    key = key_of(fen)
    db.execute(
        "INSERT INTO focus_positions (key, fen, label, source, side, ply, status, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'working', ?) "
        "ON CONFLICT(key) DO UPDATE SET status = 'working'",
        (key, fen, label, source, side, ply, _now_ms()),
    )
    db.commit()
    found = get(db, key)
    assert found is not None
    return found


def update(db: sqlite3.Connection, key: str, **fields: Any) -> dict[str, Any] | None:
    """Change the note, label, side or status of a marked position."""
    allowed = {}
    if "note" in fields:
        allowed["note"] = fields["note"] or None
    if "label" in fields:
        allowed["label"] = fields["label"] or None
    if fields.get("side") in ("white", "black"):
        allowed["side"] = fields["side"]
    if "status" in fields:
        if fields["status"] not in STATUSES:
            raise ValueError(f"unknown status {fields['status']!r}")
        allowed["status"] = fields["status"]
    if allowed:
        sets = ", ".join(f"{column} = ?" for column in allowed)
        db.execute(f"UPDATE focus_positions SET {sets} WHERE key = ?",
                   (*allowed.values(), key))
        db.commit()
    return get(db, key)


def remove(db: sqlite3.Connection, key: str) -> None:
    db.execute("DELETE FROM focus_positions WHERE key = ?", (key,))
    db.commit()


def record_result(db: sqlite3.Connection, key: str, outcome: str) -> dict[str, Any] | None:
    """Count one practice game played from the position against the engine."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    column = {"win": "wins", "draw": "draws", "loss": "losses"}[outcome]
    db.execute(
        f"UPDATE focus_positions SET {column} = {column} + 1, last_played = ? WHERE key = ?",
        (_now_ms(), key),
    )
    db.commit()
    return get(db, key)


def explore(db: sqlite3.Connection, fen: str, *, limit: int = 12) -> dict[str, Any]:
    """What is known about a position besides the engine: your games and the book.

    `mine` groups your games through the position by the move played next,
    with your score after it, like an opening explorer limited to you. The
    match is on the 4-field FEN, so transpositions count.
    """
    key = key_of(fen)
    board = chess.variant.AtomicBoard(fen)
    # A range on the indexed full FEN: every counter suffix of this key sorts
    # between "<key> " and "<key> ~".
    rows = db.execute(
        "SELECT p.game_id, p.ply, p.mover, p.uci, p.san, p.loss, p.judgement, "
        "p.best_san, g.my_color, g.winner, g.created_at, g.white, g.black, g.pool "
        "FROM plies p JOIN games g ON g.id = p.game_id "
        "WHERE p.fen > ? AND p.fen < ? AND g.my_color IS NOT NULL "
        "ORDER BY g.created_at DESC",
        (key + " ", key + " ~"),
    ).fetchall()

    def my_score(row: sqlite3.Row) -> float:
        if row["winner"] is None:
            return 0.5
        return 1.0 if row["winner"] == row["my_color"] else 0.0

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    games: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        pool = row["pool"]
        group = grouped.setdefault((pool, row["uci"]), {
            "pool": pool, "uci": row["uci"], "san": row["san"],
            "games": 0, "points": 0.0, "loss": 0.0, "mine": row["mover"] == row["my_color"],
        })
        group["games"] += 1
        group["points"] += my_score(row)
        group["loss"] += row["loss"]
        if pool == "me" and row["game_id"] not in seen and len(games) < limit:
            seen.add(row["game_id"])
            games.append({
                "id": row["game_id"], "ply": row["ply"], "san": row["san"],
                "mover_is_me": row["mover"] == row["my_color"],
                "judgement": row["judgement"], "best_san": row["best_san"],
                "my_color": row["my_color"], "created_at": row["created_at"],
                "opponent": row["black"] if row["my_color"] == "white" else row["white"],
                "result": "win" if my_score(row) == 1.0
                else "draw" if my_score(row) == 0.5 else "loss",
            })

    def moves(pool: str) -> list[dict[str, Any]]:
        out = []
        for group in grouped.values():
            if group["pool"] != pool:
                continue
            n = group["games"]
            out.append({
                "uci": group["uci"], "san": group["san"], "games": n,
                "score": 100.0 * group["points"] / n,
                "avg_loss": group["loss"] / n,
                # Whose move it was: yours, or your opponent's.
                "by_me": group["mine"],
            })
        return sorted(out, key=lambda m: -m["games"])

    field = [
        {"san": e.san, "uci": e.uci, "games": e.games, "score": e.score, "elo": e.elo}
        for e in book.lookup(db, fen)[:8]
        if chess.Move.from_uci(e.uci) in board.legal_moves
    ]
    return {
        "key": key,
        "mine": moves("me"),
        "top": moves("reference"),
        "games": games,
        "book": field,
        "marked": get(db, key),
    }


__all__ = [
    "OUTCOMES", "STATUSES", "add", "all_positions", "explore", "get", "key_of",
    "record_result", "remove", "update",
]
