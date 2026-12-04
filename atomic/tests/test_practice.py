"""Practice queue: schema, SM-2-lite scheduling, retrieval and queue stats.

Run: python -m pytest atomic/tests/test_practice.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import practice, store  # noqa: E402

NOW = 1_700_000_000.0
DAY = 86_400.0


def _add(
    db,
    item_id="a",
    *,
    concept="fuse_before:positive",
    label="King ring had a fuse",
    fen="8/8/8/8/8/8/8/K6k w - - 0 1",
    solution_uci="a1a2",
    due_at=NOW,
    stability=1.0,
    ease=2.5,
    reps=0,
    lapses=0,
    source="own_game",
    game_id=None,
    ply=None,
):
    db.execute(
        "INSERT INTO practice_items "
        "(id, concept, label, fen, solution_uci, solution_san, source, game_id, "
        " ply, due_at, stability, ease, reps, lapses, last_grade, created_at) "
        "VALUES (?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,NULL,?)",
        (
            item_id, concept, label, fen, solution_uci, source, game_id, ply,
            due_at, stability, ease, reps, lapses, NOW,
        ),
    )
    db.commit()


def _game(db, game_id="g1", account="me"):
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, speed, source, "
        "created_at, white, black, white_rating, black_rating, moves, ply, raw) "
        "VALUES (?, 'lichess', ?, 'white', 1, 'blitz', 'lobby', 0, 'me', "
        "'them', 1500, 1500, '', 20, '{}')",
        (game_id, account),
    )


def _mistake(
    db,
    game_id="g1",
    ply=0,
    *,
    fen="8/8/8/8/8/8/8/K6k w - - 0 1",
    best_uci="a1a2",
    best_san="Qd1",
    san="b6",
    loss=30.0,
    fuse_before=1,
    material=0.0,
    delta=0,
):
    db.execute(
        "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, "
        "win_after, loss, judgement, best_uci, best_san, win_best, win_second, "
        "unique_gap, nodes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            game_id, ply, fen, "white", "b5b6", san,
            50.0, 50.0 - loss, loss, "blunder", best_uci, best_san,
            50.0, None, None, 1_000_000,
        ),
    )
    payload = {
        "before": {
            "phase": "middlegame",
            "fuse_units": fuse_before,
            "material": material,
            "latent_fuses": 0,
            "intruders": 0,
            "shared_fuses": 0,
            "fuse_pressure": 0,
        },
        "played": {"fuse_units": fuse_before, "material": material},
        "best": {"fuse_units": fuse_before - delta, "material": material},
        "delta": {"fuse_units": delta},
    }
    db.execute(
        "INSERT INTO ply_concepts (game_id, ply, fuse_before, fuse_after, "
        "fuse_best, latent_before, latent_after, intruders, shared_fuses, "
        "fuse_pressure, material_before, material_after, material_best, "
        "ref_uci, ref_type, concepts_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,'unknown',?)",
            (
                game_id, ply, fuse_before, fuse_before, fuse_before - delta,
                0, 0, 0, 0, 0,
                material, material, material, json.dumps(payload, sort_keys=True),
            ),
    )
    db.commit()


def _sig_row(row_id, ply, *, fuse=0, latent=0, intruders=0, shared=0,
             pressure=0, material=0.0, phase="middlegame", loss=0.0):
    return {
        "game_id": row_id,
        "ply": ply,
        "fuse_before": fuse,
        "latent_before": latent,
        "intruders": intruders,
        "shared_fuses": shared,
        "fuse_pressure": pressure,
        "material_before": material,
        "phase": phase,
        "loss": loss,
        "tag": row_id,
    }


# -- schema ----------------------------------------------------------------


def test_schema_is_v11_and_creates_practice_items(tmp_path):
    assert store.SCHEMA_VERSION == 11
    with store.open_db(tmp_path / "t.sqlite") as db:
        assert store.get_meta(db, "schema_version") == "11"
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'practice_items'"
        ).fetchone() is not None
        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(practice_items)")
        }
        assert {
            "id", "concept", "label", "fen", "solution_uci", "solution_san",
            "source", "game_id", "ply", "due_at", "stability", "ease", "reps",
            "lapses", "last_grade", "created_at",
        } <= columns


# -- scheduling ------------------------------------------------------------


def test_grade_failure_resets_reps_halves_stability_and_waits_a_day(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _add(db, "a", stability=1.0, ease=2.5, reps=4, lapses=2)
        item = practice.grade(db, "a", 0, now=NOW)
        assert item.reps == 0
        assert item.lapses == 3
        assert item.stability == pytest.approx(0.5)
        assert item.ease == pytest.approx(2.5)
        assert item.due_at == pytest.approx(NOW + DAY)

        item = practice.grade(db, "a", 1, now=NOW)
        assert item.reps == 0
        assert item.lapses == 4
        assert item.stability == pytest.approx(0.5)
        assert item.due_at == pytest.approx(NOW + DAY)


def test_grade_good_walks_one_then_three_then_interval_times_ease(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _add(db, "a")

        first = practice.grade(db, "a", 2, now=NOW)
        assert (first.reps, first.stability) == (1, 1.0)
        assert first.ease == pytest.approx(2.52)
        assert first.due_at == pytest.approx(NOW + DAY)

        second = practice.grade(db, "a", 2, now=NOW + DAY)
        assert (second.reps, second.stability) == (2, 3.0)
        assert second.ease == pytest.approx(2.54)
        assert second.due_at == pytest.approx(NOW + DAY + 3 * DAY)

        third = practice.grade(db, "a", 2, now=NOW + 2 * DAY)
        assert third.reps == 3
        assert third.ease == pytest.approx(2.56)
        assert third.stability == pytest.approx(round(3 * 2.56))
        assert third.due_at == pytest.approx(NOW + 2 * DAY + third.stability * DAY)


def test_grade_easy_raises_ease_and_clamps_at_both_ends(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _add(db, "a", ease=2.5)
        easy = practice.grade(db, "a", 3, now=NOW)
        assert easy.ease == pytest.approx(2.6)
        assert easy.reps == 1
        assert easy.due_at == pytest.approx(NOW + DAY)

        _add(db, "high", ease=2.75)
        assert practice.grade(db, "high", 3, now=NOW).ease == pytest.approx(2.8)

        _add(db, "low", ease=1.2)
        assert practice.grade(db, "low", 2, now=NOW).ease == pytest.approx(1.3)


def test_grade_rejects_unknown_item_and_bad_grade(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        with pytest.raises(KeyError):
            practice.grade(db, "missing", 2, now=NOW)
        _add(db, "a")
        with pytest.raises(ValueError):
            practice.grade(db, "a", 4, now=NOW)


# -- due ordering ----------------------------------------------------------


def test_due_orders_by_time_then_lapses_then_id_and_limits(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _add(db, "c", due_at=NOW - 100, lapses=0)
        _add(db, "b", due_at=NOW - 200, lapses=1)
        _add(db, "a", due_at=NOW - 200, lapses=3)
        _add(db, "d", due_at=NOW + 100, lapses=9)

        assert [item.id for item in practice.due(db, now=NOW)] == ["a", "b", "c"]
        assert [item.id for item in practice.due(db, now=NOW, limit=2)] == ["a", "b"]


# -- retrieval -------------------------------------------------------------


def test_nearest_returns_closest_and_excludes_the_target(tmp_path):
    target = _sig_row("target", 0)
    near = _sig_row("near", 0, fuse=1, loss=30.0)
    rows = [
        target,
        near,
        _sig_row("mid", 0, fuse=3),
        _sig_row("far", 0, fuse=5),
        _sig_row("latent", 0, latent=2),
        _sig_row("material", 0, material=200.0),
    ]

    found = practice.nearest(rows, target, k=5)
    assert len(found) == 5
    ids = {(row["game_id"], row["ply"]) for _d, row in found}
    assert ("target", 0) not in ids
    assert found[0][1] is near
    assert found[0][0] == pytest.approx(1.0)
    distances = [distance for distance, _row in found]
    assert distances == sorted(distances)
    assert found[0][1]["loss"] >= 20.0


# -- build -----------------------------------------------------------------


def test_build_items_is_idempotent_and_caps_per_concept(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db)
        for ply in range(5):
            _mistake(
                db,
                ply=ply,
                best_uci=f"a1a{ply + 2}",
                best_san="Qd1",
                fuse_before=1,
            )

        first = practice.build_items(
            db, "me", limit_per_concept=2, now=NOW,
            leaks=["fuse_before:positive"],
        )
        assert first == 2
        count = db.execute("SELECT COUNT(*) FROM practice_items").fetchone()[0]
        assert count == 2
        assert db.execute(
            "SELECT COUNT(*) FROM practice_items WHERE concept = 'fuse_before:positive'"
        ).fetchone()[0] == 2

        second = practice.build_items(
            db, "me", limit_per_concept=2, now=NOW,
            leaks=["fuse_before:positive"],
        )
        assert second == 0
        assert db.execute("SELECT COUNT(*) FROM practice_items").fetchone()[0] == 2

        row = db.execute("SELECT * FROM practice_items LIMIT 1").fetchone()
        assert row["source"] == "own_game"
        assert row["due_at"] == NOW
        assert row["game_id"] == "g1"
        assert row["solution_uci"] is not None
        assert len(row["fen"].split()) == 4


def test_build_items_includes_overlapping_tablebase_puzzles(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db)
        _mistake(db, ply=0, best_uci="a1a2", fen="8/8/8/8/8/8/8/K6k w - - 0 1")
        db.execute(
            "INSERT INTO puzzles (id, source, fen, solver, solution, solution_san, "
            "themes, phase, motive, mine, created_at, pos_key) "
            "VALUES ('p1', 'tablebase', '8/8/8/8/8/8/8/K6k w - - 0 1', 'white', "
            "'[\"a1a3\"]', '[\"Ka3\"]', '[\"king-blast\"]', 'endgame', 'win', 0, 1, "
            "'8/8/8/8/8/8/8/K6k w - -')"
        )
        db.execute(
            "INSERT INTO puzzle_themes (puzzle_id, theme) VALUES ('p1', 'king-blast')"
        )
        db.commit()

        built = practice.build_items(
            db, "me", limit_per_concept=10, now=NOW,
            leaks=["mechanism:immediate_king_blast"],
        )
        assert built == 1
        row = db.execute("SELECT * FROM practice_items").fetchone()
        assert row["source"] == "tablebase"
        assert row["concept"] == "mechanism:immediate_king_blast"
        assert row["solution_uci"] == "a1a3"


# -- stats and empty store -------------------------------------------------


def test_stats_counts_by_concept_due_lapses_and_retention(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _add(db, "a", concept="x", due_at=NOW - 10, reps=2, lapses=1)
        _add(db, "b", concept="x", due_at=NOW + 100, reps=1, lapses=0)
        _add(db, "c", concept="y", due_at=NOW - 10, reps=0, lapses=3)

        block = practice.stats(db, now=NOW)
        assert block["total"] == 3
        assert block["by_concept"] == {"x": 2, "y": 1}
        assert block["due"] == 2
        assert block["lapses"] == 4
        assert block["reps"] == 3
        assert block["retention"] == pytest.approx(100.0 * 3 / 7)


def test_empty_store_does_not_crash(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        assert practice.due(db, now=NOW) == []
        assert practice.stats(db, now=NOW)["total"] == 0
        assert practice.build_items(db, "nobody", now=NOW) == 0
        assert practice.signature({"ply": None}) == (
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        )
