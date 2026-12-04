"""Accept every equally good answer to a puzzle.

A puzzle's stored line is the engine's *best* move, but "best" is often one of
several moves that win by the same amount. Marking one of the others wrong is
a bug in the trainer, not a lesson. This script analyses every puzzle with
Fairy-Stockfish, finds the moves within a centipawn tolerance of the best, and
stores a legal continuation for each.

    python -m threecheck.trainer.alternatives --variant both
    python -m threecheck.trainer.alternatives --variant 3check --nodes 200000

Outputs:

* `threecheck/data/puzzles.json` — each puzzle gains a `lines` list.
* `atomic/data/puzzle_alternatives.json` — keyed by atomic puzzle id.

The primary line is kept first and unchanged, so the corpus stays comparable
to what was measured before; the alternatives are additive.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import chess
import chess.engine
import chess.variant

from ..lab import config as tc_config
from ..lab import fsf as tc_fsf


def atomic_paths():
    import sys

    root = tc_config.ROOT.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from atomic.lab import config as a_config
    from atomic.lab import fsf as a_fsf

    return a_config, a_fsf


def score_cp(info: dict, turn: chess.Color) -> int:
    score = info["score"].pov(turn)
    if score.is_mate():
        mate = score.mate()
        return 100_000 if mate and mate > 0 else -100_000
    return int(score.score())


def legal_pv(board: chess.Board, pv: list[chess.Move], limit: int = 3) -> list[chess.Move]:
    replay = board.copy(stack=False)
    out: list[chess.Move] = []
    for move in pv[:limit]:
        if move not in replay.legal_moves:
            break
        out.append(move)
        replay.push(move)
    return out


def line_san(board: chess.Board, line: list[chess.Move]) -> list[str]:
    replay = board.copy(stack=False)
    out: list[str] = []
    for move in line:
        if move not in replay.legal_moves:
            break
        out.append(replay.san(move))
        replay.push(move)
    return out


def ends_game(variant: str, board: chess.Board, move: chess.Move) -> bool:
    child = board.copy(stack=False)
    child.push(move)
    if child.is_game_over(claim_draw=True):
        return True
    if variant == "3check" and getattr(child, "is_variant_end", lambda: False)():
        return True
    if variant == "atomic" and getattr(child, "is_variant_end", lambda: False)():
        return True
    return False


def build_continuation(
    variant: str,
    engine: chess.engine.SimpleEngine,
    board: chess.Board,
    move: chess.Move,
    pv: list[chess.Move],
    nodes: int,
) -> list[chess.Move]:
    """A 1- or 3-ply line starting with `move`, always legal."""
    if ends_game(variant, board, move) or len(pv) <= 1:
        return [move]
    line = legal_pv(board, pv, 3)
    if len(line) >= 3 and line[0] == move:
        return line[:3]
    # The PV was short (or started elsewhere); fill it with two searches.
    line = [move]
    replay = board.copy(stack=False)
    replay.push(move)
    for _ in range(2):
        if replay.is_game_over(claim_draw=True):
            break
        infos = engine.analyse(replay, chess.engine.Limit(nodes=nodes), multipv=1)
        if not infos or not infos[0].get("pv"):
            break
        reply = infos[0]["pv"][0]
        if reply not in replay.legal_moves:
            break
        line.append(reply)
        replay.push(reply)
    return line


def analyse_lines(
    variant: str,
    engine: chess.engine.SimpleEngine,
    board: chess.Board,
    *,
    nodes: int,
    tolerance_cp: int,
    max_lines: int = 4,
) -> list[dict]:
    """The primary move plus every legal move within `tolerance_cp` of it."""
    infos = engine.analyse(
        board, chess.engine.Limit(nodes=nodes), multipv=6
    )
    if not infos or not infos[0].get("pv"):
        return []

    best_cp = score_cp(infos[0], board.turn)
    if best_cp <= -800:
        # A lost position has no "equally good" alternatives worth teaching.
        infos_for_accept = infos[:1]
    else:
        infos_for_accept = []
        for info in infos:
            if not info.get("pv"):
                continue
            move = info["pv"][0]
            if move not in board.legal_moves:
                continue
            cp = score_cp(info, board.turn)
            if best_cp >= 90_000:
                # Any positive mate is equally decisive for puzzle purposes.
                if cp >= 90_000:
                    infos_for_accept.append(info)
            elif abs(best_cp - cp) <= tolerance_cp:
                infos_for_accept.append(info)
        if not infos_for_accept:
            infos_for_accept = infos[:1]

    lines: list[dict] = []
    seen: set[str] = set()
    for info in infos_for_accept[:max_lines]:
        move = info["pv"][0]
        if move.uci() in seen:
            continue
        seen.add(move.uci())
        line = build_continuation(
            variant, engine, board, move, info.get("pv") or [], nodes
        )
        if not line:
            continue
        lines.append({
            "solution": [m.uci() for m in line],
            "solution_san": line_san(board, line),
            "cp": score_cp(info, board.turn),
        })
    return lines


def merge_primary(primary: dict, alternatives: list[dict]) -> list[dict]:
    """Primary line first, then alternatives that start with a different move."""
    merged = [primary]
    seen = {primary["solution"][0]} if primary.get("solution") else set()
    for line in alternatives:
        if not line.get("solution"):
            continue
        if line["solution"][0] in seen:
            continue
        seen.add(line["solution"][0])
        merged.append(line)
    return merged


def fix_threecheck(args: argparse.Namespace) -> int:
    path = tc_config.DATA / "puzzles.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = tc_fsf.FsfConfig(nodes=args.nodes)
    changed = 0
    with tc_fsf.open_engine(cfg) as engine:
        for i, entry in enumerate(data["puzzles"], 1):
            board = chess.variant.ThreeCheckBoard(entry["fen"])
            alternatives = analyse_lines(
                "3check", engine, board,
                nodes=args.nodes, tolerance_cp=args.tolerance_cp,
            )
            primary = {
                "solution": entry["solution"],
                "solution_san": entry["solution_san"],
                "cp": None,
                "primary": True,
            }
            lines = merge_primary(primary, alternatives)
            if len(lines) > len(entry.get("lines", [])):
                changed += 1
            entry["lines"] = lines
            if i % 10 == 0:
                print(f"  3check {i}/{len(data['puzzles'])}", flush=True)
    data["alternatives"] = {
        "nodes": args.nodes,
        "tolerance_cp": args.tolerance_cp,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": f"Fairy-Stockfish {cfg.name}, MultiPV 6",
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"3check: {changed} puzzles gained alternatives -> {path}")
    return 0


def fix_atomic(args: argparse.Namespace) -> int:
    a_config, a_fsf = atomic_paths()
    db_path = a_config.DATA / "trainer.sqlite"
    if not db_path.exists():
        print(f"atomic trainer DB not found at {db_path}; skipping")
        return 0
    out_path = a_config.DATA / "puzzle_alternatives.json"
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = list(db.execute(
            "select id, fen, solver, solution, solution_san from puzzles"
        ))
    finally:
        db.close()

    cfg = a_fsf.FsfConfig(nodes=args.nodes)
    result: dict[str, list[dict]] = {}
    with a_fsf.open_engine(cfg) as engine:
        for i, (pid, fen, solver, solution, san) in enumerate(rows, 1):
            board = chess.variant.AtomicBoard(fen)
            alternatives = analyse_lines(
                "atomic", engine, board,
                nodes=args.nodes, tolerance_cp=args.tolerance_cp,
            )
            primary = {
                "solution": json.loads(solution),
                "solution_san": json.loads(san),
                "cp": None,
                "primary": True,
            }
            result[pid] = merge_primary(primary, alternatives)
            if i % 50 == 0:
                print(f"  atomic {i}/{len(rows)}", flush=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "nodes": args.nodes,
        "tolerance_cp": args.tolerance_cp,
        "source": f"Fairy-Stockfish {cfg.name}, MultiPV 6",
        "puzzles": result,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"atomic: wrote {len(result)} puzzles -> {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=["atomic", "3check", "both"], default="both")
    parser.add_argument("--nodes", type=int, default=200_000)
    parser.add_argument("--tolerance-cp", type=int, default=40)
    args = parser.parse_args(argv)
    if args.variant in ("3check", "both"):
        fix_threecheck(args)
    if args.variant in ("atomic", "both"):
        fix_atomic(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
