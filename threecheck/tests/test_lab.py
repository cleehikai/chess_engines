"""Harness-level smoke tests: methods, rules helpers, and the puzzle server.

These are intentionally small. They catch the class of regressions that makes
a measured Elo meaningless — a method that cannot honour a budget, a rule
helper that reports the wrong winner, a puzzle whose scripted reply is illegal.
"""

from __future__ import annotations

import chess
import chess.variant
import pytest

from threecheck.lab import methods, rules
from threecheck.lab.methods import Budget


def test_methods_are_constructible() -> None:
    for name in ("M0-random", "M0-greedy", "M1-alphabeta", "M1-material-only"):
        method = methods.build(name)
        assert method.name


def test_budget_is_one_currency() -> None:
    with pytest.raises(ValueError):
        Budget(nodes=1, depth=2)


def test_greedy_takes_the_third_check() -> None:
    board = chess.variant.ThreeCheckBoard("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    move = methods.GreedyCheckMethod().choose(board, Budget(nodes=1))
    board.push(move)
    assert board.is_variant_end()


def test_termination_names_the_winner() -> None:
    board = chess.variant.ThreeCheckBoard("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    board.push_san("Qh1+")
    assert board.is_variant_end()
    assert "white" in rules.termination(board)


def test_checking_moves_helper() -> None:
    board = chess.variant.ThreeCheckBoard("7k/8/8/8/8/8/6Q1/K7 w - - 2+3 0 1")
    checks = rules.checking_moves(board)
    assert checks
    for move in checks:
        assert board.gives_check(move)


def test_atomic_alternatives_are_legal() -> None:
    from variants import puzzles

    checked = 0
    for puzzle in puzzles.CORPUS.all("atomic"):
        for index in range(puzzle.lines_count):
            board = chess.variant.AtomicBoard(puzzle.fen)
            for uci in puzzle.line(index):
                move = chess.Move.from_uci(uci)
                assert move in board.legal_moves, (
                    f"{puzzle.id} line {index}: {uci} illegal in {board.fen()}"
                )
                board.push(move)
            checked += 1
    assert checked >= 1


def test_all_multi_line_puzzles_accept_every_line() -> None:
    from variants import puzzles

    checked = 0
    for variant in ("atomic", "3check"):
        for puzzle in puzzles.CORPUS.all(variant):
            if puzzle.lines_count <= 1:
                continue
            for line_index in range(puzzle.lines_count):
                moves = puzzle.line(line_index)
                step = 0
                line = line_index
                while step < len(moves):
                    result = puzzles.puzzle_move(
                        variant, puzzle.id, step, moves[step], line
                    )
                    assert result["correct"] is True, (
                        variant, puzzle.id, line_index, step, result
                    )
                    line = result["line"]
                    step = result["step"]
                    if result["solved"]:
                        break
                assert result["solved"] is True
                assert line == line_index
                checked += 1
    assert checked >= 1


def test_puzzle_flow() -> None:
    from variants import puzzles

    for variant in ("atomic", "3check"):
        corpus = puzzles.CORPUS.all(variant)
        if not corpus:
            continue
        puzzle = next((p for p in corpus if p.lines_count > 1), corpus[0])
        state = puzzles.puzzle_start(variant, puzzle.id)
        assert state is not None
        assert state["step"] == 0
        assert state["lines_count"] >= 1
        wrong = puzzles.puzzle_move(variant, puzzle.id, 0, "a1a1")
        assert wrong["correct"] is False

        # Walk every accepted line. The first move selects the line; the
        # opponent replies are scripted by the server.
        for line_index in range(puzzle.lines_count):
            moves = puzzle.line(line_index)
            step = 0
            line = line_index
            result = None
            while step < len(moves):
                expected = moves[step]
                result = puzzles.puzzle_move(
                    variant, puzzle.id, step, expected, line
                )
                assert result["correct"] is True, (variant, puzzle.id, line_index, step)
                line = result["line"]
                step = result["step"]
                if result["solved"]:
                    break
            assert result is not None and result["solved"] is True
            assert line_index == line

        replay = puzzles.puzzle_replay(variant, puzzle.id)
        assert replay is not None
        assert replay["id"] == puzzle.id
