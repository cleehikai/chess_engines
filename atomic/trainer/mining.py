"""Find interpretable conjunctions and error trajectories in judged moves.

Exact-FEN clustering is too sparse and SAN-at-ply is too specific. This module
mines two coarser objects instead, both from the cached analysis only:

* **subgroups** — conjunctions of a small, fixed vocabulary of interpretable
  conditions (phase, ply band, fuse state, material band, castling, speed,
  opponent band, ...) that have a high mistake+ rate relative to the base rate;
* **sequences** — short (2–4 move) label patterns that precede a mistake+
  more often than chance, using the concept events from the research brief
  §7.2 (quiet/capture/check, fuse+/fuse-, material+/material-, castle, king,
  intruder+).

Everything is association, not causation. Both miners validate on held-out
games: games are ordered by ``created_at`` and the most recent 20% form the
test set. A rule that does not reproduce there is still reported but labelled
``overfit?`` rather than quietly dropped, because "this only happens in the
older half of your games" is itself a result.

Subgroup mining is deterministic beam search:

1. every single condition with support >= ``MIN_SUPPORT`` is a candidate;
2. the top ``BEAM`` by ``lift * log1p(support)`` are expanded with conditions
   they do not already contain, up to ``MAX_CONDITIONS``;
3. candidates are deduplicated by frozenset and kept if support, lift and the
   confidence margin all clear their thresholds.

The condition vocabulary is closed. No exact FEN, no SAN, and no unbounded
continuous threshold is ever mined: those describe one position, not a habit.
The one derived count is ``my_captures`` — how many captures you have already
played in the game, including this move — because it is the only capture count
the stored schema gives us without another engine pass. It is computed by
walking each game's rows in ply order and counting SAN containing ``x``.

Sequence tokens are multi-label: one move can be ``quiet`` *and* ``fuse+``.
A window is the up-to-four moves immediately before a reference move. Error
windows end at a mistake+; control windows are full four-move windows where
neither the reference move nor any move inside the window is a mistake+. That
last exclusion matters: without it every pattern that immediately precedes an
error would also be counted in the control window that contains the error,
and lift would be pinned near 1 by construction.

CLI::

    python -m trainer.mining --account cbub96326 \\
        --out atomic/overnight/reports/mining.md
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import diagnose, store, winrate

#: A conjunction must cover at least this many moves to be reported.
MIN_SUPPORT = 20

#: Beam width for subgroup search.
BEAM = 40

#: Longest conjunction considered. Three conditions is already a narrow slice
#: of ~13k moves; four would mostly find single games.
MAX_CONDITIONS = 3

#: Minimum lift for a subgroup rule, and the confidence margin over the base
#: rate (in win-rate percentage points) that keeps a rule from being a
#: technicality in a very common condition.
MIN_LIFT = 1.25
CONFIDENCE_MARGIN = 5.0

#: Minimum lift for a sequence pattern.
MIN_SEQUENCE_LIFT = 1.3

#: Share of games held back as the test set, most recent first.
TEST_FRACTION = 0.2

#: The test split is small (about 2.8k of 13.6k moves), so many real rules
#: have only a handful of held-out moves. Below this count the test verdict is
#: reported as ``low n`` rather than pretending the rule failed or passed.
MIN_TEST_SUPPORT = 10

#: Material bands are centred on this many centipawns.
MATERIAL_EDGE = diagnose.MATERIAL_EDGE

_SPEEDS = ("bullet", "blitz", "correspondence")
_PHASES = ("opening", "middlegame", "endgame")
_PLY_BANDS = ("0-9", "10-19", "20-29", "30-39", "40+")

#: Focal labels used for the "most common pattern per mechanism" summary.
_SEQUENCE_MECHANISMS = (
    "fuse+",
    "fuse-",
    "material+",
    "material-",
    "intruder+",
    "castle",
    "king",
    "capture",
    "check",
    "quiet",
)


def _condition_labels() -> dict[str, str]:
    out: dict[str, str] = {}
    for phase in _PHASES:
        out[f"phase={phase}"] = f"phase is {phase}"
    for band in _PLY_BANDS:
        out[f"ply_band={band}"] = f"ply {band}"
    out["fuse_before>0"] = "king ring already had a fuse"
    out["d_fuse>0"] = "move added a fuse the best move avoided"
    out["latent_before>0"] = "latent fuse already existed"
    out["intruders>0"] = "enemy intruder on my king ring"
    out["my_captures>=2"] = "I had already captured twice"
    for band in ("behind", "level", "ahead"):
        out[f"material_band={band}"] = f"material {band}"
    out["castled"] = "this move castled"
    out["kings_adjacent"] = "kings adjacent"
    for speed in _SPEEDS:
        out[f"speed={speed}"] = f"speed is {speed}"
    for band in ("<1400", "1400-1699", "1700-1999", "2000+"):
        out[f"opp_band={band}"] = f"opponent {band}"
    return out


CONDITION_LABELS = _condition_labels()


# -- row accessors ---------------------------------------------------------

_get = diagnose._get
_gid = diagnose._gid
_ply = diagnose._ply
_payload = diagnose._payload


def _before(row: Any) -> dict:
    value = _payload(row).get("before") or {}
    return value if isinstance(value, dict) else {}


def _played(row: Any) -> dict:
    value = _payload(row).get("played") or {}
    return value if isinstance(value, dict) else {}


def _san(row: Any) -> str:
    return str(_get(row, "san") or "")


def _is_error(row: Any) -> bool:
    """The target: stored judgement mistake or blunder.

    Falls back to the win% loss when a caller supplies rows without a
    judgement, so the miners also work on hand-built test rows.
    """
    judgement = _get(row, "judgement")
    if judgement is not None:
        return str(judgement) in ("mistake", "blunder")
    return float(_get(row, "loss") or 0.0) >= winrate.MISTAKE


def _ply_band(ply: int) -> str:
    if ply < 10:
        return "0-9"
    if ply < 20:
        return "10-19"
    if ply < 30:
        return "20-29"
    if ply < 40:
        return "30-39"
    return "40+"


def _material_band(material: float) -> str:
    if material < -MATERIAL_EDGE:
        return "behind"
    if material > MATERIAL_EDGE:
        return "ahead"
    return "level"


def _opp_band(rating: int) -> str:
    if rating < 1400:
        return "<1400"
    if rating < 1700:
        return "1400-1699"
    if rating < 2000:
        return "1700-1999"
    return "2000+"


def _capture_counts(rows: Sequence[Any]) -> dict[tuple[str, int], int]:
    """Cumulative captures you had played, including the current move."""
    counts: dict[tuple[str, int], int] = {}
    per_game: dict[str, int] = {}
    for row in sorted(rows, key=lambda item: (_gid(item), _ply(item))):
        game = _gid(row)
        played = per_game.get(game, 0)
        if "x" in _san(row):
            played += 1
        per_game[game] = played
        counts[(game, _ply(row))] = played
    return counts


def row_conditions(
    row: Any, captures: dict[tuple[str, int], int] | None = None
) -> frozenset[str]:
    """The closed-vocabulary conditions this row satisfies."""
    out: set[str] = set()

    phase = diagnose._phase(row)
    if phase in _PHASES:
        out.add(f"phase={phase}")
    out.add(f"ply_band={_ply_band(_ply(row))}")

    fuse_before = diagnose._fuse_before(row)
    if fuse_before is not None and fuse_before > 0:
        out.add("fuse_before>0")

    delta_fuse = diagnose._delta_fuse(row)
    if delta_fuse is not None and delta_fuse > 0:
        out.add("d_fuse>0")

    latent = _get(row, "latent_before")
    if latent is None:
        latent = _before(row).get("latent_fuses")
    if latent is not None and int(latent) > 0:
        out.add("latent_before>0")

    intruders = _get(row, "intruders")
    if intruders is None:
        intruders = _before(row).get("intruders")
    if intruders is not None and int(intruders) > 0:
        out.add("intruders>0")

    if captures is not None:
        if captures.get((_gid(row), _ply(row)), 0) >= 2:
            out.add("my_captures>=2")

    material = diagnose._material_before(row)
    if material is not None:
        out.add(f"material_band={_material_band(material)}")

    if _san(row).startswith("O-O"):
        out.add("castled")

    king_distance = _before(row).get("king_distance")
    if king_distance is not None and int(king_distance) == 0:
        out.add("kings_adjacent")

    speed = str(_get(row, "speed") or "")
    if speed in _SPEEDS:
        out.add(f"speed={speed}")

    rating = diagnose._opponent_rating(row)
    if rating is not None:
        out.add(f"opp_band={_opp_band(rating)}")

    return frozenset(out)


# -- held-out split --------------------------------------------------------


def _split_games(rows: Sequence[Any]) -> tuple[set[str], int]:
    """Game ids in the most recent ``TEST_FRACTION`` of games."""
    created: dict[str, float] = {}
    for row in rows:
        game = _gid(row)
        stamp = _get(row, "created_at")
        created.setdefault(game, float(stamp) if stamp is not None else 0.0)
    ordered = sorted(created, key=lambda game: (created[game], game))
    count = len(ordered)
    if count < 2:
        return set(), 0
    n_test = max(1, int(count * TEST_FRACTION))
    n_test = min(n_test, count - 1)
    return set(ordered[-n_test:]), n_test


# -- subgroup metrics ------------------------------------------------------


@dataclass(frozen=True)
class _Metrics:
    support: int
    errors: int
    lost: float
    confidence: float
    base_rate: float
    lift: float

    @property
    def score(self) -> float:
        return self.lift * math.log1p(self.support)


def _measure(
    indices: Iterable[int],
    errors: Sequence[bool],
    losses: Sequence[float],
    base_rate: float,
) -> _Metrics:
    support = 0
    errs = 0
    lost = 0.0
    for index in indices:
        support += 1
        lost += losses[index]
        if errors[index]:
            errs += 1
    confidence = 100.0 * errs / support if support else 0.0
    lift = confidence / base_rate if base_rate else 0.0
    return _Metrics(support, errs, lost, confidence, base_rate, lift)


def _row_loss(row: Any) -> float:
    return float(_get(row, "loss") or 0.0)


def _example_of(
    indices: Iterable[int], rows: Sequence[Any], losses: Sequence[float]
) -> tuple[str, int] | None:
    best: int | None = None
    for index in indices:
        if best is None:
            best = index
            continue
        if (losses[index], _gid(rows[index]), _ply(rows[index])) > (
            losses[best],
            _gid(rows[best]),
            _ply(rows[best]),
        ):
            best = index
    if best is None:
        return None
    return (_gid(rows[best]), _ply(rows[best]))


@dataclass(frozen=True)
class Rule:
    """One interpretable conjunction, measured over all and split data."""

    conditions: tuple[str, ...]
    label: str
    support: int
    errors: int
    confidence: float
    base_rate: float
    lift: float
    lost: float
    share: float
    avg_loss: float
    train_support: int
    train_errors: int
    train_confidence: float
    train_base_rate: float
    train_lift: float
    train_lost: float
    train_share: float
    test_support: int
    test_errors: int
    test_confidence: float
    test_base_rate: float
    test_lift: float
    test_lost: float
    test_share: float
    overfit: bool
    has_heldout: bool
    example: tuple[str, int] | None

    def describe(self) -> str:
        text = " AND ".join(self.conditions)
        return f"{text} (overfit?)" if self.overfit else text


def _share(lost: float, total: float) -> float:
    return 100.0 * lost / total if total else 0.0


def _rule(
    key: frozenset[str],
    overall: _Metrics,
    train: _Metrics,
    test: _Metrics,
    total_lost: float,
    train_total_lost: float,
    test_total_lost: float,
    example: tuple[str, int] | None,
    overfit: bool,
    has_heldout: bool,
) -> Rule:
    conditions = tuple(sorted(key))
    return Rule(
        conditions=conditions,
        label=" AND ".join(CONDITION_LABELS.get(c, c) for c in conditions),
        support=overall.support,
        errors=overall.errors,
        confidence=overall.confidence,
        base_rate=overall.base_rate,
        lift=overall.lift,
        lost=overall.lost,
        share=_share(overall.lost, total_lost),
        avg_loss=overall.lost / overall.errors if overall.errors else 0.0,
        train_support=train.support,
        train_errors=train.errors,
        train_confidence=train.confidence,
        train_base_rate=train.base_rate,
        train_lift=train.lift,
        train_lost=train.lost,
        train_share=_share(train.lost, train_total_lost),
        test_support=test.support,
        test_errors=test.errors,
        test_confidence=test.confidence,
        test_base_rate=test.base_rate,
        test_lift=test.lift,
        test_lost=test.lost,
        test_share=_share(test.lost, test_total_lost),
        overfit=overfit,
        has_heldout=has_heldout,
        example=example,
    )


def _passes(metrics: _Metrics, min_support: int) -> bool:
    return (
        metrics.support >= min_support
        and metrics.lift >= MIN_LIFT
        and metrics.confidence >= metrics.base_rate + CONFIDENCE_MARGIN
    )


def _subgroup_overfit(test: _Metrics, has_heldout: bool) -> bool:
    """Whether a rule that looked good overall fails on the test split.

    ``test.support == 0`` means the rule only exists in train, which is the
    case the report calls out. Between 1 and ``MIN_TEST_SUPPORT`` moves the
    held-out verdict is not decidable, so it is reported as ``low n`` and not
    as overfit.
    """
    if not has_heldout:
        return False
    if test.support == 0:
        return True
    if test.support < MIN_TEST_SUPPORT:
        return False
    return not _passes(test, MIN_TEST_SUPPORT)


def _sequence_overfit(test_support: int, test_lift: float, has_heldout: bool) -> bool:
    if not has_heldout:
        return False
    if test_support == 0:
        return True
    if test_support < MIN_TEST_SUPPORT:
        return False
    return test_lift < MIN_SEQUENCE_LIFT


def mine_subgroups(
    rows: Iterable[Any],
    *,
    min_support: int = MIN_SUPPORT,
    beam: int = BEAM,
) -> list[Rule]:
    """Deterministic beam search over interpretable conjunctions."""
    rows = list(rows)
    if not rows:
        return []

    errors = [_is_error(row) for row in rows]
    losses = [_row_loss(row) for row in rows]
    total = len(rows)
    total_errors = sum(1 for flag in errors if flag)
    overall_base = 100.0 * total_errors / total
    total_lost = sum(losses)

    test_games, _n_test = _split_games(rows)
    has_heldout = bool(test_games)
    train_indices = {i for i, row in enumerate(rows) if _gid(row) not in test_games}
    test_indices = {i for i, row in enumerate(rows) if _gid(row) in test_games}
    train_base = (
        100.0 * sum(1 for i in train_indices if errors[i]) / len(train_indices)
        if train_indices
        else 0.0
    )
    test_base = (
        100.0 * sum(1 for i in test_indices if errors[i]) / len(test_indices)
        if test_indices
        else 0.0
    )
    train_total_lost = sum(losses[i] for i in train_indices)
    test_total_lost = sum(losses[i] for i in test_indices)

    captures = _capture_counts(rows)
    condition_sets = [row_conditions(row, captures) for row in rows]

    members: dict[str, set[int]] = {}
    for index, conditions in enumerate(condition_sets):
        for condition in conditions:
            members.setdefault(condition, set()).add(index)
    if not members:
        return []

    def evaluate(key: frozenset[str]) -> _Metrics:
        indices = set.intersection(*(members[c] for c in key))
        return _measure(indices, errors, losses, overall_base)

    def sort_key(item: tuple[frozenset[str], _Metrics]) -> tuple:
        key, metrics = item
        return (-metrics.score, -metrics.support, tuple(sorted(key)))

    seen: set[frozenset[str]] = set()
    evaluated: dict[frozenset[str], _Metrics] = {}
    singles: list[tuple[frozenset[str], _Metrics]] = []
    for condition in sorted(members):
        key = frozenset((condition,))
        seen.add(key)
        metrics = evaluate(key)
        evaluated[key] = metrics
        if metrics.support >= min_support:
            singles.append((key, metrics))

    current = sorted(singles, key=sort_key)[:beam]
    for _depth in range(1, MAX_CONDITIONS):
        candidates: list[tuple[frozenset[str], _Metrics]] = []
        for key, _metrics in current:
            for condition in sorted(members):
                if condition in key:
                    continue
                expanded = key | {condition}
                if len(expanded) > MAX_CONDITIONS:
                    continue
                if expanded in seen:
                    continue
                seen.add(expanded)
                metrics = evaluate(expanded)
                evaluated[expanded] = metrics
                if metrics.support >= min_support:
                    candidates.append((expanded, metrics))
        current = sorted(candidates, key=sort_key)[:beam]
        if not current:
            break

    rules: list[Rule] = []
    for key, overall in evaluated.items():
        if not _passes(overall, min_support):
            continue
        indices = set.intersection(*(members[c] for c in key))
        train = _measure(indices & train_indices, errors, losses, train_base)
        test = _measure(indices & test_indices, errors, losses, test_base)
        overfit = _subgroup_overfit(test, has_heldout)
        rules.append(
            _rule(
                key,
                overall,
                train,
                test,
                total_lost,
                train_total_lost,
                test_total_lost,
                _example_of(indices, rows, losses),
                overfit,
                has_heldout,
            )
        )

    rules.sort(
        key=lambda rule: (
            -(rule.lift * math.log1p(rule.support)),
            -rule.support,
            rule.conditions,
        )
    )
    return rules


# -- sequence mining -------------------------------------------------------


def event_labels(row: Any) -> frozenset[str]:
    """The concept-event labels attached to one of your moves."""
    labels: set[str] = set()
    san = _san(row)

    if san.startswith("O-O"):
        labels.add("castle")
    elif san.startswith("K"):
        labels.add("king")

    fuse_before = diagnose._fuse_before(row)
    fuse_after = _get(row, "fuse_after")
    if fuse_after is None:
        fuse_after = _played(row).get("fuse_units")
    if fuse_before is not None and fuse_after is not None:
        if int(fuse_after) > int(fuse_before):
            labels.add("fuse+")
        elif int(fuse_after) < int(fuse_before):
            labels.add("fuse-")

    see = _get(row, "blast_see_played")
    if see is not None:
        if float(see) > 0:
            labels.add("material+")
        elif float(see) < 0:
            labels.add("material-")

    before_intruders = _get(row, "intruders")
    if before_intruders is None:
        before_intruders = _before(row).get("intruders")
    after_intruders = _played(row).get("intruders")
    if before_intruders is not None and after_intruders is not None:
        if int(after_intruders) > int(before_intruders):
            labels.add("intruder+")

    if "x" in san:
        labels.add("capture")
    elif san.endswith("+") or san.endswith("#"):
        labels.add("check")
    else:
        labels.add("quiet")
    return frozenset(labels)


@dataclass(frozen=True)
class SequenceRule:
    """One label pattern and its association with a following mistake+."""

    pattern: tuple[str, ...]
    label: str
    support: int
    errors: int
    confidence: float
    base_rate: float
    lift: float
    train_support: int
    train_errors: int
    train_confidence: float
    train_base_rate: float
    train_lift: float
    test_support: int
    test_errors: int
    test_confidence: float
    test_base_rate: float
    test_lift: float
    overfit: bool
    has_heldout: bool


def _subsequences(window: Sequence[frozenset[str]]) -> set[tuple[str, ...]]:
    """Every label tuple of length 2–4 occurring contiguously in a window."""
    found: set[tuple[str, ...]] = set()
    length = len(window)
    for size in (2, 3, 4):
        if size > length:
            continue
        for start in range(length - size + 1):
            segment = window[start : start + size]
            for combination in itertools.product(*segment):
                found.add(tuple(combination))
    return found


def _windows(
    sequence: Sequence[frozenset[str]],
    errors: Sequence[bool],
    split: str,
) -> list[tuple[Sequence[frozenset[str]], bool, str]]:
    """Error and control windows for one game.

    Error windows are the up-to-four moves before a mistake+. A control window
    is a full four-move window whose reference move *and* every move inside it
    is not a mistake+; this stops an error from being counted on both sides.
    """
    out: list[tuple[Sequence[frozenset[str]], bool, str]] = []
    count = len(sequence)
    for index in range(count):
        if errors[index]:
            window = sequence[max(0, index - 4) : index]
            if window:
                out.append((window, True, split))
    for index in range(4, count):
        if errors[index]:
            continue
        if any(errors[position] for position in range(index - 4, index)):
            continue
        out.append((sequence[index - 4 : index], False, split))
    return out


def mine_sequences(
    rows: Iterable[Any],
    *,
    min_support: int = MIN_SUPPORT,
) -> list[SequenceRule]:
    """Association of 2–4 move label patterns with a following mistake+."""
    rows = list(rows)
    if not rows:
        return []

    test_games, _n_test = _split_games(rows)
    has_heldout = bool(test_games)

    games: dict[str, list[Any]] = {}
    for row in rows:
        games.setdefault(_gid(row), []).append(row)

    windows: list[tuple[Sequence[frozenset[str]], bool, str]] = []
    for game, game_rows in games.items():
        game_rows.sort(key=_ply)
        sequence = [event_labels(row) for row in game_rows]
        errors = [_is_error(row) for row in game_rows]
        split = "test" if game in test_games else "train"
        windows.extend(_windows(sequence, errors, split))

    if not windows:
        return []

    totals = {"all": 0, "train": 0, "test": 0}
    error_totals = {"all": 0, "train": 0, "test": 0}
    # pattern -> [support, errors, train_support, train_errors,
    #             test_support, test_errors]
    counts: dict[tuple[str, ...], list[int]] = {}
    for window, is_error, split in windows:
        flag = 1 if is_error else 0
        totals["all"] += 1
        error_totals["all"] += flag
        totals[split] += 1
        error_totals[split] += flag
        for pattern in _subsequences(window):
            bucket = counts.get(pattern)
            if bucket is None:
                bucket = counts[pattern] = [0, 0, 0, 0, 0, 0]
            bucket[0] += 1
            bucket[1] += flag
            if split == "train":
                bucket[2] += 1
                bucket[3] += flag
            elif split == "test":
                bucket[4] += 1
                bucket[5] += flag

    base_rate = 100.0 * error_totals["all"] / totals["all"] if totals["all"] else 0.0
    train_base = (
        100.0 * error_totals["train"] / totals["train"] if totals["train"] else 0.0
    )
    test_base = (
        100.0 * error_totals["test"] / totals["test"] if totals["test"] else 0.0
    )

    rules: list[SequenceRule] = []
    for pattern, bucket in counts.items():
        support, errors = bucket[0], bucket[1]
        if support < min_support:
            continue
        confidence = 100.0 * errors / support
        lift = confidence / base_rate if base_rate else 0.0
        if lift < MIN_SEQUENCE_LIFT:
            continue
        train_support, train_errors = bucket[2], bucket[3]
        test_support, test_errors = bucket[4], bucket[5]
        train_confidence = (
            100.0 * train_errors / train_support if train_support else 0.0
        )
        train_lift = train_confidence / train_base if train_base else 0.0
        test_confidence = 100.0 * test_errors / test_support if test_support else 0.0
        test_lift = test_confidence / test_base if test_base else 0.0
        overfit = _sequence_overfit(test_support, test_lift, has_heldout)
        rules.append(
            SequenceRule(
                pattern=pattern,
                label=" → ".join(pattern),
                support=support,
                errors=errors,
                confidence=confidence,
                base_rate=base_rate,
                lift=lift,
                train_support=train_support,
                train_errors=train_errors,
                train_confidence=train_confidence,
                train_base_rate=train_base,
                train_lift=train_lift,
                test_support=test_support,
                test_errors=test_errors,
                test_confidence=test_confidence,
                test_base_rate=test_base,
                test_lift=test_lift,
                overfit=overfit,
                has_heldout=has_heldout,
            )
        )

    rules.sort(
        key=lambda rule: (
            -(rule.lift * math.log1p(rule.support)),
            -rule.support,
            rule.pattern,
        )
    )
    return rules


# -- report ----------------------------------------------------------------


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for values in rows:
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def _pct(value: float) -> str:
    return f"{value:.1f}%"


def _split_cell(support: int, confidence: float, lift: float) -> str:
    return f"{support} / {_pct(confidence)} / {lift:.2f}"


def _heldout_cell(has_heldout: bool, overfit: bool, test_support: int) -> str:
    if not has_heldout:
        return "-"
    if overfit:
        return "yes"
    if 0 < test_support < MIN_TEST_SUPPORT:
        return "low n"
    return "no"


def _example_cell(example: tuple[str, int] | None) -> str:
    if not example:
        return "-"
    return f"`{example[0]}` ply {example[1]}"


def _top_per_mechanism(sequences: Sequence[SequenceRule]) -> list[tuple[str, SequenceRule]]:
    out: list[tuple[str, SequenceRule]] = []
    for mechanism in _SEQUENCE_MECHANISMS:
        matching = [rule for rule in sequences if mechanism in rule.pattern]
        if matching:
            out.append((mechanism, max(matching, key=lambda rule: rule.support)))
    return out


def render_report(
    subgroups: Sequence[Rule],
    sequences: Sequence[SequenceRule],
    rows: Iterable[Any],
    *,
    top: int = 15,
) -> str:
    """Markdown report with the headline, both tables, and the caveats."""
    rows = list(rows)
    lines: list[str] = ["# Atomic subgroup and sequence mining", ""]

    if not rows:
        lines.append("No judged moves matched the requested account and filters.")
        lines.append("")
        lines.append("Nothing was mined: there is no data to mine.")
        return "\n".join(lines) + "\n"

    games = len({_gid(row) for row in rows if _gid(row)})
    moves = len(rows)
    mistakes = sum(1 for row in rows if _is_error(row))
    base_rate = 100.0 * mistakes / moves if moves else 0.0
    total_lost = sum(_row_loss(row) for row in rows)
    nodes = sorted({int(_get(row, "nodes") or 0) for row in rows if _get(row, "nodes")})
    provenance = (
        f"cached verdicts at {', '.join(f'{n:,}' for n in nodes)} nodes"
        if nodes
        else "node budget not recorded"
    )
    test_games, n_test = _split_games(rows)

    lines.append(
        f"**{games:,} games, {moves:,} moves, {mistakes:,} mistakes+ "
        f"({_pct(base_rate)} base error rate); {total_lost:,.0f} win% lost in "
        f"total** ({provenance})."
    )
    lines.append("")
    if n_test:
        test_moves = sum(1 for row in rows if _gid(row) in test_games)
        lines.append(
            f"Held-out validation: the {n_test:,} most recent games "
            f"({test_moves:,} moves) are the test set; the rest are train. "
            "A rule with no test moves is labelled `overfit?`; below "
            f"{MIN_TEST_SUPPORT} test moves the verdict is `low n`; otherwise "
            "it is `yes` when the same thresholds fail on test."
        )
    else:
        lines.append(
            "Held-out validation unavailable: fewer than two games with a "
            "usable date, so every rule is reported on the full sample only."
        )
    lines.append("")

    lines.append(f"## Subgroup rules (top {min(top, len(subgroups))})")
    lines.append("")
    if subgroups:
        lines.append(
            _table(
                [
                    "Conditions",
                    "Support",
                    "Confidence",
                    "Lift",
                    "Train (n / rate / lift)",
                    "Test (n / rate / lift)",
                    "Lost share",
                    "Example",
                    "Overfit?",
                ],
                [
                    [
                        rule.label,
                        str(rule.support),
                        _pct(rule.confidence),
                        f"{rule.lift:.2f}",
                        _split_cell(
                            rule.train_support,
                            rule.train_confidence,
                            rule.train_lift,
                        ),
                        _split_cell(
                            rule.test_support,
                            rule.test_confidence,
                            rule.test_lift,
                        ),
                        _pct(rule.share),
                        _example_cell(rule.example),
                        _heldout_cell(
                            rule.has_heldout, rule.overfit, rule.test_support
                        ),
                    ]
                    for rule in subgroups[:top]
                ],
            )
        )
    else:
        lines.append(
            "No conjunction cleared support >= "
            f"{MIN_SUPPORT}, lift >= {MIN_LIFT:.2f} and a "
            f"{CONFIDENCE_MARGIN:.0f}-point confidence margin."
        )
    lines.append("")

    lines.append(f"## Sequence rules (top {min(top, len(sequences))})")
    lines.append("")
    if sequences:
        lines.append(
            _table(
                [
                    "Pattern",
                    "Support",
                    "Confidence",
                    "Lift",
                    "Train (n / rate / lift)",
                    "Test (n / rate / lift)",
                    "Overfit?",
                ],
                [
                    [
                        rule.label,
                        str(rule.support),
                        _pct(rule.confidence),
                        f"{rule.lift:.2f}",
                        _split_cell(
                            rule.train_support,
                            rule.train_confidence,
                            rule.train_lift,
                        ),
                        _split_cell(
                            rule.test_support,
                            rule.test_confidence,
                            rule.test_lift,
                        ),
                        _heldout_cell(
                            rule.has_heldout, rule.overfit, rule.test_support
                        ),
                    ]
                    for rule in sequences[:top]
                ],
            )
        )
    else:
        lines.append(
            "No 2–4 move pattern cleared support >= "
            f"{MIN_SUPPORT} and lift >= {MIN_SEQUENCE_LIFT:.2f}."
        )
    lines.append("")

    per_mechanism = _top_per_mechanism(sequences)
    if per_mechanism:
        lines.append("## Most common kept pattern per token")
        lines.append("")
        lines.append(
            _table(
                ["Token", "Most common pattern", "Support", "Lift"],
                [
                    [
                        mechanism,
                        rule.label,
                        str(rule.support),
                        f"{rule.lift:.2f}",
                    ]
                    for mechanism, rule in per_mechanism
                ],
            )
        )
        lines.append("")

    lines.append("## How to read this")
    lines.append("")
    lines.extend(
        [
            "- **Support** is the number of moves (subgroups) or windows "
            "(sequences) matching the rule.",
            "- **Confidence** is the mistake+ rate inside the rule; **base "
            "rate** is the mistake+ rate over the whole sample. **Lift** is "
            "confidence divided by the base rate of its own split.",
            "- **Train / test** repeat the same three numbers on the older 80% "
            "and the most recent 20% of games. A rule with no test moves is "
            "marked `overfit?` because it only exists in train; `low n` means "
            "too few test moves to decide; `yes` means it has enough test "
            "support and still fails the hold-out thresholds. Overfit rules "
            "stay in the table, because a habit that stopped is information.",
            "- **Lost share** weights the rule by how much win% it actually "
            "cost. Subgroup shares overlap: one move can belong to several "
            "conjunctions, so the column does not sum to 100.",
            "- Sequence windows are the up-to-four moves before a reference "
            "move. They describe *what preceded* an error, not what caused "
            "it. The pattern is an association, validated on held-out games.",
            "- A move can carry several event labels (`quiet` and `fuse+`, "
            "say); a pattern element matches if its label is present.",
        ]
    )
    lines.append("")

    lines.append("## What this does not prove")
    lines.append("")
    lines.extend(
        [
            "- **Association is not causation.** A conjunction that precedes "
            "errors does not mean the condition caused them; the position was "
            "often already worse, and the engine's verdict is an opinion at a "
            "node budget.",
            "- **Multiple comparisons.** Many conditions and patterns were "
            "scored. At these counts a lift of 1.3 can be noise; read the "
            "train/test columns before believing a small rule.",
            "- **The conditions are coarse on purpose.** Exact FENs and SAN "
            "are deliberately excluded because they do not generalise; the "
            "price is that a rule can mix several mechanisms.",
            "- **`my_captures` is cumulative in the game**, including the "
            "current move. It is a proxy for how capture-heavy the game has "
            "become, not a measure of captures available in the position.",
            "- **A sequence window excludes windows that contain an error**, "
            "so a pattern cannot be credited as both error and control. It "
            "still cannot see the opponent's moves or your clock.",
            "- **Do not tune leaks into existence.** A rule that disappears "
            "on held-out games is a hypothesis to test, not a fact to drill.",
        ]
    )
    lines.append("")

    return "\n".join(lines) + "\n"


# -- CLI -------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.mining",
        description="Mine interpretable subgroup rules and error trajectories "
        "from the cached analysis.",
    )
    parser.add_argument("--account", help="Lichess account to mine")
    parser.add_argument("--out", type=Path, help="write the Markdown report here")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument("--top", type=int, default=15, help="rows per table")
    parser.add_argument(
        "--min-support", type=int, default=MIN_SUPPORT, help="minimum support"
    )
    parser.add_argument("--beam", type=int, default=BEAM, help="beam width")
    parser.add_argument(
        "--include-ai", action="store_true", help="include games vs Lichess AI"
    )
    parser.add_argument(
        "--db", type=Path, default=None, help="trainer.sqlite path (default store)"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    db = store.connect(args.db)
    try:
        account, note = diagnose._pick_account(db, args.account)
        rows = diagnose.load_rows(db, account, include_ai=args.include_ai)
    finally:
        db.close()

    subgroups = mine_subgroups(rows, min_support=args.min_support, beam=args.beam)
    sequences = mine_sequences(rows, min_support=args.min_support)

    if args.json:
        payload = {
            "account": account,
            "account_note": note,
            "games": len({_gid(row) for row in rows if _gid(row)}),
            "moves": len(rows),
            "mistakes_plus": sum(1 for row in rows if _is_error(row)),
            "subgroups": [asdict(rule) for rule in subgroups],
            "sequences": [asdict(rule) for rule in sequences],
        }
        text = json.dumps(payload, indent=2, sort_keys=True)
    else:
        text = render_report(subgroups, sequences, rows, top=args.top)
        if note:
            text = f"> {note}\n\n" + text

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(text, end="" if text.endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
