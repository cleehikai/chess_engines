"""Explain one played move by the contract in `docs/explainability-research.md` §5.

The unit is a single judged ply. Everything claimed here is read from stored
analysis (`plies`, `ply_concepts`) or recomputed with the pure-Python concepts
in `concepts.py`. No engine is started: if the stored evidence is missing the
explanation abstains rather than inventing a reason.

Mechanism priority (the order matters; the first match wins)
-----------------------------------------------------------

1. ``immediate_king_blast`` — the refutation is a capture whose explosion
   contains the mover's king.
2. ``material_win`` — the refutation is a capture with explosion SEE
   ``>= +300`` centipawns.
3. ``mate_threat`` — after the refutation the opponent has a standing capture
   that would explode the mover's king on their next turn, and the refutation
   did not itself light that fuse.
4. ``latent_fuse`` — after the refutation the mover's king-ring fuse count is
   higher than before it (the refutation lit a fuse), e.g. a quiet move that
   creates a capture point on the ring.
5. ``check`` — the refutation gives check.
6. ``quiet_other`` — the residual: a refutation that does none of the above,
   including a low-value capture below the material threshold.
7. ``unknown`` — no refutation is stored, or it is absent/illegal here.

Steps 3 and 4 are deliberately split. A quiet refutation that *creates* a new
fuse is labelled ``latent_fuse`` because that is the explanatory fact; a
standing fuse the refutation merely leaves in place is labelled
``mate_threat``. Without the split the two labels would describe the same
position and ``latent_fuse`` could never fire.

Confidence is never a compliment: ``high`` requires a stored refutation, a
stored concept row (not a recomputation), and a node budget at least as large
as the cached search depth. A recomputed concept row is ``medium``; a missing
refutation is ``low``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import textwrap
from dataclasses import asdict, dataclass
from typing import Any, Iterable

import chess
import chess.variant

from lab.rules import explosion_squares

from . import concepts, store, winrate

#: Every mechanism name this module can return, strongest evidence first.
MECHANISMS = (
    "immediate_king_blast",
    "material_win",
    "mate_threat",
    "latent_fuse",
    "check",
    "quiet_other",
    "unknown",
)

#: A capture at or above this explosion SEE is called a material win.
MATERIAL_WIN_CP = 300.0

#: Fixed normalisation for the contrast, so two concept deltas compare.
#: Counts use 1.0 and centipawn-valued concepts use 100.0.
_DELTA_WEIGHTS: dict[str, float] = {
    "fuse_units": 1.0,
    "fuse_pawns": 1.0,
    "fuse_pieces": 1.0,
    "fuse_value": 100.0,
    "latent_fuses": 1.0,
    "intruders": 1.0,
    "ring_empty": 1.0,
    "shared_fuses": 1.0,
    "fuse_pressure": 1.0,
    "blast_see": 100.0,
    "material": 100.0,
    "activity": 1.0,
    "pawn_structure": 100.0,
    "king_distance": 1.0,
}

#: Whether "played has more of this than best" is the worse direction.
_HIGHER_IS_WORSE = frozenset(
    {
        "fuse_units",
        "fuse_pawns",
        "fuse_pieces",
        "fuse_value",
        "latent_fuses",
        "intruders",
        "ring_empty",
        "shared_fuses",
        "fuse_pressure",
    }
)

_CONCEPT_LABEL = {
    "fuse_units": "fuse",
    "fuse_pawns": "pawn fuse",
    "fuse_pieces": "piece fuse",
    "fuse_value": "fuse value",
    "latent_fuses": "latent fuse",
    "intruders": "intruder",
    "ring_empty": "empty ring square",
    "shared_fuses": "shared fuse",
    "fuse_pressure": "fuse pressure",
    "blast_see": "blast SEE",
    "material": "material",
    "activity": "activity",
    "pawn_structure": "pawn structure",
    "king_distance": "king distance",
}

_PRINCIPLE = {
    "immediate_king_blast": (
        "A friendly unit on your king ring that the opponent can capture is a "
        "fuse, not a shield."
    ),
    "material_win": (
        "In atomic, count the explosion, not the piece: a capture is only a "
        "material win if the blast does not hand back more than it takes."
    ),
    "mate_threat": (
        "After every move, ask whether the opponent still has a capture that "
        "explodes your king; a standing fuse is a mate threat."
    ),
    "latent_fuse": (
        "A quiet move can light a fuse: scan the eight squares around your king "
        "before you play it."
    ),
    "check": (
        "A check you cannot answer safely hands the opponent the initiative; "
        "look at the replies before you give it."
    ),
    "quiet_other": (
        "Quiet moves still change the king ring; compare the fuse count after "
        "your move with the engine's."
    ),
    "unknown": (
        "No stored refutation, so no mechanism is claimed; re-analyse this ply "
        "at a higher budget before trusting an explanation."
    ),
}

_PATCH = {
    "immediate_king_blast": (
        "If I am about to play a quiet move, scan the eight squares around my "
        "king for capturable units before I move."
    ),
    "material_win": (
        "If I am about to leave a piece hanging, check whether the capture's "
        "blast also removes something of mine; count the whole 3x3."
    ),
    "mate_threat": (
        "If my king is next to an enemy unit, ask what capture makes that unit "
        "a fuse; do not wait for the threat to become a check."
    ),
    "latent_fuse": (
        "If I am about to play a quiet move, count the fuses around my king "
        "before and after it; a quiet move must not raise the count."
    ),
    "check": (
        "If I am about to give check, list the opponent's legal replies and "
        "verify none of them explodes my king."
    ),
    "quiet_other": (
        "If I am about to play a quiet move, compare the resulting king ring "
        "with the engine's move before committing."
    ),
    "unknown": (
        "If this move matters, re-run the analysis at a higher node budget so "
        "the next ply's refutation is stored."
    ),
}

_CLAIM_PHRASE = {
    "immediate_king_blast": (
        "it lets {ref} capture a unit on your king ring and explode your king"
    ),
    "material_win": "it allows {ref}, a capture that wins material in the blast",
    "mate_threat": (
        "it leaves the opponent a capture that would explode your king next turn"
    ),
    "latent_fuse": "it lights a king-ring fuse",
    "check": "it allows {ref}, giving check",
    "quiet_other": "the refutation improves the opponent's position quietly",
    "unknown": "no refutation is stored, so the mechanism is unknown",
}

_MARK = {"blunder": "??", "mistake": "?", "inaccuracy": "?!", "ok": ""}


@dataclass(frozen=True)
class MoveExplanation:
    """The §5.2 explanation contract for one played move.

    ``concepts`` is ``{before, played, best, delta}``, where ``delta`` is
    played minus best. ``mechanisms`` carries the diagnostic detail behind the
    classification: the refutation blast squares, its explosion SEE, the fuse
    counts before and after the refutation, and the flags that chose the label.
    """

    game_id: str
    ply: int
    san: str
    best_san: str | None
    loss: float
    judgement: str
    mechanism: str
    ref_san: str | None
    ref_uci: str | None
    claim: str
    evidence: str
    contrast: str
    counterfactual: str | None
    principle: str
    prevalence: str
    patch: str
    confidence: str
    concepts: dict
    mechanisms: dict


def _legal_move(board: chess.Board, uci: str | None) -> chess.Move | None:
    """The move ``uci`` if it is legal on ``board``, else None."""
    if not uci:
        return None
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    return move if move in board.legal_moves else None


def _side(mover: str) -> chess.Color:
    return chess.WHITE if mover == "white" else chess.BLACK


def _classify_mechanism(
    fen: str, uci: str, ref_uci: str | None, mover: str
) -> tuple[str, dict[str, Any]]:
    """Classify how ``ref_uci`` punishes the move ``uci``.

    Pure Python: reconstructs the before and after boards and applies the
    priority order in the module docstring. Returns ``("unknown", details)``
    whenever the FEN, the played move, or the refutation is unusable.
    """
    details: dict[str, Any] = {"ref_uci": None, "ref_san": None}
    try:
        board = chess.variant.AtomicBoard(fen)
        played = _legal_move(board, uci)
        if played is None:
            details["reason"] = "played move is not legal in the stored FEN"
            return "unknown", details
        board_after = board.copy(stack=False)
        board_after.push(played)
        ref = _legal_move(board_after, ref_uci)
        if ref is None:
            details["reason"] = "no stored refutation, or it is not legal here"
            return "unknown", details
    except (ValueError, KeyError) as exc:
        details["reason"] = f"malformed stored position: {exc}"
        return "unknown", details

    color = _side(mover)
    ref_is_capture = board_after.is_capture(ref)
    details.update(
        {
            "ref_uci": ref.uci(),
            "ref_san": board_after.san(ref),
            "ref_is_capture": ref_is_capture,
        }
    )

    if ref_is_capture:
        blast = explosion_squares(board_after, ref)
        see = concepts.blast_see(board_after, ref)
        details["ref_blast"] = sorted(chess.square_name(sq) for sq in blast)
        details["ref_see"] = see
        if board_after.king(color) in blast:
            details["reason"] = "refutation blast contains the mover's king"
            return "immediate_king_blast", details
        if see >= MATERIAL_WIN_CP:
            details["reason"] = f"refutation blast SEE {see:+.0f} >= {MATERIAL_WIN_CP:+.0f}"
            return "material_win", details

    after_ref = board_after.copy(stack=False)
    after_ref.push(ref)
    in_check = after_ref.is_check()
    fuse_before = concepts.fuses(board_after, color)
    fuse_after = concepts.fuses(after_ref, color)
    standing = bool(concepts.fuse_moves(after_ref, color)) and not in_check
    lit = (not ref_is_capture) and len(fuse_after) > len(fuse_before) and not in_check
    details.update(
        {
            "in_check": in_check,
            "fuse_before_ref": len(fuse_before),
            "fuse_after_ref": len(fuse_after),
            "fuse_delta": len(fuse_after) - len(fuse_before),
            "standing_fuse": standing,
            "ref_lit_fuse": lit,
        }
    )
    if standing and not lit:
        details["reason"] = "standing king-exploding capture after the refutation"
        return "mate_threat", details
    if len(fuse_after) > len(fuse_before) and not in_check:
        details["reason"] = "the refutation increased the king-ring fuse count"
        return "latent_fuse", details
    if in_check:
        details["reason"] = "the refutation gives check"
        return "check", details
    if not ref_is_capture:
        details["reason"] = "quiet refutation with no king-ring effect"
        return "quiet_other", details
    details["reason"] = "capture below the material threshold with no other effect"
    return "quiet_other", details


def _concept_payload(
    db: sqlite3.Connection,
    row: sqlite3.Row,
    ref_uci: str | None,
) -> tuple[dict, bool]:
    """The stored or recomputed ``{before, played, best, delta}`` payload.

    Returns ``(payload, recomputed)``. A stored row is preferred; otherwise the
    pure-Python extractor rebuilds it from the FEN, the played move and the best
    move. The engine is never called.
    """
    cached = store.cached_ply_concepts(db, row["game_id"], row["ply"])
    if cached is not None:
        try:
            return json.loads(cached["concepts_json"]), False
        except (TypeError, ValueError):
            pass
    record = concepts.concept_record(
        row["fen"], row["uci"], row["best_uci"], ref_uci, row["ply"]
    )
    if record is None:
        return {}, True
    try:
        return json.loads(record["concepts_json"]), True
    except (TypeError, ValueError):
        return {}, True


def _best_and_ref(db: sqlite3.Connection, game_id: str, ply: int) -> sqlite3.Row | None:
    """The next ply's stored row, which holds the opponent's best reply."""
    return db.execute(
        "SELECT ply, best_uci, best_san FROM plies WHERE game_id = ? AND ply = ?",
        (game_id, ply + 1),
    ).fetchone()


def _tablebase_flag(db: sqlite3.Connection, game_id: str, ply: int) -> str | None:
    """A tablebase category if a puzzle proves this position is exact, else None."""
    try:
        row = db.execute(
            "SELECT tb_category FROM puzzles WHERE game_id = ? AND ply = ? "
            "AND tb_category IS NOT NULL LIMIT 1",
            (game_id, ply),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    return row["tb_category"] if row is not None else None


def _stored_depth(db: sqlite3.Connection, fen: str, nodes: int) -> int | None:
    """The deepest cached search for this position at the same node budget."""
    try:
        row = db.execute(
            "SELECT MAX(depth) AS depth FROM positions WHERE fen = ? AND nodes = ?",
            (fen, nodes),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None or row["depth"] is None:
        return None
    return int(row["depth"])


def _direction(key: str, delta: float) -> str:
    """Whether the played value is better or worse than the engine's."""
    if delta == 0:
        return "equal"
    if key in _HIGHER_IS_WORSE:
        return "played worse" if delta > 0 else "played better"
    return "played better" if delta > 0 else "played worse"


def _contrast(payload: dict) -> str:
    """The top two normalised concept deltas, played minus best."""
    played = payload.get("played") or {}
    best = payload.get("best") or {}
    delta = payload.get("delta") or {}
    if not played or not best:
        return "no engine-best concept vector is stored, so no contrast is claimed."
    scored = []
    for key, value in delta.items():
        weight = _DELTA_WEIGHTS.get(key)
        if weight is None or key not in played or key not in best:
            continue
        change = float(value)
        if change == 0.0:
            continue
        scored.append((abs(change) / weight, key, change))
    if not scored:
        return "the played and engine-best concept vectors are identical."
    scored.sort(reverse=True)
    pieces = []
    for _score, key, change in scored[:2]:
        label = _CONCEPT_LABEL.get(key, key.replace("_", " "))
        pieces.append(
            f"{label} {float(played[key]):g} vs {float(best[key]):g} "
            f"({_direction(key, change)}, {change:+g})"
        )
    return "played vs best: " + "; ".join(pieces) + "."


def _counterfactual(payload: dict, best_san: str | None) -> str | None:
    """For now, the engine's move and its concept effect.

    A full minimal-pair search belongs to phase 06; this is the extension point:
    replace this function with one that edits the board and re-evaluates.
    """
    if not best_san:
        return None
    before = payload.get("before") or {}
    played = payload.get("played") or {}
    best = payload.get("best") or {}
    if not before or not best:
        return f"{best_san} is the engine's move; its concept vector is not stored."
    parts = []
    if before.get("fuse_units") != best.get("fuse_units"):
        parts.append(f"fuse {before['fuse_units']} -> {best['fuse_units']}")
    if played and played.get("material") != best.get("material"):
        parts.append(
            f"material {float(played['material']):+.0f} -> "
            f"{float(best['material']):+.0f}"
        )
    if best.get("fuse_units", 0) < before.get("fuse_units", 0):
        lead = f"{best_san} moves a unit off the king ring"
    else:
        lead = f"{best_san} keeps the fuse count at {best.get('fuse_units', 0)}"
    return lead + ("; " + ", ".join(parts) if parts else "")


def _move_label(ply: int, mover: str, san: str, judgement: str) -> str:
    number = ply // 2 + 1
    dots = "." if mover == "white" else "..."
    return f"{number}{dots}{san}{_MARK.get(judgement, '')}"


def _claim(
    ply: int,
    mover: str,
    san: str,
    loss: float,
    mechanism: str,
    ref_san: str | None,
) -> str:
    label = _move_label(ply, mover, san, "ok")
    phrase = _CLAIM_PHRASE[mechanism].format(ref=ref_san or "the refutation")
    return f"{label} loses {loss:.1f} win% because {phrase}."


def _evidence(
    row: sqlite3.Row,
    ref_from_next: bool,
    tablebase: str | None,
) -> str:
    if tablebase:
        source = f"tablebase-exact ({tablebase})"
    else:
        source = "engine opinion, not tablebase"
    ref_note = (
        "refutation from the next ply's cached best move"
        if ref_from_next
        else "warning: no refutation is stored for this ply"
    )
    return (
        f"engine verdict: {row['judgement']}; {int(row['nodes']):,} nodes; "
        f"win% {float(row['win_before']):.1f} -> {float(row['win_after']):.1f}; "
        f"{ref_note}; {source}."
    )


def _prevalence(
    db: sqlite3.Connection, account: str | None, my_color: str | None, mechanism: str
) -> str:
    """How often this account makes the same mechanism, by count and lost win%.

    The query is the simple indexed one: every mistake+ of the account, with the
    next ply's cached best move as the refutation. Mechanism classification is
    the same pure-Python function used for the ply itself. If the table is empty
    the honest answer is "not measured", not zero.
    """
    if mechanism == "unknown":
        return "not measured (no mechanism to compare)."
    if not account:
        return "not measured (the game has no account)."
    try:
        rows = db.execute(
            "SELECT p.game_id, p.ply, p.fen, p.uci, p.mover, p.loss, "
            "       nxt.best_uci AS ref_uci "
            "FROM plies p "
            "JOIN games g ON g.id = p.game_id "
            "LEFT JOIN plies nxt ON nxt.game_id = p.game_id AND nxt.ply = p.ply + 1 "
            "WHERE g.account = ? AND p.mover = g.my_color AND p.loss >= ? "
            "ORDER BY p.loss DESC",
            (account, winrate.MISTAKE),
        ).fetchall()
    except sqlite3.OperationalError:
        return "not measured (the plies table is unavailable)."
    if not rows:
        return "not measured (no mistakes+ stored for this account)."

    same = 0
    same_loss = 0.0
    total_loss = 0.0
    for item in rows:
        total_loss += float(item["loss"])
        try:
            found, _details = _classify_mechanism(
                item["fen"], item["uci"], item["ref_uci"], item["mover"]
            )
        except Exception:  # noqa: BLE001 - one bad row must not stop the count
            found = "unknown"
        if found == mechanism:
            same += 1
            same_loss += float(item["loss"])
    share = 100.0 * same_loss / total_loss if total_loss > 0 else 0.0
    return (
        f"{same} of {len(rows)} mistakes+ ({100.0 * same / len(rows):.1f}%) "
        f"carry this mechanism, and they are {share:.1f}% of your lost win%."
    )


def explain_ply(
    db: sqlite3.Connection, game_id: str, ply: int, *, nodes: int | None = None
) -> MoveExplanation:
    """Explain one played move from stored analysis.

    Raises ``KeyError`` when the ply (or its game) is not in the store. Missing
    concepts are recomputed from the FEN and moves; a missing refutation is
    reported as such rather than guessed.
    """
    row = db.execute(
        "SELECT * FROM plies WHERE game_id = ? AND ply = ?", (game_id, ply)
    ).fetchone()
    if row is None:
        raise KeyError(f"no ply {ply} for game {game_id!r} in the store")
    game = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if game is None:
        raise KeyError(f"no game {game_id!r} in the store")

    next_ply = _best_and_ref(db, game_id, ply)
    ref_uci = next_ply["best_uci"] if next_ply is not None else None
    ref_from_next = bool(ref_uci)

    mechanism, details = _classify_mechanism(
        row["fen"], row["uci"], ref_uci, row["mover"]
    )
    payload, recomputed = _concept_payload(db, row, ref_uci)

    best_san = row["best_san"]
    ref_san = details.get("ref_san")
    if next_ply is not None and next_ply["best_san"] and ref_san:
        ref_san = next_ply["best_san"]

    tablebase = _tablebase_flag(db, game_id, ply)
    if tablebase:
        evidence = _evidence(row, ref_from_next, tablebase)
    else:
        evidence = _evidence(row, ref_from_next, None)
    if mechanism == "unknown" and "warning" not in evidence.lower():
        evidence = "warning: no usable refutation. " + evidence

    best_vector = payload.get("best") or {}
    if (
        mechanism != "unknown"
        and best_san
        and ref_from_next
        and not recomputed
        and best_vector
    ):
        budget = int(row["nodes"] if nodes is None else nodes)
        depth = _stored_depth(db, row["fen"], int(row["nodes"]))
        deep_enough = depth is None or budget >= depth
        confidence = "high" if deep_enough else "medium"
    elif mechanism != "unknown" and payload:
        confidence = "medium"
    else:
        confidence = "low"

    return MoveExplanation(
        game_id=game_id,
        ply=ply,
        san=row["san"],
        best_san=best_san,
        loss=float(row["loss"]),
        judgement=row["judgement"],
        mechanism=mechanism,
        ref_san=ref_san,
        ref_uci=details.get("ref_uci"),
        claim=_claim(ply, row["mover"], row["san"], float(row["loss"]), mechanism, ref_san),
        evidence=evidence,
        contrast=_contrast(payload),
        counterfactual=_counterfactual(payload, best_san),
        principle=_PRINCIPLE[mechanism],
        prevalence=_prevalence(db, game["account"], game["my_color"], mechanism),
        patch=_PATCH[mechanism],
        confidence=confidence,
        concepts=payload,
        mechanisms=details,
    )


def render(explanation: MoveExplanation, *, width: int = 88) -> str:
    """The human-readable contract, in the style of the research example.

    The board is deliberately omitted: the UI draws it. The text carries the
    played and engine moves, the refutation, the concept numbers and the
    provenance.
    """
    width = max(40, width)
    label = _move_label(
        explanation.ply, "white" if explanation.ply % 2 == 0 else "black",
        explanation.san, explanation.judgement,
    )
    best = explanation.best_san or "not stored"
    result = f"{explanation.game_id}  ply {explanation.ply}  {label}"

    lines = [result]
    lines.append(
        textwrap.fill(
            f"You played {label}.  Engine: {best}.",
            width=width,
            subsequent_indent="  ",
        )
    )
    lines.append(
        textwrap.fill(
            f"Loss: {explanation.loss:.1f} win%.",
            width=width,
            subsequent_indent="  ",
        )
    )
    lines.append("")
    lines.append(
        textwrap.fill(
            f"Why: {explanation.claim}",
            width=width,
            subsequent_indent="     ",
        )
    )
    ref = explanation.ref_san or "not stored"
    if explanation.ref_uci:
        ref += f" ({explanation.ref_uci})"
    lines.append("")
    lines.append(textwrap.fill(f"Refutation: {ref}.", width=width, subsequent_indent="  "))
    lines.append(
        textwrap.fill(
            f"Contrast: {explanation.contrast}", width=width, subsequent_indent="  "
        )
    )
    if explanation.counterfactual:
        lines.append(
            textwrap.fill(
                f"Counterfactual: {explanation.counterfactual}",
                width=width,
                subsequent_indent="  ",
            )
        )
    lines.append(
        textwrap.fill(
            f"Evidence: {explanation.evidence}", width=width, subsequent_indent="  "
        )
    )
    lines.append(
        textwrap.fill(
            f"Principle: {explanation.principle}", width=width, subsequent_indent="  "
        )
    )
    lines.append(
        textwrap.fill(
            f"Prevalence: {explanation.prevalence}", width=width, subsequent_indent="  "
        )
    )
    lines.append(
        textwrap.fill(f"Patch: {explanation.patch}", width=width, subsequent_indent="  ")
    )
    lines.append(f"Confidence: {explanation.confidence}")
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.explain",
        description="Explain one played move from the stored analysis.",
    )
    parser.add_argument("game_id", help="lichess game id")
    parser.add_argument("--ply", type=int, required=True, help="0-based ply")
    parser.add_argument("--json", action="store_true", help="print the dataclass as JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)

    with store.open_db() as db:
        try:
            explanation = explain_ply(db, args.game_id, args.ply)
        except KeyError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(asdict(explanation), indent=2, sort_keys=True))
    else:
        print(render(explanation))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
