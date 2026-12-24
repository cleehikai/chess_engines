"""Styled move choice: right quality, bounded cost, honest empties.

Run: python -m pytest atomic/tests/test_styles.py -q   (from the repo root)
"""

from __future__ import annotations

import sys
from pathlib import Path

import chess.variant
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trainer import styles  # noqa: E402


def board_after(*sans):
    board = chess.variant.AtomicBoard()
    for san in sans:
        board.push_san(san)
    return board


def cands(board, **wins):
    return [{"uci": board.parse_san(san).uci(), "san": san, "win": win}
            for san, win in wins.items()]


def none(_fen, _count):
    raise AssertionError("only 'tricky' may search replies")


def sans(found):
    return [line["san"] for line in found]


def test_attack_prefers_the_king_threat_and_reports_its_cost():
    board = board_after("Nf3", "a6")
    found = styles.pick(board.fen(), "attack", cands(board, a3=55.0, Ng5=50.0), none)
    assert sans(found) == ["Ng5"]
    assert found[0]["cost"] == 5.0


def test_a_styled_move_may_not_cost_too_much():
    board = board_after("Nf3", "a6")
    assert styles.pick(board.fen(), "attack", cands(board, a3=70.0, Ng5=50.0), none) == []


def test_defend_only_offers_moves_that_stop_the_king_threat():
    board = board_after("Nf3", "a6", "Ng5")
    found = styles.pick(board.fen(), "defend", cands(board, a5=50.0, f6=50.0), none)
    assert sans(found) == ["f6"]


def test_simplify_wants_pieces_off_and_no_bad_exchange():
    # Rxd5 swaps rooks; Rxa7 gives a rook for a pawn.
    board = chess.variant.AtomicBoard("7k/p7/8/3r4/8/8/8/R2R3K w - - 0 1")
    found = styles.pick(
        board.fen(), "simplify", cands(board, Rxd5=50.0, Rxa7=50.0, Kg1=50.0), none)
    assert sans(found) == ["Rxd5"]


@pytest.mark.parametrize("wins, words", [
    ((50.0, 20.0, 18.0), "White must find e4"),
    ((50.0, 48.0, 20.0), "Only e4 and d4 answer it"),
    ((50.0, 48.0, 47.0), None),
    ((10.0, 0.0, 0.0), None),       # already lost for them
])
def test_tricky_counts_the_good_replies(wins, words):
    board = board_after("Nf3")
    def replies(_fen, count):
        return [{"san": s, "win": w} for s, w in zip(("e4", "d4", "c4"), wins)][:count]
    found = styles.pick(board.fen(), "tricky", cands(board, a6=50.0), replies)
    assert bool(found) is (words is not None)
    if words:
        assert found[0]["why"].startswith(words)


def test_winning_on_the_spot_suits_every_style():
    board = board_after("Nf3", "a6", "Ng5", "a5")
    lines = cands(board, **{"Nxf7#": 100.0, "a3": 60.0})
    for style in styles.STYLES:
        assert sans(styles.pick(board.fen(), style, lines, none)) == ["Nxf7#"]


def test_unknown_style_is_refused():
    with pytest.raises(ValueError):
        styles.pick(chess.variant.AtomicBoard().fen(), "reckless", [], none)
