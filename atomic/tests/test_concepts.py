"""Concept-extractor tests on explicit atomic positions.

Run: python -m pytest atomic/tests/test_concepts.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from dataclasses import fields
from pathlib import Path

import chess
import chess.variant
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab.methods import ATOMIC_PIECE_VALUES  # noqa: E402
from lab.rules import explosion_squares  # noqa: E402
from trainer import concepts  # noqa: E402
from trainer.concepts import ConceptVector  # noqa: E402


def sq(name: str) -> int:
    return chess.parse_square(name)


def board(fen: str | None = None) -> chess.variant.AtomicBoard:
    return chess.variant.AtomicBoard() if fen is None else chess.variant.AtomicBoard(fen)


class TestNxf7Mate:
    def test_the_knights_capture_is_a_fuse_and_a_king_kill(self):
        # The prompt's line plays ...f6, which vacates f7 and makes Nxf7 a
        # quiet knight move. Keep the f-pawn at home instead so e5f7 is the
        # capture/blast the test is about; the rest of the line is unchanged.
        position = board()
        for uci in ("g1f3", "b8c6", "f3e5", "d7d6"):
            move = chess.Move.from_uci(uci)
            assert move in position.legal_moves
            position.push(move)

        move = chess.Move.from_uci("e5f7")
        assert move in position.legal_moves
        assert move in concepts.fuse_moves(position, chess.BLACK)
        assert concepts.fuses(position, chess.BLACK)
        assert sq("f7") in concepts.fuses(position, chess.BLACK)
        assert concepts.blast_see(position, move) == 100_000.0


class TestBxd2Mate:
    def test_the_bishop_capture_is_white_s_fuse(self):
        position = board("4k3/8/8/8/1b6/8/3P4/4K3 w - - 0 1")
        move = chess.Move.from_uci("b4d2")
        assert sq("d2") in concepts.fuses(position, chess.WHITE)
        assert move in concepts.fuse_moves(position, chess.WHITE)
        assert concepts.blast_see(position, move) == 100_000.0


class TestConnectedKings:
    def test_a_shared_unit_is_on_both_rings_and_is_not_a_fuse(self):
        # White Kd4, black Ke5, white pawn e4 between them. Bxe4 would destroy
        # both kings and is therefore not legal for Black.
        position = board("8/1b6/8/4k3/3KP3/8/8/8 w - - 0 1")
        assert sq("e4") in concepts.shared_fuses(position, chess.WHITE)
        assert concepts.fuses(position, chess.WHITE) == []
        assert chess.Move.from_uci("b7e4") not in concepts.fuse_moves(
            position, chess.WHITE
        )


class TestPawnImmunity:
    def test_a_pawn_beside_a_blast_is_not_counted(self):
        position = board(
            "rnbqkbnr/pp2pppp/2p5/3p4/8/2N5/PPPPPPPP/R1BQKBNR w KQkq - 0 3"
        )
        move = chess.Move.from_uci("c3d5")
        blast = explosion_squares(position, move)
        assert sq("c6") not in blast, "pawns survive adjacent blast damage"
        # Victim pawn d5 (+100) minus the capturing knight (-190).
        assert concepts.blast_see(position, move) == (
            ATOMIC_PIECE_VALUES[chess.PAWN] - ATOMIC_PIECE_VALUES[chess.KNIGHT]
        )


class TestEnPassant:
    def test_the_blast_is_centred_on_the_landing_square(self):
        # Black pawn d4 can capture White's just-pushed e4 pawn en passant.
        # The landing square is e3 and White's king on d3 is in its blast.
        position = board("k7/8/8/8/3pP3/3K4/8/8 b - e3 0 1")
        move = chess.Move.from_uci("d4e3")
        assert move in position.legal_moves
        blast = explosion_squares(position, move)
        assert sq("e3") in blast
        assert sq("d3") in blast, "a king adjacent to the landing square dies"
        assert sq("e4") in blast, "the en-passant victim dies beside the landing square"

        assert move in concepts.fuse_moves(position, chess.WHITE)
        assert sq("e4") in concepts.fuses(position, chess.WHITE)
        assert concepts.blast_see(position, move) == 100_000.0


class TestNoCaptures:
    def test_a_quiet_position_has_zero_capture_activity_and_zero_blast_see(self):
        position = board()
        assert not any(position.is_capture(m) for m in position.legal_moves)
        assert concepts.activity(position, chess.WHITE) == 0
        assert concepts.blast_see(position, chess.Move.from_uci("e2e4")) == 0.0


class TestIntruderInvulnerability:
    def test_an_intruder_is_counted_but_cannot_be_captured(self):
        # Black knight d2 sits on White's king ring. Rxd2 would explode the
        # White king on e1, so it is not legal; kings cannot capture either.
        position = board("k7/8/8/8/8/8/3n4/3RK3 w - - 0 1")
        assert sq("d2") in concepts.intruders(position, chess.WHITE)
        assert not any(
            position.is_capture(move) and move.to_square == sq("d2")
            for move in position.legal_moves
        )
        assert chess.Move.from_uci("d1d2") not in position.legal_moves
        assert concepts.fuse_moves(position, chess.WHITE) == []


class TestKingDistance:
    def test_adjacent_kings_have_distance_zero(self):
        assert concepts.king_distance(board("8/8/8/3kK3/8/8/8/8 w - - 0 1"), chess.WHITE) == 0

    def test_otherwise_chebyshev(self):
        assert concepts.king_distance(board("8/8/8/3k4/8/8/8/K7 w - - 0 1"), chess.WHITE) == 4

    def test_missing_king_is_zero(self):
        assert concepts.king_distance(board("8/8/8/8/8/8/8/K7 w - - 0 1"), chess.WHITE) == 0


class TestPawnStructure:
    def test_a_passed_pawn_scores_better_than_a_blocked_one(self):
        passed = board("7k/8/8/4P3/8/8/8/K7 w - - 0 1")
        blocked = board("7k/8/4p3/4P3/8/8/8/K7 w - - 0 1")
        assert concepts.pawn_structure(passed, chess.WHITE) > concepts.pawn_structure(
            blocked, chess.WHITE
        )

    def test_a_pawn_on_the_king_ring_is_a_liability(self):
        near_king = board("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
        far_from_king = board("4k3/8/8/8/8/8/P7/4K3 w - - 0 1")
        assert concepts.pawn_structure(near_king, chess.WHITE) < concepts.pawn_structure(
            far_from_king, chess.WHITE
        )

    def test_doubled_and_isolated_pawns_are_penalised(self):
        doubled = board("7k/8/8/8/4P3/8/4P3/K7 w - - 0 1")
        healthy = board("7k/8/8/8/4P3/8/3P4/K7 w - - 0 1")
        assert concepts.pawn_structure(doubled, chess.WHITE) < concepts.pawn_structure(
            healthy, chess.WHITE
        )


class TestConceptVector:
    @pytest.fixture()
    def position(self):
        return board("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4")

    def test_vector_is_json_serialisable(self, position):
        vector = concepts.concept_vector(position, ply=7)
        payload = json.loads(json.dumps(concepts.concept_dict(position, ply=7)))
        assert payload["phase"] == "opening"
        assert isinstance(vector, ConceptVector)

    def test_dict_keys_match_the_dataclass(self, position):
        assert set(concepts.concept_dict(position)) == {
            field.name for field in fields(ConceptVector)
        }

    def test_vector_is_frozen(self, position):
        vector = concepts.concept_vector(position)
        with pytest.raises(Exception):
            vector.fuse_units = 99  # type: ignore[misc]
