"""Finding the mistakes you make more than once.

A single blunder is a story; the same blunder in five games is a habit, and a
habit is the only thing here worth spending study time on. Three groupings,
each answering a different question:

- **by phase** — where in the game do errors happen? Atomic's median game is
  ~30 ply, so "the opening" is a much larger share of it than in standard
  chess, and the answer decides what to work on at all.
- **by position and move** — the same FEN answered with the same wrong move
  repeatedly. This is the "theory" signal: same position, same mistaken reply,
  and no inference required to connect them.
- **by move** — the same move played at the same ply across *different*
  positions. Catches a move applied by rote whose correctness depends on what
  the opponent did, which position-grouping alone would split into unrelated
  singletons.

Games against Lichess AI are excluded by default: losing to a level-1 bot is
not a habit worth drilling.

`book_context` adds the fourth question — what does everybody *else* do here?
— which decides whether a mistake is an idiosyncrasy or a known trap.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from . import book, winrate

#: Plies at or below this count as "the opening" for grouping purposes. Atomic
#: has no ECO and no published book depth; 12 is where this account's own
#: blunder rate stops being elevated (see `phase_table`), not a borrowed
#: standard-chess convention.
OPENING_PLY = 12


def _base_query(include_ai: bool, pool: str | None = "me") -> str:
    sql = (
        "SELECT p.*, g.id AS gid, g.account, g.my_color, g.winner, "
        "g.created_at, g.source, g.pool, g.moves AS game_moves "
        "FROM plies p JOIN games g ON g.id = p.game_id "
        "WHERE p.mover = g.my_color "
    )
    if not include_ai:
        sql += "AND (g.source IS NULL OR g.source != 'ai') "
    if pool:
        sql += "AND g.pool = ? "
    sql += "ORDER BY g.id, p.ply"
    return sql


def my_plies(
    db: sqlite3.Connection, include_ai: bool = False, pool: str | None = "me"
) -> list[sqlite3.Row]:
    """Every move the subject played, in an analysed game, with its judgement.

    `pool` is `me` by default, which is the personal history every report was
    built for. `reference` reads the strong players imported from the Lichess
    leaderboard — they play both colours in their own games, so `my_color` is
    still the side that made the move. None pools both, which is what the
    "include top players" toggle asks for.
    """
    params: tuple[object, ...] = (pool,) if pool else ()
    return list(db.execute(_base_query(include_ai, pool), params))


@dataclass
class Bucket:
    low: int
    high: int
    moves: int = 0
    blunders: int = 0
    lost: float = 0.0

    @property
    def rate(self) -> float:
        return 100.0 * self.blunders / self.moves if self.moves else 0.0

    @property
    def per_move(self) -> float:
        """Average win% thrown away per move played in this phase."""
        return self.lost / self.moves if self.moves else 0.0


def phase_table(
    db: sqlite3.Connection, *, width: int = 10, buckets: int = 5,
    include_ai: bool = False, pool: str | None = "me",
) -> list[Bucket]:
    """Blunder rate by ply band — the "where do I lose games" question."""
    out = [Bucket(low=i * width, high=i * width + width - 1) for i in range(buckets)]
    out[-1].high = 10**6  # the last band is open-ended
    for row in my_plies(db, include_ai, pool):
        bucket = out[min(row["ply"] // width, buckets - 1)]
        bucket.moves += 1
        bucket.lost += row["loss"]
        if row["judgement"] == "blunder":
            bucket.blunders += 1
    return out


@dataclass
class PositionCluster:
    fen: str
    ply: int
    best_san: str | None
    rows: list[sqlite3.Row] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def avg_loss(self) -> float:
        return sum(row["loss"] for row in self.rows) / self.count

    @property
    def played(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            counts[row["san"]] = counts.get(row["san"], 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    @property
    def games(self) -> list[str]:
        return [row["gid"] for row in self.rows]


def recurring_positions(
    db: sqlite3.Connection,
    *,
    max_ply: int = OPENING_PLY,
    min_loss: float = winrate.MISTAKE,
    min_count: int = 2,
    include_ai: bool = False,
    pool: str | None = "me",
) -> list[PositionCluster]:
    """The same position *and* the same wrong move, more than once.

    This is the "theory" bucket: not merely a familiar position, but literally
    the same mistake twice — the same FEN answered with the same bad move. A
    position mishandled in two different ways is two separate mistakes, and
    merging them would hide which move is the habit.
    """
    clusters: dict[tuple[str, str], PositionCluster] = {}
    for row in my_plies(db, include_ai, pool):
        if row["ply"] > max_ply or row["loss"] < min_loss:
            continue
        key = (row["fen"], row["san"])
        cluster = clusters.get(key)
        if cluster is None:
            cluster = clusters[key] = PositionCluster(
                fen=row["fen"], ply=row["ply"], best_san=row["best_san"]
            )
        cluster.rows.append(row)
    found = [c for c in clusters.values() if c.count >= min_count]
    return sorted(found, key=lambda c: (-c.count, -c.avg_loss))


@dataclass
class MoveCluster:
    san: str
    ply: int
    rows: list[sqlite3.Row] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def avg_loss(self) -> float:
        return sum(row["loss"] for row in self.rows) / self.count

    @property
    def positions(self) -> int:
        return len({row["fen"] for row in self.rows})

    @property
    def plies(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for row in self.rows:
            counts[row["ply"]] = counts.get(row["ply"], 0) + 1
        return dict(sorted(counts.items()))

    @property
    def alternatives(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            key = row["best_san"] or "?"
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def repeated_moves(
    db: sqlite3.Connection,
    *,
    max_ply: int = OPENING_PLY,
    min_loss: float = winrate.MISTAKE,
    min_count: int = 2,
    include_ai: bool = False,
    pool: str | None = "me",
) -> list[MoveCluster]:
    """The same move, wrong across several different positions.

    This is the first half of the "positional" bucket: not the same position,
    but the same reflex applied where it does not work. The ply is deliberately
    *not* part of the key — a move that is wrong whenever it is played is the
    habit, and requiring the same move number would split it into singletons
    and hide the thing worth seeing. `MoveCluster.plies` records where it
    actually occurred.
    """
    clusters: dict[str, MoveCluster] = {}
    for row in my_plies(db, include_ai, pool):
        if row["ply"] > max_ply or row["loss"] < min_loss:
            continue
        cluster = clusters.get(row["san"])
        if cluster is None:
            cluster = clusters[row["san"]] = MoveCluster(san=row["san"], ply=row["ply"])
        cluster.rows.append(row)
    found = [c for c in clusters.values() if c.count >= min_count]
    return sorted(found, key=lambda c: (-c.count, -c.avg_loss))


@dataclass
class PunishedBy:
    """One opponent move that keeps beating you, across different positions.

    The other half of the "positional" bucket. `repeated_moves` catches a move
    *you* play by rote; this catches a move *they* play that you fail to meet —
    the same idea arriving in more than one shape and being missed each time.
    """

    san: str
    uci: str
    rows: list[sqlite3.Row] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def positions(self) -> int:
        return len({row["fen"] for row in self.rows})

    @property
    def games(self) -> list[str]:
        return sorted({row["gid"] for row in self.rows})

    @property
    def avg_loss(self) -> float:
        return sum(row["loss"] for row in self.rows) / self.count

    @property
    def answers(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            key = row["best_san"] or "?"
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def punished_by(
    db: sqlite3.Connection,
    *,
    max_ply: int = OPENING_PLY,
    min_loss: float = winrate.MISTAKE,
    min_count: int = 2,
    include_ai: bool = False,
    pool: str | None = "me",
) -> list[PunishedBy]:
    """Opponent moves that repeatedly produced a mistake from you.

    Requires more than one distinct position: the same position reached twice
    is already the theory grouping, and counting it here as well would present
    one habit twice under two names.

    Unlike the other groupings this one needs the *opponent's* plies too — the
    move before your error is the whole signal — so it reads every ply in the
    selected pool and filters to your errors afterwards.
    """
    sql = (
        "SELECT p.*, g.id AS gid, g.account, g.my_color, g.created_at, "
        "g.source, g.pool, g.moves AS game_moves "
        "FROM plies p JOIN games g ON g.id = p.game_id WHERE 1 = 1 "
    )
    params: list[object] = []
    if pool:
        sql += "AND g.pool = ? "
        params.append(pool)
    if not include_ai:
        sql += "AND (g.source IS NULL OR g.source != 'ai') "
    sql += "ORDER BY g.id, p.ply"
    rows = list(db.execute(sql, params))
    by_key = {(row["gid"], row["ply"]): row for row in rows}
    clusters: dict[str, PunishedBy] = {}
    for row in rows:
        if row["mover"] != row["my_color"]:
            continue
        if row["ply"] > max_ply or row["loss"] < min_loss:
            continue
        previous = by_key.get((row["gid"], row["ply"] - 1))
        if previous is None:
            continue
        cluster = clusters.get(previous["san"])
        if cluster is None:
            cluster = clusters[previous["san"]] = PunishedBy(
                san=previous["san"], uci=previous["uci"]
            )
        cluster.rows.append(row)
    found = [
        cluster for cluster in clusters.values()
        if cluster.count >= min_count and cluster.positions > 1
    ]
    return sorted(found, key=lambda cluster: (-cluster.count, -cluster.avg_loss))


@dataclass
class BookContext:
    """How the wider population handles a position you got wrong.

    The engine says what is *best*; the book says what is *usual*. The gap
    between them is the useful part: a bad move that nobody else plays is your
    own invention, while a bad move that half the player base plays is a trap
    worth knowing by name. `share` and `rank` separate those two cases.
    """

    moves: list[book.Entry]
    played: book.Entry | None
    best: book.Entry | None

    @property
    def total(self) -> int:
        return sum(entry.games for entry in self.moves)

    @property
    def share(self) -> float:
        """Percentage of games in which the population plays your move."""
        if self.played is None or not self.total:
            return 0.0
        return 100.0 * self.played.games / self.total

    @property
    def rank(self) -> int | None:
        """1-based popularity rank of your move, or None if it is off-book."""
        for index, entry in enumerate(self.moves, start=1):
            if self.played is not None and entry.san == self.played.san:
                return index
        return None


def book_context(
    db: sqlite3.Connection, fen: str, san: str, best_san: str | None = None
) -> BookContext:
    """Look a position up in the book, tagging the move you played."""
    moves = book.lookup(db, fen)
    by_san = {entry.san: entry for entry in moves}
    return BookContext(
        moves=moves,
        played=by_san.get(san),
        best=by_san.get(best_san) if best_san else None,
    )


def move_number(ply: int) -> str:
    """`3.` for a White move, `3...` for a Black one."""
    return f"{ply // 2 + 1}{'.' if ply % 2 == 0 else '...'}"
