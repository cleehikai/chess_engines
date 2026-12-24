"""Marking recurring mistakes, and drilling the ones that need it.

Patterns finds the same mistake made more than once. This module stores what
you decided about each one:

- **solved**: you understand it, so it leaves the list.
- **drill**: you don't trust yourself on it yet. It becomes a flashcard in the
  Drill tab and comes up again on a short spaced schedule.
- **safe**: drilled, and you won't make it again. Archived.
- **watch**: drilled, but keep an eye on it. If the same mistake shows up in
  `WATCH_REPEATS` games played *after* you marked it, it goes back to drill.

The key names the pattern rather than a stored ply, so re-scoring games or
importing new ones never orphans a mark.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from . import analysis, winrate

STATUSES = ("solved", "drill", "safe", "watch")
KINDS = ("theory", "move", "punished")

#: New occurrences, in games played after the mark, that send a watched
#: pattern back to drill. Two rather than one: "if I keep on repeating it".
WATCH_REPEATS = 2

#: Days until a card is due again, indexed by its run of correct answers.
INTERVALS_DAYS = (0, 1, 3, 7, 14, 30)

#: A move within this many win% of the engine's best still counts as right:
#: two moves that are both winning shouldn't make you guess which one the
#: engine happened to rank first.
ACCEPT_GAP = 5.0

DAY_MS = 86_400_000.0


def _now_ms() -> float:
    return time.time() * 1000.0


def key_for(kind: str, *, fen: str | None = None, san: str | None = None) -> str:
    if kind == "theory":
        return f"theory:{fen}|{san}"
    if kind in ("move", "punished"):
        return f"{kind}:{san}"
    raise ValueError(f"unknown pattern kind {kind!r}")


def _public(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    out["due"] = out["status"] == "drill" and (out["due_at"] or 0) <= _now_ms()
    return out


def all_marks(db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return {
        row["key"]: _public(row)
        for row in db.execute("SELECT * FROM pattern_marks")
    }


def get(db: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    return _public(db.execute(
        "SELECT * FROM pattern_marks WHERE key = ?", (key,)
    ).fetchone())


def set_mark(
    db: sqlite3.Connection, key: str, kind: str, status: str | None,
    label: str | None = None,
) -> dict[str, Any] | None:
    """Set a pattern's status; `None` clears the mark entirely."""
    if kind not in KINDS:
        raise ValueError(f"unknown pattern kind {kind!r}")
    if status is None:
        db.execute("DELETE FROM pattern_marks WHERE key = ?", (key,))
        db.commit()
        return None
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    now = _now_ms()
    existing = get(db, key)
    if existing is None:
        db.execute(
            "INSERT INTO pattern_marks (key, kind, status, label, marked_at, due_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (key, kind, status, label, now, now if status == "drill" else None),
        )
    else:
        # Going (back) to drill starts the schedule over: it's due now.
        due = now if status == "drill" else existing["due_at"]
        streak = 0 if status == "drill" and existing["status"] != "drill" else existing["streak"]
        db.execute(
            "UPDATE pattern_marks SET status = ?, label = COALESCE(?, label), "
            "marked_at = ?, due_at = ?, streak = ? WHERE key = ?",
            (status, label, now, due, streak, key),
        )
    db.commit()
    return get(db, key)


def resurface(db: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    """A watched pattern came back: send it to drill again."""
    now = _now_ms()
    db.execute(
        "UPDATE pattern_marks SET status = 'drill', marked_at = ?, due_at = ?, "
        "streak = 0, returned = returned + 1 WHERE key = ? AND status = 'watch'",
        (now, now, key),
    )
    db.commit()
    return get(db, key)


def repeats_since(rows: list[sqlite3.Row], mark: dict[str, Any] | None) -> int:
    """How many of a cluster's rows are your games played after the mark."""
    if not mark:
        return 0
    since = mark["marked_at"]
    return sum(
        1 for row in rows
        if row["pool"] == "me" and (row["created_at"] or 0) > since
    )


def accepted_moves(
    db: sqlite3.Connection, fen: str, best_uci: str | None
) -> list[str]:
    """Moves that count as a right answer in `fen`, best first.

    The stored deep analysis (the same cache the games were judged on) decides;
    a second line within `ACCEPT_GAP` win% of the best also counts.
    """
    model = winrate.load()
    lines = analysis.cached_lines(
        db, fen, analysis.DEFAULT_NODES, analysis.DEFAULT_MULTIPV
    )
    out: list[str] = []
    if lines:
        top = lines[0].win_pct(model)
        out = [line.uci for line in lines if top - line.win_pct(model) <= ACCEPT_GAP]
    if best_uci and best_uci not in out:
        out.insert(0, best_uci)
    return out


def record_answer(db: sqlite3.Connection, key: str, correct: bool) -> dict[str, Any] | None:
    mark = get(db, key)
    if mark is None:
        return None
    now = _now_ms()
    streak = mark["streak"] + 1 if correct else 0
    days = INTERVALS_DAYS[min(streak, len(INTERVALS_DAYS) - 1)]
    db.execute(
        "UPDATE pattern_marks SET reps = reps + 1, correct = correct + ?, "
        "streak = ?, last_drilled = ?, due_at = ? WHERE key = ?",
        (1 if correct else 0, streak, now, now + days * DAY_MS, key),
    )
    db.commit()
    return get(db, key)


__all__ = [
    "ACCEPT_GAP", "INTERVALS_DAYS", "KINDS", "STATUSES", "WATCH_REPEATS",
    "accepted_moves", "all_marks", "get", "key_for", "record_answer",
    "repeats_since", "resurface", "set_mark",
]
