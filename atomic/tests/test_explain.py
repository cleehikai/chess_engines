"""Explanation-contract tests on synthetic games.

Run: python -m pytest atomic/tests/test_explain.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import concepts, explain, store  # noqa: E402

# The fU9Ys1jg shape: White Kd2, Qe2; Black Kc1, Qe3; White to move.
# b6 ignores the queen on e2, which is a fuse: Qxe2 explodes the king on d2.
FUSE_FEN = "8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1"
FUSE_AFTER = "8/8/1P6/8/5p2/4q1P1/3KQ3/2k5 b - - 0 1"

# A quiet move that leaves the queen on d4 capturable by Nxd4. The knight dies
# in the blast too, so the explosion SEE is queen (+1018) - knight (-190).
MATERIAL_FEN = "k7/8/4n3/8/3Q4/8/P7/7K w - - 0 1"
MATERIAL_AFTER = "k7/8/4n3/8/3Q4/P7/8/7K b - - 0 1"

# A quiet rook check: Rh8+ down the h-file. No capture and no fuse is created.
CHECK_FEN = "r7/8/8/k7/8/8/P7/7K w - - 0 1"
CHECK_AFTER = "r7/8/8/k7/8/P7/8/7K b - - 0 1"


def _seed_game(db, game_id="test-fuse", plies=(), account="test", my_color="white"):
    """Insert one game and its plies. Each ply is a dict of column values."""
    moves = " ".join(ply["san"] for ply in plies)
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, source, moves, ply, raw) "
        "VALUES (?, 'lichess', ?, ?, 1, 'lobby', ?, ?, '{}')",
        (game_id, account, my_color, moves, len(plies)),
    )
    db.executemany(
        "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, win_after, "
        "loss, judgement, best_uci, best_san, win_best, win_second, unique_gap, nodes) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                game_id,
                ply["ply"],
                ply["fen"],
                ply["mover"],
                ply["uci"],
                ply["san"],
                ply.get("win_before", 50.0),
                ply.get("win_after", 50.0),
                ply["loss"],
                ply["judgement"],
                ply.get("best_uci"),
                ply.get("best_san"),
                ply.get("win_best", 50.0),
                None,
                None,
                ply.get("nodes", 1_000_000),
            )
            for ply in plies
        ],
    )
    db.commit()


def _fuse_game(db, game_id="test-fuse", with_ref=True):
    plies = [
        {
            "ply": 0,
            "fen": FUSE_FEN,
            "mover": "white",
            "uci": "b5b6",
            "san": "b6",
            "win_before": 95.0,
            "win_after": 36.3,
            "loss": 58.7,
            "judgement": "blunder",
            "best_uci": "e2f1",
            "best_san": "Qf1",
            "nodes": 1_000_000,
        }
    ]
    if with_ref:
        plies.append(
            {
                "ply": 1,
                "fen": FUSE_AFTER,
                "mover": "black",
                "uci": "e3e2",
                "san": "Qxe2#",
                "win_before": 100.0,
                "win_after": 100.0,
                "loss": 0.0,
                "judgement": "ok",
                "best_uci": "e3e2",
                "best_san": "Qxe2#",
                "nodes": 1_000_000,
            }
        )
    _seed_game(db, game_id, plies)
    concepts.backfill_ply_concepts(db)


def test_immediate_king_blast_and_the_rendered_contract(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        explanation = explain.explain_ply(db, "test-fuse", 0)

    assert explanation.mechanism == "immediate_king_blast"
    assert explanation.ref_san == "Qxe2#"
    assert explanation.ref_uci == "e3e2"
    assert explanation.best_san == "Qf1"
    assert explanation.loss == pytest.approx(58.7)
    assert explanation.confidence == "high"

    text = explain.render(explanation)
    for token in ("b6", "Qf1", "Qxe2", "fuse", "58.7"):
        assert token in text
    assert "warning" not in text.lower()


def test_missing_refutation_abstains_with_a_warning(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db, with_ref=False)
        explanation = explain.explain_ply(db, "test-fuse", 0)

    assert explanation.mechanism == "unknown"
    assert explanation.ref_san is None
    assert explanation.confidence == "low"
    assert "warning" in explanation.evidence.lower()
    assert "unknown" in explain.render(explanation).lower()


def test_asdict_is_json_serialisable(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        explanation = explain.explain_ply(db, "test-fuse", 0)
    payload = json.loads(json.dumps(asdict(explanation)))
    assert payload["mechanism"] == "immediate_king_blast"
    assert payload["concepts"]["before"]["fuse_units"] == 1
    assert payload["mechanisms"]["ref_uci"] == "e3e2"


def test_default_evidence_is_engine_opinion_not_tablebase(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        explanation = explain.explain_ply(db, "test-fuse", 0)
    assert "engine opinion" in explanation.evidence.lower()
    assert "tablebase-exact" not in explanation.evidence.lower()
    assert "tablebase" not in explanation.claim.lower()


def test_recomputes_concepts_when_the_ply_concepts_row_is_missing(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        db.execute("DELETE FROM ply_concepts")
        db.commit()
        explanation = explain.explain_ply(db, "test-fuse", 0)

    assert explanation.mechanism == "immediate_king_blast"
    assert explanation.concepts["before"]["fuse_units"] == 1
    assert explanation.concepts["best"]["fuse_units"] == 0
    assert explanation.confidence == "medium"


def test_material_win_outranks_a_quiet_refutation(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_game(
            db,
            "test-material",
            [
                {
                    "ply": 0,
                    "fen": MATERIAL_FEN,
                    "mover": "white",
                    "uci": "a2a3",
                    "san": "a3",
                    "win_before": 60.0,
                    "win_after": 40.0,
                    "loss": 20.0,
                    "judgement": "mistake",
                    "best_uci": "d4d5",
                    "best_san": "Qd5",
                },
                {
                    "ply": 1,
                    "fen": MATERIAL_AFTER,
                    "mover": "black",
                    "uci": "e6d4",
                    "san": "Nxd4",
                    "loss": 0.0,
                    "judgement": "ok",
                    "best_uci": "e6d4",
                    "best_san": "Nxd4",
                },
            ],
        )
        concepts.backfill_ply_concepts(db)
        explanation = explain.explain_ply(db, "test-material", 0)

    assert explanation.mechanism == "material_win"
    assert explanation.ref_san == "Nxd4"
    assert explanation.mechanisms["ref_see"] >= explain.MATERIAL_WIN_CP


def test_a_quiet_check_is_classified_as_check(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_game(
            db,
            "test-check",
            [
                {
                    "ply": 0,
                    "fen": CHECK_FEN,
                    "mover": "white",
                    "uci": "a2a3",
                    "san": "a3",
                    "win_before": 55.0,
                    "win_after": 40.0,
                    "loss": 15.0,
                    "judgement": "inaccuracy",
                    "best_uci": "h1g2",
                    "best_san": "Kg2",
                },
                {
                    "ply": 1,
                    "fen": CHECK_AFTER,
                    "mover": "black",
                    "uci": "a8h8",
                    "san": "Rh8+",
                    "loss": 0.0,
                    "judgement": "ok",
                    "best_uci": "a8h8",
                    "best_san": "Rh8+",
                },
            ],
        )
        concepts.backfill_ply_concepts(db)
        explanation = explain.explain_ply(db, "test-check", 0)

    assert explanation.mechanism == "check"
    assert explanation.ref_san == "Rh8+"
    assert explanation.mechanisms["in_check"] is True


def test_missing_ply_raises_a_clear_key_error(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        with pytest.raises(KeyError, match="no ply 99"):
            explain.explain_ply(db, "test-fuse", 99)
        with pytest.raises(KeyError, match="no ply 0"):
            explain.explain_ply(db, "absent", 0)
