"""SQLite store for the 3-check trainer.

Deliberately smaller than the atomic trainer's schema: games, analysed plies,
the counted book, traps, and a derived repertoire. Everything is keyed on the
same FENs the rules core uses, so a line can be replayed without a translation
layer.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from pathlib import Path
from typing import Iterator

from ..lab import config

DB_PATH: Path = config.DATA / "trainer.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS games (
    id             TEXT PRIMARY KEY,
    account        TEXT,
    url            TEXT,
    white          TEXT,
    black          TEXT,
    white_elo      INTEGER,
    black_elo      INTEGER,
    result         TEXT NOT NULL,
    winner         TEXT,
    plies          INTEGER NOT NULL,
    imported_at    REAL NOT NULL,
    analysed_nodes INTEGER
);
CREATE INDEX IF NOT EXISTS games_account ON games(account, imported_at);
CREATE INDEX IF NOT EXISTS games_pending ON games(analysed_nodes) WHERE analysed_nodes IS NULL;

CREATE TABLE IF NOT EXISTS plies (
    game_id     TEXT NOT NULL,
    ply         INTEGER NOT NULL,
    fen         TEXT NOT NULL,
    mover       TEXT NOT NULL,
    uci         TEXT NOT NULL,
    san         TEXT NOT NULL,
    win_before  REAL NOT NULL,
    win_after   REAL NOT NULL,
    loss        REAL NOT NULL,
    judgement   TEXT NOT NULL,
    best_uci    TEXT,
    best_san    TEXT,
    win_best    REAL,
    win_second  REAL,
    checks_white INTEGER,
    checks_black INTEGER,
    PRIMARY KEY (game_id, ply),
    FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS plies_loss ON plies(loss DESC);
CREATE INDEX IF NOT EXISTS plies_fen ON plies(fen);

CREATE TABLE IF NOT EXISTS book (
    fen        TEXT NOT NULL,
    ply        INTEGER NOT NULL,
    uci        TEXT NOT NULL,
    san        TEXT NOT NULL,
    games      INTEGER NOT NULL,
    white_wins INTEGER NOT NULL DEFAULT 0,
    draws      INTEGER NOT NULL DEFAULT 0,
    black_wins INTEGER NOT NULL DEFAULT 0,
    score      REAL NOT NULL,
    PRIMARY KEY (fen, uci)
);
CREATE INDEX IF NOT EXISTS book_games ON book(games DESC);
CREATE INDEX IF NOT EXISTS book_ply ON book(ply, games DESC);

CREATE TABLE IF NOT EXISTS traps (
    id          TEXT PRIMARY KEY,
    fen         TEXT NOT NULL,
    ply         INTEGER NOT NULL,
    best_uci    TEXT NOT NULL,
    best_san    TEXT NOT NULL,
    alt_uci     TEXT NOT NULL,
    alt_san     TEXT NOT NULL,
    best_win    REAL NOT NULL,
    alt_win     REAL NOT NULL,
    field_games INTEGER NOT NULL,
    field_alt   INTEGER NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS traps_bait ON traps(field_alt DESC);

CREATE TABLE IF NOT EXISTS repertoire (
    color     TEXT NOT NULL,
    ply       INTEGER NOT NULL,
    fen       TEXT NOT NULL,
    uci       TEXT NOT NULL,
    san       TEXT NOT NULL,
    games     INTEGER NOT NULL,
    win_pct   REAL,
    note      TEXT,
    validated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (color, fen, uci)
);
CREATE INDEX IF NOT EXISTS repertoire_ply ON repertoire(color, ply);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


@contextlib.contextmanager
def open_db(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    db = connect(path)
    try:
        yield db
        db.commit()
    finally:
        db.close()


def get_meta(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(db: sqlite3.Connection, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def stamp(db: sqlite3.Connection, key: str) -> None:
    set_meta(db, key, str(time.time()))


def counts(db: sqlite3.Connection) -> dict:
    games = db.execute("SELECT COUNT(*) AS n FROM games").fetchone()["n"]
    analysed = db.execute(
        "SELECT COUNT(*) AS n FROM games WHERE analysed_nodes IS NOT NULL"
    ).fetchone()["n"]
    plies = db.execute("SELECT COUNT(*) AS n FROM plies").fetchone()["n"]
    book = db.execute("SELECT COUNT(*) AS n FROM book").fetchone()["n"]
    traps = db.execute("SELECT COUNT(*) AS n FROM traps").fetchone()["n"]
    repertoire = db.execute("SELECT COUNT(*) AS n FROM repertoire").fetchone()["n"]
    return {
        "games": games,
        "analysed": analysed,
        "plies": plies,
        "book_positions": len({
            row["fen"] for row in db.execute("SELECT DISTINCT fen FROM book")
        }),
        "book_moves": book,
        "traps": traps,
        "repertoire_nodes": repertoire,
    }
