"""Rule-level checks for the 3-check core.

The point of these tests is not to re-test shakmaty's movegen (perft does that
against Fairy-Stockfish) but to pin the counter semantics the whole project
depends on: one check per move, double check counts once, third check ends the
game, and the FEN carries the counters.
"""

from __future__ import annotations

import chess
import chess.variant
import pytest

import threecheck_core


def test_startpos_counters_and_fen() -> None:
    board = threecheck_core.Board()
    assert board.remaining_checks() == (3, 3)
    assert board.fen().split()[4] == "3+3"
    assert board.turn_white() is True


def test_a_check_decrements_the_mover_counter() -> None:
    board = threecheck_core.Board()
    for uci in ("e2e4", "f7f5", "d1h5"):
        board.push(uci)
    # White gave the check, so White has two checks left to give.
    assert board.remaining_checks() == (2, 3)
    assert board.is_check() is True
    assert board.is_variant_end() is False
    assert board.fen().split()[4] == "2+3"


def test_third_check_ends_the_game_immediately() -> None:
    board = threecheck_core.Board("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    assert board.remaining_checks() == (1, 3)
    board.push("g2h1")  # Qh1+ is the third check, not mate
    assert board.is_variant_end() is True
    assert board.is_game_over() is True
    assert board.result() == "1-0"


def test_pop_restores_the_counter() -> None:
    board = threecheck_core.Board()
    board.push("e2e4")
    board.push("f7f5")
    board.push("d1h5")
    assert board.remaining_checks() == (2, 3)
    board.pop()
    assert board.remaining_checks() == (3, 3)
    assert board.fen().split()[4] == "3+3"


def test_python_chess_agrees_on_the_counter() -> None:
    """The Rust core and python-chess are two independent implementations.

    They share shakmaty only in spirit (python-chess has its own movegen), so
    agreement here is a real cross-check rather than a tautology.
    """
    fen = "rnbqkbnr/ppppp1pp/8/5p1Q/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 2+3 1 2"
    rust = threecheck_core.Board(fen)
    py = chess.variant.ThreeCheckBoard(fen)
    assert rust.remaining_checks() == (py.remaining_checks[chess.WHITE],
                                       py.remaining_checks[chess.BLACK])
    assert sorted(rust.legal_moves()) == sorted(move.uci() for move in py.legal_moves)


def test_checking_moves_api() -> None:
    board = threecheck_core.Board("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    checks = board.checking_moves()
    assert checks
    for uci in checks:
        replay = board.copy()
        replay.push(uci)
        assert replay.is_check()


def test_engine_finds_the_third_check() -> None:
    engine = threecheck_core.Engine()
    uci, score, _depth, _nodes = engine.search(
        "7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1", nodes=50_000
    )
    assert uci is not None
    replay = threecheck_core.Board("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    replay.push(uci)
    assert replay.is_variant_end()
    assert score > 20_000


def test_eval_terms_are_exposed() -> None:
    engine = threecheck_core.Engine(terms=["material", "check_progress"])
    assert engine.terms == ["material", "check_progress"]
    with pytest.raises(ValueError):
        threecheck_core.Engine(terms=["nonsense"])


def test_checks_available_is_sane() -> None:
    engine = threecheck_core.Engine()
    white, black = engine.checks_available(
        "7k/8/8/8/8/8/6Q1/K7 w - - 2+3 0 1"
    )
    assert white > 0
    assert black == 0
