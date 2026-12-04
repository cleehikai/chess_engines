"""The shared puzzle store and solve engine.

Two corpora behind one interface:

* **Atomic** — the trainer database built by `atomic/trainer`, read-only. It
  already contains 700+ verified puzzles with theme tags and measured
  difficulty. Re-deriving them here would be worse than reading them.
* **3-Check** — `threecheck/data/puzzles.json`, produced by
  `threecheck/trainer/mine.py` and curated for the checks-first themes.

The *answer* never reaches the browser. The server validates the solver's move
against the stored line and plays the opponent's reply itself, exactly as the
atomic trainer does. That keeps a puzzle from being solved by reading the page.
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
import dataclasses
from dataclasses import dataclass
from pathlib import Path

import chess
import chess.variant

ROOT = Path(__file__).resolve().parent.parent
ATOMIC_DB = ROOT / "atomic" / "data" / "trainer.sqlite"
ATOMIC_ALTERNATIVES = ROOT / "atomic" / "data" / "puzzle_alternatives.json"
THREECHECK_JSON = ROOT / "threecheck" / "data" / "puzzles.json"
PROGRESS_DB = ROOT / "data" / "hub.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    variant   TEXT NOT NULL,
    puzzle_id TEXT NOT NULL,
    at        REAL NOT NULL,
    solved    INTEGER NOT NULL,
    hints     INTEGER NOT NULL DEFAULT 0,
    wrong     INTEGER NOT NULL DEFAULT 0,
    ms        INTEGER
);
CREATE INDEX IF NOT EXISTS attempts_variant ON attempts(variant, at);
CREATE INDEX IF NOT EXISTS attempts_puzzle  ON attempts(variant, puzzle_id, at);
"""


@dataclass(frozen=True)
class Puzzle:
    id: str
    variant: str
    fen: str
    solver: str
    solution: tuple[str, ...]
    solution_san: tuple[str, ...]
    themes: tuple[str, ...]
    phase: str
    motive: str
    source: str
    #: Every accepted line. The first is the primary/best line; the rest are
    #: moves within the tolerance that also solve the position.
    lines: tuple[tuple[str, ...], ...] = ()
    line_sans: tuple[tuple[str, ...], ...] = ()
    win_before: float | None = None
    win_second: float | None = None
    elo: float | None = None

    @property
    def total(self) -> int:
        return len(self.lines[0]) if self.lines else len(self.solution)

    @property
    def lines_count(self) -> int:
        return max(1, len(self.lines))

    def line(self, index: int) -> tuple[str, ...]:
        if not self.lines:
            return self.solution
        if 0 <= index < len(self.lines):
            return self.lines[index]
        return self.lines[0]

    def line_san(self, index: int) -> tuple[str, ...]:
        if not self.line_sans:
            return self.solution_san
        if 0 <= index < len(self.line_sans):
            return self.line_sans[index]
        return self.line_sans[0]

    def add_line(self, line: tuple[str, ...], sans: tuple[str, ...]) -> "Puzzle":
        """Return a copy with one more accepted line."""
        return dataclasses.replace(
            self,
            lines=self.lines + (tuple(line),),
            line_sans=self.line_sans + (tuple(sans),),
        )

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "variant": self.variant,
            "fen": self.fen,
            "solver": self.solver,
            "themes": list(self.themes),
            "phase": self.phase,
            "motive": self.motive,
            "source": self.source,
            "total": self.total,
            "lines_count": self.lines_count,
            "elo": round(self.elo) if self.elo else None,
        }


def _connect(path: Path = PROGRESS_DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(_SCHEMA)
    return db


def _wilson(solved: int, seen: int) -> tuple[float, float]:
    """95% interval. Wilson rather than normal: small samples and 0/1 rates."""
    if seen == 0:
        return 0.0, 100.0
    p = solved / seen
    z = 1.96
    denom = 1 + z * z / seen
    centre = (p + z * z / (2 * seen)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * seen)) / seen) / denom
    return max(0.0, 100 * (centre - half)), min(100.0, 100 * (centre + half))


class Corpus:
    """Metadata for every puzzle, loaded once at start-up."""

    def __init__(self) -> None:
        self._puzzles: dict[str, dict[str, Puzzle]] = {"atomic": {}, "3check": {}}
        self._load_atomic()
        self._load_threecheck()

    # -- loading -----------------------------------------------------------

    def _load_atomic(self) -> None:
        if not ATOMIC_DB.exists():
            return
        alternatives: dict[str, list[dict]] = {}
        if ATOMIC_ALTERNATIVES.exists():
            try:
                payload = json.loads(ATOMIC_ALTERNATIVES.read_text(encoding="utf-8"))
                alternatives = payload.get("puzzles", {})
            except (OSError, ValueError):
                alternatives = {}
        try:
            db = sqlite3.connect(f"file:{ATOMIC_DB}?mode=ro", uri=True)
        except sqlite3.Error:
            db = sqlite3.connect(ATOMIC_DB)
        try:
            themes: dict[str, list[str]] = {}
            for pid, theme in db.execute("select puzzle_id, theme from puzzle_themes"):
                themes.setdefault(pid, []).append(theme)
            ratings = {
                pid: elo for pid, elo in db.execute("select puzzle_id, elo from puzzle_ratings")
            }
            rows = db.execute(
                "select id, fen, solver, solution, solution_san, themes, phase, "
                "motive, source, win_before, win_second from puzzles"
            )
            for (pid, fen, solver, solution, sans, theme_json, phase, motive,
                 source, win_before, win_second) in rows:
                try:
                    line = tuple(json.loads(solution))
                    san_line = tuple(json.loads(sans))
                    theme_list = themes.get(pid) or list(json.loads(theme_json))
                except (ValueError, TypeError):
                    continue
                raw_lines = alternatives.get(pid) or [{
                    "solution": line,
                    "solution_san": san_line,
                    "primary": True,
                }]
                lines = tuple(
                    tuple(item["solution"])
                    for item in raw_lines
                    if item.get("solution")
                )
                line_sans = tuple(
                    tuple(item.get("solution_san") or item["solution"])
                    for item in raw_lines
                    if item.get("solution")
                )
                if not lines:
                    lines = (line,)
                    line_sans = (san_line,)
                self._puzzles["atomic"][pid] = Puzzle(
                    id=pid, variant="atomic", fen=fen, solver=solver,
                    solution=line, solution_san=san_line,
                    lines=lines, line_sans=line_sans,
                    themes=tuple(sorted(set(theme_list))),
                    phase=phase or "middlegame", motive=motive or "win",
                    source=source or "game", win_before=win_before,
                    win_second=win_second, elo=ratings.get(pid),
                )
        finally:
            db.close()

    def _load_threecheck(self) -> None:
        if not THREECHECK_JSON.exists():
            return
        try:
            data = json.loads(THREECHECK_JSON.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        entries = data.get("puzzles", []) if isinstance(data, dict) else data
        for entry in entries:
            try:
                raw_lines = entry.get("lines") or [{
                    "solution": entry["solution"],
                    "solution_san": entry.get("solution_san") or entry["solution"],
                    "primary": True,
                }]
                lines = tuple(
                    tuple(item["solution"])
                    for item in raw_lines
                    if item.get("solution")
                )
                line_sans = tuple(
                    tuple(item.get("solution_san") or item["solution"])
                    for item in raw_lines
                    if item.get("solution")
                )
                if not lines:
                    lines = (tuple(entry["solution"]),)
                    line_sans = (tuple(entry.get("solution_san") or entry["solution"]),)
                puzzle = Puzzle(
                    id=str(entry["id"]),
                    variant="3check",
                    fen=entry["fen"],
                    solver=entry["solver"],
                    solution=tuple(entry["solution"]),
                    solution_san=tuple(entry.get("solution_san") or entry["solution"]),
                    lines=lines,
                    line_sans=line_sans,
                    themes=tuple(sorted(set(entry.get("themes") or []))),
                    phase=entry.get("phase") or "middlegame",
                    motive=entry.get("motive") or "win",
                    source=entry.get("source") or "mined",
                    win_before=entry.get("win_before"),
                    win_second=entry.get("win_second"),
                    elo=entry.get("elo"),
                )
            except (KeyError, TypeError):
                continue
            self._puzzles["3check"][puzzle.id] = puzzle

    # -- queries -----------------------------------------------------------

    def all(self, variant: str) -> list[Puzzle]:
        return list(self._puzzles.get(variant, {}).values())

    def get(self, variant: str, puzzle_id: str) -> Puzzle | None:
        return self._puzzles.get(variant, {}).get(puzzle_id)

    def themes(self, variant: str) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for puzzle in self.all(variant):
            for theme in puzzle.themes:
                counts[theme] = counts.get(theme, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

    def count(self, variant: str) -> int:
        return len(self._puzzles.get(variant, {}))

    def add_line(
        self, variant: str, puzzle_id: str, line: list[str], sans: list[str]
    ) -> int:
        """Append a dynamically accepted line; return its index."""
        puzzle = self._puzzles[variant][puzzle_id]
        updated = puzzle.add_line(tuple(line), tuple(sans))
        self._puzzles[variant][puzzle_id] = updated
        return len(puzzle.lines)

    def list(
        self,
        variant: str,
        *,
        theme: str | None = None,
        phase: str | None = None,
        motive: str | None = None,
        source: str | None = None,
        order: str = "default",
        limit: int = 40,
        exclude: set[str] | None = None,
    ) -> list[Puzzle]:
        items = self.all(variant)
        if theme:
            items = [p for p in items if theme in p.themes]
        if phase:
            items = [p for p in items if p.phase == phase]
        if motive:
            items = [p for p in items if p.motive == motive]
        if source:
            items = [p for p in items if p.source == source]
        if exclude:
            items = [p for p in items if p.id not in exclude]
        if order == "random":
            import random

            random.Random().shuffle(items)
        elif order == "difficulty":
            items.sort(key=lambda p: (p.elo is None, p.elo or 0))
        else:
            items.sort(key=lambda p: (p.elo is None, p.elo or 0, p.id))
        return items[:limit]


# -- solving ---------------------------------------------------------------


def board_for(variant: str, fen: str) -> chess.Board:
    if variant == "atomic":
        return chess.variant.AtomicBoard(fen)
    return chess.variant.ThreeCheckBoard(fen)


def blast_squares(board: chess.Board, move: chess.Move) -> list[str]:
    if not isinstance(board, chess.variant.AtomicBoard):
        return []
    from atomic.lab.rules import explosion_squares

    return [chess.square_name(sq) for sq in explosion_squares(board, move)]


def state_for(
    board: chess.Board,
    variant: str,
    *,
    last: chess.Move | None = None,
    last_blast: list[str] | None = None,
    last_gave_check: bool = False,
) -> dict:
    legal: dict[str, list[str]] = {}
    for move in board.legal_moves:
        legal.setdefault(chess.square_name(move.from_square), []).append(move.uci())

    over = board.is_game_over(claim_draw=True)
    state = {
        "variant": variant,
        "fen": board.fen(),
        "turn": "white" if board.turn == chess.WHITE else "black",
        "legal": legal,
        "check": board.is_check(),
        "over": over,
        "result": board.result(claim_draw=True) if over else None,
        "last": last.uci() if last else None,
        "blast": last_blast or [],
        "ply": board.ply(),
    }
    if variant == "3check":
        state["checks"] = {
            "white": board.remaining_checks[chess.WHITE],
            "black": board.remaining_checks[chess.BLACK],
            "last_gave_check": last_gave_check,
        }
    return state


def puzzle_start(variant: str, puzzle_id: str) -> dict | None:
    puzzle = CORPUS.get(variant, puzzle_id)
    if puzzle is None:
        return None
    board = board_for(variant, puzzle.fen)
    state = state_for(board, variant)
    state.update({
        "id": puzzle.id,
        "solver": puzzle.solver,
        "themes": list(puzzle.themes),
        "phase": puzzle.phase,
        "motive": puzzle.motive,
        "step": 0,
        "total": puzzle.total,
        "line": 0,
        "lines_count": puzzle.lines_count,
        "solved": False,
    })
    return state


def puzzle_move(
    variant: str, puzzle_id: str, step: int, uci: str, line: int = 0
) -> dict:
    """Validate one solver move and play the scripted opponent reply.

    A puzzle may have several accepted lines. At step 0 the move selects the
    line: if it is the first move of one or more accepted lines, the first such
    line is used and its index is returned. Later moves must match that line.

    Returns `{correct: False}` without touching the position when the move is
    wrong, so the page can keep the user on the same square and try again.
    """
    puzzle = CORPUS.get(variant, puzzle_id)
    if puzzle is None:
        raise KeyError(f"unknown puzzle {puzzle_id!r}")

    if step == 0:
        matches = [
            index for index, candidate in enumerate(puzzle.lines)
            if candidate and candidate[0] == uci
        ]
        if matches:
            line = matches[0]
        else:
            # Not a stored first move. Ask the engine whether it is within
            # tolerance; if it is, append a fresh line so the rest can use it.
            try:
                from . import judge

                ok, dynamic, dynamic_san = judge.accept(
                    variant, board_for(variant, puzzle.fen), uci
                )
            except Exception:
                ok, dynamic, dynamic_san = False, [], []
            if not ok or not dynamic or dynamic[0] != uci:
                return {"correct": False, "step": step, "line": line}
            line = CORPUS.add_line(variant, puzzle.id, dynamic, dynamic_san)
            puzzle = CORPUS.get(variant, puzzle_id)
    elif line < 0 or line >= len(puzzle.lines):
        line = 0

    moves = puzzle.line(line)
    if step < 0 or step >= len(moves):
        raise ValueError("puzzle is already solved")
    if step % 2:
        raise ValueError("not the solver's turn")

    expected = moves[step]
    if uci != expected:
        # A different continuation at a later solver turn is judged the same
        # way: accept it if it is within tolerance, and splice it onto the
        # moves already played.
        try:
            from . import judge

            replay = board_for(variant, puzzle.fen)
            for past in moves[:step]:
                replay.push(chess.Move.from_uci(past))
            ok, dynamic, dynamic_san = judge.accept(variant, replay, uci)
        except Exception:
            ok, dynamic, dynamic_san = False, [], []
        if not ok or not dynamic or dynamic[0] != uci:
            return {"correct": False, "step": step, "line": line}
        full = tuple(moves[:step]) + tuple(dynamic)
        full_san = tuple(puzzle.line_san(line)[:step]) + tuple(dynamic_san)
        line = CORPUS.add_line(variant, puzzle.id, full, full_san)
        puzzle = CORPUS.get(variant, puzzle_id)
        moves = puzzle.line(line)
        if uci != moves[step]:
            return {"correct": False, "step": step, "line": line}
        expected = moves[step]

    board = board_for(variant, puzzle.fen)
    for past in moves[:step]:
        board.push(chess.Move.from_uci(past))

    move = chess.Move.from_uci(expected)
    if move not in board.legal_moves:
        raise ValueError(f"stored solution move {expected} is illegal in {board.fen()}")
    san = board.san(move)
    gave_check = board.gives_check(move)
    blast = blast_squares(board, move)
    board.push(move)
    last = move

    index = step + 1
    # The opponent's reply is scripted at the next index.
    if index < len(moves):
        reply = chess.Move.from_uci(moves[index])
        if reply not in board.legal_moves:
            raise ValueError(
                f"stored reply {reply.uci()} is illegal in {board.fen()}"
            )
        reply_san = board.san(reply)
        reply_check = board.gives_check(reply)
        reply_blast = blast_squares(board, reply)
        board.push(reply)
        last = reply
        blast = reply_blast
        gave_check = reply_check
        index += 1

    state = state_for(
        board, variant, last=last, last_blast=blast, last_gave_check=gave_check
    )
    solved = index >= len(moves)
    state.update({
        "id": puzzle.id,
        "solver": puzzle.solver,
        "themes": list(puzzle.themes),
        "phase": puzzle.phase,
        "motive": puzzle.motive,
        "step": index,
        "total": len(moves),
        "line": line,
        "lines_count": puzzle.lines_count,
        "solved": solved,
        "correct": True,
        "san": san,
    })
    return state


def puzzle_replay(variant: str, puzzle_id: str, line: int = 0) -> dict | None:
    """The final position of one accepted line, for the answer reveal."""
    puzzle = CORPUS.get(variant, puzzle_id)
    if puzzle is None:
        return None
    moves = puzzle.line(line)
    board = board_for(variant, puzzle.fen)
    last = None
    blast: list[str] = []
    gave_check = False
    for uci in moves:
        move = chess.Move.from_uci(uci)
        if move not in board.legal_moves:
            break
        gave_check = board.gives_check(move)
        blast = blast_squares(board, move)
        board.push(move)
        last = move
    state = state_for(
        board, variant, last=last, last_blast=blast, last_gave_check=gave_check
    )
    state.update({
        "id": puzzle.id,
        "solver": puzzle.solver,
        "themes": list(puzzle.themes),
        "phase": puzzle.phase,
        "motive": puzzle.motive,
        "step": len(moves),
        "total": len(moves),
        "line": line,
        "lines_count": puzzle.lines_count,
        "solved": True,
    })
    return state


def record_attempt(
    variant: str,
    puzzle_id: str,
    *,
    solved: bool,
    hints: int = 0,
    wrong: int = 0,
    ms: int | None = None,
) -> None:
    db = _connect()
    try:
        db.execute(
            "insert into attempts(variant, puzzle_id, at, solved, hints, wrong, ms) "
            "values (?,?,?,?,?,?,?)",
            (variant, puzzle_id, time.time(), int(solved), hints, wrong, ms),
        )
        db.commit()
    finally:
        db.close()


def attempted(variant: str) -> tuple[set[str], set[str]]:
    """`(tried, ever_solved)` puzzle ids for this variant."""
    db = _connect()
    try:
        tried = {
            pid for (pid,) in db.execute(
                "select distinct puzzle_id from attempts where variant=?", (variant,)
            )
        }
        solved = {
            pid for (pid,) in db.execute(
                "select distinct puzzle_id from attempts where variant=? and solved=1",
                (variant,),
            )
        }
    finally:
        db.close()
    return tried, solved


# -- progress --------------------------------------------------------------


def _rate(solved: int, seen: int) -> dict:
    lower, upper = _wilson(solved, seen)
    rate = 100 * solved / seen if seen else 0.0
    if seen < 5:
        verdict = "unknown"
    elif lower > 55:
        verdict = "strong"
    elif upper < 45:
        verdict = "weak"
    else:
        verdict = "even"
    return {
        "seen": seen, "solved": solved, "rate": rate,
        "lower": lower, "upper": upper, "verdict": verdict,
    }


def progress(variant: str) -> dict:
    corpus = CORPUS.all(variant)
    by_id = {p.id: p for p in corpus}
    db = _connect()
    try:
        rows = list(db.execute(
            "select puzzle_id, at, solved from attempts where variant=? order by at",
            (variant,),
        ))
    finally:
        db.close()

    first: dict[str, bool] = {}
    timeline = []
    for pid, _at, solved in rows:
        if pid not in first:
            first[pid] = bool(solved)
        timeline.append({"puzzle_id": pid, "solved": bool(solved)})

    seen = len(first)
    solved_n = sum(1 for ok in first.values() if ok)

    def bucket(getter) -> list[dict]:
        counts: dict[str, list[int]] = {}
        for pid, ok in first.items():
            puzzle = by_id.get(pid)
            if puzzle is None:
                continue
            for key in getter(puzzle):
                entry = counts.setdefault(key, [0, 0])
                entry[1] += 1
                entry[0] += int(ok)
        out = []
        for key, (solved, total) in counts.items():
            out.append({"key": key, **_rate(solved, total)})
        out.sort(key=lambda row: (-row["seen"], row["key"]))
        return out

    return {
        "overall": {
            **_rate(solved_n, seen),
            "attempts": len(rows),
            "corpus": len(corpus),
            "min_sample": 5,
        },
        "themes": bucket(lambda p: p.themes),
        "phases": bucket(lambda p: [p.phase]),
        "motives": bucket(lambda p: [p.motive]),
        "sources": bucket(lambda p: [p.source]),
        "timeline": timeline[-120:],
    }


CORPUS = Corpus()
