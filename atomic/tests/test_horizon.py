"""Checks for the strength tools that need no engine."""

import chess.engine
import chess.variant

from lab import duel, horizon


def features(fen, attacker):
    return dict(zip(horizon.FEATURES, horizon.blast_features(chess.variant.AtomicBoard(fen), attacker)))


def test_quiet_move_that_creates_a_blast_threat_is_counted():
    # Black king h8, pawn h7. Only Ra1-a7 newly attacks h7: the e1 king blocks Ra1-h1.
    f = features("7k/7p/8/8/8/8/8/R3K3 w - - 0 1", True)
    assert f["fuses"] == 1 and f["lit"] == 0
    assert f["soon"] == 1


def test_lit_fuse():
    f = features("7k/7p/8/8/8/8/8/4K2R w - - 0 1", True)
    assert f["lit"] == 1


def test_fuse_next_to_own_king_does_not_count():
    # Capturing h7 would explode White's king on g6 too, which is illegal.
    assert features("7k/7p/6K1/8/8/8/8/7R w - - 0 1", True)["fuses"] == 0


def test_win_pct_is_monotonic_and_pins_mates():
    cp, mate = chess.engine.Cp, chess.engine.Mate
    assert horizon.win_pct(mate(3)) == 100 and horizon.win_pct(mate(-3)) == 0
    assert horizon.win_pct(cp(0)) == 50
    assert horizon.win_pct(cp(-100)) < 50 < horizon.win_pct(cp(100)) < horizon.win_pct(cp(200))


def test_elo():
    assert duel.elo(0.5) == 0
    assert round(duel.elo(0.75)) == 191
