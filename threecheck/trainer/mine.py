"""Mine a 3-check puzzle corpus from rated Lichess games.

The question a puzzle answers is not "what is the best move" in the abstract —
it is "where does a checking move matter so much that the alternative is
clearly worse". So the miner screens every position with Fairy-Stockfish at a
fixed node budget, keeps positions where the best move gives check and the
second-best is at least `min_gap` win% behind, and stores a short engine line.

    python -m threecheck.trainer.mine --games 5 --nodes 150000

Output: `threecheck/data/puzzles.json`. The corpus is deduplicated on the
position and on the solution, because 3-check openings are narrow and
unrelated games reach the same critical position constantly.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import random
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import chess
import chess.engine
import chess.pgn
import chess.variant

from ..lab import config, fsf

USERS = (
    "VariantsOnly",
    "gavity",
    "Shield_Winner",
    "fireatash",
    "SuperbAmir",
    "HomayooonT",
    "the_blunder_king",
    "KrasnayaZvezda",
)

USER_AGENT = "variant-lab/0.1 (local research; contact: local)"


def win_percent(cp: int) -> float:
    """Lichess's cp -> expected score logistic."""
    if cp >= 9_000:
        return 100.0
    if cp <= -9_000:
        return 0.0
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def fetch_games(user: str, count: int) -> str:
    query = urllib.parse.urlencode({
        "perfType": "threeCheck",
        "max": count,
        "pgnInJson": "true",
        "clocks": "false",
        "evals": "false",
        "opening": "false",
    })
    url = f"https://lichess.org/api/games/user/{user}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", "replace")


@dataclass
class Candidate:
    fen: str
    solver: str
    solution: list[str]
    solution_san: list[str]
    themes: list[str]
    phase: str
    motive: str
    win_before: float
    win_second: float
    gap: float
    ply: int
    game_id: str
    players: str

    def to_json(self) -> dict:
        key = self.fen + "|" + " ".join(self.solution)
        return {
            "id": "tc-" + hashlib.sha1(key.encode()).hexdigest()[:12],
            "fen": self.fen,
            "solver": self.solver,
            "solution": self.solution,
            "solution_san": self.solution_san,
            "themes": self.themes,
            "phase": self.phase,
            "motive": self.motive,
            "source": "lichess",
            "win_before": round(self.win_before, 1),
            "win_second": round(self.win_second, 1),
            "unique_gap": round(self.gap, 1),
            "ply": self.ply,
            "game_id": self.game_id,
            "players": self.players,
        }


def phase_of(board: chess.variant.ThreeCheckBoard, ply: int) -> str:
    if ply < 16:
        return "opening"
    material = 0
    for piece_type, value in [
        (chess.PAWN, 100), (chess.KNIGHT, 310), (chess.BISHOP, 345),
        (chess.ROOK, 500), (chess.QUEEN, 980),
    ]:
        material += value * (
            len(board.pieces(piece_type, chess.WHITE))
            + len(board.pieces(piece_type, chess.BLACK))
        )
    if material <= 2_300 or not board.queens:
        return "endgame"
    return "middlegame"


def themes_of(
    board: chess.variant.ThreeCheckBoard,
    move: chess.Move,
    *,
    ply: int,
    win_before: float,
    gives_check: bool,
    mate: bool,
) -> list[str]:
    themes: list[str] = []
    if not gives_check:
        return themes
    remaining = board.remaining_checks[board.turn]
    piece = board.piece_at(move.from_square)
    if mate:
        themes.append("mate")
    if remaining == 1:
        themes.append("third-check")
    else:
        themes.append("check")
    if board.is_check():
        themes.append("cross-check")
    if piece and piece.piece_type == chess.QUEEN:
        themes.append("queen-check")
    if remaining == 2:
        themes.append("counter-management")
    if ply < 16:
        themes.append("opening-lines")
    if win_before >= 85:
        themes.append("conversion")
    if piece and piece.piece_type in (chess.BISHOP, chess.ROOK, chess.QUEEN):
        themes.append("king-lines")
    if not mate and remaining > 1:
        themes.append("forcing-checks")
    return themes


def primary_theme(themes: list[str]) -> str:
    order = [
        "third-check", "mate", "cross-check", "queen-check",
        "counter-management", "forcing-checks", "king-lines",
        "opening-lines", "conversion", "check",
    ]
    for theme in order:
        if theme in themes:
            return theme
    return "check"


def line_from_pv(board: chess.variant.ThreeCheckBoard, pv: list[chess.Move]) -> tuple[list[str], list[str]]:
    """Turn an engine PV into a legal, alternating solution line.

    Truncates at the first illegal move, which should not happen but is cheaper
    to tolerate than to crash a mining run over.
    """
    replay = board.copy(stack=False)
    uci: list[str] = []
    san: list[str] = []
    for move in pv:
        if move not in replay.legal_moves:
            break
        san.append(replay.san(move))
        uci.append(move.uci())
        replay.push(move)
    return uci, san


def analyse_game(
    engine: chess.engine.SimpleEngine,
    game: chess.pgn.Game,
    *,
    nodes: int,
    min_gap: float,
    min_win: float,
    max_win: float,
) -> list[Candidate]:
    game_id = game.headers.get("GameId", "?")
    players = f"{game.headers.get('White', '?')} vs {game.headers.get('Black', '?')}"
    board = chess.variant.ThreeCheckBoard()
    node = game.next()
    candidates: list[Candidate] = []
    ply = 0

    while node is not None:
        try:
            move = board.parse_san(node.san())
        except ValueError:
            break
        if ply >= 6 and not board.is_game_over(claim_draw=True):
            if len(list(board.legal_moves)) > 1:
                infos = engine.analyse(
                    board, chess.engine.Limit(nodes=nodes), multipv=5
                )
                if len(infos) >= 2 and infos[0].get("pv"):
                    best = infos[0]["pv"][0]
                    pov = infos[0]["score"].pov(board.turn)
                    cp = pov.score(mate_score=10_000)
                    win_before = win_percent(cp)

                    # The meaningful comparison is the best *non-checking*
                    # move, not the second-best move overall: when a position
                    # is winning, several checks can all win, and a puzzle
                    # should still teach "find the check".
                    win_alternative = 0.0
                    for info in infos[1:]:
                        if not info.get("pv"):
                            continue
                        alternative = info["pv"][0]
                        if not board.gives_check(alternative):
                            win_alternative = win_percent(
                                info["score"].pov(board.turn).score(mate_score=10_000)
                            )
                            break
                    gap = win_before - win_alternative
                    gives = board.gives_check(best)
                    remaining = board.remaining_checks[board.turn]
                    mate = _is_mate_in_one(board, best)
                    # A final check or mate is a puzzle even in an already
                    # winning position: the point is to find the game-ending
                    # move. For ordinary checks, demand a sharp position and a
                    # real gap over the best non-checking move, otherwise the
                    # "answer" is one of several equally good moves and the
                    # puzzle is unfair.
                    if remaining == 1 or mate:
                        unique_enough = win_before >= min_win
                    else:
                        unique_enough = (
                            min_win <= win_before <= max_win and gap >= min_gap
                        )
                    if (
                        best in board.legal_moves
                        and gives
                        and unique_enough
                    ):
                        pv = infos[0]["pv"][:3]
                        # A final check or mate ends the game on move one.
                        line = pv[:1] if (remaining == 1 or mate) else pv
                        if len(line) >= 1 and (remaining == 1 or mate or len(line) >= 3):
                            uci, san = line_from_pv(board, line)
                            if uci:
                                themes = themes_of(
                                    board, best, ply=ply, win_before=win_before,
                                    gives_check=gives, mate=mate,
                                )
                                candidates.append(Candidate(
                                    fen=board.fen(),
                                    solver="white" if board.turn == chess.WHITE else "black",
                                    solution=uci,
                                    solution_san=san,
                                    themes=themes or ["check"],
                                    phase=phase_of(board, ply),
                                    motive="save" if board.is_check() else "win",
                                    win_before=win_before,
                                    win_second=win_alternative,
                                    gap=gap,
                                    ply=ply,
                                    game_id=game_id,
                                    players=players,
                                ))
        board.push(move)
        node = node.next()
        ply += 1
    return candidates


def _is_mate_in_one(board: chess.variant.ThreeCheckBoard, move: chess.Move) -> bool:
    replay = board.copy(stack=False)
    replay.push(move)
    return replay.is_checkmate()


def select(candidates: list[Candidate], limit: int) -> list[Candidate]:
    """Deduplicate, then keep a spread across the primary themes.

    Sorting by gap alone over-represents `third-check` positions (they are the
    most lopsided and the most common in short games). A per-theme cap keeps
    the corpus teachable rather than just sharp, and a reserve for ordinary
    checks keeps it from collapsing into a mate-in-one set.
    """
    seen_positions: set[str] = set()
    seen_solutions: set[str] = set()
    unique: list[Candidate] = []
    for candidate in sorted(candidates, key=lambda c: (-c.gap, -c.win_before)):
        position_key = candidate.fen.split(" ")[0] + " " + candidate.fen.split(" ")[1]
        solution_key = candidate.fen + "|" + " ".join(candidate.solution)
        if position_key in seen_positions or solution_key in seen_solutions:
            continue
        seen_positions.add(position_key)
        seen_solutions.add(solution_key)
        unique.append(candidate)

    terminal = [c for c in unique if {"third-check", "mate"} & set(c.themes)]
    ordinary = [c for c in unique if not ({"third-check", "mate"} & set(c.themes))]

    # At most 40% of the corpus may be game-ending checks; the rest has to
    # teach the build-up (queen checks, line pressure, consecutive checks).
    terminal_cap = max(6, int(limit * 0.4))
    chosen = terminal[:terminal_cap] + ordinary[: limit - min(terminal_cap, len(terminal))]
    if len(chosen) < limit:
        extras = ordinary[len(chosen) - min(terminal_cap, len(terminal)):]
        chosen.extend(extras[: limit - len(chosen)])
    if len(chosen) < limit:
        chosen.extend(terminal[terminal_cap:][: limit - len(chosen)])

    # Spread the ordinary part across primary themes so one sharp pattern does
    # not dominate.
    buckets: dict[str, list[Candidate]] = {}
    for candidate in chosen:
        buckets.setdefault(primary_theme(candidate.themes), []).append(candidate)
    spread: list[Candidate] = []
    per_theme = max(6, limit // max(len(buckets), 1))
    for theme in sorted(buckets, key=lambda t: -len(buckets[t])):
        spread.extend(buckets[theme][:per_theme])
    for candidate in chosen:
        if len(spread) >= limit:
            break
        if candidate not in spread:
            spread.append(candidate)
    return sorted(spread[:limit], key=lambda c: (-c.gap, -c.win_before))


def top_users(count: int = 100) -> list[str]:
    """The current three-check leaderboard, used to diversify the corpus."""
    url = f"https://lichess.org/api/player/top/{count}/threeCheck"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.load(response)
    return [user["username"] for user in data.get("users", [])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", nargs="*", default=list(USERS))
    parser.add_argument("--top", type=int, default=0,
                        help="use the top N three-check players instead of --users")
    parser.add_argument("--games", type=int, default=5, help="games per user")
    parser.add_argument("--nodes", type=int, default=120_000)
    parser.add_argument("--min-gap", type=float, default=4.0)
    parser.add_argument("--min-win", type=float, default=48.0)
    parser.add_argument("--max-win", type=float, default=95.0)
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--out", type=Path, default=config.DATA / "puzzles.json")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)

    if args.top:
        try:
            args.users = top_users(args.top)
        except Exception as exc:
            print(f"could not fetch the leaderboard ({exc}); using defaults")
    print(f"mining {len(args.users)} users x {args.games} games at {args.nodes:,} nodes")

    random.seed(args.seed)
    all_candidates: list[Candidate] = []
    started = time.perf_counter()

    cfg = fsf.FsfConfig(nodes=args.nodes)
    with fsf.open_engine(cfg) as engine:
        for user in args.users:
            try:
                pgn = fetch_games(user, args.games)
            except Exception as exc:
                print(f"  {user}: fetch failed ({exc})", flush=True)
                continue
            games = 0
            stream = io.StringIO(pgn)
            while games < args.games:
                game = chess.pgn.read_game(stream)
                if game is None:
                    break
                if game.headers.get("Variant") != "Three-check":
                    continue
                try:
                    found = analyse_game(
                        engine, game,
                        nodes=args.nodes,
                        min_gap=args.min_gap,
                        min_win=args.min_win,
                        max_win=args.max_win,
                    )
                except Exception as exc:
                    print(f"  {user}: game skipped ({type(exc).__name__}: {exc})", flush=True)
                    continue
                games += 1
                all_candidates.extend(found)
                print(f"  {user}: game {games} -> {len(found)} candidates "
                      f"(total {len(all_candidates)})", flush=True)
            time.sleep(0.4)

    chosen = select(all_candidates, args.limit)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": f"Lichess rated three-check; Fairy-Stockfish {cfg.name} "
                  f"({args.nodes:,} nodes, MultiPV 2)",
        "criteria": {
            "best_move_gives_check": True,
            "min_gap_win_percent": args.min_gap,
            "min_win_percent": args.min_win,
        },
        "count": len(chosen),
        "puzzles": [c.to_json() for c in chosen],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    elapsed = time.perf_counter() - started
    print(f"\n{len(all_candidates)} candidates -> {len(chosen)} selected")
    print(f"wrote {args.out} in {elapsed:.1f}s")
    print("next: accept alternative solutions with "
          "`python -m threecheck.trainer.alternatives --variant 3check`")
    for theme, count in sorted(
        ((theme, sum(1 for c in chosen if theme in c.themes)) for theme in {
            t for c in chosen for t in c.themes
        }), key=lambda kv: -kv[1]
    ):
        print(f"  {theme:<22} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

