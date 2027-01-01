"""The training bank: clear quiet moves from games you have never seen.

    python -m trainer.gym_bank --per-family 130 --minutes 40

See `docs/training-spec.md`. Reads the Lichess dumps already on disk (nothing
is downloaded), takes one position from each game, and keeps it only if one
move is best at three budgets by a clear margin. Safe to stop and run again:
finished positions are saved as they come, games already looked at are skipped,
and a position never changes the pool it was put in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import chess
import chess.engine
import chess.variant

from lab import config

from . import analysis, atlas, dump, fsfnet, mine, store, winrate

PATH = config.DATA / "gym.sqlite"

FAMILIES = ("queen", "bishop", "rook", "knight", "pawn", "king")
MIXER = "mixer"

#: (nodes, win% the second choice must give up). Same best move at each.
STAGES = ((20_000, 8.0), (400_000, 10.0), (2_000_000, 10.0))
#: Budget for scoring every legal move, and what still counts as good.
TABLE_NODES = 2_000_000
GOOD_ENOUGH = atlas.GOOD_ENOUGH

MIN_ELO = 1700
MIN_PLY, MAX_PLY = 10, 60
MIN_LEGAL = 10

FORMS = 8
PER_FORM = 4               # test positions per family in one checkup
MIXERS_PER_FORM = 6

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id       TEXT PRIMARY KEY,
    fen      TEXT NOT NULL,
    key      TEXT NOT NULL UNIQUE,   -- FEN without move counters
    family   TEXT NOT NULL,          -- a piece, or 'mixer'
    kind     TEXT NOT NULL,          -- quiet | check | capture
    best     TEXT NOT NULL,
    good     TEXT NOT NULL,          -- JSON list: every move that counts
    moves    TEXT NOT NULL,          -- JSON {uci: win% for the mover}
    pv       TEXT NOT NULL,          -- JSON list of uci
    rank     INTEGER,                -- the net's own ranking of the best move
    game     TEXT NOT NULL,
    ply      INTEGER NOT NULL,
    played   TEXT NOT NULL,          -- what was played in that game
    elo      INTEGER,
    pool     TEXT,                   -- 'practice' or 'checkup'; fixed once set
    form     INTEGER,                -- which checkup, from 1
    seq      INTEGER,                -- order within its pool and family
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS looked (game TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS answers (
    id       INTEGER PRIMARY KEY,
    item     TEXT NOT NULL REFERENCES items(id),
    mode     TEXT NOT NULL,          -- practice | review | probe | checkup
    form     INTEGER,
    uci      TEXT,                   -- NULL when you passed
    correct  INTEGER NOT NULL,
    lost     REAL NOT NULL,          -- win% given up
    ms       INTEGER,
    at       REAL NOT NULL,
    verdict  TEXT,                   -- your call: winning | equal | losing
    listed   TEXT                    -- JSON list of uci, your answer first
);
CREATE UNIQUE INDEX IF NOT EXISTS answers_once
    ON answers(item, mode) WHERE mode != 'review';
CREATE TABLE IF NOT EXISTS reviews (
    item     TEXT PRIMARY KEY REFERENCES items(id),
    step     INTEGER NOT NULL,       -- how many intervals have been passed
    due_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plan (
    family   TEXT PRIMARY KEY,
    role     TEXT NOT NULL,          -- practice | comparison
    pair     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@contextmanager
def open_gym(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(path or PATH, timeout=30.0)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=30000")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(_SCHEMA)
        have = {row["name"] for row in db.execute("PRAGMA table_info(answers)")}
        for column in ("verdict", "listed"):        # added after answers existed
            if column not in have:
                db.execute(f"ALTER TABLE answers ADD COLUMN {column} TEXT")
        yield db
    finally:
        db.close()


def key_of(fen: str) -> str:
    return " ".join(fen.split(" ")[:4])


def family_of(board: chess.Board, move: chess.Move) -> tuple[str, str]:
    """`(family, kind)`: quiet moves by piece, everything else a mixer."""
    kind = atlas.kind_of(board, move)
    if kind != "quiet":
        return MIXER, kind
    return chess.piece_name(board.piece_type_at(move.from_square)), kind


# -- finding positions -----------------------------------------------------


def pick(game: dump.RawGame, identifier: str) -> tuple[str, int, str] | None:
    """One position from a game, chosen by its id: `(fen, ply, move played)`."""
    sans = game.moves()
    last = min(MAX_PLY, len(sans) - 1)
    if last < MIN_PLY:
        return None
    rng = random.Random(identifier)
    ply = rng.randint(MIN_PLY, last)
    board = chess.variant.AtomicBoard()
    try:
        for san in sans[:ply]:
            board.push_san(san)
        played = board.parse_san(sans[ply]).uci()
    except ValueError:
        return None
    if board.is_check() or board.legal_moves.count() < MIN_LEGAL:
        return None
    return board.fen(), ply, played


def games(months: Iterable[str], skip: set[str], account: set[str]) -> Iterator[tuple[str, dump.RawGame]]:
    """Unseen games, taking a slice of each month in turn so no month dominates."""
    streams = [
        dump.read(dump.DUMPS / f"lichess_db_atomic_rated_{month}.pgn.zst") for month in months
    ]
    while streams:
        for stream in list(streams):
            for _ in range(200):
                game = next(stream, None)
                if game is None:
                    streams.remove(stream)
                    break
                if not mine.eligible(game, min_elo=MIN_ELO, min_ply=MIN_PLY + 2):
                    continue
                players = {game.headers.get(c, "").lower() for c in ("White", "Black")}
                identifier = mine.game_id(game)
                if identifier and identifier not in skip and not players & account:
                    yield identifier, game


def search(
    pool: analysis.EnginePool, board: chess.Board, nodes: int, multipv: int
) -> list[analysis.Line]:
    infos = pool.engine().analyse(
        board, chess.engine.Limit(nodes=nodes), multipv=multipv, game=object()
    )
    return analysis._read_infos(infos)[0]


def judge(
    fen: str, pool: analysis.EnginePool, model: winrate.WinModel, wanted,
) -> dict[str, Any] | None:
    """The position as a bank item, or None if no single move clearly stands out.

    `wanted(family)` is asked after the cheap look, so a full family costs no
    deep searches.
    """
    board = chess.variant.AtomicBoard(fen)
    best = None
    lines: list[analysis.Line] = []
    for nodes, margin in STAGES:
        lines = search(pool, board, nodes, 2)
        if len(lines) < 2 or best not in (None, lines[0].uci):
            return None
        if lines[0].win_pct(model) - lines[1].win_pct(model) < margin:
            return None
        if best is None:
            best = lines[0].uci
            if not wanted(family_of(board, chess.Move.from_uci(best))[0]):
                return None
    move = chess.Move.from_uci(best)
    after = board.copy(stack=False)
    after.push(move)
    if after.is_game_over():
        return None                      # mate in one is not a quiet decision
    table = {line.uci: line.win_pct(model)
             for line in search(pool, board, TABLE_NODES, board.legal_moves.count())}
    # The wide search is shallower per move, so the narrow one keeps the top score.
    table[best] = lines[0].win_pct(model)
    if any(table[best] - win <= GOOD_ENOUGH for uci, win in table.items() if uci != best):
        return None
    if len(table) < board.legal_moves.count():
        return None
    family, kind = family_of(board, move)
    moves = list(board.legal_moves)
    scores = fsfnet.score_moves(board, moves)
    at = moves.index(move)
    return {
        "family": family, "kind": kind, "best": best, "good": [best],
        "moves": {uci: round(win, 1) for uci, win in table.items()},
        "pv": list(lines[0].pv)[:8], "rank": int((scores > scores[at]).sum()) + 1,
    }


def add(gym: sqlite3.Connection, fen: str, item: dict[str, Any], *, game: str, ply: int,
        played: str, elo: int | None) -> bool:
    ident = hashlib.sha1(key_of(fen).encode()).hexdigest()[:16]
    cursor = gym.execute(
        "INSERT OR IGNORE INTO items (id, fen, key, family, kind, best, good, moves, pv,"
        " rank, game, ply, played, elo, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ident, fen, key_of(fen), item["family"], item["kind"], item["best"],
         json.dumps(item["good"]), json.dumps(item["moves"]), json.dumps(item["pv"]),
         item["rank"], game, ply, played, elo, time.time()),
    )
    return cursor.rowcount == 1


# -- pools -----------------------------------------------------------------


def allocate(gym: sqlite3.Connection, seed: int = 20261225) -> None:
    """Give each unplaced position a pool, for good.

    Checkups fill first, and are dealt like cards from a deck sorted by whether
    the net sees the move at once. That keeps easy and hard positions evenly
    spread, so one checkup is not simply harder than the next. Each family
    carries on dealing where the last one stopped; starting every deal at
    checkup 1 would hand it all the spare easy ones and flatter the "before".
    """
    turn = 0
    for family in (*FAMILIES, MIXER):
        each = MIXERS_PER_FORM if family == MIXER else PER_FORM
        rows = gym.execute(
            "SELECT id, rank FROM items WHERE family = ? AND pool IS NULL ORDER BY id", (family,)
        ).fetchall()
        rng = random.Random(f"{seed}/{family}")
        rng.shuffle(rows)
        filled = Counter(row["form"] for row in gym.execute(
            "SELECT form FROM items WHERE family = ? AND pool = 'checkup'", (family,)))
        # A checkup somebody has begun is closed: adding to it would reopen it.
        begun = {row[0] for row in gym.execute(
            "SELECT DISTINCT form FROM answers WHERE mode = 'checkup'")}
        open_forms = [form for form in range(1, FORMS + 1) if form not in begun]
        need = sum(max(0, each - filled[form]) for form in open_forms)
        # Keep at least half for practice while the bank is still small.
        need = min(need, len(rows) // 2)
        chosen = sorted(rows[:need], key=lambda row: (row["rank"] or 99) > 3)
        easy = sum((row["rank"] or 99) <= 3 for row in chosen)
        for row in chosen:
            form = min(open_forms, key=lambda f: (filled[f], (f - 1 - turn) % FORMS))
            gym.execute("UPDATE items SET pool = 'checkup', form = ?, seq = ? WHERE id = ?",
                        (form, filled[form], row["id"]))
            filled[form] += 1
        turn = (turn + easy) % FORMS
        start = gym.execute(
            "SELECT COALESCE(MAX(seq), -1) + 1 FROM items WHERE family = ? AND pool = 'practice'",
            (family,)).fetchone()[0]
        for i, row in enumerate(rows[need:]):
            gym.execute("UPDATE items SET pool = 'practice', seq = ? WHERE id = ?",
                        (start + i, row["id"]))
    gym.commit()


def counts(gym: sqlite3.Connection) -> dict[str, int]:
    have = dict(gym.execute("SELECT family, COUNT(*) FROM items GROUP BY family").fetchall())
    return {family: have.get(family, 0) for family in (*FAMILIES, MIXER)}


def build(
    gym: sqlite3.Connection, seen: set[str], account: set[str], *,
    per_family: int, mixers: int, minutes: float, workers: int, progress=print,
) -> dict[str, int]:
    """Look through games until every family is full or the time is up."""
    model = winrate.load()
    have = Counter(counts(gym))
    goal = {**dict.fromkeys(FAMILIES, per_family), MIXER: mixers}
    skip = {row[0] for row in gym.execute("SELECT game FROM looked")}
    stop_at = time.time() + 60 * minutes
    source = games(mine.months_available(), skip, account)
    looked = 0

    def full() -> bool:
        return all(have[f] >= goal[f] for f in goal)

    def wanted(family: str) -> bool:
        return have[family] < goal[family]

    with analysis.EnginePool(STAGES[0][0], hash_mb=32) as pool, ThreadPoolExecutor(workers) as run:
        running: dict[Any, tuple] = {}
        while True:
            while len(running) < workers * 2 and not full() and time.time() < stop_at:
                entry = next(source, None)
                if entry is None:
                    stop_at = 0
                    break
                identifier, game = entry
                chosen = pick(game, identifier)
                looked += 1
                gym.execute("INSERT OR IGNORE INTO looked VALUES (?)", (identifier,))
                if chosen is None or key_of(chosen[0]) in seen:
                    continue
                mover = "White" if chosen[1] % 2 == 0 else "Black"
                running[run.submit(judge, chosen[0], pool, model, wanted)] = (
                    identifier, *chosen, game.elo(mover))
            if not running:
                break
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                identifier, fen, ply, played, elo = running.pop(future)
                item = future.result()
                if item and wanted(item["family"]) and add(
                    gym, fen, item, game=identifier, ply=ply, played=played, elo=elo
                ):
                    have[item["family"]] += 1
                    if sum(have.values()) % 25 == 0:
                        progress(f"{looked:,} games looked at: {dict(have)}")
            gym.commit()
    allocate(gym)
    return counts(gym)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trainer.gym_bank")
    parser.add_argument("--per-family", type=int, default=130)
    parser.add_argument("--mixers", type=int, default=200)
    parser.add_argument("--minutes", type=float, default=40)
    parser.add_argument("--workers", type=int, default=analysis.default_workers())
    parser.add_argument("--path", type=Path, default=PATH)
    args = parser.parse_args(list(argv) if argv is not None else None)
    with store.open_db() as db:
        seen = {key_of(row[0]) for row in db.execute(
            "SELECT fen FROM plies UNION SELECT fen FROM puzzles")}
        account = {row[0].lower() for row in db.execute(
            "SELECT DISTINCT account FROM games WHERE pool = 'me'")}
    started = time.time()
    with open_gym(args.path) as gym:
        have = build(gym, seen, account, per_family=args.per_family, mixers=args.mixers,
                     minutes=args.minutes, workers=args.workers,
                     progress=lambda text: print(text, flush=True))
    print(f"bank: {have} after {(time.time() - started) / 60:.1f} min")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
