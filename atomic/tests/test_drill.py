"""Pattern marks: solved / drill / safe / watch, and the drill schedule."""

from __future__ import annotations

import pytest

from trainer import drill, store


@pytest.fixture
def db(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as conn:
        yield conn


def test_keys_name_the_pattern():
    assert drill.key_for("theory", fen="F", san="Qa4") == "theory:F|Qa4"
    assert drill.key_for("move", san="Nh6") == "move:Nh6"
    with pytest.raises(ValueError):
        drill.key_for("nope", san="x")


def test_drill_is_due_now_and_answers_space_it_out(db):
    mark = drill.set_mark(db, "move:Nh6", "move", "drill", "Nh6 by reflex")
    assert mark["status"] == "drill" and mark["due"]
    mark = drill.record_answer(db, "move:Nh6", True)
    assert (mark["reps"], mark["correct"], mark["streak"]) == (1, 1, 1)
    assert not mark["due"]  # a right answer pushes it a day out
    mark = drill.record_answer(db, "move:Nh6", False)
    assert mark["streak"] == 0 and mark["due"]


def test_graduate_then_clear(db):
    drill.set_mark(db, "move:Nh6", "move", "drill")
    assert drill.set_mark(db, "move:Nh6", "move", "safe")["status"] == "safe"
    assert drill.set_mark(db, "move:Nh6", "move", None) is None
    assert drill.get(db, "move:Nh6") is None
    with pytest.raises(ValueError):
        drill.set_mark(db, "move:Nh6", "move", "bogus")


def test_watch_counts_only_later_games_of_yours_and_resurfaces(db):
    mark = drill.set_mark(db, "move:Nh6", "move", "watch")
    since = mark["marked_at"]
    rows = [
        {"pool": "me", "created_at": since - 1},        # before the mark
        {"pool": "me", "created_at": since + 1},
        {"pool": "reference", "created_at": since + 1},  # not your game
        {"pool": "me", "created_at": since + 2},
    ]
    assert drill.repeats_since(rows, mark) == 2
    back = drill.resurface(db, "move:Nh6")
    assert back["status"] == "drill" and back["returned"] == 1 and back["due"]
