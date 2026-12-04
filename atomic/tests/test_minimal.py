"""Minimal-pair counterfactual tests.

Run: python -m pytest atomic/tests/test_minimal.py -q   (from the repo root)

Every test uses a fake evaluator; no Fairy-Stockfish process is started.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import chess
import chess.variant
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import analysis, minimal, store  # noqa: E402

# The fU9Ys1jg shape, reduced: White Kd2, Qe2; Black Kc1, Qe3; White to move.
# b6 ignores the queen on e2, which is a fuse: Qxe2 explodes the king on d2.
FUSE_FEN = "8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1"
PLAYED_UCI = "b5b6"
PLAYED_SAN = "b6"
BEST_UCI = "e2f1"
BEST_SAN = "Qf1"


def _seed_ply(
    db,
    game_id="test-minimal",
    *,
    fen=FUSE_FEN,
    uci=PLAYED_UCI,
    san=PLAYED_SAN,
    best_uci=BEST_UCI,
    best_san=BEST_SAN,
    win_after=0.0,
):
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, source, moves, ply, raw) "
        "VALUES (?, 'lichess', 'test', 'white', 1, 'lobby', '', 1, '{}')",
        (game_id,),
    )
    db.execute(
        "INSERT INTO plies (game_id, ply, fen, mover, uci, san, win_before, win_after, "
        "loss, judgement, best_uci, best_san, win_best, win_second, unique_gap, nodes) "
        "VALUES (?, 0, ?, 'white', ?, ?, 95.0, ?, 58.7, 'blunder', ?, ?, NULL, NULL, "
        "NULL, 1000000)",
        (game_id, fen, uci, san, win_after, best_uci, best_san),
    )
    db.commit()


def _queen_safety(fen: str) -> float:
    """Fake score: 100 if White's queen is off White's king ring, else 0."""
    board = chess.variant.AtomicBoard(fen)
    king = board.king(chess.WHITE)
    queens = board.pieces(chess.QUEEN, chess.WHITE)
    if king is None or not queens:
        return 0.0
    queen = next(iter(queens))
    return 0.0 if chess.square_distance(king, queen) <= 1 else 100.0


def _constant(_fen: str) -> float:
    return 50.0


def _board():
    return chess.variant.AtomicBoard(FUSE_FEN)


def _move(uci: str) -> chess.Move:
    return chess.Move.from_uci(uci)


def test_generate_edits_starts_with_the_best_move_and_relocates_the_queen():
    board = _board()
    candidates = minimal.generate_edits(
        board, _move(PLAYED_UCI), _move(BEST_UCI), chess.WHITE
    )

    assert candidates[0].kind == "best_move"
    assert candidates[0].edits == 0
    assert candidates[0].move_uci == BEST_UCI

    relocations = [c for c in candidates if c.kind == "relocate"]
    assert relocations
    queen_moves = [
        c
        for c in relocations
        if "queen" in c.description and "from e2" in c.description
    ]
    assert queen_moves
    assert any(" to f1" in c.description for c in queen_moves)

    fens = [c.fen for c in candidates]
    assert len(fens) == len(set(fens))
    assert all(minimal.is_usable(fen) for fen in fens)


def test_best_move_wins_when_it_clears_the_threshold(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_ply(db)
        pair = minimal.find_minimal_pair(
            db, "test-minimal", 0, evaluator=_queen_safety
        )

    assert pair.best is not None
    assert pair.best.kind == "best_move"
    assert pair.best.edits == 0
    assert pair.best.improvement == pytest.approx(100.0)
    assert pair.best_san == BEST_SAN
    assert "fuse 1 -> 0" in pair.note


def test_a_one_square_relocation_is_returned_when_the_best_move_is_unavailable(
    tmp_path,
):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_ply(db, best_uci=None, best_san=None)
        pair = minimal.find_minimal_pair(
            db, "test-minimal", 0, evaluator=_queen_safety
        )

    assert pair.best is not None
    assert pair.best.edits == 1
    assert pair.best.kind == "relocate"
    assert "queen" in pair.best.description
    # Every 0-edit option is gone; nothing can outrank the one-edit relocation.
    assert pair.best_san is None


def test_no_flip_when_every_candidate_scores_the_same(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_ply(db, win_after=50.0)
        pair = minimal.find_minimal_pair(
            db, "test-minimal", 0, evaluator=_constant
        )

    assert pair.best is None
    assert pair.alternatives == ()
    assert "no flip found" in pair.note.lower()


def test_alternatives_have_no_duplicate_fens(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_ply(db)
        pair = minimal.find_minimal_pair(
            db, "test-minimal", 0, evaluator=_queen_safety
        )

    assert pair.alternatives
    fens = [edit.fen for edit in pair.alternatives]
    assert len(fens) == len(set(fens))
    assert pair.best is not None
    assert pair.best.fen not in fens


def test_asdict_output_is_json_serialisable(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _seed_ply(db)
        pair = minimal.find_minimal_pair(
            db, "test-minimal", 0, evaluator=_queen_safety
        )

    payload = json.loads(json.dumps(asdict(pair)))
    assert payload["best"]["kind"] == "best_move"
    assert payload["best"]["move_uci"] == BEST_UCI
    assert payload["best"]["concepts"]["fuse_units"] == 0
    assert payload["alternatives"]


def test_illegal_or_kingless_positions_are_rejected():
    assert minimal.is_usable(FUSE_FEN)

    # A king explosion leaves a legal *terminal* atomic position whose side to
    # move has no king. It must not become an evaluable counterfactual.
    kingless = "8/8/1P6/8/5p2/6P1/8/2k5 w - - 0 2"
    assert chess.variant.AtomicBoard(kingless).is_valid()
    assert not minimal.is_usable(kingless)

    assert not minimal.is_usable("not a fen")
    assert not minimal.is_usable("8/8/8/8/8/8/8/8 w - - 0 1")


def test_evaluate_fen_reads_the_cache_and_flips_to_the_requested_side(tmp_path):
    fen = "8/8/8/8/8/8/8/k6K b - - 0 1"
    with store.open_db(tmp_path / "t.sqlite") as db:
        store.store_analysis(
            db,
            fen,
            50_000,
            1,
            analysis.ENGINE_ID,
            [{"uci": "a1a2", "cp": None, "mate": 1, "depth": 8, "pv": ["a1a2"]}],
            8,
            0.0,
        )
        db.commit()

        black_view, lines = minimal.evaluate_fen(
            db, fen, 50_000, perspective=chess.BLACK
        )
        white_view, _ = minimal.evaluate_fen(
            db, fen, 50_000, perspective=chess.WHITE
        )

    assert lines
    assert black_view == pytest.approx(100.0)
    assert white_view == pytest.approx(0.0)
