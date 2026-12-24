"""The sentences on the analysis page, each checked against a known position.

Run: python -m pytest atomic/tests/test_insight.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import chess
import chess.variant
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trainer import analysis, insight, server, store  # noqa: E402

START = chess.variant.AtomicBoard().fen()


def board_after(*sans: str) -> chess.variant.AtomicBoard:
    board = chess.variant.AtomicBoard()
    for san in sans:
        board.push_san(san)
    return board


def line(board, *sans, win=50.0, mate=None):
    replay = board.copy()
    ucis = [replay.push_san(san).uci() for san in sans]
    return {"uci": ucis[0], "san": sans[0], "win": win, "mate": mate,
            "cp": 0, "depth": 10, "pv_uci": ucis}


def test_a_king_blast_is_the_only_idea_when_it_is_there():
    board = board_after("Nf3", "a6", "Ng5", "a5")
    ideas = insight.position_ideas(board, [])
    assert [idea.kind for idea in ideas] == ["win"]
    assert ideas[0].title == "Nxf7 wins on the spot"
    assert {"e8", "f7"} <= set(ideas[0].zone)


def test_the_opponents_king_threat_is_named_and_the_defence_says_what_it_stops():
    board = board_after("Nf3", "a6", "Ng5")
    danger = insight.position_ideas(board, [])[0]
    assert (danger.kind, danger.side) == ("danger", "white")
    assert danger.title == "White threatens Nxf7"
    said = insight.describe_move(board, board.parse_san("f6"))
    assert said.text.startswith("Stops Nxf7")
    # A move that leaves the threat standing must not claim to stop it.
    assert "tops" not in insight.describe_move(board, board.parse_san("a5")).text


def test_a_quiet_move_that_creates_a_king_threat_says_so():
    board = board_after("Nf3", "a6")
    said = insight.describe_move(board, board.parse_san("Ng5"))
    assert (said.kind, said.text) == ("threat", "Threatens Nxf7, exploding the king")


def test_an_explosion_counts_everything_it_destroys():
    # Nxd5 takes the pawn; the queen and rook beside it go too, the pawn on e6 not.
    board = chess.variant.AtomicBoard("k7/8/2q1p3/3p4/3r4/2N5/8/7K w - - 0 1")
    move = board.parse_san("Nxd5")
    assert insight.describe_move(board, move).text == (
        "Wins a queen, a rook and a pawn for a knight"
    )


def test_like_pieces_cancel():
    queen, pawn, knight = (chess.Piece(k, True) for k in (5, 1, 2))
    assert insight._for([queen, pawn], [pawn]) == "a queen"
    assert insight._for([queen], [knight]) == "a queen for a knight"


def test_line_steps_are_playable_and_end_with_the_explosion():
    board = board_after("Nf3")
    raw = line(board, "a6", "Ng5", "a5", "Nxf7#", win=0.0, mate=-2)
    told = insight.analyse(board.fen(), [raw])
    steps = told["lines"][0]["steps"]
    assert [step["san"] for step in steps] == ["a6", "Ng5", "a5", "Nxf7#"]
    replay = board.copy()
    for step in steps:
        replay.push_uci(step["uci"])
        assert step["fen"] == replay.fen()
    assert "e8" in steps[-1]["blast"]
    assert told["lines"][0]["outcome"] == "Black's king explodes"
    assert told["lines"][0]["idea"] == "Loses to Nxf7, which explodes the king"
    assert told["verdict"]["text"] == "White wins by force in 2"
    json.dumps(told)


def test_quiet_first_move_reports_what_it_prepares():
    board = board_after()
    told = insight.describe_line(board.fen(), line(board, "Nf3", "a6", "Ng5")["pv_uci"])
    assert told["idea"] == "Prepares Ng5, which threatens Nxf7, exploding the king"


def test_only_move_needs_a_real_gap():
    board = board_after("Nf3", "a6", "Ng5")
    def kinds(second):
        return [i.kind for i in insight.position_ideas(
            board, [line(board, "f6", win=50.0), line(board, "h6", win=second)])]
    assert "only" in kinds(20.0)
    assert "only" not in kinds(45.0)


def test_a_truncated_or_illegal_variation_stops_cleanly():
    assert len(insight.describe_line(START, ["g1f3", "e2e4", "zzzz"])["steps"]) == 1


@pytest.mark.parametrize("fen", [
    START,
    "8/8/8/3kK3/8/8/7P/8 w - - 0 1",                           # touching kings
    "rnbqkbnr/pp1p2pp/4pp2/7Q/8/4P3/PPPP1PPP/RNB1KB1R b KQkq - 1 5",  # in check
    "k7/8/8/3pP3/8/8/8/K7 w - d6 0 2",                         # en passant
])
def test_every_legal_move_can_be_described(fen):
    board = chess.variant.AtomicBoard(fen)
    before = board.fen()
    insight.position_ideas(board, [])
    for move in list(board.legal_moves):
        text = insight.describe_move(board, move).text
        assert "  " not in text and not text.endswith((",", "for ", "."))
    assert board.fen() == before


def test_the_endpoint_lengthens_short_lines_and_carries_the_state(tmp_path, monkeypatch):
    calls = []

    def fake(db, fen, *, nodes, multipv):
        board = chess.variant.AtomicBoard(fen)
        calls.append(nodes)
        uci = next(iter(board.legal_moves)).uci()
        return [analysis.Line(uci=uci, cp=10, mate=None, depth=5, pv=[uci])]

    monkeypatch.setattr(analysis, "evaluate_now", fake)
    with store.open_db(tmp_path / "t.sqlite") as db:
        api = server.Api()
        short = api.insight(db, {"fen": START})
        long = api.insight(db, {"fen": START, "extend": True})
    assert len(short["lines"][0]["steps"]) == 1
    assert len(long["lines"][0]["steps"]) == 4      # one, plus three searches
    assert short["state"]["legal"]["e2"]
    assert calls.count(server.EXTEND_NODES) == 3
