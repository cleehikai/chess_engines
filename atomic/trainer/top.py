"""Import the strong end of the Lichess atomic leaderboard as reference material.

The personal corpus answers "what do *I* do wrong". A reference corpus answers a
different and useful question: what do strong players do, and what do they
punish? It is opt-in everywhere — puzzles mined from it carry their own source
and are hidden from the personal queue unless the page asks for them, and the
pattern report can pool it in without pretending someone else's habit is yours.

**Why the leaderboard endpoint.** `GET /api/player/top/{n}/{perf}` is the
supported way to name the top players in a variant; it returns ids, display
names and the atomic rating in one request. The alternative — crawling
usernames — is exactly what `mine.py` says not to do. Games then come through
the ordinary per-user export (`ingest.lichess`), which is incremental and
rate-limited, and are stored with `pool = 'reference'`.

**The reference pool is not a second personal corpus.** `my_color` still names
the side the imported account played, so the existing review readers describe
*that player's* mistakes when pointed at this pool. Nothing in the personal
reports changes unless the pool is explicitly chosen.
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from . import analysis, generate, winrate
from .ingest import lichess

API = "https://lichess.org/api/player/top/{nb}/{perf}"
USER_AGENT = "atomic-trainer/0.1 (research; contact: cleehikai@gmail.com)"

#: The reference pool's name in `games.pool` and `puzzles.source`. Two names for
#: one idea, because the tables predate each other; kept here so they cannot
#: drift.
POOL = "reference"

#: Conservative defaults. The leaderboard is 50 players; a handful of recent
#: games each is enough to expose their habits without turning one click into a
#: multi-hour engine job.
PLAYERS = 50
GAMES_PER_PLAYER = 5
NODES = 400_000


class LichessError(RuntimeError):
    pass


def leaderboard(nb: int = PLAYERS, perf: str = "atomic") -> list[dict[str, Any]]:
    """The top `nb` players for `perf`, strongest first.

    Returns the small part of the payload this module needs rather than the
    whole thing: id, display name and rating. The endpoint caps `nb` at 200 and
    we ask for a handful at most, so there is no pagination to handle.
    """
    url = API.format(nb=max(1, min(int(nb), 200)), perf=perf)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                time.sleep(60)
                continue
            raise LichessError(f"lichess returned HTTP {exc.code}") from None
        except urllib.error.URLError as exc:  # pragma: no cover - network failure
            raise LichessError(f"could not reach Lichess: {exc.reason}") from None
    else:  # pragma: no cover - exercised only under sustained rate limiting
        raise LichessError("gave up after repeated rate limiting")

    out: list[dict[str, Any]] = []
    for user in payload.get("users", []):
        perf_stats = (user.get("perfs") or {}).get(perf) or {}
        out.append({
            "id": user.get("id"),
            "username": user.get("username") or user.get("id"),
            "title": user.get("title"),
            "rating": perf_stats.get("rating"),
        })
    return out


def import_players(
    db: sqlite3.Connection,
    players: Sequence[dict[str, Any]],
    *,
    games_per_player: int = GAMES_PER_PLAYER,
    on_progress: Callable[[str, int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, int]:
    """Import each player's recent atomic games into the reference pool."""
    fetched = added = skipped = 0
    for index, player in enumerate(players):
        if cancelled and cancelled():
            break
        name = player.get("username") or player.get("id")
        if not name:
            continue
        if on_progress:
            on_progress("importing", index, len(players))
        try:
            result = lichess.import_account(
                db, name, max_games=games_per_player, pool=POOL,
                cancelled=cancelled,
            )
        except lichess.LichessError:
            # A closed or renamed account must not abandon every player after
            # it; the leaderboard is live and occasionally stale.
            skipped += 1
            continue
        fetched += result["seen"]
        added += result["added"]
        skipped += result["skipped"]
        # The per-user export is ~20 games/s anonymous. A short gap keeps this
        # a polite client rather than a crawler.
        time.sleep(0.3)
    return {"fetched": fetched, "added": added, "skipped": skipped}


def run(
    db: sqlite3.Connection,
    *,
    nb_players: int = PLAYERS,
    games_per_player: int = GAMES_PER_PLAYER,
    nodes: int = NODES,
    multipv: int = analysis.DEFAULT_MULTIPV,
    mine_puzzles: bool = True,
    confirm_nodes: int = generate.CONFIRM_NODES,
    on_progress: Callable[[str, int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Import, analyse and optionally mine the top of the atomic leaderboard."""
    players = leaderboard(nb_players)
    imported = import_players(
        db, players,
        games_per_player=games_per_player,
        on_progress=on_progress, cancelled=cancelled,
    )

    pending = analysis.pending_games(db, nodes, pool=POOL)
    if cancelled and cancelled():
        pending = []
    analysed = 0
    if pending:
        def watched(index: int, _game: sqlite3.Row, _judged: list) -> None:
            if on_progress:
                on_progress("analysing", index, len(pending))

        analysed = analysis.analyse_games(
            db, pending, nodes=nodes, multipv=multipv, on_game=watched,
            cancelled=cancelled,
        )

    made = 0
    report = None
    if mine_puzzles and not (cancelled and cancelled()):
        if on_progress:
            on_progress("mining", 0, 1)
        made, report = generate.run(
            db,
            model=winrate.load(),
            pool=POOL,
            nodes=confirm_nodes,
            saves=True,
        )

    return {
        "players": len(players),
        "imported": imported,
        "analysed": analysed,
        "puzzles": made,
        "summary": (
            f"{len(players)} players, {imported['added']} new games, "
            f"{analysed} analysed, {made} puzzles"
            + (f" ({report.line()})" if report else "")
        ),
    }


def stats(db: sqlite3.Connection) -> dict[str, Any]:
    """What the reference pool currently holds, and what is waiting on it."""
    row = db.execute(
        "SELECT COUNT(*) AS games, "
        "SUM(analysed_nodes IS NOT NULL) AS analysed, "
        "COUNT(DISTINCT account) AS players "
        "FROM games WHERE pool = ?",
        (POOL,),
    ).fetchone()
    made = db.execute(
        "SELECT COUNT(*) AS n FROM puzzles WHERE source = ?", (POOL,)
    ).fetchone()["n"]
    return {
        "pool": POOL,
        "players": row["players"] or 0,
        "games": row["games"] or 0,
        "analysed": row["analysed"] or 0,
        "puzzles": made,
        "default_players": PLAYERS,
        "default_games_per_player": GAMES_PER_PLAYER,
        "default_nodes": NODES,
    }


__all__ = [
    "GAMES_PER_PLAYER", "NODES", "PLAYERS", "POOL",
    "leaderboard", "run", "stats",
]
