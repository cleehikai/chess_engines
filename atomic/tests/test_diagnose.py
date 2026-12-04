"""Attributable-loss and FMEA tests on a synthetic store.

Run: python -m pytest atomic/tests/test_diagnose.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import diagnose, store  # noqa: E402

# A quiet move (b6) that leaves the queen on e2, a fuse: Qxe2 explodes Kd2.
BLAST_FEN = "8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1"
BLAST = {"uci": "b5b6", "san": "b6", "best_uci": "e2f1", "best_san": "Qf1"}

# A quiet move with a quiet refutation: neither capture nor check.
QUIET_FEN = "4k3/8/8/8/8/8/P7/4K3 w - - 0 1"
QUIET = {"uci": "a2a3", "san": "a3", "best_uci": "e1d1", "best_san": "Kd1"}

# Bare kings for the "ok" moves; no refutation is stored for them.
OK_FEN = "4k3/8/8/8/8/8/8/4K3 w - - 0 1"
OK = {"uci": "e1e2", "san": "Ke2", "best_uci": "e1d1", "best_san": "Kd1"}


def _game(db, game_id, *, source="lobby", speed="blitz", account="me",
          my_color="white", white_rating=1500, black_rating=1500, plies=10):
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, speed, source, "
        "created_at, white, black, white_rating, black_rating, moves, ply, raw) "
        "VALUES (?, 'lichess', ?, ?, 1, ?, ?, 0, 'me', 'them', ?, ?, '', ?, '{}')",
        (game_id, account, my_color, speed, source, white_rating, black_rating,
         plies),
    )


def _ply(db, game_id, ply, spec, loss, judgement):
    db.execute(
        "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, "
        "win_after, loss, judgement, best_uci, best_san, win_best, win_second, "
        "unique_gap, nodes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            game_id, ply, spec["fen"], "white", spec["uci"], spec["san"],
            50.0, 50.0 - loss, loss, judgement, spec["best_uci"],
            spec["best_san"], 50.0, None, None, 1_000_000,
        ),
    )


def _concepts(db, game_id, ply, *, fuse_before=0, delta_fuse=0, material=0.0,
              phase="endgame", ref_uci=None, ref_type="unknown"):
    payload = {
        "before": {"phase": phase, "fuse_units": fuse_before, "material": material},
        "played": {"fuse_units": fuse_before, "material": material},
        "best": {"fuse_units": fuse_before - delta_fuse, "material": material},
        "delta": {"fuse_units": delta_fuse},
    }
    db.execute(
        "INSERT INTO ply_concepts (game_id, ply, fuse_before, fuse_after, "
        "fuse_best, latent_before, latent_after, intruders, shared_fuses, "
        "fuse_pressure, ref_uci, ref_type, concepts_json) "
        "VALUES (?,?,?,?,?,0,0,0,0,0,?,?,?)",
        (game_id, ply, fuse_before, fuse_before, fuse_before - delta_fuse,
         ref_uci, ref_type, json.dumps(payload)),
    )


def _seed_ten_moves(db, game_id="g1"):
    """2 immediate-blast blunders (60), 3 quiet mistakes (20), 5 ok (0)."""
    _game(db, game_id, plies=10)
    blast = {**BLAST, "fen": BLAST_FEN}
    quiet = {**QUIET, "fen": QUIET_FEN}
    ok = {**OK, "fen": OK_FEN}
    sequence = [
        (blast, 60.0, "blunder"),
        (blast, 60.0, "blunder"),
        (quiet, 20.0, "mistake"),
        (quiet, 20.0, "mistake"),
        (quiet, 20.0, "mistake"),
        (ok, 0.0, "ok"),
        (ok, 0.0, "ok"),
        (ok, 0.0, "ok"),
        (ok, 0.0, "ok"),
        (ok, 0.0, "ok"),
    ]
    for ply, (spec, loss, judgement) in enumerate(sequence):
        _ply(db, game_id, ply, spec, loss, judgement)

    for ply in (0, 1):
        _concepts(db, game_id, ply, ref_uci="e3e2", ref_type="capture")
    for ply in (2, 3, 4):
        _concepts(db, game_id, ply, ref_uci="e8e7", ref_type="quiet")
    # An ok move that carries both a standing fuse and a fuse delta, so those
    # groupings exist without adding a mistake+ to the FMEA ranking. The other
    # ok moves carry a clean ring, keeping the "no fuse" bucket at its true
    # 10-move denominator instead of shrinking it to the mistake rows.
    _concepts(db, game_id, 5, fuse_before=1, delta_fuse=1)
    for ply in (6, 7, 8, 9):
        _concepts(db, game_id, ply)
    db.commit()


def _seed_ai_game(db, game_id="ai1"):
    _game(db, game_id, source="ai", plies=1)
    spec = {**BLAST, "fen": BLAST_FEN}
    _ply(db, game_id, 0, spec, 60.0, "blunder")
    db.commit()


def test_load_rows_keeps_only_my_moves_and_skips_ai(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _seed_ten_moves(db)
        _seed_ai_game(db)
        rows = diagnose.load_rows(db, "me")
    finally:
        db.close()
    assert len(rows) == 10
    assert {row["gid"] for row in rows} == {"g1"}
    assert all(row["mover"] == row["my_color"] for row in rows)


def test_attributable_loss_ranks_by_lost_win_share(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _seed_ten_moves(db)
        rows = diagnose.load_rows(db, "me")
    finally:
        db.close()

    leaks = diagnose.attributable_loss(rows)
    blast = leaks["mechanism:immediate_king_blast"]
    assert blast.n == 2
    assert blast.moves == 2
    assert blast.lost == pytest.approx(120.0)
    assert blast.share == pytest.approx(100.0 * 120.0 / 180.0)
    assert blast.avg_loss == pytest.approx(60.0)
    assert blast.example is not None and blast.example[0] == "g1"

    quiet = leaks["mechanism:quiet_other"]
    assert quiet.n == 3
    assert quiet.lost == pytest.approx(60.0)
    assert quiet.share == pytest.approx(100.0 * 60.0 / 180.0)

    # The fuse groupings exist when the stored concepts carry them.
    assert "fuse_before:positive" in leaks
    assert "d_fuse:positive" in leaks
    assert "capture:quiet_quiet" in leaks
    assert "material:level" in leaks


def test_fmea_sorts_the_high_severity_high_occurrence_leak_first(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _seed_ten_moves(db)
        rows = diagnose.load_rows(db, "me")
    finally:
        db.close()

    items = diagnose.fmea(rows)
    assert items
    assert items[0]["key"] == "mechanism:immediate_king_blast"
    assert items[0]["occurrence"] == 2
    assert items[0]["severity"] == pytest.approx(60.0)
    rpns = [item["rpn"] for item in items]
    assert rpns == sorted(rpns, reverse=True)


def test_tilt_is_computed_from_each_game_sequence(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _seed_ten_moves(db)
        rows = diagnose.load_rows(db, "me")
    finally:
        db.close()

    result = diagnose.tilt(rows)
    assert result["baseline"]["moves"] == 10
    assert result["baseline"]["n"] == 5
    assert result["baseline"]["rate"] == pytest.approx(50.0)

    # The previous move was a mistake+ for plies 1-5, and a blunder for 1-2.
    assert result["after_mistake"]["moves"] == 5
    assert result["after_mistake"]["n"] == 4
    assert result["after_mistake"]["rate"] == pytest.approx(80.0)
    assert result["after_blunder"]["moves"] == 2
    assert result["after_blunder"]["n"] == 2
    assert result["after_blunder"]["rate"] == pytest.approx(100.0)
    assert result["after_mistake"]["rate"] > result["baseline"]["rate"]


def test_leak_report_has_the_headline_table_and_caveats(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _seed_ten_moves(db)
        rows = diagnose.load_rows(db, "me")
    finally:
        db.close()

    report = diagnose.leak_report(rows)
    assert "10 moves" in report
    assert "| Leak |" in report
    assert "## What is not measured" in report
    assert "Engine verdicts are opinions at a node budget, not truth" in report


def test_empty_concepts_falls_back_to_plies_without_crashing(tmp_path):
    db = store.connect(tmp_path / "t.sqlite")
    try:
        _game(db, "plain", plies=3)
        spec = {**BLAST, "fen": BLAST_FEN}
        _ply(db, "plain", 0, spec, 60.0, "blunder")
        spec = {**QUIET, "fen": QUIET_FEN}
        _ply(db, "plain", 1, spec, 20.0, "mistake")
        spec = {**OK, "fen": OK_FEN}
        _ply(db, "plain", 2, spec, 0.0, "ok")
        db.commit()

        rows = diagnose.load_rows(db, "me")
        assert len(rows) == 3
        assert db.execute("SELECT COUNT(*) AS n FROM ply_concepts").fetchone()["n"] == 0

        leaks = diagnose.attributable_loss(rows)
        assert "mechanism:unknown" in leaks
        assert leaks["mechanism:unknown"].n == 2
        assert "d_fuse:positive" not in leaks
        assert diagnose.fmea(rows)
        assert diagnose.phase_profile(rows)
        assert diagnose.speed_profile(rows)
        assert diagnose.rating_profile(rows)
        assert diagnose.tilt(rows)["baseline"]["moves"] == 3

        report = diagnose.leak_report(rows)
        assert "concepts were not available" in report
    finally:
        db.close()
