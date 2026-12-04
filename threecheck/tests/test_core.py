"""Perft gate and puzzle-corpus validation.

Perft is the only thing standing between "the engine plays three-check" and
"the engine plays something that looks like three-check". These tests fail
loudly if the reference file and the Rust core disagree.
"""

from __future__ import annotations

import json
from pathlib import Path

import chess
import chess.variant
import pytest

import threecheck_core

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "tests" / "perft_positions.json"
PUZZLES = ROOT / "data" / "puzzles.json"


def test_perft_reference_exists() -> None:
    assert REFERENCE.exists(), "run `python -m threecheck.lab.perft --generate`"
    data = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert data["source"].startswith("Fairy-Stockfish")
    assert "startpos" in data["positions"]


def test_rust_perft_matches_reference() -> None:
    data = json.loads(REFERENCE.read_text(encoding="utf-8"))
    for name, entry in data["positions"].items():
        for depth_s, expected in entry["perft"].items():
            depth = int(depth_s)
            if depth > 4:
                continue
            assert threecheck_core.perft(entry["fen"], depth) == expected, name


def test_python_chess_perft_matches_reference() -> None:
    data = json.loads(REFERENCE.read_text(encoding="utf-8"))
    for name, entry in data["positions"].items():
        for depth_s, expected in entry["perft"].items():
            depth = int(depth_s)
            if depth > 3:
                continue
            board = chess.variant.ThreeCheckBoard(entry["fen"])

            def count(node: chess.Board, d: int) -> int:
                if d == 0:
                    return 1
                total = 0
                for move in node.legal_moves:
                    node.push(move)
                    total += count(node, d - 1)
                    node.pop()
                return total

            assert count(board, depth) == expected, name


def test_puzzle_corpus_is_legal() -> None:
    if not PUZZLES.exists():
        pytest.skip("no 3check puzzle corpus yet")
    data = json.loads(PUZZLES.read_text(encoding="utf-8"))
    assert data["puzzles"], "corpus is empty"
    for entry in data["puzzles"]:
        assert entry["themes"], entry["id"]
        lines = entry.get("lines") or [{
            "solution": entry["solution"],
            "solution_san": entry["solution_san"],
        }]
        for line in lines:
            board = chess.variant.ThreeCheckBoard(entry["fen"])
            assert board.turn == (
                chess.WHITE if entry["solver"] == "white" else chess.BLACK
            )
            assert len(line["solution"]) == len(line["solution_san"])
            for uci in line["solution"]:
                move = chess.Move.from_uci(uci)
                assert move in board.legal_moves, (
                    f"{entry['id']}: {uci} illegal in {board.fen()}"
                )
                board.push(move)
