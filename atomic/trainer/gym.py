"""Training sessions, and whether they are working.

The rules are in `docs/training-spec.md`; the positions come from
`gym_bank.py`. Two properties hold everywhere below:

- **The next position is a function of the answers so far.** Nothing about a
  session is kept in memory, so a reload or a restart lands on the same
  position, and an answer to any other position is refused.
- **Nothing sent before an answer gives it away.** `next_item` returns a
  position and where you are in the round, never the family, the pool or the
  reason it was chosen. A checkup or comparison answer is acknowledged without
  saying whether it was right.
"""

from __future__ import annotations

import json
import math
import random
import secrets
import sqlite3
import time
from collections.abc import Sequence
from typing import Any

import chess
import chess.variant

from . import atlas
from .gym_bank import FAMILIES, FORMS, MIXER, MIXERS_PER_FORM, PER_FORM

#: Families of about the same difficulty for this player, so the coin toss
#: cannot put all the hard ones on one side.
PAIRS = (("queen", "bishop"), ("rook", "knight"), ("pawn", "king"))

ROUND = 20
#: What each place in a round of practice is for. A review that is due takes a
#: "new" place marked "review"; otherwise that place is a new position too.
_LAYOUT = (
    "new", "review", "new", "probe", "new", "review", "mixer", "new", "review", "new",
    "new", "review", "mixer", "new", "probe", "new", "review", "new", "mixer", "new",
)
#: Practice answers between checkups.
CHECKUP_EVERY = 100
STEPS_DAYS = (1, 3, 7, 21)
DAY = 86_400.0

#: With best play, from the mover's side: at least this win% is "winning", at
#: most 100 minus it is "losing", and between them "equal". Within `UNSURE` of
#: a line either call is accepted, because the engine cannot place it better.
WINNING = 65.0
UNSURE = 5.0
VERDICTS = ("losing", "equal", "winning")
LISTED = 3                 # moves you name before seeing the answer
TIE = 1.0                  # win% inside which two moves share a place

#: Chances each group needs since the start before real games are judged.
ENOUGH_CHANCES = 150
FIRST_LOOKS = 60
Z = 1.96


class Refused(ValueError):
    """The request does not fit where the training is."""


# -- the plan --------------------------------------------------------------


def plan(gym: sqlite3.Connection) -> dict[str, str]:
    return {row["family"]: row["role"] for row in gym.execute("SELECT family, role FROM plan")}


def started_at(gym: sqlite3.Connection) -> float | None:
    row = gym.execute("SELECT value FROM meta WHERE key = 'started_at'").fetchone()
    return float(row[0]) if row else None


def begin(gym: sqlite3.Connection, now: float | None = None, seed: int | None = None) -> None:
    """Toss the coins, once. The seed is kept so the toss can be checked."""
    if plan(gym):
        return
    if not gym.execute("SELECT 1 FROM items WHERE pool = 'checkup' AND form = 1").fetchone():
        raise Refused("the training bank is empty; run `python -m trainer.gym_bank`")
    seed = secrets.randbits(32) if seed is None else seed
    rng = random.Random(seed)
    for number, pair in enumerate(PAIRS):
        chosen = rng.choice(pair)
        for family in pair:
            gym.execute("INSERT OR IGNORE INTO plan VALUES (?,?,?)",
                        (family, "practice" if family == chosen else "comparison", number))
    gym.execute("INSERT OR IGNORE INTO meta VALUES ('started_at', ?)",
                (str(time.time() if now is None else now),))
    gym.execute("INSERT OR IGNORE INTO meta VALUES ('seed', ?)", (str(seed),))
    gym.commit()


# -- where you are ---------------------------------------------------------


def _practice_count(gym: sqlite3.Connection) -> int:
    return gym.execute("SELECT COUNT(*) FROM answers WHERE mode != 'checkup'").fetchone()[0]


def _form_items(gym: sqlite3.Connection, form: int) -> list[sqlite3.Row]:
    """A checkup's positions in their fixed, shuffled order."""
    rows = gym.execute(
        "SELECT * FROM items WHERE pool = 'checkup' AND form = ? ORDER BY id", (form,)
    ).fetchall()
    random.Random(f"form/{form}").shuffle(rows)
    return rows


def _forms_done(gym: sqlite3.Connection) -> int:
    done = 0
    for form in range(1, FORMS + 1):
        items = _form_items(gym, form)
        answered = gym.execute(
            "SELECT COUNT(*) FROM answers WHERE mode = 'checkup' AND form = ?", (form,)
        ).fetchone()[0]
        if not items or answered < len(items):
            break
        done += 1
    return done


def _forms_built(gym: sqlite3.Connection) -> int:
    return gym.execute(
        "SELECT COUNT(DISTINCT form) FROM items WHERE pool = 'checkup'").fetchone()[0]


def checkup_due(gym: sqlite3.Connection) -> bool:
    """One before any practice, then one for every `CHECKUP_EVERY` answers."""
    done = _forms_done(gym)
    return done < _forms_built(gym) and _practice_count(gym) >= done * CHECKUP_EVERY


# -- choosing the next position --------------------------------------------


def _unseen(gym: sqlite3.Connection, families: Sequence[str]) -> sqlite3.Row | None:
    """The next new practice position from the family with the fewest so far."""
    best = None
    for family in families:
        row = gym.execute(
            "SELECT * FROM items WHERE pool = 'practice' AND family = ? AND id NOT IN"
            " (SELECT item FROM answers) ORDER BY seq LIMIT 1", (family,)
        ).fetchone()
        if row is None:
            continue
        used = gym.execute(
            "SELECT COUNT(*) FROM answers a JOIN items i ON i.id = a.item"
            " WHERE i.family = ? AND a.mode IN ('practice', 'probe')", (family,)
        ).fetchone()[0]
        if best is None or used < best[0]:
            best = (used, row)
    return best and best[1]


def _due(gym: sqlite3.Connection, now: float) -> sqlite3.Row | None:
    return gym.execute(
        "SELECT i.* FROM reviews r JOIN items i ON i.id = r.item"
        " WHERE r.due_at <= ? ORDER BY r.due_at, r.item LIMIT 1", (now,)
    ).fetchone()


def _choose(gym: sqlite3.Connection, now: float) -> tuple[sqlite3.Row, str] | None:
    """The next practice position and what it is for."""
    roles = plan(gym)
    practising = [f for f in FAMILIES if roles.get(f) == "practice"]
    compared = [f for f in FAMILIES if roles.get(f) == "comparison"]
    choices = {
        "new": lambda: (_unseen(gym, practising), "practice"),
        "review": lambda: (_due(gym, now), "review"),
        "probe": lambda: (_unseen(gym, compared), "probe"),
        "mixer": lambda: (_unseen(gym, [MIXER]), "practice"),
    }
    wanted = _LAYOUT[_practice_count(gym) % ROUND]
    # When a pool runs dry its places go to whatever can still teach something.
    for name in dict.fromkeys((wanted, "new", "review", "mixer")):
        item, mode = choices[name]()
        if item is not None:
            return item, mode
    return None


def _current(gym: sqlite3.Connection, mode: str, now: float) -> tuple[sqlite3.Row, str, dict] | None:
    if not plan(gym):
        raise Refused("training has not been started")
    if mode == "checkup":
        done = _forms_done(gym)
        form = done + 1
        items = _form_items(gym, form)
        if not items:
            return None
        answered = {row[0] for row in gym.execute(
            "SELECT item FROM answers WHERE mode = 'checkup' AND form = ?", (form,))}
        if not answered and not checkup_due(gym):
            raise Refused("the next checkup is not due yet")
        for item in items:
            if item["id"] not in answered:
                return item, "checkup", {"place": len(answered) + 1, "of": len(items), "form": form}
        return None
    if mode != "practice":
        raise Refused(f"no such mode: {mode}")
    if not _forms_done(gym):
        raise Refused("take the first checkup before any practice")
    chosen = _choose(gym, now)
    if chosen is None:
        return None
    return *chosen, {"place": _practice_count(gym) % ROUND + 1, "of": ROUND}


def next_item(gym: sqlite3.Connection, mode: str, now: float | None = None) -> dict[str, Any]:
    """The position to answer now. Says nothing about why it was chosen."""
    current = _current(gym, mode, time.time() if now is None else now)
    if current is None:
        return {"done": True, "mode": mode}
    item, _purpose, place = current
    return {
        "done": False, "mode": mode, "id": item["id"], "fen": item["fen"],
        "turn": "white" if item["fen"].split(" ")[1] == "w" else "black", **place,
    }


# -- answering -------------------------------------------------------------


def _schedule(gym: sqlite3.Connection, item: str, purpose: str, correct: bool, now: float) -> None:
    row = gym.execute("SELECT step FROM reviews WHERE item = ?", (item,)).fetchone()
    if not correct:
        gym.execute("INSERT OR REPLACE INTO reviews VALUES (?, 0, ?)",
                    (item, now + STEPS_DAYS[0] * DAY))
    elif purpose == "review" and row:
        step = row["step"] + 1
        if step >= len(STEPS_DAYS):
            gym.execute("DELETE FROM reviews WHERE item = ?", (item,))
        else:
            gym.execute("UPDATE reviews SET step = ?, due_at = ? WHERE item = ?",
                        (step, now + STEPS_DAYS[step] * DAY, item))


def _hotspot(board: chess.Board, move: chess.Move) -> str | None:
    """The atlas's word on where this move lands, if it has a reliable one."""
    data = atlas.load()
    if data is None:
        return None
    kind = atlas.kind_of(board, move)
    piece, files, ranks = atlas.cell_of(board, move)
    cell = next((c for c in atlas.view(data, kind=kind, piece=piece)["cells"]
                 if (c["files"], c["ranks"]) == (files, ranks)), None)
    if not cell or not cell["reliable"] or cell["lift"] < atlas.MIN_LIFT:
        return None
    side = f"{files} file{'s' * (files != 1)} to the side" if files else "on the king's file"
    row = (f"{abs(ranks)} rank{'s' * (abs(ranks) != 1)} "
           f"{'in front of' if ranks < 0 else 'behind'} the enemy king"
           if ranks else "level with the enemy king")
    return (f"A common shape: a {kind} {piece} move {side}, {row}, is best "
            f"{cell['lift']:.1f} times as often as chance.")


def verdicts_for(win: float) -> list[str]:
    """Every call that fits this win%, the most fitting first."""
    def call(value: float) -> str:
        if value >= WINNING:
            return "winning"
        return "losing" if value <= 100 - WINNING else "equal"
    return list(dict.fromkeys(call(value) for value in (win, win - UNSURE, win + UNSURE)))


def _judged(item: sqlite3.Row, verdict: str | None, listed: Sequence[str]) -> dict[str, Any]:
    """Your call on the position and your moves, beside the engine's."""
    board = chess.variant.AtomicBoard(item["fen"])
    wins = json.loads(item["moves"])
    order = sorted(wins, key=lambda uci: (uci != item["best"], -wins[uci]))
    top = order[:LISTED]
    bar = wins[top[-1]] - TIE

    def row(uci: str) -> dict[str, Any]:
        return {
            "uci": uci, "san": board.san(chess.Move.from_uci(uci)), "win": wins[uci],
            # Equal moves share a place: the third and fifth best are often
            # a tenth of a point apart, which is not a mistake.
            "place": 1 + sum(wins[other] > wins[uci] + TIE for other in wins),
            "in_top": wins[uci] >= bar,
        }

    fits = verdicts_for(wins[item["best"]])
    return {
        "win": wins[item["best"]], "verdict": fits[0], "said": verdict,
        "verdict_right": None if verdict is None else verdict in fits,
        "borderline": len(fits) > 1, "top": [row(uci) for uci in top],
        "listed": [row(uci) for uci in listed],
    }


def _feedback(item: sqlite3.Row, uci: str | None, correct: bool, lost: float) -> dict[str, Any]:
    board = chess.variant.AtomicBoard(item["fen"])
    best = chess.Move.from_uci(item["best"])
    line, sans = board.copy(stack=False), []
    for step in json.loads(item["pv"]):
        move = chess.Move.from_uci(step)
        if move not in line.legal_moves:
            break
        sans.append(line.san(move))
        line.push(move)
    text = "The best move is a " + (
        f"quiet {item['family']} move." if item["family"] != MIXER else f"{item['kind']}.")
    return {
        "correct": correct, "lost": round(lost, 1), "best": item["best"],
        "best_san": board.san(best), "line": sans, "kind_text": text,
        "played_san": board.san(chess.Move.from_uci(uci)) if uci else None,
        "hotspot": _hotspot(board, best),
        "on_sight": (item["rank"] or 99) <= 3,
        "game": item["game"], "ply": item["ply"],
    }


def answer(
    gym: sqlite3.Connection, mode: str, item_id: str, uci: str | None,
    ms: int | None = None, now: float | None = None,
    verdict: str | None = None, listed: Sequence[str] = (),
) -> dict[str, Any]:
    """Record one answer. `uci` None means you passed.

    `verdict` and `listed` are the rest of what you say in practice: who is
    better, and up to three moves with your answer first. Only `uci` decides
    whether the answer was right, so scores mean what they did before these
    were asked for. A checkup stays one move for the same reason.
    """
    listed = list(listed)
    if mode == "checkup" and (verdict or listed):
        raise Refused("a checkup asks for one move only")
    if verdict not in (None, *VERDICTS):
        raise Refused(f"no such verdict: {verdict}")
    if listed and (listed[0] != uci or len(listed) > LISTED or len(set(listed)) < len(listed)):
        raise Refused("list up to three different moves, your answer first")
    now = time.time() if now is None else now
    gym.execute("BEGIN IMMEDIATE")      # two tabs cannot both answer this one
    try:
        current = _current(gym, mode, now)
        if current is None or current[0]["id"] != item_id:
            raise Refused("that position has already been answered")
        item, purpose, place = current
        wins = json.loads(item["moves"])
        for move in listed or ([uci] if uci is not None else []):
            if move not in wins:
                raise Refused(f"{move} is not legal here")
        correct = uci in json.loads(item["good"])
        top = wins[item["best"]]
        lost = 0.0 if correct else max(0.0, top - (wins[uci] if uci else min(wins.values())))
        if ms is not None:
            ms = min(max(int(ms), 0), 3_600_000)
        gym.execute(
            "INSERT INTO answers (item, mode, form, uci, correct, lost, ms, at, verdict, listed)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (item_id, purpose, place.get("form"), uci, int(correct), lost, ms, now,
             verdict, json.dumps(listed) if listed else None),
        )
        if purpose in ("practice", "review"):
            _schedule(gym, item_id, purpose, correct, now)
        gym.commit()
    except BaseException:
        gym.rollback()
        raise
    out: dict[str, Any] = {"recorded": True, "last": place["place"] == place["of"]}
    if purpose in ("practice", "review"):
        out["feedback"] = {**_feedback(item, uci, correct, lost),
                           **_judged(item, verdict, listed)}
    return out


# -- is it working? --------------------------------------------------------


Count = tuple[int, int]            # found, chances


def difference(practice: tuple[Count, Count], comparison: tuple[Count, Count]) -> dict[str, Any]:
    """How much more the practised group rose, in points, with a 95% interval.

    One success and one failure are added to each count, so a run of 12 out of
    12 does not claim to have no uncertainty.
    """
    change, spread = 0.0, 0.0
    for sign, (before, after) in ((1, practice), (-1, comparison)):
        for direction, (found, n) in ((-1, before), (1, after)):
            rate = (found + 1) / (n + 2)
            change += sign * direction * rate
            spread += rate * (1 - rate) / (n + 2)
    half = Z * math.sqrt(spread)
    return {"points": 100 * change, "low": 100 * (change - half), "high": 100 * (change + half)}


def verdict(result: dict[str, Any], enough: bool) -> str:
    if not enough:
        return "too early"
    if result["low"] > 0:
        return "helped"
    if result["high"] < 0:
        return "hurt"
    return "no clear difference"


def _measure(name: str, groups: dict[str, list[Count]], enough: bool, need: str) -> dict[str, Any]:
    result = difference(tuple(groups["practice"]), tuple(groups["comparison"]))
    return {
        "name": name, "enough": enough, "verdict": verdict(result, enough), "need": need,
        **{role: [{"found": f, "of": n} for f, n in groups[role]]
           for role in ("practice", "comparison")},
        **(result if enough else {}),
    }


def _count(rows: Sequence[Any]) -> Count:
    return sum(int(row["correct"]) for row in rows), len(rows)


def checkup_measure(gym: sqlite3.Connection, roles: dict[str, str]) -> dict[str, Any]:
    done = _forms_done(gym)
    rows = gym.execute(
        "SELECT a.correct, a.form, i.family FROM answers a JOIN items i ON i.id = a.item"
        " WHERE a.mode = 'checkup' AND a.form <= ?", (done,)).fetchall()
    groups = {
        role: [_count([r for r in rows if roles.get(r["family"]) == role
                       and (r["form"] == 1) == first]) for first in (True, False)]
        for role in ("practice", "comparison")
    }
    return _measure("Checkups", groups, done >= 2, "Needs a checkup after some practice.")


def first_look_measure(gym: sqlite3.Connection, roles: dict[str, str]) -> dict[str, Any]:
    """Early against late, on positions being seen for the first time."""
    rows = gym.execute(
        "SELECT a.correct, i.family FROM answers a JOIN items i ON i.id = a.item"
        " WHERE a.mode IN ('practice', 'probe') AND i.family != ? ORDER BY a.id", (MIXER,)
    ).fetchall()
    groups, enough = {}, True
    for role in ("practice", "comparison"):
        mine = [row for row in rows if roles.get(row["family"]) == role]
        size = min(FIRST_LOOKS, len(mine) // 2)
        groups[role] = [_count(mine[:size]), _count(mine[len(mine) - size:])]
        # Comparison positions are rarer, so they may be judged on fewer.
        enough &= size >= (FIRST_LOOKS if role == "practice" else FIRST_LOOKS // 4)
    return _measure("First looks", groups, enough,
                    f"Needs {2 * FIRST_LOOKS} new practice positions.")


_chances: tuple[tuple, list[dict[str, Any]]] | None = None


def game_chances(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every clear quiet chance in your own games: family, date, found or not.

    A position counts the first time you reach it. Meeting it again tests
    memory, and would let an opening you repeat pass for improvement.
    """
    global _chances
    # Reading them takes a couple of seconds, and they change only when games do.
    stamp = (*db.execute("PRAGMA database_list").fetchone(),
             *db.execute("SELECT COUNT(*), MAX(rowid) FROM plies").fetchone())
    if _chances and _chances[0] == stamp:
        return _chances[1]
    out, seen = [], set()
    for row in db.execute(
        "SELECT p.fen, p.best_uci, p.uci, p.loss, g.created_at FROM plies p"
        " JOIN games g ON g.id = p.game_id WHERE g.pool = 'me' AND p.mover = g.my_color"
        " AND p.ply >= ? AND p.win_best - p.win_second >= ? ORDER BY g.created_at", (atlas.MIN_PLY, atlas.CLEAR_GAP)
    ):
        key = " ".join(row[0].split(" ")[:4])
        if key in seen:
            continue
        seen.add(key)
        board = chess.variant.AtomicBoard(row[0])
        move = chess.Move.from_uci(row[1])
        if move not in board.legal_moves or atlas.kind_of(board, move) != "quiet":
            continue
        out.append({
            "family": chess.piece_name(board.piece_type_at(move.from_square)),
            "at": (row[4] or 0) / 1000.0,
            "correct": row[2] == row[1] or row[3] < atlas.GOOD_ENOUGH,
        })
    _chances = (stamp, out)
    return out


def game_measure(
    chances: list[dict[str, Any]], roles: dict[str, str], start: float
) -> dict[str, Any]:
    groups = {
        role: [_count([c for c in chances if roles.get(c["family"]) == role
                       and (c["at"] >= start) == after]) for after in (False, True)]
        for role in ("practice", "comparison")
    }
    least = min(groups[role][1][1] for role in groups)
    return _measure(
        "Your real games", groups, least >= ENOUGH_CHANCES,
        f"Needs {ENOUGH_CHANCES} clear chances in each group from games played since you "
        f"started; the smaller group has {least}.")


def judging(gym: sqlite3.Connection) -> dict[str, int]:
    """How your calls and lists have gone, over positions seen the first time."""
    out = {"calls": 0, "right": 0, "too_hopeful": 0, "too_gloomy": 0,
           "lists": 0, "best_first": 0, "best_listed": 0}
    for row in gym.execute(
        "SELECT a.verdict, a.listed, i.best, i.moves FROM answers a JOIN items i ON i.id = a.item"
        " WHERE a.mode IN ('practice', 'probe') AND (a.verdict NOT NULL OR a.listed NOT NULL)"
    ):
        if row["verdict"]:
            fits = verdicts_for(json.loads(row["moves"])[row["best"]])
            out["calls"] += 1
            if row["verdict"] in fits:
                out["right"] += 1
            elif VERDICTS.index(row["verdict"]) > VERDICTS.index(fits[0]):
                out["too_hopeful"] += 1
            else:
                out["too_gloomy"] += 1
        listed = json.loads(row["listed"] or "[]")
        if len(listed) == LISTED:
            out["lists"] += 1
            out["best_first"] += listed[0] == row["best"]
            out["best_listed"] += row["best"] in listed
    return out


def overview(gym: sqlite3.Connection, db: sqlite3.Connection, now: float | None = None) -> dict[str, Any]:
    """Everything the training page shows before a session."""
    now = time.time() if now is None else now
    roles, start = plan(gym), started_at(gym)
    stock = {row[0]: row[1] for row in gym.execute(
        "SELECT family, COUNT(*) FROM items WHERE pool = 'practice' GROUP BY family")}
    out: dict[str, Any] = {
        "built": _forms_built(gym) > 0, "started": bool(roles), "stock": stock,
        "round": ROUND, "checkup_size": PER_FORM * len(FAMILIES) + MIXERS_PER_FORM,
    }
    if not roles:
        return out
    done, count = _forms_done(gym), _practice_count(gym)
    chances = game_chances(db)
    families = []
    for family in FAMILIES:
        first = gym.execute(
            "SELECT a.correct FROM answers a JOIN items i ON i.id = a.item"
            " WHERE i.family = ? AND a.mode IN ('practice', 'probe')", (family,)).fetchall()
        before = _count([c for c in chances if c["family"] == family and c["at"] < start])
        since = _count([c for c in chances if c["family"] == family and c["at"] >= start])
        families.append({
            "family": family, "role": roles[family], "before": before, "since": since,
            # Showing these for comparison families is feedback in total only.
            "practice": _count(first),
        })
    forms = []
    for form in range(1, done + 1):
        rows = gym.execute("SELECT correct FROM answers WHERE mode = 'checkup' AND form = ?",
                           (form,)).fetchall()
        forms.append({"form": form, "score": _count(rows)})
    part = gym.execute("SELECT COUNT(*) FROM answers WHERE mode = 'checkup' AND form = ?",
                       (done + 1,)).fetchone()[0]
    out.update(
        started_at=start, practice_answers=count, checkups=forms, checkup_part=part,
        checkup_due=bool(part) or checkup_due(gym),
        next_checkup=None if done >= _forms_built(gym) else max(0, done * CHECKUP_EVERY - count),
        reviews_due=gym.execute("SELECT COUNT(*) FROM reviews WHERE due_at <= ?",
                                (now,)).fetchone()[0],
        reviews=gym.execute("SELECT COUNT(*) FROM reviews").fetchone()[0],
        families=families, judging=judging(gym),
        evidence=[game_measure(chances, roles, start), checkup_measure(gym, roles),
                  first_look_measure(gym, roles)],
    )
    return out


def misses(gym: sqlite3.Connection, limit: int = 60) -> list[dict[str, Any]]:
    """Practice positions you got wrong, newest first, to look at again."""
    out = []
    for row in gym.execute(
        "SELECT i.*, a.uci AS answer, a.lost, MAX(a.at) AS at FROM answers a"
        " JOIN items i ON i.id = a.item WHERE a.mode IN ('practice', 'review') AND a.correct = 0"
        " GROUP BY i.id ORDER BY at DESC LIMIT ?", (limit,)
    ):
        board = chess.variant.AtomicBoard(row["fen"])
        out.append({
            "fen": row["fen"], "best": row["best"], "family": row["family"],
            "best_san": board.san(chess.Move.from_uci(row["best"])),
            "played_san": board.san(chess.Move.from_uci(row["answer"])) if row["answer"] else None,
            "lost": round(row["lost"], 1),
        })
    return out
