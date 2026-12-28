"""The player's rating: it falls on a loss, and the phone page agrees with it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from trainer import glicko, puzzles, server, store

PHONE = Path(__file__).resolve().parents[2] / "phone"

CASES = [
    (1500.0, 350.0, 0.09, 1691.0, True),
    (1500.0, 350.0, 0.09, 1366.0, False),
    (1803.0, 150.0, 0.09, 1704.0, False),
    (1803.0, 60.0, 0.09, 1951.0, True),
    (1366.0, 45.0, 0.06, 1951.0, False),
]


@pytest.fixture
def db(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as handle:
        yield handle


def _rated(db, uci, elo=1500.0):
    puzzle = puzzles.Puzzle(
        fen="r1bqkb1r/ppp1pppp/2n5/3p4/4n3/2P1PQ1N/PP1P1PPP/RNB1KB1R w KQkq - 2 5",
        solver="white", solution=[uci], solution_san=[uci],
        source="game", themes=["x"], phase="opening", motive="win",
    )
    puzzles.save(db, [puzzle])
    db.execute(
        "INSERT INTO puzzle_ratings VALUES (?, ?, 0, '', 1, 1, '{}', 't', 't', 0)",
        (puzzle.id, elo))
    db.commit()
    return puzzle.id


def _go(db, puzzle, **payload):
    api = server.Api.__new__(server.Api)
    return api.puzzle_attempt(db, {"id": puzzle, "rated": True, **payload})


def test_an_uncertain_rating_moves_further_and_then_settles():
    new = glicko.update(glicko.Rating(1500, 350), 1500, won=True)
    old = glicko.update(glicko.Rating(1500, 60), 1500, won=True)
    assert new.rating - 1500 > 100 > 15 > old.rating - 1500 > 0
    assert new.rd < 350


def test_a_loss_costs_more_against_an_easier_puzzle():
    start = glicko.Rating(1700, 80)
    easy = glicko.update(start, 1366, won=False).rating
    hard = glicko.update(start, 1951, won=False).rating
    assert easy < hard < 1700


def test_the_first_mistake_is_the_loss_and_solving_it_later_changes_nothing(db):
    puzzle = _rated(db, "f3f7")
    lost = _go(db, puzzle, solved=False, wrong=1)
    assert lost["change"]["delta"] < 0
    closed = _go(db, puzzle, solved=False, wrong=3, hints=1, ms=9, attempt=lost["attempt"])
    assert closed["change"] is None
    assert closed["profile"]["rating"] == lost["profile"]["rating"]
    rows = puzzles.history(db, puzzle)
    assert [(r["solved"], r["wrong"], r["hints"]) for r in rows] == [(0, 3, 1)]


def test_a_clean_solve_gains_and_a_repeat_does_not(db):
    puzzle = _rated(db, "f3f7")
    first = _go(db, puzzle, solved=True)
    assert first["change"]["delta"] > 0
    again = _go(db, puzzle, solved=True)
    assert again["change"] is None and "before" in again["reason"]


def test_a_hint_before_any_mistake_makes_it_casual(db):
    result = _go(db, _rated(db, "f3f7"), solved=False, hints=1)
    assert result["change"] is None and "hint" in result["reason"]


def test_an_instant_win_that_is_not_the_stored_move_is_not_a_mistake(db):
    puzzle = _rated(db, "h3g5")
    api = server.Api.__new__(server.Api)
    result = api.puzzle_move(db, {"id": puzzle, "index": 0, "move": "f3f7"})
    assert result["also_good"] and not result["correct"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_phone_page_scores_exactly_like_the_trainer():
    script = (
        "import {update} from " + json.dumps((PHONE / "src" / "glicko.js").as_uri()) + ";"
        "const c=" + json.dumps(CASES) + ";"
        "console.log(JSON.stringify(c.map(([rating,rd,vol,p,won])=>"
        "{const r=update({rating,rd,vol},p,won);return [r.rating,r.rd,r.vol]})))"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script],
                         capture_output=True, text=True, check=True).stdout
    for (rating, rd, vol, against, won), got in zip(CASES, json.loads(out)):
        want = glicko.update(glicko.Rating(rating, rd, vol), against, won=won)
        assert got == pytest.approx([want.rating, want.rd, want.vol], abs=1e-6)
