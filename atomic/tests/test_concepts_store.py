"""Per-ply concept storage and the idempotent backfill.

Run: python -m pytest atomic/tests/test_concepts_store.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import concepts, store  # noqa: E402

# White to move; the pawn on d2 is a fuse (Bxd2 explodes the king on e1).
# Kd1 keeps the pawn on the new king ring; Kf1 is the defusing best move.
FEN = "4k3/8/8/8/1b6/8/3P4/4K3 w - - 0 1"
AFTER_KD1 = "4k3/8/8/8/1b6/8/3P4/3K4 b - - 1 1"


def _seed_game(db, game_id, plies):
    """plies: (ply, fen, mover, uci, san, best_uci)."""
    db.execute(
        "INSERT OR IGNORE INTO games "
        "(id, site, account, my_color, rated, source, moves, ply, raw) "
        "VALUES (?, 'lichess', 'me', 'white', 1, 'lobby', '', ?, '{}')",
        (game_id, len(plies)),
    )
    db.executemany(
        "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, "
        "win_after, loss, judgement, best_uci, win_best, win_second, "
        "unique_gap, nodes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                game_id, ply, fen, mover, uci, san, 50.0, 40.0, 10.0,
                "inaccuracy", best_uci, 50.0, None, None, 1000,
            )
            for ply, fen, mover, uci, san, best_uci in plies
        ],
    )
    db.execute(
        "INSERT OR REPLACE INTO positions "
        "(fen, nodes, multipv, engine, lines, depth, created_at) "
        "VALUES ('SENTINEL', 1000, 2, 'e', '[]', 12, 1.0)"
    )
    db.commit()


def _tiny_game(db, game_id="g1"):
    _seed_game(
        db,
        game_id,
        [
            (0, FEN, "white", "e1d1", "Kd1", "e1f1"),
            (1, AFTER_KD1, "black", "b4d2", "Bxd2", "b4d2"),
        ],
    )


# -- schema ----------------------------------------------------------------


def test_schema_is_v11_and_creates_ply_concepts(tmp_path):
    assert store.SCHEMA_VERSION == 11
    with store.open_db(tmp_path / "t.sqlite") as db:
        assert store.get_meta(db, "schema_version") == "11"
        row = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ply_concepts'"
        ).fetchone()
        assert row is not None
        columns = {r["name"] for r in db.execute("PRAGMA table_info(ply_concepts)")}
        assert {
            "game_id", "ply", "fuse_before", "fuse_after", "fuse_best",
            "latent_before", "latent_after", "intruders", "shared_fuses",
            "fuse_pressure", "blast_see_played", "blast_see_best",
            "material_before", "material_after", "material_best", "ref_uci",
            "ref_type", "concepts_json",
        } <= columns


def test_the_v8_migration_adds_the_table_without_touching_positions(tmp_path):
    path = tmp_path / "t.sqlite"
    with store.open_db(path) as db:
        store.store_analysis(db, "FEN", 1000, 2, "e", [{"uci": "a1a2"}], 12, 1.0)
        db.commit()
        db.execute("DROP TABLE ply_concepts")
        store.set_meta(db, "schema_version", "8")

    with store.open_db(path) as db:
        assert store.get_meta(db, "schema_version") == "11"
        assert store.cached_analysis(db, "FEN", 1000, 2, "e") == [{"uci": "a1a2"}]
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'ply_concepts'"
        ).fetchone() is not None


# -- backfill --------------------------------------------------------------


def test_backfill_writes_meaningful_concepts_for_each_ply(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _tiny_game(db)
        written = concepts.backfill_ply_concepts(db)
        assert written == 2

        row = store.cached_ply_concepts(db, "g1", 0)
        assert row is not None
        assert row["fuse_before"] == 1
        assert row["fuse_after"] == 1
        assert row["fuse_best"] == 0  # Kf1 moves the pawn off the king ring
        assert row["material_before"] == pytest.approx(-152.0)
        assert row["material_after"] == pytest.approx(-152.0)
        assert row["material_best"] == pytest.approx(-152.0)
        assert row["ref_uci"] == "b4d2"
        assert row["ref_type"] == "capture"

        payload = json.loads(row["concepts_json"])
        assert set(payload) == {"before", "played", "best", "delta"}
        assert payload["before"]["fuse_units"] == 1
        assert payload["played"]["fuse_units"] == 1
        assert payload["best"]["fuse_units"] == 0
        assert payload["delta"]["fuse_units"] == 1

        last = store.cached_ply_concepts(db, "g1", 1)
        assert last is not None
        assert last["ref_uci"] is None
        assert last["ref_type"] == "unknown"


def test_backfill_is_idempotent(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _tiny_game(db)
        first = concepts.backfill_ply_concepts(db)
        second = concepts.backfill_ply_concepts(db)
        count = db.execute("SELECT COUNT(*) AS n FROM ply_concepts").fetchone()["n"]
    assert first == second == 2
    assert count == 2


def test_backfill_does_not_touch_positions(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _tiny_game(db)
        before = store.cache_stats(db)["positions"]
        concepts.backfill_ply_concepts(db)
        after = store.cache_stats(db)["positions"]
        assert before == after == 1
        assert store.cached_analysis(db, "SENTINEL", 1000, 2, "e") == []


def test_a_malformed_ply_is_skipped_without_aborting_the_run(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _tiny_game(db)
        _seed_game(
            db,
            "broken",
            [(0, FEN, "white", "a1a8", "??", "e1f1")],  # illegal for this position
        )
        written = concepts.backfill_ply_concepts(db)
        assert written == 2  # the two good plies only
        assert store.cached_ply_concepts(db, "broken", 0) is None
        assert store.cached_ply_concepts(db, "g1", 0) is not None


def test_limit_caps_the_work(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _tiny_game(db)
        assert concepts.backfill_ply_concepts(db, limit=1) == 1
        assert db.execute("SELECT COUNT(*) AS n FROM ply_concepts").fetchone()["n"] == 1
