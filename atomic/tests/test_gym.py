"""Training: choosing positions, keeping answers hidden, and judging progress.

Run: python -m pytest atomic/tests/test_gym.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import chess
import chess.variant
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import dump, gym, gym_bank  # noqa: E402
from trainer.gym_bank import FAMILIES, FORMS, MIXER  # noqa: E402

NOW = 1_800_000_000.0
START = chess.variant.AtomicBoard().fen()
WINS = {"g1f3": 80.0, "b1c3": 77.0, "e2e4": 60.0, "a2a3": 20.0}


def fill(db, family, n, tag=""):
    for i in range(n):
        name = f"{family}{tag}{i:03}"
        db.execute(
            "INSERT INTO items (id, fen, key, family, kind, best, good, moves, pv, rank, game,"
            " ply, played, elo, added_at) VALUES (?,?,?,?,'quiet','g1f3',?,?,?,?,?,10,'e2e4',1800,0)",
            (name, START, name, family, json.dumps(["g1f3", "b1c3"]), json.dumps(WINS),
             json.dumps(["g1f3", "g8f6"]), 1 + i % 8, f"game-{name}"))
    db.commit()


@pytest.fixture
def empty(tmp_path):
    with gym_bank.open_gym(tmp_path / "gym.sqlite") as db:
        yield db


@pytest.fixture
def bank(empty):
    for family in FAMILIES:
        fill(empty, family, 80)
    fill(empty, MIXER, 110)
    gym_bank.allocate(empty)
    return empty


def take_checkup(db, uci="g1f3", now=NOW):
    n = 0
    while True:
        item = gym.next_item(db, "checkup", now)
        out = gym.answer(db, "checkup", item["id"], uci, 1000, now)
        assert set(out) == {"recorded", "last"}      # never says if it was right
        n += 1
        if out["last"]:
            return n


@pytest.fixture
def ready(bank):
    gym.begin(bank, now=NOW, seed=3)
    take_checkup(bank)
    return bank


def practise(db, n, uci="g1f3", now=NOW):
    out = []
    for _ in range(n):
        item = gym.next_item(db, "practice", now)
        reply = gym.answer(db, "practice", item["id"], uci(item) if callable(uci) else uci, 500, now)
        out.append((item, reply))
    return out


# -- the bank --------------------------------------------------------------


def test_each_checkup_has_the_same_make_up(bank):
    for form in range(1, FORMS + 1):
        have = dict(bank.execute("SELECT family, COUNT(*) FROM items WHERE form = ? GROUP BY family",
                                 (form,)).fetchall())
        assert have == {**dict.fromkeys(FAMILIES, 4), MIXER: 6}


def test_checkups_are_about_equally_hard(bank):
    easy = [bank.execute("SELECT SUM(rank <= 3) FROM items WHERE form = ?", (f,)).fetchone()[0]
            for f in range(1, FORMS + 1)]
    assert max(easy) - min(easy) <= 1


def test_growing_the_bank_moves_nothing(bank):
    before = dict(bank.execute("SELECT id, pool || COALESCE(form, '') || '/' || seq FROM items"))
    fill(bank, "queen", 30, tag="later")
    gym_bank.allocate(bank)
    after = dict(bank.execute("SELECT id, pool || COALESCE(form, '') || '/' || seq FROM items"))
    assert all(after[k] == v for k, v in before.items())
    assert len(after) == len(before) + 30 and None not in after.values()


def test_a_begun_checkup_is_never_added_to(empty):
    for family in (*FAMILIES, MIXER):
        fill(empty, family, 20)
    gym_bank.allocate(empty)
    gym.begin(empty, now=NOW, seed=1)
    size = take_checkup(empty)
    for family in (*FAMILIES, MIXER):
        fill(empty, family, 90, tag="later")
    gym_bank.allocate(empty)
    assert len(gym._form_items(empty, 1)) == size
    assert gym._forms_done(empty) == 1


def test_one_position_per_game_and_always_the_same_one():
    text = "1. Nf3 f6 2. Nd4 Nh6 3. Nc3 c6 4. e3 d5 5. Qh5+ g6 6. Qh4 e5 7. Nf3 Bg4 8. h3 Bf5 1-0"
    game = dump.RawGame({}, text)
    first = gym_bank.pick(game, "abc")
    assert first == gym_bank.pick(game, "abc")
    if first:
        board = chess.variant.AtomicBoard(first[0])
        assert chess.Move.from_uci(first[2]) in board.legal_moves
    assert gym_bank.pick(dump.RawGame({}, "1. Nf3 f6 2. Nd4 e5"), "abc") is None
    assert gym_bank.pick(dump.RawGame({}, "1. Nf3 " + "Qh9 " * 30), "abc") is None


def test_captures_and_checks_are_mixers():
    board = chess.variant.AtomicBoard("4k3/8/8/3p4/8/2N5/8/R3K3 w - - 0 1")
    assert gym_bank.family_of(board, chess.Move.from_uci("c3d5")) == (MIXER, "capture")
    assert gym_bank.family_of(board, chess.Move.from_uci("a1a8")) == (MIXER, "check")
    assert gym_bank.family_of(board, chess.Move.from_uci("a1a2")) == ("rook", "quiet")


# -- the plan --------------------------------------------------------------


def test_the_coin_toss_splits_every_pair_and_happens_once(bank):
    gym.begin(bank, now=NOW, seed=3)
    first = gym.plan(bank)
    for a, b in gym.PAIRS:
        assert {first[a], first[b]} == {"practice", "comparison"}
    gym.begin(bank, now=NOW + 9, seed=4)
    assert gym.plan(bank) == first and gym.started_at(bank) == NOW


def test_an_empty_bank_cannot_start(empty):
    with pytest.raises(gym.Refused):
        gym.begin(empty)


# -- sessions --------------------------------------------------------------


def test_the_first_checkup_comes_before_practice(bank):
    gym.begin(bank, now=NOW, seed=3)
    with pytest.raises(gym.Refused):
        gym.next_item(bank, "practice", NOW)
    assert take_checkup(bank) == 30
    assert not gym.next_item(bank, "practice", NOW)["done"]


def test_nothing_sent_before_the_answer_gives_it_away(ready):
    for item, _ in practise(ready, 25):
        assert set(item) == {"done", "mode", "id", "fen", "turn", "place", "of"}


def test_asking_again_gives_the_same_position(ready):
    assert gym.next_item(ready, "practice", NOW) == gym.next_item(ready, "practice", NOW)


def test_an_answer_counts_once(ready):
    item = gym.next_item(ready, "practice", NOW)
    gym.answer(ready, "practice", item["id"], "g1f3", now=NOW)
    before = ready.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
    with pytest.raises(gym.Refused):
        gym.answer(ready, "practice", item["id"], "g1f3", now=NOW)
    assert ready.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == before


def test_an_illegal_move_is_refused_and_not_recorded(ready):
    item = gym.next_item(ready, "practice", NOW)
    with pytest.raises(gym.Refused):
        gym.answer(ready, "practice", item["id"], "a1a8", now=NOW)
    assert gym.next_item(ready, "practice", NOW)["id"] == item["id"]


def test_near_best_counts_and_a_pass_does_not(ready):
    (_, near), (_, passed) = practise(ready, 1, "b1c3") + practise(ready, 1, None)
    assert near["feedback"]["correct"] and near["feedback"]["lost"] == 0
    assert not passed["feedback"]["correct"] and passed["feedback"]["played_san"] is None


def test_comparison_positions_get_no_feedback(ready):
    roles = gym.plan(ready)
    for item, reply in practise(ready, 40):
        family = ready.execute("SELECT family FROM items WHERE id = ?", (item["id"],)).fetchone()[0]
        assert ("feedback" in reply) == (roles.get(family) != "comparison")
    modes = dict(ready.execute("SELECT mode, COUNT(*) FROM answers GROUP BY mode").fetchall())
    assert modes["probe"] == 4                       # two in every round of twenty


def test_checkup_positions_never_turn_up_in_practice(ready):
    practise(ready, 120)
    assert not ready.execute("SELECT COUNT(*) FROM answers a JOIN items i ON i.id = a.item"
                             " WHERE (a.mode = 'checkup') != (i.pool = 'checkup')").fetchone()[0]


def test_misses_return_after_a_day_then_further_apart(ready):
    item, _ = practise(ready, 1, "a2a3")[0]
    due = lambda: ready.execute(  # noqa: E731
        "SELECT due_at FROM reviews WHERE item = ?", (item["id"],)).fetchone()
    assert due()[0] == NOW + gym.DAY
    assert gym._due(ready, NOW) is None
    now = NOW
    for step in (3, 7, 21, None):
        now = due()[0]
        while True:
            current = gym.next_item(ready, "practice", now)
            gym.answer(ready, "practice", current["id"], "g1f3", now=now)
            if current["id"] == item["id"]:
                break
        if step is None:
            assert due() is None
        else:
            assert due()[0] == now + step * gym.DAY


def test_a_checkup_falls_due_every_hundred_answers(ready):
    assert not gym.checkup_due(ready)
    with pytest.raises(gym.Refused):
        gym.next_item(ready, "checkup", NOW)
    practise(ready, 99)
    assert not gym.checkup_due(ready)
    practise(ready, 1)
    assert gym.checkup_due(ready)
    assert gym.next_item(ready, "checkup", NOW)["form"] == 2


def test_running_out_of_positions_ends_cleanly(ready):
    for _ in range(2000):
        item = gym.next_item(ready, "practice", NOW)
        if item["done"]:
            break
        gym.answer(ready, "practice", item["id"], "g1f3", now=NOW)
    assert item["done"]


# -- evidence --------------------------------------------------------------


def test_equal_gains_are_not_credited_to_practice():
    both = gym.difference(((60, 100), (80, 100)), ((60, 100), (80, 100)))
    assert abs(both["points"]) < 1e-9 and both["low"] < 0 < both["high"]


def test_a_large_gain_in_practised_moves_only_is_found():
    out = gym.difference(((100, 200), (160, 200)), ((100, 200), (100, 200)))
    assert out["low"] > 0 and gym.verdict(out, True) == "helped"
    assert gym.verdict(out, False) == "too early"


def test_no_effect_is_rarely_called_one():
    rng = random.Random(5)
    hits = lambda p, n: (sum(rng.random() < p for _ in range(n)), n)  # noqa: E731
    wrong = 0
    for _ in range(600):
        # Both groups improve by the same ten points, from different levels.
        out = gym.difference((hits(.55, 1500), hits(.65, 150)), (hits(.6, 1500), hits(.7, 150)))
        wrong += gym.verdict(out, True) != "no clear difference"
    assert wrong / 600 < 0.08


def test_real_games_are_split_at_the_start_and_not_judged_early():
    roles = {"queen": "practice", "bishop": "comparison"}
    chances = [{"family": f, "at": at, "correct": True}
               for f in roles for at in (NOW - 1, NOW - 1, NOW + 1)]
    out = gym.game_measure(chances, roles, NOW)
    assert out["verdict"] == "too early" and "points" not in out
    assert out["practice"] == [{"found": 2, "of": 2}, {"found": 1, "of": 1}]


def test_reviews_are_never_evidence(ready):
    practise(ready, 20, "a2a3")
    roles = gym.plan(ready)
    before = gym.first_look_measure(ready, roles)
    ready.execute("INSERT INTO answers (item, mode, uci, correct, lost, at)"
                  " SELECT item, 'review', 'g1f3', 1, 0, 0 FROM reviews")
    assert gym.first_look_measure(ready, roles) == before


def test_misses_list_what_was_played(ready):
    practise(ready, 3, "a2a3")
    rows = gym.misses(ready)
    assert rows and rows[0]["played_san"] == "a3" and rows[0]["lost"] == 60.0


# -- the call and the three moves ------------------------------------------


def say(db, verdict, listed, **kwargs):
    item = gym.next_item(db, "practice", NOW)
    return gym.answer(db, "practice", item["id"], listed[0] if listed else None, now=NOW,
                      verdict=verdict, listed=listed, **kwargs)


def test_only_the_first_move_listed_is_scored(ready):
    told = say(ready, "winning", ["e2e4", "g1f3", "a2a3"])["feedback"]
    assert not told["correct"] and told["verdict_right"]
    assert [(m["san"], m["place"], m["in_top"]) for m in told["listed"]] == [
        ("e4", 3, True), ("Nf3", 1, True), ("a3", 4, False)]
    assert [m["san"] for m in told["top"]] == ["Nf3", "Nc3", "e4"]
    assert gym.judging(ready) == {"calls": 1, "right": 1, "too_hopeful": 0, "too_gloomy": 0,
                                  "lists": 1, "best_first": 0, "best_listed": 1}


def test_calls_near_a_line_are_accepted_either_way():
    assert gym.verdicts_for(80) == ["winning"]
    assert gym.verdicts_for(50) == ["equal"]
    assert gym.verdicts_for(10) == ["losing"]
    assert gym.verdicts_for(67) == ["winning", "equal"]
    assert gym.verdicts_for(62) == ["equal", "winning"]
    assert gym.verdicts_for(38) == ["equal", "losing"]


def test_a_gloomy_call_is_counted_as_one(ready):
    assert say(ready, "losing", [])["feedback"]["verdict_right"] is False
    assert gym.judging(ready)["too_gloomy"] == 1


@pytest.mark.parametrize("listed", [
    ["g1f3", "g1f3"], ["g1f3", "a1a8"], ["g1f3", "b1c3", "e2e4", "a2a3"],
])
def test_a_bad_list_is_refused_and_not_recorded(ready, listed):
    before = gym._practice_count(ready)
    with pytest.raises(gym.Refused):
        say(ready, "equal", listed)
    assert gym._practice_count(ready) == before


def test_a_checkup_still_asks_for_one_move(bank):
    gym.begin(bank, now=NOW, seed=3)
    item = gym.next_item(bank, "checkup", NOW)
    with pytest.raises(gym.Refused):
        gym.answer(bank, "checkup", item["id"], "g1f3", now=NOW, listed=["g1f3"])


def test_a_comparison_position_stays_silent_about_the_call_too(ready):
    for _ in range(20):
        reply = say(ready, "winning", ["g1f3"])
        if "feedback" not in reply:
            assert set(reply) == {"recorded", "last"}
            return
    raise AssertionError("no comparison position in a round")


def test_answers_from_before_the_questions_are_kept(tmp_path):
    path = tmp_path / "old.sqlite"
    with gym_bank.open_gym(path) as db:
        fill(db, "queen", 1)
        db.execute("ALTER TABLE answers DROP COLUMN verdict")
        db.execute("ALTER TABLE answers DROP COLUMN listed")
        db.execute("INSERT INTO answers (item, mode, uci, correct, lost, at)"
                   " VALUES ('queen000', 'practice', 'g1f3', 1, 0, 0)")
        db.commit()
    with gym_bank.open_gym(path) as db:
        row = db.execute("SELECT * FROM answers").fetchone()
        assert row["correct"] == 1 and row["verdict"] is None
        assert gym.judging(db)["calls"] == 0
