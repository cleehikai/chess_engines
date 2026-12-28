"""Where the engine's best moves land, relative to the enemy king.

    python -m trainer.atlas            # about a minute; writes data/hotspots.json

A heatmap of best moves alone mostly shows where moves *can* go. So every count
here is divided by what picking a legal move of the same kind at random would
give: `lift` 3 means the engine chooses that cell three times as often as
chance. Quiet moves, checks and captures are counted apart, because a check is
good for its own reason and would drown out the quiet moves next to it.

The board is folded left to right (files are a distance from the king) and
turned so the mover always plays up the page. `rank` -3 is three ranks on the
mover's side of the enemy king.

Every game falls in one of two halves by a hash of its id. A cell is *reliable*
only if both halves show it, which is the guard against reading a pattern into
a few hundred cells of noise.

Beside the engine's map is yours, under two rules learned the hard way. Only
*clear* positions count, where the second-best move is worse by `CLEAR_GAP`:
elsewhere several moves are as good, and "you did not play the engine's one"
says nothing. And your rate is always set beside your opponents' in the same
games, because a cell everyone misses is a hard cell, not your weakness.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import time
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import chess
import chess.variant

from lab import config

from . import concepts, store

PATH = config.DATA / "hotspots.json"
VERSION = 2

KINDS = ("quiet", "check", "capture")
PHASES = ("opening", "middlegame", "endgame")
SHELTERS = ("bare", "sheltered")

#: Plies skipped at the start: everyone's openings are the same few positions.
MIN_PLY = 8
#: Best moves per half before a cell may be called reliable, and the lift both
#: halves must then show (or fall under the inverse of).
MIN_HALF = 12
MIN_LIFT = 1.3
#: Pulls small cells towards "no effect" before they are drawn.
SHRINK = 5.0
#: Clear chances each side needs in a group before the rates are compared.
MIN_MINE = 15
#: Win% the second-best move must give up for the best one to be "clear", and
#: how much a played move may give up and still count as finding it.
CLEAR_GAP = 8.0
GOOD_ENOUGH = 5.0
#: Expected share of false alarms among the weaknesses reported.
FALSE_ALARMS = 0.10
#: Total win% a missed plan must have cost to be counted as costly.
COSTLY_PLAN = 10.0
EXAMPLES = 6
#: A missed plan was best this many of your turns running (or more).
STANDING_TURNS = 2


def half_of(game_id: str) -> int:
    return hashlib.sha1(game_id.encode()).digest()[0] & 1


def cell_of(board: chess.Board, move: chess.Move) -> tuple[str, int, int]:
    """`(piece, files from the enemy king, ranks past it)` for a move."""
    king = board.king(not board.turn)
    ranks = chess.square_rank(move.to_square) - chess.square_rank(king)
    return (
        chess.piece_name(board.piece_type_at(move.from_square)),
        abs(chess.square_file(move.to_square) - chess.square_file(king)),
        ranks if board.turn else -ranks,
    )


def kind_of(board: chess.Board, move: chess.Move) -> str:
    if board.is_capture(move):
        return "capture"
    return "check" if board.gives_check(move) else "quiet"


def shelter_of(board: chess.Board) -> str:
    """Whether the enemy king has two or more of its own pawns beside it."""
    enemy = not board.turn
    ring = chess.BB_KING_ATTACKS[board.king(enemy)]
    count = (ring & board.pieces_mask(chess.PAWN, enemy)).bit_count()
    return "sheltered" if count >= 2 else "bare"


#: fen, best, played, loss, mine, game, ply, gap to the second-best move
Row = tuple[str, str, str, float, bool, str, int, float]
WIDTH = 10


def tally(rows: Iterable[Row]) -> dict[tuple, list[float]]:
    """Counts per `(phase, shelter, kind, piece, files, ranks)`.

    `[best half 0, best half 1, expected half 0, expected half 1,
      your clear chances, found, win% lost, your opponents' three]`
    """
    out: dict[tuple, list[float]] = defaultdict(lambda: [0.0] * WIDTH)
    for fen, best_uci, played, loss, mine, game, ply, gap in rows:
        board = chess.variant.AtomicBoard(fen)
        if board.king(chess.WHITE) is None or board.king(chess.BLACK) is None:
            continue
        best = chess.Move.from_uci(best_uci)
        legal = list(board.legal_moves)
        if best not in legal:
            continue
        kind = kind_of(board, best)
        stratum = (concepts.phase(board, ply), shelter_of(board), kind)
        # Your score counts every clear chance. The map below cannot: with only
        # one move of a kind there is no choice of square to learn from.
        if gap >= CLEAR_GAP:
            chances = out[stratum + cell_of(board, best)]
            side = 4 if mine else 7
            chances[side] += 1
            chances[side + 1] += played == best_uci or loss < GOOD_ENOUGH
            chances[side + 2] += loss
        same = [move for move in legal if kind_of(board, move) == kind]
        if len(same) < 2:
            continue
        half = half_of(game)
        for move in same:
            out[stratum + cell_of(board, move)][2 + half] += 1 / len(same)
        out[stratum + cell_of(board, best)][half] += 1
    return dict(out)


def merge(parts: Iterable[dict[tuple, list[float]]]) -> dict[tuple, list[float]]:
    out: dict[tuple, list[float]] = {}
    for part in parts:
        for key, values in part.items():
            into = out.setdefault(key, [0.0] * WIDTH)
            for i, value in enumerate(values):
                into[i] += value
    return out


def summarise(values: list[float]) -> dict[str, Any]:
    """One cell as the page shows it."""
    b0, b1, e0, e1, wanted, found, lost, their_wanted, their_found, _ = values
    lifts = [b / e if e else None for b, e in ((b0, e0), (b1, e1))]
    enough = b0 + b1 >= 2 * MIN_HALF or e0 + e1 >= 2 * MIN_HALF
    both = None not in lifts and enough
    reliable = both and (
        (min(b0, b1) >= MIN_HALF and min(lifts) >= MIN_LIFT)
        or (min(e0, e1) >= MIN_HALF and max(lifts) <= 1 / MIN_LIFT)
    )
    return {
        "best": int(b0 + b1), "expected": round(e0 + e1, 1),
        "lift": round((b0 + b1 + SHRINK) / (e0 + e1 + SHRINK), 2),
        "halves": [None if v is None else round(v, 2) for v in lifts],
        "reliable": bool(reliable),
        "wanted": int(wanted), "found": int(found), "lost": round(lost, 1),
        "their_wanted": int(their_wanted), "their_found": int(their_found),
    }


def replication(table: dict[tuple, list[float]], kind: str) -> dict[str, Any]:
    """Do the two halves of the games agree? Correlation of log lift over cells."""
    cells: dict[tuple, list[float]] = {}
    for key, values in table.items():
        if key[2] == kind:
            into = cells.setdefault(key[3:], [0.0] * 4)
            for i in range(4):
                into[i] += values[i]
    # Chosen on what was *available*, never on what was picked, or the test
    # would be run only on the cells that already look strong.
    pairs = [
        (math.log((b0 + 1) / (e0 + 1)), math.log((b1 + 1) / (e1 + 1)))
        for b0, b1, e0, e1 in cells.values() if min(e0, e1) >= MIN_HALF
    ]
    if len(pairs) < 5:
        return {"cells": len(pairs), "r": None}
    n = len(pairs)
    mx, my = (sum(p[i] for p in pairs) / n for i in (0, 1))
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    return {"cells": n, "r": round(sxy / math.sqrt(sxx * syy), 3) if sxx and syy else None}


def _load(db) -> list[Row]:
    rows = db.execute(
        "SELECT p.fen, p.best_uci, p.uci, p.loss, p.mover = g.my_color, p.game_id, p.ply,"
        " p.win_best - p.win_second"
        " FROM plies p JOIN games g ON g.id = p.game_id"
        " WHERE g.pool = 'me' AND p.best_uci IS NOT NULL AND p.ply >= ?"
        " ORDER BY g.created_at, p.game_id, p.ply", (MIN_PLY,),
    ).fetchall()
    seen: set[str] = set()
    out = []
    for row in rows:
        key = " ".join(row[0].split(" ")[:4])
        if key not in seen:
            seen.add(key)
            out.append((row[0], row[1], row[2], float(row[3]), bool(row[4]), row[5], row[6],
                        float(row[7] or 0.0)))
    return out


def standing_misses(db, limit: int = 40) -> dict[str, Any]:
    """Quiet moves that stayed best over several of your turns and never came.

    Broken off when you play the move or the engine stops wanting it, so each
    entry is one idea in one game.
    """
    rows = db.execute(
        "SELECT p.game_id, p.ply, p.fen, p.best_uci, p.best_san, p.uci, p.loss"
        " FROM plies p JOIN games g ON g.id = p.game_id"
        " WHERE g.pool = 'me' AND p.mover = g.my_color AND p.best_uci IS NOT NULL"
        " ORDER BY p.game_id, p.ply"
    ).fetchall()
    runs, current = [], None
    for game, ply, fen, best, san, played, loss in rows:
        same = (current and current["game"] == game and current["uci"] == best
                and current["ply"] + 2 * current["turns"] == ply)
        if same:
            current["turns"] += 1
            current["lost"] += loss
            current["played"] = played == best
        else:
            if current:
                runs.append(current)
            current = {"game": game, "ply": ply, "fen": fen, "uci": best, "san": san,
                       "turns": 1, "lost": loss, "played": played == best}
        if played == best:
            runs.append(current)
            current = None
    if current:
        runs.append(current)
    asked = [run for run in runs if run["turns"] >= STANDING_TURNS]
    missed = []
    by_piece: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for run in asked:
        board = chess.variant.AtomicBoard(run["fen"])
        move = chess.Move.from_uci(run["uci"])
        if move not in board.legal_moves or kind_of(board, move) != "quiet":
            continue
        piece = chess.piece_name(board.piece_type_at(move.from_square))
        by_piece[piece][0] += 1
        if not run["played"]:
            by_piece[piece][1] += 1
            missed.append({**run, "piece": piece, "lost": round(run["lost"], 1)})
    missed.sort(key=lambda run: -run["lost"])
    return {
        "runs": sum(n for n, _ in by_piece.values()), "missed": len(missed),
        "costly": sum(run["lost"] >= COSTLY_PLAN for run in missed),
        "by_piece": {k: {"runs": n, "missed": m} for k, (n, m) in sorted(by_piece.items())},
        "worst": missed[:limit],
    }


def _examples(rows: list[Row]) -> dict[str, list[dict[str, Any]]]:
    """Your costliest misses for each cell, from different games."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fen, best_uci, played, loss, mine, game, ply, _gap in sorted(rows, key=lambda r: -r[3]):
        if not mine or played == best_uci or loss < 5:
            continue
        board = chess.variant.AtomicBoard(fen)
        best = chess.Move.from_uci(best_uci)
        if best not in board.legal_moves:
            continue
        piece, files, ranks = cell_of(board, best)
        bucket = out[f"{kind_of(board, best)}/{piece}/{files}/{ranks}"]
        if len(bucket) < EXAMPLES and all(item["game"] != game for item in bucket):
            bucket.append({"fen": fen, "uci": best_uci, "san": board.san(best),
                           "played": board.san(chess.Move.from_uci(played)),
                           "loss": round(loss, 1), "game": game, "ply": ply})
    return dict(out)


def build(db, workers: int | None = None) -> dict[str, Any]:
    rows = _load(db)
    workers = workers or max(1, min(6, (os.cpu_count() or 2) // 2))
    size = 2000
    chunks = [rows[i:i + size] for i in range(0, len(rows), size)]
    if workers == 1 or len(chunks) < 2:
        table = merge(map(tally, chunks))
    else:
        with ProcessPoolExecutor(workers) as pool:
            table = merge(pool.map(tally, chunks))
    mine = [row for row in rows if row[4]]
    return {
        "version": VERSION, "built_at": time.time(),
        "positions": len(rows), "games": len({row[5] for row in rows}),
        "mine": {
            "positions": len(mine),
            "clear": sum(row[7] >= CLEAR_GAP for row in mine),
        },
        "replication": {kind: replication(table, kind) for kind in KINDS},
        "cells": [[*key, *(round(v, 3) for v in values)]
                  for key, values in sorted(table.items())],
        "examples": _examples(rows),
        "standing": standing_misses(db),
    }


def save(result: dict[str, Any], path: Path = PATH) -> None:
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(result), encoding="utf-8")
    partial.replace(path)


def load(path: Path = PATH) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if data.get("version") == VERSION else None


def view(
    data: dict[str, Any], *, kind: str = "quiet", piece: str = "knight",
    phase: str = "", shelter: str = "",
) -> dict[str, Any]:
    """One map: every cell for a piece, plus how you do there."""
    if kind not in KINDS or piece not in chess.PIECE_NAMES[1:]:
        raise ValueError("no such map")
    if phase and phase not in PHASES or shelter and shelter not in SHELTERS:
        raise ValueError("no such filter")
    cells: dict[tuple[int, int], list[float]] = {}
    total = [0.0] * WIDTH
    for p, s, k, name, files, ranks, *values in data["cells"]:
        if k != kind or phase and p != phase or shelter and s != shelter:
            continue
        for i, value in enumerate(values):
            total[i] += value
        if name == piece:
            into = cells.setdefault((files, ranks), [0.0] * WIDTH)
            for i, value in enumerate(values):
                into[i] += value
    rows = []
    for (files, ranks), values in sorted(cells.items()):
        key = f"{kind}/{piece}/{files}/{ranks}"
        rows.append({"files": files, "ranks": ranks, **summarise(values),
                     "examples": data["examples"].get(key, [])})
    return {
        "kind": kind, "piece": piece, "phase": phase, "shelter": shelter, "cells": rows,
        "find_rate": total[5] / total[4] if total[4] else None,
        "their_rate": total[8] / total[7] if total[7] else None,
        "min_mine": MIN_MINE, "replication": data["replication"][kind],
        "positions": data["positions"], "games": data["games"], "built_at": data["built_at"],
    }


def flag_false_alarms(p_values: list[float], share: float = FALSE_ALARMS) -> list[bool]:
    """Benjamini-Hochberg: which results survive having looked at all of them.

    With a hundred-odd cells, a few look bad by luck alone. This keeps the
    expected share of lucky ones among those reported under `share`.
    """
    order = sorted(range(len(p_values)), key=p_values.__getitem__)
    keep = 0
    for place, i in enumerate(order, 1):
        if p_values[i] <= share * place / len(p_values):
            keep = place
    kept = set(order[:keep])
    return [i in kept for i in range(len(p_values))]


def worse_than(found: float, wanted: float, their_found: float, their_wanted: float) -> float:
    """One-sided p-value that you find these less often than your opponents do."""
    pooled = (found + their_found) / (wanted + their_wanted)
    spread = math.sqrt(pooled * (1 - pooled) * (1 / wanted + 1 / their_wanted))
    if not spread:
        return 1.0
    z = (their_found / their_wanted - found / wanted) / spread
    return 0.5 * math.erfc(z / math.sqrt(2))


def _against_opponents(groups: dict[tuple, list[float]]) -> list[dict[str, Any]]:
    out = []
    for key, v in groups.items():
        if min(v[4], v[7]) < MIN_MINE:
            continue
        out.append({
            "key": key, "wanted": int(v[4]), "found": int(v[5]), "lost": round(v[6], 1),
            "rate": v[5] / v[4], "their_rate": v[8] / v[7], "their_wanted": int(v[7]),
            "p": worse_than(v[5], v[4], v[8], v[7]),
        })
    for row, real in zip(out, flag_false_alarms([row["p"] for row in out]), strict=True):
        row["weakness"] = real
    out.sort(key=lambda row: -row["lost"])
    return out


def families(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Clear chances by kind of move and piece, costliest first."""
    groups: dict[tuple, list[float]] = {}
    for _phase, _shelter, kind, piece, _files, _ranks, *values in data["cells"]:
        into = groups.setdefault((kind, piece), [0.0] * WIDTH)
        for i, value in enumerate(values):
            into[i] += value
    return [{**row, "kind": row["key"][0], "piece": row["key"][1]}
            for row in _against_opponents(groups)]


def blind_spots(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Single cells where you do worse than your opponents, by more than luck.

    Usually empty, and that is an answer: one player's games rarely hold enough
    clear chances per cell to single one out.
    """
    groups: dict[tuple, list[float]] = {}
    for _phase, _shelter, *key, a, b, c, d, e, f, g, h, i, j in data["cells"]:
        into = groups.setdefault(tuple(key), [0.0] * WIDTH)
        for at, value in enumerate((a, b, c, d, e, f, g, h, i, j)):
            into[at] += value
    return [
        {**row, "kind": row["key"][0], "piece": row["key"][1],
         "files": row["key"][2], "ranks": row["key"][3]}
        for row in _against_opponents(groups) if row["weakness"]
    ]


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trainer.atlas", description=__doc__)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--out", type=Path, default=PATH)
    args = parser.parse_args(list(argv) if argv is not None else None)
    started = time.time()
    with store.open_db() as db:
        result = build(db, args.workers)
    save(result, args.out)
    print(f"atlas: {result['positions']:,} positions, {result['games']:,} games, "
          f"{time.time() - started:.0f}s -> {args.out}")
    print("agreement between halves:", result["replication"])
    print("standing plans missed:", result["standing"]["missed"], "of",
          result["standing"]["runs"], "costly:", result["standing"]["costly"])
    for row in families(result):
        print(f"  {row['kind']:7} {row['piece']:6} you {row['rate']:.0%} of {row['wanted']}, "
              f"opponents {row['their_rate']:.0%}, {row['lost']:.0f} win% lost"
              f"{'  <- weaker than opponents' if row['weakness'] else ''}")
    print("single cells that stand out:", blind_spots(result) or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
