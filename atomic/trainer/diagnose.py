"""Turn judged moves into ranked, measured leaks.

A single bad move is an anecdote; a *condition* that keeps costing win% is a
leak. The unit here is therefore **attributable lost win%**, not frequency:

    share = 100 * lost / total lost

so a rare mess that throws away a game outranks a common inaccuracy.

Two families of grouping are reported separately:

- **leaks** — mechanisms (`explain.py`'s refutation classifier), fuse state and
  its delta, castling, the capture choice, and the material balance. A move may
  belong to several of these, so their shares deliberately overlap.
- **profiles** — phase, game speed and opponent rating. These are partitions,
  used to say *when* the leaks happen, not *what* they are.

FMEA comes from reliability engineering: occurrence (affected mistakes+) x
severity (mean loss) x miss rate. The stored proxy for detectability is
``100 * (1 - mistakes+ / moves_with_concept)`` — how often the condition is
handled — so the risk term uses its complement, ``100 - detectability``. It is
not a puzzle solve rate and it cannot see a mistake that was never available in
the data.

Everything is read from the cached analysis (`plies`, `games`,
`ply_concepts`). No engine is started. When `ply_concepts` is empty the module
still works on `plies` alone: mechanisms become ``unknown``, the concept
groupings are skipped, and the report says so instead of inventing numbers.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from . import explain, store, themes, winrate

#: Mechanisms in the order `explain.py` tests them. Re-exported so callers do
#: not have to know where the classifier lives.
MECHANISMS = explain.MECHANISMS

#: A material edge beyond this many centipawns is called ahead/behind.
MATERIAL_EDGE = 200.0

_MECHANISM_LABEL = {
    "immediate_king_blast": "Immediate king blast",
    "material_win": "Material win",
    "latent_fuse": "Latent fuse",
    "mate_threat": "Mate threat",
    "check": "Check",
    "quiet_other": "Quiet move, quiet punishment",
    "unknown": "Unknown mechanism",
}

_PHASE_LABEL = {
    "opening": "Opening",
    "middlegame": "Middlegame",
    "endgame": "Endgame",
}

_CAPTURE_LABEL = {
    "played_capture_best_quiet": "You captured, a quiet move was best",
    "best_capture_played_quiet": "You played quiet, a capture was best",
    "quiet_quiet": "Quiet move, quiet refutation",
    "capture_capture": "Capture, capture refutation",
}

_MATERIAL_LABEL = {
    "behind": "Behind (< -200 cp)",
    "level": "Level (-200 .. +200 cp)",
    "ahead": "Ahead (> +200 cp)",
}

#: Actionable if-then patches for the non-mechanism leaks. The mechanism
#: patches come from `explain.py` so the report and the single-move
#: explanation never disagree.
_PATCH = {
    "phase:opening": "If I am still in the opening, check the king ring before "
    "every quiet move rather than relying on the book.",
    "phase:middlegame": "If the game is in the middlegame, slow down on the "
    "first capture-rich position and scan for fuses.",
    "phase:endgame": "If few pieces remain, convert with the tablebase plan "
    "instead of playing a routine move.",
    "fuse_before:positive": "If my king already has a fuse, spend the move "
    "defusing it; do not continue the plan.",
    "fuse_before:none": "If my king ring is clean, keep it clean: a quiet move "
    "must not create a capture point.",
    "d_fuse:positive": "If the engine's move removes a fuse and mine adds one, "
    "play the engine's defusing move.",
    "castled:yes": "If I castle, check the destination ring for enemy units "
    "and pawn capture points first.",
    "castled:no": "If I do not castle, guard the king ring anyway; castling is "
    "not the only way to leave a fuse.",
    "capture:played_capture_best_quiet": "If I am about to capture, count the "
    "whole explosion before assuming it wins material.",
    "capture:best_capture_played_quiet": "If I am about to play quiet, look "
    "for a forcing capture first.",
    "capture:quiet_quiet": "If both moves are quiet, compare the resulting "
    "king-ring fuse count.",
    "capture:capture_capture": "If both moves capture, choose the explosion "
    "that does not leave my own king in the blast.",
    "material:behind": "If I am behind, avoid speculative material; defend the "
    "king ring and wait for a blast.",
    "material:level": "If material is level, the first king-ring fuse is the "
    "whole game.",
    "material:ahead": "If I am ahead, trade into a simpler position and never "
    "leave a fuse while converting.",
}


@dataclass(frozen=True)
class Leak:
    """One attributable condition, measured over the account's own moves."""

    key: str
    label: str
    n: int
    moves: int
    error_rate: float
    lost: float
    share: float
    avg_loss: float
    example: tuple[str, int] | None
    mechanism: str | None
    patch: str


# -- row helpers -----------------------------------------------------------


def _get(row: sqlite3.Row | dict, key: str, default: Any = None) -> Any:
    """`row[key]` that works for both sqlite3.Row and plain dicts."""
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def _gid(row: sqlite3.Row | dict) -> str:
    return str(_get(row, "gid") or _get(row, "game_id") or "")


def _ply(row: sqlite3.Row | dict) -> int:
    return int(_get(row, "ply") or 0)


def _is_mistake(row: sqlite3.Row | dict) -> bool:
    """Mistake-or-worse: the unit of a leak, by stored loss."""
    return float(_get(row, "loss") or 0.0) >= winrate.MISTAKE


def _is_blunder(row: sqlite3.Row | dict) -> bool:
    return float(_get(row, "loss") or 0.0) >= winrate.BLUNDER


def _payload(row: sqlite3.Row | dict) -> dict:
    raw = _get(row, "concepts_json")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def concepts_available(rows: Iterable[sqlite3.Row | dict]) -> bool:
    """Whether any row carries a stored concept payload."""
    return any(_payload(row) for row in rows)


# -- loading ---------------------------------------------------------------


def load_rows(
    db: sqlite3.Connection, account: str | None = None, include_ai: bool = False
) -> list[sqlite3.Row]:
    """Every judged move of ``account``, with its concept signature.

    The join is a LEFT JOIN on `ply_concepts` so a store whose concept table is
    empty still yields useful rows: the concept columns are then NULL and the
    caller falls back to `plies`. Games against Lichess AI are excluded by
    default, matching `review.my_plies`.
    """
    sql = (
        "SELECT p.game_id, p.ply, p.fen, p.mover, p.uci, p.san, "
        "       p.win_before, p.win_after, p.loss, p.judgement, "
        "       p.best_uci, p.best_san, p.win_best, p.win_second, "
        "       p.unique_gap, p.nodes, "
        "       g.id AS gid, g.account, g.my_color, g.speed, g.rated, "
        "       g.created_at, g.source, g.white_rating, g.black_rating, "
        "       pc.fuse_before, pc.fuse_after, pc.fuse_best, "
        "       pc.latent_before, pc.latent_after, pc.intruders, "
        "       pc.shared_fuses, pc.fuse_pressure, "
        "       pc.blast_see_played, pc.blast_see_best, "
        "       pc.material_before, pc.material_after, pc.material_best, "
        "       pc.ref_uci, pc.ref_type, pc.concepts_json "
        "FROM plies p "
        "JOIN games g ON g.id = p.game_id "
        "LEFT JOIN ply_concepts pc "
        "       ON pc.game_id = p.game_id AND pc.ply = p.ply "
        "WHERE p.mover = g.my_color "
    )
    params: list[Any] = []
    if account:
        sql += "AND g.account = ? "
        params.append(account.lower())
    if not include_ai:
        sql += "AND (g.source IS NULL OR g.source != 'ai') "
    sql += "ORDER BY g.id, p.ply"
    return list(db.execute(sql, params).fetchall())


# -- classification --------------------------------------------------------


@lru_cache(maxsize=65_536)
def _classify(fen: str, uci: str, ref_uci: str | None, mover: str) -> str:
    """`explain.py`'s classifier, memoised on the stored inputs."""
    if not ref_uci:
        return "unknown"
    try:
        found, _details = explain._classify_mechanism(fen, uci, ref_uci, mover)
    except Exception:  # noqa: BLE001 - one malformed row must not stop the scan
        return "unknown"
    return found


def mechanism_of(row: sqlite3.Row | dict) -> str:
    """How the stored refutation punished this move, in one priority order."""
    return _classify(
        str(_get(row, "fen") or ""),
        str(_get(row, "uci") or ""),
        _get(row, "ref_uci"),
        str(_get(row, "mover") or ""),
    )


def _phase(row: sqlite3.Row | dict) -> str:
    """Stored phase, falling back to the same ply/piece-count rule."""
    before = _payload(row).get("before") or {}
    stored = before.get("phase")
    if stored:
        return str(stored)
    fen = str(_get(row, "fen") or "")
    board_part = fen.split()[0] if fen else ""
    if board_part and sum(1 for ch in board_part if ch.isalpha()) <= themes.ENDGAME_PIECES:
        return "endgame"
    if _ply(row) <= themes.OPENING_PLY:
        return "opening"
    return "middlegame"


def _fuse_before(row: sqlite3.Row | dict) -> int | None:
    value = _get(row, "fuse_before")
    if value is None:
        before = _payload(row).get("before") or {}
        value = before.get("fuse_units")
    return None if value is None else int(value)


def _delta_fuse(row: sqlite3.Row | dict) -> float | None:
    delta = _payload(row).get("delta") or {}
    if "fuse_units" not in delta:
        return None
    try:
        return float(delta["fuse_units"])
    except (TypeError, ValueError):
        return None


def _material_before(row: sqlite3.Row | dict) -> float | None:
    value = _get(row, "material_before")
    if value is None:
        value = (_payload(row).get("before") or {}).get("material")
    return None if value is None else float(value)


def _opponent_rating(row: sqlite3.Row | dict) -> int | None:
    mine = _get(row, "my_color") or _get(row, "mover")
    value = _get(row, "black_rating") if mine == "white" else _get(row, "white_rating")
    return None if value is None else int(value)


def _rating_band(rating: int) -> str:
    if rating < 1000:
        return "<1000"
    if rating < 1300:
        return "1000-1299"
    if rating < 1600:
        return "1300-1599"
    if rating < 1900:
        return "1600-1899"
    if rating < 2200:
        return "1900-2199"
    return "2200+"


_RATING_ORDER = ("<1000", "1000-1299", "1300-1599", "1600-1899", "1900-2199", "2200+")


# -- attributable loss -----------------------------------------------------


@dataclass
class _Bucket:
    key: str
    label: str
    patch: str
    mechanism: str | None = None
    moves: int = 0
    n: int = 0
    lost: float = 0.0
    lost_mistakes: float = 0.0
    worst: tuple[float, str, int] | None = None

    def add(self, row: sqlite3.Row | dict) -> None:
        loss = float(_get(row, "loss") or 0.0)
        self.moves += 1
        self.lost += loss
        if loss >= winrate.MISTAKE:
            self.n += 1
            self.lost_mistakes += loss
        if self.worst is None or loss > self.worst[0]:
            self.worst = (loss, _gid(row), _ply(row))

    def leak(self, total_lost: float) -> Leak:
        example = None
        if self.n and self.worst is not None:
            example = (self.worst[1], self.worst[2])
        return Leak(
            key=self.key,
            label=self.label,
            n=self.n,
            moves=self.moves,
            error_rate=100.0 * self.n / self.moves if self.moves else 0.0,
            lost=self.lost,
            share=100.0 * self.lost / total_lost if total_lost else 0.0,
            avg_loss=self.lost_mistakes / self.n if self.n else 0.0,
            example=example,
            mechanism=self.mechanism,
            patch=self.patch,
        )


def _conditions(row: sqlite3.Row | dict) -> list[tuple[str, str, str]]:
    """Every actionable grouping this row belongs to, as (key, label, patch)."""
    out: list[tuple[str, str, str]] = []

    mechanism = mechanism_of(row)
    out.append(
        (
            f"mechanism:{mechanism}",
            _MECHANISM_LABEL.get(mechanism, mechanism),
            explain._PATCH.get(mechanism, explain._PATCH["unknown"]),
        )
    )

    phase = _phase(row)
    out.append((f"phase:{phase}", _PHASE_LABEL.get(phase, phase), _PATCH.get(f"phase:{phase}", "")))

    fuse_before = _fuse_before(row)
    if fuse_before is not None:
        bucket = "positive" if fuse_before > 0 else "none"
        out.append(
            (
                f"fuse_before:{bucket}",
                "King ring had a fuse" if bucket == "positive" else "King ring was clean",
                _PATCH[f"fuse_before:{bucket}"],
            )
        )

    d_fuse = _delta_fuse(row)
    if d_fuse is not None and d_fuse > 0:
        out.append(
            (
                "d_fuse:positive",
                "Move added a fuse the best move avoided",
                _PATCH["d_fuse:positive"],
            )
        )

    san = str(_get(row, "san") or "")
    castled = "yes" if san.startswith("O-O") else "no"
    out.append(
        (
            f"castled:{castled}",
            "Castled on this move" if castled == "yes" else "Did not castle",
            _PATCH[f"castled:{castled}"],
        )
    )

    best_san = _get(row, "best_san")
    if best_san and san:
        played_capture = "x" in san
        best_capture = "x" in str(best_san)
        if played_capture and not best_capture:
            choice = "played_capture_best_quiet"
        elif best_capture and not played_capture:
            choice = "best_capture_played_quiet"
        elif played_capture and best_capture:
            choice = "capture_capture"
        else:
            choice = "quiet_quiet"
        out.append(
            (
                f"capture:{choice}",
                _CAPTURE_LABEL[choice],
                _PATCH[f"capture:{choice}"],
            )
        )

    material = _material_before(row)
    if material is not None:
        if material < -MATERIAL_EDGE:
            status = "behind"
        elif material > MATERIAL_EDGE:
            status = "ahead"
        else:
            status = "level"
        out.append(
            (
                f"material:{status}",
                _MATERIAL_LABEL[status],
                _PATCH[f"material:{status}"],
            )
        )

    return out


def attributable_loss(rows: Iterable[sqlite3.Row | dict]) -> dict[str, Leak]:
    """Every grouping, measured in lost win% rather than in occurrences.

    `n` counts mistakes+ in the group, `moves` every move matching its
    condition, `lost` is the group's total loss (all judgements), and `share`
    is that total as a percentage of all loss. Shares overlap across
    groupings by design; within one grouping they sum to 100.
    """
    rows = list(rows)
    total_lost = sum(float(_get(row, "loss") or 0.0) for row in rows)
    buckets: dict[str, _Bucket] = {}
    for row in rows:
        for key, label, patch in _conditions(row):
            bucket = buckets.get(key)
            if bucket is None:
                mechanism = key.split(":", 1)[1] if key.startswith("mechanism:") else None
                bucket = buckets[key] = _Bucket(
                    key=key, label=label, patch=patch, mechanism=mechanism
                )
            bucket.add(row)
    return {key: bucket.leak(total_lost) for key, bucket in buckets.items()}


# -- FMEA ------------------------------------------------------------------


def fmea(rows: Iterable[sqlite3.Row | dict]) -> list[dict]:
    """A reliability-style ranking of the same leaks.

    - occurrence: mistakes+ matching the condition (affected moves);
    - severity: mean loss among those mistakes+ (win%);
    - detectability: ``100 * (1 - mistakes+ / moves_with_concept)`` — the share
      of matching moves handled without a mistake. This is a *proxy* for
      handling rate from stored judgements, not a puzzle solve rate;
    - RPN: ``occurrence * severity * (100 - detectability) / 100``. The
      complement is the miss rate, so a condition you always mishandle ranks
      higher, which is the risk direction FMEA intends.
    """
    items: list[dict] = []
    for leak in attributable_loss(rows).values():
        if leak.n == 0 or leak.moves == 0 or _is_baseline(leak.key):
            continue
        detectability = 100.0 * (1.0 - leak.n / leak.moves)
        miss_rate = 100.0 - detectability
        items.append(
            {
                "key": leak.key,
                "label": leak.label,
                "occurrence": leak.n,
                "severity": leak.avg_loss,
                "detectability": detectability,
                "rpn": leak.n * leak.avg_loss * miss_rate / 100.0,
                "mechanism": leak.mechanism,
            }
        )
    items.sort(key=lambda item: (-item["rpn"], -item["severity"], -item["occurrence"]))
    return items


# -- profiles --------------------------------------------------------------


def _profile(
    rows: Iterable[sqlite3.Row | dict],
    key_of,
    label_of,
    order: Iterable[str] | None = None,
) -> list[dict]:
    rows = list(rows)
    total_lost = sum(float(_get(row, "loss") or 0.0) for row in rows)
    buckets: dict[str, dict] = {}
    for row in rows:
        key = key_of(row)
        if key is None:
            continue
        bucket = buckets.setdefault(
            key,
            {"key": key, "label": label_of(key), "moves": 0, "n": 0, "lost": 0.0},
        )
        loss = float(_get(row, "loss") or 0.0)
        bucket["moves"] += 1
        bucket["lost"] += loss
        if loss >= winrate.MISTAKE:
            bucket["n"] += 1
    out: list[dict] = []
    for key, bucket in buckets.items():
        out.append(
            {
                "key": key,
                "label": bucket["label"],
                "moves": bucket["moves"],
                "n": bucket["n"],
                "error_rate": 100.0 * bucket["n"] / bucket["moves"]
                if bucket["moves"]
                else 0.0,
                "lost": bucket["lost"],
                "share": 100.0 * bucket["lost"] / total_lost if total_lost else 0.0,
            }
        )
    if order is not None:
        rank = {key: index for index, key in enumerate(order)}
        out.sort(key=lambda item: (rank.get(item["key"], len(rank)), item["key"]))
    else:
        out.sort(key=lambda item: -item["lost"])
    return out


def phase_profile(rows: Iterable[sqlite3.Row | dict]) -> list[dict]:
    return _profile(
        rows,
        _phase,
        lambda key: _PHASE_LABEL.get(key, key),
        order=("opening", "middlegame", "endgame"),
    )


def speed_profile(rows: Iterable[sqlite3.Row | dict]) -> list[dict]:
    order = ("bullet", "blitz", "rapid", "classical", "correspondence", "unknown")
    return _profile(
        rows,
        lambda row: (_get(row, "speed") or "unknown"),
        lambda key: str(key).capitalize(),
        order=order,
    )


def rating_profile(rows: Iterable[sqlite3.Row | dict]) -> list[dict]:
    def key_of(row):
        rating = _opponent_rating(row)
        return "unknown" if rating is None else _rating_band(rating)

    return _profile(
        rows,
        key_of,
        lambda key: "Unknown" if key == "unknown" else key,
        order=(*_RATING_ORDER, "unknown"),
    )


# -- tilt ------------------------------------------------------------------


def tilt(rows: Iterable[sqlite3.Row | dict]) -> dict:
    """Mistake+ rate after a previous mistake or blunder, versus baseline.

    Rows are your own moves only, grouped by game and ordered by ply, so
    "after" means your next move — the opponent's reply sits between them in
    the game but not in these data. No clock is stored; this is inference from
    the move sequence, not a measurement of time pressure.
    """
    ordered = sorted(rows, key=lambda row: (_gid(row), _ply(row)))
    base_moves = base_n = 0
    after_mistake_moves = after_mistake_n = 0
    after_blunder_moves = after_blunder_n = 0
    previous_game: str | None = None
    previous_loss: float | None = None

    for row in ordered:
        game = _gid(row)
        if game != previous_game:
            previous_game = game
            previous_loss = None
        loss = float(_get(row, "loss") or 0.0)
        mistake = loss >= winrate.MISTAKE

        base_moves += 1
        base_n += mistake
        if previous_loss is not None:
            if previous_loss >= winrate.MISTAKE:
                after_mistake_moves += 1
                after_mistake_n += mistake
            if previous_loss >= winrate.BLUNDER:
                after_blunder_moves += 1
                after_blunder_n += mistake
        previous_loss = loss

    def block(moves: int, n: int) -> dict:
        return {
            "moves": moves,
            "n": n,
            "rate": 100.0 * n / moves if moves else 0.0,
        }

    return {
        "baseline": block(base_moves, base_n),
        "after_mistake": block(after_mistake_moves, after_mistake_n),
        "after_blunder": block(after_blunder_moves, after_blunder_n),
    }


# -- report ----------------------------------------------------------------


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for values in rows:
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def _fmt_loss(value: float) -> str:
    return f"{value:.0f}"


def _fmt_pct(value: float) -> str:
    return f"{value:.1f}%"


def _is_baseline(key: str) -> bool:
    """Conditions that are the complement of a contrast, not a leak.

    "Did not castle" covers almost every move, so it would head any table
    ranked by lost win% without saying anything. The contrast buckets
    (`castled:yes`, `fuse_before:positive`, `material:ahead/behind`) stay.
    Phase is a profile and is reported on its own.
    """
    return key.startswith("phase:") or key in {
        "castled:no",
        "fuse_before:none",
        "material:level",
    }


def _example(example: tuple[str, int] | None) -> str:
    if not example:
        return "-"
    return f"`{example[0]}` ply {example[1]}"


def leak_report(rows: Iterable[sqlite3.Row | dict], top: int = 8) -> str:
    """The human-readable diagnosis: headline, leaks, FMEA, profiles, tilt."""
    rows = list(rows)
    games = len({_gid(row) for row in rows if _gid(row)})
    moves = len(rows)
    mistakes = sum(1 for row in rows if _is_mistake(row))
    blunders = sum(1 for row in rows if _is_blunder(row))
    total_lost = sum(float(_get(row, "loss") or 0.0) for row in rows)
    has_concepts = concepts_available(rows)
    node_budgets = sorted({int(_get(row, "nodes") or 0) for row in rows if _get(row, "nodes")})

    lines: list[str] = ["# Atomic leak report", ""]
    if not rows:
        lines.append("No judged moves matched the requested account and filters.")
        return "\n".join(lines) + "\n"

    provenance = (
        f"cached verdicts at {', '.join(f'{n:,}' for n in node_budgets)} nodes"
        if node_budgets
        else "node budget not recorded"
    )
    lines.append(
        f"**{games:,} games, {moves:,} moves, {mistakes:,} mistakes+ "
        f"({_fmt_pct(100.0 * mistakes / moves)}), {blunders:,} blunders; "
        f"{total_lost:,.0f} win% lost in total** ({provenance})."
    )
    lines.append("")
    if not has_concepts:
        lines.append(
            "> concepts were not available (`ply_concepts` is empty), so every "
            "mechanism is labelled `unknown` and the fuse/material groupings "
            "are omitted. Run `python -m trainer.concepts --backfill`."
        )
        lines.append("")

    leaks = attributable_loss(rows)
    ranked = [
        leak for leak in leaks.values()
        if leak.n > 0 and not _is_baseline(leak.key)
    ]
    ranked.sort(key=lambda leak: (-leak.lost, -leak.n, leak.key))

    lines.append(f"## Top {min(top, len(ranked))} leaks by attributable lost win%")
    lines.append("")
    lines.append(
        "Shares are exposure-weighted: a large share can simply mean the "
        "condition is common. The error rate is the per-move risk, and the "
        "FMEA table below adds severity."
    )
    lines.append("")
    if ranked:
        lines.append(
            _table(
                ["Leak", "n", "Error rate", "Lost win%", "Share", "Avg loss", "Example"],
                [
                    [
                        leak.label,
                        str(leak.n),
                        _fmt_pct(leak.error_rate),
                        _fmt_loss(leak.lost),
                        _fmt_pct(leak.share),
                        _fmt_loss(leak.avg_loss),
                        _example(leak.example),
                    ]
                    for leak in ranked[:top]
                ],
            )
        )
    else:
        lines.append("No mistakes+ matched any condition.")
    lines.append("")

    items = fmea(rows)
    lines.append("## FMEA: occurrence x severity x miss rate")
    lines.append("")
    if items:
        lines.append(
            _table(
                ["Item", "Occurrence", "Severity (win%)", "Detectability", "RPN"],
                [
                    [
                        item["label"],
                        str(item["occurrence"]),
                        f"{item['severity']:.1f}",
                        _fmt_pct(item["detectability"]),
                        f"{item['rpn']:.0f}",
                    ]
                    for item in items
                ],
            )
        )
        lines.append("")
        lines.append(
            "Detectability is a proxy for how often the condition is handled "
            "(`100 * (1 - mistakes+ / moves`), not a puzzle solve rate. RPN "
            "uses its complement, the miss rate."
        )
    else:
        lines.append("No mistakes+ to rank.")
    lines.append("")

    for title, profile in (
        ("By phase", phase_profile(rows)),
        ("By game speed", speed_profile(rows)),
        ("By opponent rating", rating_profile(rows)),
    ):
        lines.append(f"## {title}")
        lines.append("")
        if profile:
            lines.append(
                _table(
                    [title.split()[-1].capitalize(), "Moves", "Mistakes+", "Error rate", "Lost win%", "Share"],
                    [
                        [
                            item["label"],
                            str(item["moves"]),
                            str(item["n"]),
                            _fmt_pct(item["error_rate"]),
                            _fmt_loss(item["lost"]),
                            _fmt_pct(item["share"]),
                        ]
                        for item in profile
                    ],
                )
            )
        else:
            lines.append("No rows.")
        lines.append("")

    tilt_block = tilt(rows)
    lines.append("## Tilt: mistakes+ after a previous mistake or blunder")
    lines.append("")
    lines.append(
        _table(
            ["Window", "Moves", "Mistakes+", "Error rate"],
            [
                ["baseline", str(tilt_block["baseline"]["moves"]), str(tilt_block["baseline"]["n"]), _fmt_pct(tilt_block["baseline"]["rate"])],
                ["after a mistake+", str(tilt_block["after_mistake"]["moves"]), str(tilt_block["after_mistake"]["n"]), _fmt_pct(tilt_block["after_mistake"]["rate"])],
                ["after a blunder", str(tilt_block["after_blunder"]["moves"]), str(tilt_block["after_blunder"]["n"]), _fmt_pct(tilt_block["after_blunder"]["rate"])],
            ],
        )
    )
    lines.append("")

    lines.append("## What is not measured")
    lines.append("")
    caveats = [
        "Engine verdicts are opinions at a node budget, not truth; a deeper "
        "search can relabel any move here.",
        "Games against Lichess AI are excluded by default; losing to a bot is "
        "not a habit worth drilling.",
        "No clock data is stored, so tilt is inferred from the move sequence, "
        "not from time pressure.",
        "Castling, speed and rating buckets are correlational: the position may "
        "already have been worse for reasons this report cannot see.",
        "Leak shares overlap because one move can carry several conditions; "
        "only the phase, speed and rating profiles partition the moves.",
        "FMEA detectability is a proxy for handling rate from stored "
        "judgements, not a puzzle solve rate.",
        "Multiple comparisons across many small buckets: treat single-digit n "
        "as a hypothesis, not an effect size.",
    ]
    if not has_concepts:
        caveats.insert(
            0,
            "Concepts were not available, so mechanisms, fuse state and "
            "material status are not measured here.",
        )
    lines.extend(f"- {caveat}" for caveat in caveats)
    lines.append("")

    return "\n".join(lines) + "\n"


# -- CLI -------------------------------------------------------------------


def _pick_account(db: sqlite3.Connection, requested: str | None) -> tuple[str | None, str | None]:
    """Resolve the account, returning (account, note-if-fallback)."""
    if requested:
        row = db.execute(
            "SELECT 1 FROM games WHERE account = ? LIMIT 1", (requested.lower(),)
        ).fetchone()
        if row is not None:
            return requested.lower(), None
    row = db.execute(
        "SELECT account, COUNT(*) AS n FROM games WHERE account IS NOT NULL "
        "GROUP BY account ORDER BY n DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None, None
    fallback = row["account"]
    if requested:
        note = (
            f"note: account {requested!r} was not present; used {fallback!r} "
            "instead (the account with the most games)."
        )
    else:
        note = f"note: no account requested; used {fallback!r}."
    return fallback, note


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.diagnose",
        description="Rank your leaks by attributable lost win%, with FMEA.",
    )
    parser.add_argument("--account", help="Lichess account to diagnose")
    parser.add_argument("--out", type=Path, help="write the Markdown report here")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument("--top", type=int, default=8, help="leaks in the top table")
    parser.add_argument("--include-ai", action="store_true", help="include games vs Lichess AI")
    parser.add_argument("--db", type=Path, default=None, help="trainer.sqlite path (default store)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    db = store.connect(args.db)
    try:
        account, note = _pick_account(db, args.account)
        rows = load_rows(db, account, include_ai=args.include_ai)
    finally:
        db.close()

    leaks = attributable_loss(rows)
    payload = {
        "account": account,
        "account_note": note,
        "games": len({_gid(row) for row in rows if _gid(row)}),
        "moves": len(rows),
        "mistakes_plus": sum(1 for row in rows if _is_mistake(row)),
        "blunders": sum(1 for row in rows if _is_blunder(row)),
        "total_lost": sum(float(_get(row, "loss") or 0.0) for row in rows),
        "concepts_available": concepts_available(rows),
        "leaks": [asdict(leak) for leak in leaks.values()],
        "fmea": fmea(rows),
        "phase": phase_profile(rows),
        "speed": speed_profile(rows),
        "rating": rating_profile(rows),
        "tilt": tilt(rows),
    }

    if args.json:
        text = json.dumps(payload, indent=2, sort_keys=True)
    else:
        text = leak_report(rows, top=args.top)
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
