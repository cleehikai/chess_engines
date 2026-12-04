"""The shared hub's pure functions: board state and the learning radar.

These do not start the HTTP server or build an engine, so they are fast and
still cover the referee-facing code the UI depends on.
"""

from __future__ import annotations

import random

import chess
import chess.variant
import pytest

from variants import analysis, curriculum, puzzles, server, wolfrandom


def test_curriculum_has_both_variants() -> None:
    for variant in ("atomic", "3check"):
        data = curriculum.get(variant)
        assert data["skills"]
        assert data["rules"]
        for skill in data["skills"]:
            assert skill["cues"], skill["id"]
            assert skill["themes"], skill["id"]


def test_threecheck_state_reports_counters() -> None:
    board = chess.variant.ThreeCheckBoard()
    state = puzzles.state_for(board, "3check")
    assert state["checks"] == {"white": 3, "black": 3, "last_gave_check": False}
    board.push_san("e4")
    board.push_san("f5")
    board.push_san("Qh5+")
    state = puzzles.state_for(board, "3check")
    assert state["checks"]["white"] == 2
    assert state["check"] is True


def test_atomic_radar_shows_pawn_fuses() -> None:
    # A pawn on the ring is a fuse: capturing it explodes the king. The radar
    # must say so, or the lesson and the tool disagree.
    result = server.radar("atomic", "5r1k/8/8/8/8/8/3P1P2/4K3 b - - 0 1")
    pawns = [fuse for fuse in result["their_fuses"] if fuse["pawn"]]
    assert any(fuse["square"] == "f2" and fuse["lit"] for fuse in pawns)


def test_threecheck_radar_lists_checks() -> None:
    result = server.radar("3check", "7k/8/8/8/8/8/6Q1/K7 w - - 2+3 0 1")
    assert result["checks"], "the radar found no checks in a queen endgame"
    assert all("uci" in check and "san" in check for check in result["checks"])


def test_wolfrandom_generation_keeps_a_balanced_six_ply_line() -> None:
    # Use a fixed score instead of an engine so this test is about the
    # generator's contract, not Fairy-Stockfish's availability.
    data = wolfrandom._generate_with(
        lambda board: wolfrandom.Evaluation(cp=25),
        -1.0, 1.0, seed=7, attempts=10,
    )
    assert data["plies"] == wolfrandom.PLIES
    assert len(data["moves"]) == len(data["history"]) == 6
    assert data["state"]["ply"] == 6
    assert data["attempts"] == 1
    assert data["eval"] == 0.25

    board = chess.variant.AtomicBoard()
    for uci in data["moves"]:
        move = chess.Move.from_uci(uci)
        assert move in board.legal_moves
        board.push(move)
    assert board.fen() == data["fen"]


def test_wolfrandom_import_replays_the_public_generator_line() -> None:
    data = wolfrandom.from_pgn(
        "1. a4 b6 2. Ra3 e5 3. d3 Ba6", evaluate=False
    )
    assert data["pgn"] == "1. a4 b6 2. Ra3 e5 3. d3 Ba6"
    assert data["state"]["ply"] == 6
    assert data["state"]["turn"] == "white"
    assert len(data["history"]) == 6
    assert data["fen"].split()[0] == "rn1qkbnr/p1pp1ppp/bp6/4p3/P7/R2P4/1PP1PPPP/1NBQKBNR"


def test_wolfrandom_rejects_a_short_line() -> None:
    with pytest.raises(wolfrandom.WolfRandomError):
        wolfrandom.from_pgn("1. e4 e5", evaluate=False)


def test_random_line_is_legal_and_replayable() -> None:
    rng = random.Random(3)
    for _ in range(12):
        line = wolfrandom._random_line(rng)
        if line is None:
            continue
        board = chess.variant.AtomicBoard()
        for uci, san in zip(line.moves, line.sans):
            move = chess.Move.from_uci(uci)
            assert move in board.legal_moves
            assert board.san(move) == san
            board.push(move)
        assert board.fen() == line.board.fen()


def test_position_state_replays_a_game_prefix() -> None:
    moves = ["a2a4", "b7b6", "a1a3", "e7e5", "d2d3", "c8a6"]
    state = server.position_state("atomic", moves)
    assert state["ply"] == 6
    assert state["turn"] == "white"
    assert state["last"] == "c8a6"
    assert state["san"] == "Ba6"
    assert state["fen"].startswith("rn1qkbnr/p1pp1ppp/bp6/4p3")


def test_position_state_keeps_threecheck_counters() -> None:
    state = server.position_state("3check", [])
    assert state["checks"] == {
        "white": 3, "black": 3, "last_gave_check": False,
    }
    assert state["ply"] == 0


def test_analysis_reports_a_finished_game_without_searching() -> None:
    result = analysis.analyse(
        "atomic",
        "rn1q1bnr/ppp1pppp/8/8/8/8/PPPPPPPP/R1BQKB1R b KQ - 0 4",
    )
    assert result["over"] is True
    assert result["result"] == "1-0"
    assert result["lines"] == []
