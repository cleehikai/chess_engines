"""Positions marked for improvement: marking, practice record, explorer."""

from __future__ import annotations

import chess
import chess.variant
import pytest

from trainer import focus, store

START = chess.variant.AtomicBoard().fen()


@pytest.fixture
def db(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as conn:
        yield conn


def test_key_drops_the_move_counters():
    assert focus.key_of(START) == " ".join(START.split()[:4])


def test_add_update_record_remove(db):
    row = focus.add(db, START, label="the start", source="drill")
    assert row["status"] == "working" and row["side"] == "white"
    key = row["key"]
    focus.record_result(db, key, "win")
    focus.record_result(db, key, "loss")
    row = focus.update(db, key, note="play d4", status="comfortable")
    assert (row["wins"], row["losses"], row["note"], row["status"]) == (1, 1, "play d4", "comfortable")
    # Marking it again sends it back to work but keeps the record.
    row = focus.add(db, START)
    assert row["status"] == "working" and row["wins"] == 1 and row["label"] == "the start"
    with pytest.raises(ValueError):
        focus.record_result(db, key, "bogus")
    focus.remove(db, key)
    assert focus.get(db, key) is None and focus.all_positions(db) == []


def _game(db, gid, my_color, winner, created, plies):
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, moves, ply, raw, winner, created_at, white, black) "
        "VALUES (?, 'lichess', 'me', ?, 1, '', ?, '{}', ?, ?, 'w', 'b')",
        (gid, my_color, len(plies), winner, created),
    )
    for ply, (fen, mover, uci, san, loss) in enumerate(plies):
        db.execute(
            "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, win_after, loss, judgement, nodes) "
            "VALUES (?, ?, ?, ?, ?, ?, 50, 50, ?, 'ok', 1)",
            (gid, ply, fen, mover, uci, san, loss),
        )
    db.commit()


def test_explore_groups_my_games_through_the_position(db):
    # Same position, different move counters: still one position.
    other_counters = " ".join(START.split()[:4]) + " 3 9"
    _game(db, "g1", "white", "white", 1, [(START, "white", "g1f3", "Nf3", 0.0)])
    _game(db, "g2", "white", "black", 2, [(other_counters, "white", "g1f3", "Nf3", 30.0)])
    _game(db, "g3", "white", None, 3, [(START, "white", "e2e4", "e4", 5.0)])
    out = focus.explore(db, START)
    by = {m["san"]: m for m in out["mine"]}
    assert by["Nf3"]["games"] == 2 and by["Nf3"]["score"] == 50.0 and by["Nf3"]["avg_loss"] == 15.0
    assert by["e4"]["score"] == 50.0 and by["e4"]["by_me"]
    assert [g["id"] for g in out["games"]] == ["g3", "g2", "g1"]
    assert out["marked"] is None
