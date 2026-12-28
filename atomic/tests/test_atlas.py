"""The hotspot atlas and the net-concept helpers, on small made-up data.

Run: python -m pytest atomic/tests/test_atlas.py -q   (from the repo root)
"""

from __future__ import annotations

import sys
from pathlib import Path

import chess
import chess.variant
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import atlas, netconcepts, server  # noqa: E402

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def test_cells_look_the_same_from_both_sides():
    white = chess.variant.AtomicBoard(START)
    black = chess.variant.AtomicBoard(START.replace(" w ", " b "))
    # Kings on e8 and e1: Nf3 and Nf6 are mirror images.
    assert atlas.cell_of(white, chess.Move.from_uci("g1f3")) == ("knight", 1, -5)
    assert atlas.cell_of(black, chess.Move.from_uci("g8f6")) == ("knight", 1, -5)


def test_expected_counts_sum_to_the_number_of_positions():
    rows = [(START, "g1f3", "e2e4", 7.0, True, "game", 0, 12.0)]
    table = atlas.tally(rows)
    assert sum(v[2] + v[3] for v in table.values()) == pytest.approx(1.0)
    best = next(v for v in table.values() if v[0] + v[1])
    assert best[4:] == [1, 0, 7.0, 0, 0, 0]
    assert atlas.merge([table, table]).keys() == table.keys()


def test_the_only_check_still_counts_as_a_chance():
    # One check on the board: no choice of square, but a chance all the same.
    fen = "4k3/8/8/8/8/8/8/R3K3 w - - 0 1"
    table = atlas.tally([(fen, "a1a8", "a1a2", 40.0, True, "game", 9, 40.0)])
    assert sum(v[4] for v in table.values()) == 1
    assert sum(v[0] + v[1] for v in table.values()) == 0


def test_a_near_tie_is_not_a_missed_chance():
    # The second-best move is nearly as good, so not finding the first is no miss.
    table = atlas.tally([(START, "g1f3", "e2e4", 1.0, True, "game", 0, 1.5)])
    assert sum(v[4] for v in table.values()) == 0


def test_a_cell_everyone_misses_is_not_your_weakness():
    assert atlas.worse_than(20, 100, 20, 100) > 0.4
    assert atlas.worse_than(20, 100, 60, 100) < 0.001


def test_many_looks_do_not_make_a_weakness():
    rng = np.random.default_rng(1)
    luck = [atlas.flag_false_alarms(list(rng.random(137))) for _ in range(200)]
    assert np.mean([any(run) for run in luck]) < 0.2
    assert atlas.flag_false_alarms([1e-6, 0.5, 0.9]) == [True, False, False]


def test_one_half_of_the_games_cannot_make_a_cell_reliable():
    assert not atlas.summarise([90, 2, 20, 20, *[0] * 6])["reliable"]
    assert atlas.summarise([60, 55, 20, 20, *[0] * 6])["reliable"]
    assert not atlas.summarise([3, 3, 1, 1, *[0] * 6])["reliable"]
    assert atlas.summarise([2, 3, 30, 30, *[0] * 6])["reliable"]      # avoided


def test_replication_sees_noise_as_noise():
    rng = np.random.default_rng(0)
    noise = {("opening", "bare", "quiet", "pawn", i, 0):
             [*rng.poisson(30, 2).tolist(), 30.0, 30.0, *[0] * 6] for i in range(300)}
    assert abs(atlas.replication(noise, "quiet")["r"]) < 0.2


def test_unknown_filters_are_refused():
    with pytest.raises(ValueError):
        atlas.view({"cells": []}, kind="sideways")


def test_the_page_is_told_when_nothing_is_built(tmp_path, monkeypatch):
    monkeypatch.setattr(atlas, "load", lambda: None)
    monkeypatch.setattr(netconcepts, "load", lambda: None)
    assert server.Api.atlas({}) == {"built": False}
    assert server.Api.concepts() == {"built": False}


def test_input_names_match_their_columns():
    board = chess.variant.AtomicBoard("4k3/8/8/3n4/8/8/8/K6R b - - 0 1")
    row = netconcepts._simple_inputs([board], [chess.BLACK])[0]
    names = {netconcepts._input_name(int(i)) for i in np.flatnonzero(row)}
    # Black's view turns the board over: d5 is d4, e8 is e1.
    assert {"own knight on d4", "own king on e1", "enemy king on a8",
            "enemy rook on h8", "no own queen on the board"} <= names


def test_topk_keeps_only_the_strongest_features():
    sae = {"centre": np.zeros(4), "scale": 1.0, "encoder": np.eye(4),
           "decoder": np.eye(4), "offset": np.zeros(4), "active": 2}
    code = netconcepts.encode(sae, np.array([[4.0, 3.0, 2.0, -5.0]]))
    assert code.tolist() == [[4.0, 3.0, 0.0, 0.0]]
    assert netconcepts.decode(sae, code).tolist() == [[4.0, 3.0, 0.0, 0.0]]


def test_the_autoencoder_recovers_planted_features_across_seeds():
    pytest.importorskip("torch")
    rng = np.random.default_rng(0)
    truth = rng.normal(size=(12, 32))
    truth /= np.linalg.norm(truth, axis=1, keepdims=True)
    on = (rng.random((6000, 12)) < 0.15) * rng.uniform(5, 10, (6000, 12))
    x = (on @ truth).astype(np.float32)
    a, b = (netconcepts.train_sae(x, seed, latents=24, active=3, steps=500) for seed in (0, 1))
    assert (netconcepts.matches(truth, a["decoder"]) > 0.9).mean() > 0.7
    # Real features come back under another seed.
    found = a["decoder"][(a["decoder"] @ truth.T).max(1) > 0.9]
    assert (netconcepts.matches(found, b["decoder"]) > netconcepts.SAME).mean() > 0.7
