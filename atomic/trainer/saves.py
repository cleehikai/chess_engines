"""Puzzles you set aside yourself, and why.

Two reasons, kept apart because they are trained differently:

- `unfamiliar` - a type of position you do not know well yet. Its label is the
  type: one of the puzzle themes, or a name of your own. Saved puzzles of one
  type form a set to work through.
- `learned` - a puzzle that taught you something. Its label is a note on what,
  and the set comes back longest-unseen first.

Authored, like `pattern_marks`: rows are keyed on the puzzle's content hash and
carry no foreign key, so clearing or regenerating the corpus leaves them alone.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

KINDS = ("unfamiliar", "learned")

#: How an unfamiliar puzzle with no type yet is named outside the database,
#: where its label is ''.
UNSORTED = "unsorted"

MAX_LABEL = 300


def clean_label(kind: str, label: str | None) -> str:
    text = " ".join((label or "").split())[:MAX_LABEL]
    return "" if kind == "unfamiliar" and text.lower() == UNSORTED else text


def put(db: sqlite3.Connection, puzzle_id: str, kind: str, label: str | None = "") -> None:
    """Save a puzzle, or relabel one already saved. Keeps the first date."""
    if kind not in KINDS:
        raise ValueError(f"no such kind of save: {kind!r}")
    db.execute(
        "INSERT INTO puzzle_saves (puzzle_id, kind, label, saved_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(puzzle_id, kind) DO UPDATE SET label = excluded.label",
        (puzzle_id, kind, clean_label(kind, label), time.time()),
    )
    db.commit()


def remove(db: sqlite3.Connection, puzzle_id: str, kind: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"no such kind of save: {kind!r}")
    db.execute("DELETE FROM puzzle_saves WHERE puzzle_id = ? AND kind = ?", (puzzle_id, kind))
    db.commit()


def of(db: sqlite3.Connection, puzzle_id: str) -> dict[str, str]:
    """This puzzle's saves, as kind -> label."""
    return {row["kind"]: row["label"] for row in db.execute(
        "SELECT kind, label FROM puzzle_saves WHERE puzzle_id = ?", (puzzle_id,))}


def counts(db: sqlite3.Connection) -> dict[str, int]:
    """How many of each kind can be trained, i.e. are still in the corpus."""
    found = {row["kind"]: row["n"] for row in db.execute(
        "SELECT s.kind, COUNT(*) AS n FROM puzzle_saves s "
        "JOIN puzzles p ON p.id = s.puzzle_id GROUP BY s.kind")}
    return {kind: found.get(kind, 0) for kind in KINDS}


def types(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """The unfamiliar types, biggest first, with how many you now solve.

    `solved` looks at the latest attempt made after saving: an earlier success
    is not evidence, since you saved the puzzle in spite of it.
    """
    return [
        {"type": row["label"] or UNSORTED, "count": row["n"], "solved": row["solved"]}
        for row in db.execute(
            "SELECT s.label, COUNT(*) AS n, SUM(COALESCE((SELECT a.solved FROM puzzle_attempts a "
            " WHERE a.puzzle_id = s.puzzle_id AND a.at > s.saved_at "
            " ORDER BY a.id DESC LIMIT 1), 0)) AS solved "
            "FROM puzzle_saves s JOIN puzzles p ON p.id = s.puzzle_id "
            "WHERE s.kind = 'unfamiliar' GROUP BY s.label ORDER BY s.label = '', n DESC, s.label"
        )
    ]


def learned(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """What you wanted to review, longest unseen first."""
    return [dict(row) for row in db.execute(
        "SELECT s.puzzle_id AS id, s.label AS note, s.saved_at, p.phase, p.solver, "
        " (SELECT MAX(a.at) FROM puzzle_attempts a WHERE a.puzzle_id = p.id) AS last_tried "
        "FROM puzzle_saves s JOIN puzzles p ON p.id = s.puzzle_id "
        "WHERE s.kind = 'learned' ORDER BY last_tried, s.saved_at")]
