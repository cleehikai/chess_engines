"""A diagnosis-driven practice queue over your own atomic positions.

Phase 07 of the explainability track (``docs/explainability-phases.md``). The
inputs are the ranked leaks from ``diagnose.py`` and the stored per-ply
concept signatures; the output is a small, scheduled list of positions worth
drilling.

Two ideas meet here:

- **Case retrieval** (``nearest``). A leak is easier to recognise next to the
  cases that produced it. ``signature`` is the fixed, normalised concept vector
  used for retrieval: fuses, latent fuses, intruders, shared fuses, fuse
  pressure, material, ply and a one-hot phase. Two positions that look alike to
  this signature are near cases, whether you solved them or not.
- **Spaced repetition** (``grade``). A deliberately small SM-2-lite scheduler:
  deterministic arithmetic, no dependencies, and no claim to be FSRS. A failure
  resets the item to a one-day interval and halves its stability; a success
  walks 1 day -> 3 days -> ``stability * ease``, capped at a year. A later
  phase can replace the arithmetic with FSRS without changing the queue or the
  ids.

Items are derived from ``plies``/``ply_concepts`` and the tablebase puzzles.
The id is a content hash of the position and the answer, so regenerating the
queue with a different cap reproduces the ids and keeps the review state. The
table is droppable and rebuildable; nothing here writes to ``puzzles``,
``puzzle_attempts``, ``positions`` or authored repertoire.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from . import diagnose, store, themes, winrate

PHASES = ("opening", "middlegame", "endgame")

DEFAULT_EASE = 2.5
MIN_EASE = 1.3
MAX_EASE = 2.8
MIN_STABILITY = 0.5
MAX_INTERVAL_DAYS = 365.0
DAY = 86_400.0

_THEME_ALIASES = {
    "tb-conversion": frozenset({"endgame"}),
}

#: Most specific leak first. The item id hashes only the position and answer, so
#: one position can belong to one concept; assigning it to the narrowest
#: condition keeps the queue varied instead of putting every mistake under
#: "mechanism:*". If that concept is already at its cap the row still falls
#: through to the next condition.
_CONDITION_PRIORITY = (
    "d_fuse:",
    "fuse_before:",
    "capture:",
    "material:",
    "mechanism:",
    "castled:",
    "phase:",
)


def _condition_rank(key: str) -> tuple[int, str]:
    for index, prefix in enumerate(_CONDITION_PRIORITY):
        if key.startswith(prefix):
            return index, key
    return len(_CONDITION_PRIORITY), key



@dataclass(frozen=True)
class Item:
    id: str
    concept: str
    label: str
    fen: str
    solution_uci: str | None
    solution_san: str | None
    source: str
    game_id: str | None
    ply: int | None
    due_at: float
    stability: float
    ease: float
    reps: int
    lapses: int


def _now(now: float | None) -> float:
    return time.time() if now is None else float(now)


def _get(row: sqlite3.Row | dict, key: str, default: Any = None) -> Any:
    try:
        value = row[key]
    except (IndexError, KeyError, TypeError):
        return default
    return default if value is None else value


def _payload(row: sqlite3.Row | dict) -> dict:
    raw = _get(row, "concepts_json")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _phase(row: sqlite3.Row | dict) -> str | None:
    before = _payload(row).get("before") or {}
    stored = before.get("phase") or _get(row, "phase")
    if stored in PHASES:
        return str(stored)
    fen = str(_get(row, "fen") or "")
    board_part = fen.split()[0] if fen else ""
    if board_part and sum(1 for ch in board_part if ch.isalpha()) <= themes.ENDGAME_PIECES:
        return "endgame"
    ply = _get(row, "ply")
    if ply is not None:
        return "opening" if int(ply) <= themes.OPENING_PLY else "middlegame"
    return None


def _number(
    row: sqlite3.Row | dict,
    column: str,
    payload_key: str | None = None,
    scale: float = 1.0,
) -> float:
    value = _get(row, column)
    if value is None and payload_key is not None:
        value = (_payload(row).get("before") or {}).get(payload_key)
    try:
        return float(value) / scale
    except (TypeError, ValueError):
        return 0.0


def signature(row: sqlite3.Row | dict) -> tuple[float, ...]:
    """A fixed, normalised concept signature for nearest-case retrieval.

    Order: fuse_before, latent_before, intruders, shared_fuses,
    fuse_pressure, material/100, ply/40, then the one-hot phase. Missing values
    become 0.0 so a row without a stored concept payload still has a distance.
    """
    phase = _phase(row)
    return (
        _number(row, "fuse_before", "fuse_units"),
        _number(row, "latent_before", "latent_fuses"),
        _number(row, "intruders", "intruders"),
        _number(row, "shared_fuses", "shared_fuses"),
        _number(row, "fuse_pressure", "fuse_pressure"),
        _number(row, "material_before", "material", 100.0),
        _number(row, "ply", None, 40.0),
        1.0 if phase == "opening" else 0.0,
        1.0 if phase == "middlegame" else 0.0,
        1.0 if phase == "endgame" else 0.0,
    )


def _identity(row: sqlite3.Row | dict) -> tuple[str, int] | None:
    game_id = _get(row, "game_id") or _get(row, "gid")
    ply = _get(row, "ply")
    if game_id is None or ply is None:
        return None
    try:
        return (str(game_id), int(ply))
    except (TypeError, ValueError):
        return None


def nearest(
    rows: Iterable[sqlite3.Row | dict],
    target_row: sqlite3.Row | dict,
    k: int = 5,
) -> list[tuple[float, sqlite3.Row | dict]]:
    """The ``k`` nearest rows by Euclidean distance in ``signature`` space.

    The target is excluded by identity when the row carries ``(game_id, ply)``
    and by object identity otherwise. The rows themselves are returned, so the
    caller can show whether each near case was a mistake+ or a solved contrast.
    """
    target = signature(target_row)
    target_id = _identity(target_row)
    scored: list[tuple[float, sqlite3.Row | dict]] = []
    for row in rows:
        if row is target_row:
            continue
        if target_id is not None and _identity(row) == target_id:
            continue
        scored.append((math.dist(signature(row), target), row))
    scored.sort(key=lambda pair: (pair[0], str(_identity(pair[1]))))
    return scored[: max(0, int(k))]


def _fen4(fen: str | None) -> str:
    return " ".join(str(fen or "").split()[:4])


def _item_id(fen: str, solution_uci: str) -> str:
    return hashlib.sha1(f"{fen}|{solution_uci}".encode()).hexdigest()[:16]


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _item(row: sqlite3.Row) -> Item:
    return Item(
        id=row["id"],
        concept=row["concept"],
        label=row["label"],
        fen=row["fen"],
        solution_uci=row["solution_uci"],
        solution_san=row["solution_san"],
        source=row["source"],
        game_id=row["game_id"],
        ply=row["ply"],
        due_at=float(row["due_at"]),
        stability=float(row["stability"]),
        ease=float(row["ease"]),
        reps=int(row["reps"]),
        lapses=int(row["lapses"]),
    )


def _json_list(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _leak_map(rows: Iterable[sqlite3.Row | dict], leaks: Any) -> dict[str, str]:
    if leaks is None:
        return {item["key"]: item["label"] for item in diagnose.fmea(rows)}
    out: dict[str, str] = {}
    for leak in leaks:
        if isinstance(leak, str):
            out[leak] = leak
            continue
        if isinstance(leak, dict):
            key = leak.get("key")
            label = leak.get("label", key)
        else:
            key = getattr(leak, "key", None)
            label = getattr(leak, "label", key)
        if key:
            out[str(key)] = str(label)
    return out


def _words(text: Any) -> set[str]:
    return {word for word in re.split(r"[^a-z0-9]+", str(text).lower()) if word}


def _concept_for_themes(themes_: Iterable[str], keys: Iterable[str]) -> str | None:
    theme_words: set[str] = set()
    for theme in themes_:
        theme_words |= _words(theme)
        theme_words |= _THEME_ALIASES.get(str(theme), frozenset())
    if not theme_words:
        return None
    for key in sorted(keys):
        if _words(key.split(":", 1)[-1]) & theme_words:
            return key
    return None


def _insert(
    db: sqlite3.Connection,
    *,
    item_id: str,
    concept: str,
    label: str,
    fen: str,
    solution_uci: str | None,
    solution_san: str | None,
    source: str,
    game_id: str | None,
    ply: int | None,
    now: float,
) -> bool:
    cursor = db.execute(
        "INSERT OR IGNORE INTO practice_items "
        "(id, concept, label, fen, solution_uci, solution_san, source, "
        " game_id, ply, due_at, stability, ease, reps, lapses, last_grade, "
        " created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, NULL, ?)",
        (
            item_id,
            concept,
            label,
            fen,
            solution_uci,
            solution_san,
            source,
            game_id,
            ply,
            now,
            MIN_STABILITY,
            DEFAULT_EASE,
            now,
        ),
    )
    return cursor.rowcount > 0


def build_items(
    db: sqlite3.Connection,
    account: str,
    *,
    limit_per_concept: int = 20,
    now: float | None = None,
    leaks: Any = None,
) -> int:
    """Populate ``practice_items`` from the account's diagnosed leaks.

    For every mistake+ whose stored conditions match a leak, the position
    *before* the mistake is the practice position and the engine's best move is
    the answer. Tablebase puzzles whose themes overlap a diagnosed concept are
    added too. Ids are content hashes, so a rerun is idempotent, and
    ``limit_per_concept`` keeps the queue small. Returns the number of new rows.
    """
    now = _now(now)
    cap = max(0, int(limit_per_concept))
    rows = diagnose.load_rows(db, account)
    label_of = _leak_map(rows, leaks)
    keys = set(label_of)

    counts: dict[str, int] = {}
    for row in db.execute(
        "SELECT concept, COUNT(*) AS n FROM practice_items GROUP BY concept"
    ):
        counts[str(row["concept"])] = int(row["n"])

    seen: set[str] = set()
    inserted = 0

    def add(
        concept: str,
        label: str,
        fen: str | None,
        solution_uci: str | None,
        solution_san: str | None,
        source: str,
        game_id: str | None,
        ply: int | None,
    ) -> None:
        nonlocal inserted
        if not concept or not solution_uci:
            return
        fen4 = _fen4(fen)
        if not fen4:
            return
        item_id = _item_id(fen4, solution_uci)
        if item_id in seen:
            return
        if counts.get(concept, 0) >= cap:
            return
        if _insert(
            db,
            item_id=item_id,
            concept=concept,
            label=label,
            fen=fen4,
            solution_uci=solution_uci,
            solution_san=solution_san,
            source=source,
            game_id=game_id,
            ply=ply,
            now=now,
        ):
            counts[concept] = counts.get(concept, 0) + 1
            inserted += 1
        seen.add(item_id)

    for row in rows:
        if not diagnose._is_mistake(row):
            continue
        solution_uci = _get(row, "best_uci")
        if not solution_uci:
            continue
        solution_san = _get(row, "best_san")
        game_id = _get(row, "game_id") or _get(row, "gid")
        ply = _get(row, "ply")
        conditions = sorted(diagnose._conditions(row), key=lambda item: _condition_rank(item[0]))
        for key, label, _patch in conditions:
            if key not in keys:
                continue
            add(
                key,
                label_of.get(key, label),
                _get(row, "fen"),
                str(solution_uci),
                solution_san,
                "own_game",
                str(game_id) if game_id is not None else None,
                int(ply) if ply is not None else None,
            )

    if keys:
        for puzzle in db.execute(
            "SELECT id, fen, solution, solution_san, themes, game_id, ply "
            "FROM puzzles WHERE source = 'tablebase'"
        ):
            concept = _concept_for_themes(_json_list(puzzle["themes"]), keys)
            if concept is None:
                continue
            solution = _json_list(puzzle["solution"])
            if not solution:
                continue
            sans = _json_list(puzzle["solution_san"])
            add(
                concept,
                label_of.get(concept, concept),
                puzzle["fen"],
                str(solution[0]),
                str(sans[0]) if sans else None,
                "tablebase",
                puzzle["game_id"],
                puzzle["ply"],
            )

    db.commit()
    return inserted


def due(
    db: sqlite3.Connection, now: float | None = None, limit: int = 20
) -> list[Item]:
    """Items whose ``due_at`` has arrived, hardest-lapsed first."""
    now = _now(now)
    rows = db.execute(
        "SELECT * FROM practice_items WHERE due_at <= ? "
        "ORDER BY due_at ASC, lapses DESC, id ASC LIMIT ?",
        (now, int(limit)),
    ).fetchall()
    return [_item(row) for row in rows]


def grade(
    db: sqlite3.Connection, item_id: str, grade: int, now: float | None = None
) -> Item:
    """Schedule one review: 0 again, 1 hard, 2 good, 3 easy.

    This is SM-2-lite, not FSRS. A failure (grade < 2) adds a lapse, resets the
    repetition count, halves stability (floor 0.5) and schedules the item one
    day out. A success raises ease by ``0.1 - (3 - grade) * 0.08`` clamped to
    1.3 .. 2.8, then walks 1 day, 3 days, ``round(stability * ease)``, capped at
    365 days. ``stability`` is the interval in days; it is a proxy, not a
    fitted memory parameter.
    """
    grade = int(grade)
    if not 0 <= grade <= 3:
        raise ValueError("grade must be 0, 1, 2 or 3")
    now = _now(now)

    row = db.execute("SELECT * FROM practice_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown practice item {item_id!r}")

    stability = float(row["stability"])
    ease = float(row["ease"])
    reps = int(row["reps"])
    lapses = int(row["lapses"])

    if grade < 2:
        lapses += 1
        reps = 0
        stability = max(MIN_STABILITY, stability * 0.5)
        interval = 1.0
    else:
        reps += 1
        ease = _clamp(ease + 0.1 - (3 - grade) * 0.08, MIN_EASE, MAX_EASE)
        if reps == 1:
            interval = 1.0
        elif reps == 2:
            interval = 3.0
        else:
            interval = float(round(stability * ease))
        interval = min(interval, MAX_INTERVAL_DAYS)
        stability = float(interval)

    due_at = now + interval * DAY
    db.execute(
        "UPDATE practice_items SET due_at = ?, stability = ?, ease = ?, "
        "reps = ?, lapses = ?, last_grade = ? WHERE id = ?",
        (due_at, stability, ease, reps, lapses, grade, item_id),
    )
    db.commit()
    return _item(
        db.execute("SELECT * FROM practice_items WHERE id = ?", (item_id,)).fetchone()
    )


def stats(db: sqlite3.Connection, now: float | None = None) -> dict[str, Any]:
    """Queue counts, due items, lapses and a simple retention proxy.

    Retention is ``100 * successes / (successes + lapses)`` over the stored
    review state. It is a proxy: an item's ``reps`` resets after a lapse, so
    this counts the reviews currently remembered in the scheduler, not every
    answer ever given.
    """
    now = _now(now)
    rows = db.execute(
        "SELECT concept, due_at, reps, lapses FROM practice_items"
    ).fetchall()
    by_concept: dict[str, int] = {}
    due_count = 0
    lapses = 0
    reps = 0
    for row in rows:
        concept = str(row["concept"])
        by_concept[concept] = by_concept.get(concept, 0) + 1
        if float(row["due_at"]) <= now:
            due_count += 1
        lapses += int(row["lapses"])
        reps += int(row["reps"])

    reviews = reps + lapses
    retention = 100.0 * reps / reviews if reviews else 0.0
    return {
        "total": len(rows),
        "due": due_count,
        "due_today": due_count,
        "by_concept": by_concept,
        "reps": reps,
        "lapses": lapses,
        "retention": retention,
    }


def _pick_account(db: sqlite3.Connection, requested: str | None) -> tuple[str | None, str | None]:
    if requested:
        row = db.execute(
            "SELECT 1 FROM games WHERE account = ? LIMIT 1", (requested.lower(),)
        ).fetchone()
        if row is not None:
            return requested.lower(), None
    row = db.execute(
        "SELECT account, COUNT(*) AS n FROM games WHERE account IS NOT NULL "
        "GROUP BY account ORDER BY n DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None, None
    fallback = str(row["account"])
    if requested:
        note = (
            f"note: account {requested!r} was not present; used {fallback!r} "
            "instead (the account with the most games)."
        )
    else:
        note = f"note: no account requested; used {fallback!r}."
    return fallback, note


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.practice",
        description="Build, review and schedule personal atomic practice items.",
    )
    parser.add_argument("--build", action="store_true", help="build the queue from leaks")
    parser.add_argument("--account", help="Lichess account to build for")
    parser.add_argument("--due", action="store_true", help="list due practice items")
    parser.add_argument("--limit", type=int, default=20, help="due items to list")
    parser.add_argument(
        "--per-concept", type=int, default=10, help="cap per concept when building"
    )
    parser.add_argument(
        "--grade",
        nargs=2,
        metavar=("ID", "GRADE"),
        help="grade an item 0 (again) .. 3 (easy)",
    )
    parser.add_argument("--stats", action="store_true", help="print queue statistics")
    parser.add_argument("--db", type=Path, default=None, help="trainer.sqlite path")
    args = parser.parse_args(list(argv) if argv is not None else None)

    db = store.connect(args.db)
    try:
        acted = False
        if args.build:
            account, note = _pick_account(db, args.account)
            if note:
                print(note)
            if account is not None:
                built = build_items(
                    db, account, limit_per_concept=args.per_concept
                )
                print(f"practice: built {built} new items for {account!r}")
            acted = True
        if args.due:
            print(
                json.dumps(
                    [asdict(item) for item in due(db, limit=args.limit)],
                    indent=2,
                    sort_keys=True,
                )
            )
            acted = True
        if args.grade:
            item_id, raw_grade = args.grade
            item = grade(db, item_id, int(raw_grade))
            print(json.dumps(asdict(item), indent=2, sort_keys=True))
            acted = True
        if args.stats:
            print(json.dumps(stats(db), indent=2, sort_keys=True))
            acted = True
        if not acted:
            parser.print_help()
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
