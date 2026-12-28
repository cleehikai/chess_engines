"""The NumPy net against the engine's own `eval` table.

Run: python -m pytest atomic/tests/test_fsfnet.py -q   (from the repo root)
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import chess
import chess.variant
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab import config  # noqa: E402
from trainer import fsfnet  # noqa: E402

needs_net = pytest.mark.skipif(not config.FSF_NNUE.exists(), reason="atomic net not fetched")

FENS = [
    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
    "rnbqkb1r/pppp1ppp/4pn2/6N1/8/8/PPPPPPPP/RNBQKB1R w KQkq - 0 3",
    "rn2kbnr/pp4pp/2p1p3/3p4/7q/2NBPPP1/PPPP3P/R1BQK2R b KQkq - 0 8",
    "r5k1/pp4pp/2p5/8/1b3P1P/2N5/PPP5/R3K2R w KQ - 0 19",
    "5rk1/3r3p/3P4/ppP3p1/8/N7/PP5P/R3R2K b - - 0 25",
    "8/5k2/8/3p4/8/2K5/4P3/8 w - - 0 1",
]


@needs_net
@pytest.mark.skipif(not config.FSF_EXE.exists(), reason="engine not fetched")
def test_matches_the_engine_eval_table():
    script = (
        "uci\nsetoption name UCI_Variant value atomic\n"
        f"setoption name EvalFile value {config.FSF_NNUE}\n"
        "setoption name Use NNUE value true\n"
        + "".join(f"position fen {fen}\neval\n" for fen in FENS) + "quit\n"
    )
    out = subprocess.run(
        [str(config.FSF_EXE)], input=script, capture_output=True, text=True, timeout=60
    ).stdout
    rows = re.findall(
        r"\|\s*\d\s*\|\s*[+-]?\s*[\d.]+\s*\|\s*[+-]?\s*[\d.]+\s*\|"
        r"\s*([+-]?)\s*([\d.]+)\s*\|\s*<--", out,
    )
    assert len(rows) == len(FENS)
    engine = np.array([float(sign + value) for sign, value in rows])
    ours = fsfnet.load().evaluate([chess.variant.AtomicBoard(f) for f in FENS])
    assert np.abs(engine - ours).max() < 0.02


@needs_net
def test_score_moves_knows_a_finished_game():
    # Rxe7 blows up the king on e8.
    board = chess.variant.AtomicBoard("4k3/4p3/8/8/8/8/8/K3R3 w - - 0 1")
    moves = [chess.Move.from_uci("e1e7"), chess.Move.from_uci("e1e2")]
    won, quiet = fsfnet.score_moves(board, moves)
    assert won == fsfnet.WON
    assert abs(quiet) < fsfnet.WON


def test_rejects_a_file_that_is_not_the_net(tmp_path):
    bad = tmp_path / "x.nnue"
    bad.write_bytes(b"\0" * 64)
    with pytest.raises(ValueError, match="not an atomic"):
        fsfnet.Net(bad)
