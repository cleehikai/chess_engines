"""Subgroup and sequence mining tests on synthetic rows.

Run: python -m pytest atomic/tests/test_mining.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trainer import mining, winrate  # noqa: E402


def _mk(
    gid: str,
    ply: int,
    created: int,
    *,
    san: str = "a3",
    loss: float = 0.0,
    fuse_before: int = 0,
    fuse_after: int | None = None,
    latent: int = 0,
    intruders: int = 0,
    intruders_after: int | None = None,
    material: float = 0.0,
    see: float = 0.0,
    delta_fuse: int = 0,
    phase: str = "middlegame",
    speed: str = "blitz",
    rating: int = 1600,
) -> dict:
    """One synthetic row shaped like `diagnose.load_rows` output."""
    judgement = winrate.classify(loss)
    after_fuse = fuse_before if fuse_after is None else fuse_after
    after_intruders = intruders if intruders_after is None else intruders_after
    before = {
        "phase": phase,
        "fuse_units": fuse_before,
        "latent_fuses": latent,
        "intruders": intruders,
        "material": material,
        "king_distance": 4,
    }
    played = {
        **before,
        "fuse_units": after_fuse,
        "intruders": after_intruders,
    }
    payload = {
        "before": before,
        "played": played,
        "best": dict(before),
        "delta": {"fuse_units": delta_fuse},
    }
    return {
        "game_id": gid,
        "gid": gid,
        "ply": ply,
        "san": san,
        "mover": "white",
        "my_color": "white",
        "loss": loss,
        "judgement": judgement,
        "created_at": created,
        "speed": speed,
        "white_rating": rating,
        "black_rating": rating,
        "fuse_before": fuse_before,
        "fuse_after": after_fuse,
        "latent_before": latent,
        "intruders": intruders,
        "material_before": material,
        "blast_see_played": see,
        "concepts_json": json.dumps(payload),
        "nodes": 1_000_000,
    }


def _planted_seed() -> list[dict]:
    """30 planted rows in the older games, a 10% null baseline behind them.

    24 of the 30 rows with both conditions are mistakes (80%); 6 null errors
    make the whole sample 30 / 300 = 10% before the rule is applied.
    """
    rows: list[dict] = []
    for game in range(10):
        gid = f"p{game:02d}"
        created = 1000 + game
        rows.append(_mk(gid, 0, created, san="exd5"))
        rows.append(_mk(gid, 1, created, san="dxc6"))
        for slot in range(3):
            rank = game * 3 + slot
            rows.append(
                _mk(
                    gid,
                    2 + slot,
                    created,
                    san="a3",
                    loss=25.0 if rank < 24 else 0.0,
                    fuse_before=1,
                    latent=1,
                )
            )
        for slot in range(5):
            rows.append(_mk(gid, 5 + slot, created, san="a3"))

    for game in range(20):
        gid = f"n{game:02d}"
        created = 2000 + game
        for slot in range(10):
            loss = 25.0 if game < 6 and slot == 0 else 0.0
            rows.append(_mk(gid, slot, created, san="a3", loss=loss))
    return rows


def _both_seed() -> list[dict]:
    """The same rule planted in old and new games; it must survive held-out."""
    rows: list[dict] = []
    planted_games = set(range(14, 20))  # 2 train games + the 4 newest (test)
    planted_rank = 0
    for game in range(20):
        gid = f"b{game:02d}"
        created = 100 + game
        rows.append(_mk(gid, 0, created, san="exd5"))
        rows.append(_mk(gid, 1, created, san="dxc6"))
        if game in planted_games:
            for slot in range(5):
                loss = 25.0 if planted_rank < 24 else 0.0
                planted_rank += 1
                rows.append(
                    _mk(
                        gid,
                        2 + slot,
                        created,
                        san="a3",
                        loss=loss,
                        fuse_before=1,
                        latent=1,
                    )
                )
            start = 7
        else:
            start = 2
        for slot in range(start, 20):
            rows.append(_mk(gid, slot, created, san="a3"))

    # 34 null mistakes: 30 in train, 4 in the test games (one each).
    null_budget = {"train": 30, "test": 4}
    for row in rows:
        if row["fuse_before"] or row["san"] != "a3":
            continue
        split = "test" if int(row["gid"][1:]) >= 16 else "train"
        if null_budget[split] > 0:
            row["loss"] = 25.0
            row["judgement"] = "mistake"
            null_budget[split] -= 1
    return rows


def _sequence_seed(games: int = 20, blocks: int = 5) -> list[dict]:
    """Each game repeats quiet, quiet, fuse+, mistake, then a capture tail."""
    rows: list[dict] = []
    for game in range(games):
        gid = f"s{game:02d}"
        created = 100 + game
        ply = 0
        for _block in range(blocks):
            rows.append(_mk(gid, ply, created, san="a3"))
            rows.append(_mk(gid, ply + 1, created, san="a3"))
            rows.append(
                _mk(
                    gid,
                    ply + 2,
                    created,
                    san="Nf3",
                    fuse_before=0,
                    fuse_after=1,
                )
            )
            rows.append(_mk(gid, ply + 3, created, san="a3", loss=25.0))
            for tail in range(4):
                rows.append(_mk(gid, ply + 4 + tail, created, san="exd5"))
            ply += 8
    return rows


def _subgroup_match(rules, required):
    required = set(required)
    return [rule for rule in rules if set(rule.conditions) >= required]


# -- 1. planted subgroup ---------------------------------------------------


def test_planted_subgroup_is_found_with_high_lift():
    rows = _planted_seed()
    assert len(rows) == 300
    rules = mining.mine_subgroups(rows)
    matches = _subgroup_match(rules, {"fuse_before>0", "my_captures>=2"})
    assert matches, "the planted conjunction was not mined"
    best = matches[0]
    assert best.support >= mining.MIN_SUPPORT
    assert best.support == 30
    assert best.lift > 2.0
    assert best.confidence > 2.0 * best.base_rate
    assert best.example is not None


# -- 2. held-out validation ------------------------------------------------


def test_rule_only_in_train_is_marked_overfit():
    rows = _planted_seed()
    rules = mining.mine_subgroups(rows)
    matches = _subgroup_match(rules, {"fuse_before>0", "my_captures>=2"})
    assert matches
    best = matches[0]
    assert best.has_heldout is True
    assert best.test_support < mining.MIN_SUPPORT
    assert best.overfit is True


def test_rule_that_holds_in_both_splits_is_kept():
    rows = _both_seed()
    rules = mining.mine_subgroups(rows)
    matches = _subgroup_match(rules, {"fuse_before>0", "my_captures>=2"})
    assert matches
    best = matches[0]
    assert best.has_heldout is True
    assert best.test_support >= mining.MIN_SUPPORT
    assert best.test_lift >= mining.MIN_LIFT
    assert best.overfit is False


# -- 3. planted sequence ---------------------------------------------------


def test_planted_sequence_is_found_with_high_lift():
    rows = _sequence_seed()
    rules = mining.mine_sequences(rows)
    assert rules
    match = [rule for rule in rules if rule.pattern == ("quiet", "quiet", "fuse+")]
    assert match, "the planted sequence was not mined"
    best = match[0]
    assert best.support >= mining.MIN_SUPPORT
    assert best.lift > 2.0
    assert best.confidence > 2.0 * best.base_rate


# -- 4. no data ------------------------------------------------------------


def test_empty_rows_return_empty_lists_and_a_report_that_says_so():
    assert mining.mine_subgroups([]) == []
    assert mining.mine_sequences([]) == []
    report = mining.render_report([], [], [])
    assert "No judged moves" in report
    assert "Nothing was mined" in report


# -- 5. determinism --------------------------------------------------------


def test_mining_is_deterministic():
    rows = _planted_seed()
    first = mining.mine_subgroups(rows)
    second = mining.mine_subgroups(rows)
    assert [rule.conditions for rule in first] == [
        rule.conditions for rule in second
    ]
    assert [rule.example for rule in first] == [rule.example for rule in second]

    sequence_rows = _sequence_seed()
    first_seq = mining.mine_sequences(sequence_rows)
    second_seq = mining.mine_sequences(sequence_rows)
    assert [rule.pattern for rule in first_seq] == [
        rule.pattern for rule in second_seq
    ]


# -- report ----------------------------------------------------------------


def test_report_has_headline_tables_and_caveats():
    rows = _planted_seed()
    subgroups = mining.mine_subgroups(rows)
    sequences = mining.mine_sequences(rows)
    report = mining.render_report(subgroups, sequences, rows)
    assert "300 moves" in report
    assert "10.0% base error rate" in report
    assert "## Subgroup rules" in report
    assert "## Sequence rules" in report
    assert "## How to read this" in report
    assert "## What this does not prove" in report
    assert "Association is not causation" in report
