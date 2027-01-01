"""Move attribution, plans, and the pattern/calculation split.

Run: python -m pytest atomic/tests/test_xray.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import chess
import chess.variant
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab import config  # noqa: E402
from trainer import server, xray  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (config.FSF_NNUE.exists() and config.FSF_EXE.exists()), reason="engine not fetched"
)

#: 1. Rxe7 blows up the king: the pawn on e7 is the whole point.
BLAST = "4k3/p3p2p/8/8/8/8/P6P/K3R3 w - - 0 1"
QH3 = "rn2kbnr/pp4pp/2p1p3/3p4/7q/2NBPPP1/PPPP3P/R1BQK2R b KQkq - 0 8"
QUIET = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


@pytest.fixture(scope="module", autouse=True)
def _close_engines():
    yield
    xray.ENGINES.close()


def _row(result, square):
    return next(r for r in result["pieces"] if r["square"] == square)


@pytest.mark.parametrize("layer", ["net", "search"])
def test_the_attacked_piece_ranks_first(layer):
    result = xray.why(QH3, "h4h3", layer)
    assert result["pieces"][0]["square"] == "h2"
    # Without g3 the queen already gives check, with Black to move: impossible.
    assert "g3" in {row["square"] for row in result["untested"]}
    assert "attacked by the moved piece" in result["pieces"][0]["relations"]
    assert result["pieces"][0]["matters"]


def test_a_removed_capture_target_is_untested_not_unimportant():
    result = xray.why(BLAST, "e1e7", "net")
    # Without the pawn, Re7 is a different move (and Re1 already gives check).
    assert "e7" in {row["square"] for row in result["untested"]}
    assert "e7" not in {row["square"] for row in result["pieces"]}


def test_effect_separates_a_failing_move_from_rivals_catching_up():
    assert xray._effect((90.0, 50.0), (40.0, 50.0)) == "fails"
    assert xray._effect((90.0, 50.0), (90.0, 89.0)) == "others work too"


def test_removing_a_piece_never_leaves_an_illegal_position():
    board = chess.variant.AtomicBoard("4k3/8/8/8/4n3/8/8/K3R3 w - - 0 1")
    # Without the knight, Black is in check with White to move.
    assert xray.without(board, chess.E4) is None
    # Touching kings cancel check, so the same removal is fine there.
    board = chess.variant.AtomicBoard("4k3/3K4/8/8/4n3/8/8/4R3 w - - 0 1")
    assert xray.without(board, chess.E4) is not None
    castle = xray.without(chess.variant.AtomicBoard(QUIET), chess.H1)
    assert not castle.has_kingside_castling_rights(chess.WHITE)


def test_displaced_pieces_stay_clear_of_kings_and_the_move():
    board = chess.variant.AtomicBoard(QH3)
    move = chess.Move.from_uci("h4h3")
    boards = xray.elsewhere(board, chess.H2, move)
    assert boards
    for moved in boards:
        assert moved.piece_at(chess.H2) is None
        assert len(moved.piece_map()) == len(board.piece_map())
        assert move in moved.legal_moves


def test_plans_find_the_threat_and_flip_the_turn_safely():
    # Regression: a flipped turn must reach the engine, not the game's history.
    board = chess.variant.AtomicBoard(QUIET)
    board.push_san("Nf3")
    free = xray.free_moves(board, chess.WHITE)
    assert free["side"] == "white"
    assert 1 <= len(free["moves"]) <= 3
    replay = chess.variant.AtomicBoard(free["start"])
    assert chess.Move.from_uci(free["moves"][0]["uci"]) in replay.legal_moves


def test_forcing_positions_claim_no_plans():
    result = xray.plans(QH3)
    assert result["forcing"] and result["ideas"] == []


def test_split_ranks_the_chosen_move():
    result = xray.split(QH3)
    assert result["best"]["uci"] == "h4h3"
    assert result["kind"] == "pattern" and result["rank"] <= 3


def test_in_check_the_net_abstains():
    fen = "4k3/8/8/8/8/8/3P4/K3R2r b - - 0 1"
    assert chess.variant.AtomicBoard(fen).is_check()
    move = next(iter(chess.variant.AtomicBoard(fen).legal_moves)).uci()
    assert xray.why(fen, move, "net")["edge"] is None
    assert xray.split(fen)["rank"] is None


def test_api_rejects_nonsense_and_returns_json():
    api = server.Api()
    with pytest.raises(ValueError):
        api.xray_why({"fen": QUIET, "uci": "e2e5"})
    with pytest.raises(ValueError):
        api.xray_why({"fen": QUIET, "uci": "e2e4", "layer": "vibes"})
    json.dumps(api.xray_why({"fen": QH3, "uci": "h4h3"}))


def test_a_tie_still_names_what_the_move_relies_on():
    # Ng5 and Ne5 are equally good; both are aimed at f7.
    fen = "rnbqkb1r/pp1ppppp/2p2n2/8/8/2P2N2/PP1PPPPP/RNBQKB1R w KQkq - 0 3"
    result = xray.why(fen, "f3g5", "search")
    assert result["thin"]
    assert "black pawn on f7" in result["headline"]


def test_every_piece_that_matters_is_given_a_job_or_called_material():
    result = xray.why(QH3, "h4h3", "search")
    groups = {row["square"]: row["group"] for row in result["pieces"] if row["matters"]}
    assert groups["h2"] == "target"
    assert set(groups.values()) <= {
        "target", "threat", "helper", "blocker", "stake", "rival", "against", "material"}
    for row in result["pieces"]:
        if row["matters"] and row["group"] != "material":
            assert row["text"].endswith(".") and set(row["arrow"]) == {"from", "to"}


def test_a_piece_shielding_its_king_is_pinned_not_just_untested():
    row = next(r for r in xray.why(QH3, "h4h3", "search")["untested"] if r["square"] == "g3")
    assert row["group"] == "pinned"
    assert "black queen on h4" in row["text"]


def test_a_piece_that_threatens_the_king_is_a_threat():
    # Black threatens Bxd1, exploding the king; f3 answers it.
    fen = "rn1qkbnr/p1p3pp/5p2/1p6/3P2b1/4P3/PPP2PPP/R1BQKB1R w KQkq - 1 8"
    row = _row(xray.why(fen, "f2f3", "search"), "g4")
    assert row["group"] == "threat" and "Bxd1" in row["text"]


def test_the_captured_piece_is_the_target():
    row = next(r for r in xray.why(BLAST, "e1e7", "search")["untested"] if r["square"] == "e7")
    assert row["group"] == "target"


def test_a_king_never_attacks_a_target():
    # Kings may not capture in atomic, so Ke2 does not "attack" the knight on f3.
    fen = "5r1k/pb1p3p/8/1p6/4P3/1PPP1nP1/P4K1P/5R2 w - - 0 23"
    row = _row(xray.why(fen, "f2e2", "search"), "f3")
    assert row.get("group") != "target"
