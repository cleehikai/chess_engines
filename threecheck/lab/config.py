"""Paths and shared constants for the 3-Check lab."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # .../chess/threecheck
BIN = ROOT / "bin"
DATA = ROOT / "data"
RESULTS = ROOT / "results"
DOCS = ROOT / "docs"

# The same Fairy-Stockfish binary the atomic lab uses; it supports every
# variant this project cares about, selected with `UCI_Variant`.
FSF_EXE = Path(os.environ.get("THREECHECK_FSF", BIN / "fairy-stockfish.exe"))
FSF_NNUE = Path(os.environ.get("THREECHECK_FSF_NNUE", DATA / "3check.nnue"))

# Puzzle/progress storage for the 3-check trainer lives next to the data it
# describes, but progress for both variants is collected by the root hub.
PUZZLES = DATA / "puzzles.json"

#: Difficulty levels offered by the shared UI. The node budgets are the same as
#: the atomic hub's, so the toggle does not change the meaning of "Casual".
LEVELS = (
    ("Casual", 2_000),
    ("Club", 16_000),
    ("Strong", 64_000),
    ("Full strength", 1_024_000),
)

for _d in (BIN, DATA, RESULTS):
    _d.mkdir(parents=True, exist_ok=True)
