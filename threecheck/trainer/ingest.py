"""Import a Lichess player's 3-check games.

No token is required for public games. The API is rate-limited; this is a
local, one-user tool, so a single request per import is enough.
"""

from __future__ import annotations

import hashlib
import io
import time
import urllib.parse
import urllib.request

import chess
import chess.pgn
import chess.variant

from . import store

USER_AGENT = "variant-lab/0.1 (local trainer)"


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


def fetch(username: str, max_games: int = 40) -> str:
    query = urllib.parse.urlencode({
        "perfType": "threeCheck",
        "max": max_games,
        "pgnInJson": "true",
        "clocks": "false",
        "evals": "false",
        "opening": "false",
    })
    url = f"https://lichess.org/api/games/user/{username}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read().decode("utf-8", "replace")


def import_account(
    username: str,
    *,
    max_games: int = 40,
    pgn: str | None = None,
) -> dict:
    """Store the games (unanalysed). Returns `{imported, skipped}`."""
    text = pgn if pgn is not None else fetch(username, max_games)
    stream = io.StringIO(text)
    imported = skipped = 0
    with store.open_db() as db:
        while True:
            game = chess.pgn.read_game(stream)
            if game is None:
                break
            if game.headers.get("Variant") not in (None, "Three-check", "Three check"):
                skipped += 1
                continue
            game_id = game.headers.get("GameId")
            if not game_id:
                game_id = hashlib.sha1(str(game).encode("utf-8")).hexdigest()[:12]
            result = game.headers.get("Result", "*")
            winner = "white" if result == "1-0" else "black" if result == "0-1" else None
            row = db.execute(
                "SELECT id FROM games WHERE id = ?", (game_id,)
            ).fetchone()
            if row is not None:
                skipped += 1
                continue

            board = chess.variant.ThreeCheckBoard()
            node = game.next()
            plies: list[tuple] = []
            ply = 0
            while node is not None:
                try:
                    move = board.parse_san(node.san())
                except ValueError:
                    plies = []
                    break
                plies.append((
                    board.fen(), "white" if board.turn == chess.WHITE else "black",
                    move.uci(), board.san(move),
                    board.remaining_checks[chess.WHITE],
                    board.remaining_checks[chess.BLACK],
                ))
                board.push(move)
                node = node.next()
                ply += 1
            if not plies:
                skipped += 1
                continue

            db.execute(
                "INSERT INTO games(id, account, url, white, black, white_elo, "
                "black_elo, result, winner, plies, imported_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    game_id, username,
                    game.headers.get("Site") or f"https://lichess.org/{game_id}",
                    game.headers.get("White"), game.headers.get("Black"),
                    _int(game.headers.get("WhiteElo")),
                    _int(game.headers.get("BlackElo")),
                    result, winner, len(plies), time.time(),
                ),
            )
            db.executemany(
                "INSERT INTO plies(game_id, ply, fen, mover, uci, san, "
                "win_before, win_after, loss, judgement, checks_white, checks_black) "
                "VALUES(?,?,?,?,?,?,0,0,0,'unknown',?,?)",
                [
                    (game_id, index, fen, mover, uci, san, cw, cb)
                    for index, (fen, mover, uci, san, cw, cb) in enumerate(plies)
                ],
            )
            imported += 1
        store.set_meta(db, "last_import", str(time.time()))
    return {"imported": imported, "skipped": skipped, "account": username}
