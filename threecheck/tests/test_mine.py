"""Miner logic, without the network.

The mining run itself is a long, rate-limited crawl. These tests cover the
decisions that decide corpus quality: the win% curve, theme detection, and the
terminal/ordinary balance in `select`.
"""

from __future__ import annotations

import chess
import chess.variant

from threecheck.trainer import mine


def test_win_percent_midpoint_and_bounds() -> None:
    assert mine.win_percent(0) == 50.0
    assert mine.win_percent(10_000) == 100.0
    assert mine.win_percent(-10_000) == 0.0
    assert mine.win_percent(200) > 50.0


def test_phase_of_startpos_is_opening() -> None:
    board = chess.variant.ThreeCheckBoard()
    assert mine.phase_of(board, 2) == "opening"


def test_third_check_is_detected_as_terminal_theme() -> None:
    board = chess.variant.ThreeCheckBoard("7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1")
    move = chess.Move.from_uci("g2h1")
    themes = mine.themes_of(
        board, move, ply=20, win_before=100.0, gives_check=True, mate=False
    )
    assert "third-check" in themes
    assert "counter-management" not in themes  # only two checks left


def _candidate(identifier: str, themes: list[str], gap: float) -> mine.Candidate:
    # Unique piece placement so `select`'s position dedup does not throw most
    # of the fixture away before the balance check.
    code = int(identifier[1:]) + (0 if identifier[0] == "t" else 100)
    files = "abcdefgh"
    fen = (
        f"7k/8/{files[code % 8]}7/{files[(code // 8) % 8]}6/8/"
        f"{files[(code // 64) % 8]}6/6Q1/K7 w - - 1+3 0 1"
    )
    return mine.Candidate(
        fen=fen,
        solver="white",
        solution=["g2h1"],
        solution_san=["Qh1+"],
        themes=themes,
        phase="middlegame",
        motive="win",
        win_before=90.0,
        win_second=90.0 - gap,
        gap=gap,
        ply=20,
        game_id=identifier,
        players="a vs b",
    )


def test_select_reserves_room_for_ordinary_checks() -> None:
    candidates = [
        *[_candidate(f"t{i}", ["third-check", "mate"], 50 - i) for i in range(40)],
        *[_candidate(f"o{i}", ["check", "forcing-checks"], 10 - i / 10) for i in range(40)],
    ]
    chosen = mine.select(candidates, 20)
    terminal = [c for c in chosen if "third-check" in c.themes]
    ordinary = [c for c in chosen if "third-check" not in c.themes]
    assert len(chosen) <= 20
    assert ordinary, "the ordinary-check budget disappeared"
    assert len(terminal) <= max(6, int(20 * 0.4))
