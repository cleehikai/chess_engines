"""AtomicDB integration: a cached client and the reports that make it useful.

AtomicDB (https://belzedar.duckdns.org/atomicdb/) is a community, distributed
proof-number / df-pn search over atomic chess. It is **practical**, not
game-theoretic: a position closes only through TERMINAL, MATE_PV, MINIMAX or a
verified SOLVE certificate, and engine centipawns never close anything. It
ignores repetition history in position identity. Those limits are recorded in
every report this module writes, because the repo's rule is that an engine
opinion is not truth and a number without its provenance is not a number.

What this module does, in one place:

- ``Client``: FEN-keyed ``query`` / ``principal-variations`` / ``roots`` /
  ``request``, rate-limited to stay under the API's 5 req/s, retrying 429s, and
  caching every answer in its own SQLite file. It never writes the trainer
  store, so it is safe to run while the trainer is analysing.
- ``seed``: fills that cache from the trainer's own assets (book, repertoire,
  traps, puzzles, review cache) plus AtomicDB's named opening roots.
- ``calibrate`` / ``join``: compares AtomicDB's ``point`` and ``backed`` values
  and best move against the repo's Fairy-Stockfish cache. This is the honesty
  gate: until it is run, AtomicDB is a status/provenance source only.
- ``openings``: imports the community opening names and proven/losing statuses
  to ``atomic/data/atomicdb_openings.json``, joined to the human book counts.
- ``sites``: ranks positions by where the community is still brute-forcing
  (searched nodes per backed ply), joined to the book's popularity.
- ``verdicts``: writes the AtomicDB verdict for every puzzle and trap position
  to ``atomic/data/atomicdb_verdicts.json``, so generators can label trust
  without touching the trainer schema.

The API is free and needs no account. Be polite: the default rate is 4 req/s.
Set ``ATOMICDB_BASE`` to point at a mirror, and ``ATOMICDB_OFFLINE=1`` to read
only the cache.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import chess
import chess.variant

from lab import config

BASE = os.environ.get("ATOMICDB_BASE", "https://belzedar.duckdns.org").rstrip("/")
API = f"{BASE}/atomicdb/api"
CACHE_PATH = config.DATA / "atomicdb_cache.sqlite"
TRAINER_DB = config.DATA / "trainer.sqlite"
REPORTS = config.ROOT / "overnight" / "reports"
OPENINGS_JSON = config.DATA / "atomicdb_openings.json"
VERDICTS_JSON = config.DATA / "atomicdb_verdicts.json"
USER_AGENT = "atomic-trainer/0.1 (research; contact: cleehikai@gmail.com)"
DEFAULT_RATE = 4.0

#: Statuses the API uses. A proven status is a gate closure, not an eval.
PROVEN = frozenset({"WHITE_WIN", "BLACK_WIN", "DRAW"})

#: Sentinel returned by `query` when the position is not in the tree.
NOT_IN_TREE = None


class AtomicDBError(RuntimeError):
    """The endpoint answered something this module cannot use."""


class AtomicDBUnavailable(RuntimeError):
    """The network is down, or the caller asked for a fetch while offline."""


# -- small parsing helpers -------------------------------------------------


def _opt_int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _opt_str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _tuple_str(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if isinstance(value, (list, tuple)) else ()


def canonical_fen(fen: str) -> str | None:
    """A full 6-field FEN, or None if ``fen`` is not a legal atomic position.

    AtomicDB is keyed by FEN and ignores repetition history, but it still wants
    a readable FEN. The trainer stores 4-field book keys and full review FENs,
    so both are normalised through python-chess here.
    """
    if not isinstance(fen, str) or not fen.strip():
        return None
    try:
        return chess.variant.AtomicBoard(fen).fen()
    except (ValueError, TypeError):
        return None


def position_key(fen: str) -> str:
    """The first four FEN fields: placement, side, castling, en passant."""
    return " ".join(fen.split()[:4])


@dataclass(frozen=True)
class MoveRow:
    """One move in an AtomicDB position row."""

    uci: str
    status: str
    closure: str | None
    score: int | None
    point: int | None
    mate: int | None
    backed_plies: int | None
    node_backed_plies: int | None
    visits: int
    searched_nodes: int | None
    floor: bool
    borrowed: bool

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> "MoveRow":
        return cls(
            uci=str(raw.get("uci") or ""),
            status=str(raw.get("status") or "UNKNOWN"),
            closure=_opt_str(raw.get("closure")),
            score=_opt_int(raw.get("score")),
            point=_opt_int(raw.get("point")),
            mate=_opt_int(raw.get("mate")),
            backed_plies=_opt_int(raw.get("backed_plies")),
            node_backed_plies=_opt_int(raw.get("node_backed_plies")),
            visits=_opt_int(raw.get("visits")) or 0,
            searched_nodes=_opt_int(raw.get("searched_nodes")),
            floor=bool(raw.get("floor", False)),
            borrowed=bool(raw.get("borrowed", False)),
        )


@dataclass(frozen=True)
class EngineLine:
    """One line from the position's own engine pass."""

    move: str
    cp: int | None
    mate: int | None
    pv: tuple[str, ...]
    depth: int | None
    seldepth: int | None
    nodes: int | None
    raw: str | None

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> "EngineLine":
        return cls(
            move=str(raw.get("move") or ""),
            cp=_opt_int(raw.get("cp")),
            mate=_opt_int(raw.get("mate")),
            pv=_tuple_str(raw.get("pv")),
            depth=_opt_int(raw.get("depth")),
            seldepth=_opt_int(raw.get("seldepth")),
            nodes=_opt_int(raw.get("nodes")),
            raw=_opt_str(raw.get("raw")),
        )


@dataclass(frozen=True)
class Pass:
    """One recorded search pass, newest first in a position's history."""

    at: str | None
    move: str | None
    depth: int | None
    seldepth: int | None
    nodes: int | None
    budget: int | None
    eval_cp: int | None
    mate: int | None
    lines: int | None
    showcase: bool

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> "Pass":
        return cls(
            at=_opt_str(raw.get("at")),
            move=_opt_str(raw.get("move")),
            depth=_opt_int(raw.get("depth")),
            seldepth=_opt_int(raw.get("seldepth")),
            nodes=_opt_int(raw.get("nodes")),
            budget=_opt_int(raw.get("budget")),
            eval_cp=_opt_int(raw.get("eval_cp")),
            mate=_opt_int(raw.get("mate")),
            lines=_opt_int(raw.get("lines")),
            showcase=bool(raw.get("showcase", False)),
        )


@dataclass(frozen=True)
class Position:
    """An AtomicDB position row, normalised and cacheable."""

    fen: str
    key: str | None
    status: str
    closure: str | None
    score: int | None
    point: int | None
    best_move: str | None
    backed_plies: int | None
    nodes: int | None
    visits: int | None
    tier: str | None
    trust: str | None
    opening: str | None
    moves: tuple[MoveRow, ...] = ()
    analysis: tuple[EngineLine, ...] = ()
    passes: tuple[Pass, ...] = ()
    fetched_at: float | None = None
    raw: dict[str, Any] | None = None

    @property
    def proven(self) -> bool:
        return self.status in PROVEN

    @property
    def max_searched_nodes(self) -> int:
        return max((m.searched_nodes or 0 for m in self.moves), default=0)

    @property
    def deepest_pass_nodes(self) -> int | None:
        values = [p.nodes for p in self.passes if p.nodes]
        return max(values) if values else self.nodes

    @classmethod
    def from_payload(
        cls, fen: str, payload: dict[str, Any], fetched_at: float | None = None
    ) -> "Position":
        analysis = payload.get("analysis") or {}
        if not isinstance(analysis, dict):
            analysis = {}
        return cls(
            fen=fen,
            key=_opt_str(payload.get("key")),
            status=str(payload.get("status") or "UNKNOWN"),
            closure=_opt_str(payload.get("closure")),
            score=_opt_int(payload.get("score")),
            point=_opt_int(payload.get("point")),
            best_move=_opt_str(payload.get("best_move")),
            backed_plies=_opt_int(payload.get("backed_plies")),
            nodes=_opt_int(payload.get("nodes")),
            visits=_opt_int(payload.get("visits")),
            tier=_opt_str(payload.get("tier")),
            trust=_opt_str(payload.get("trust")),
            opening=_opt_str(payload.get("opening")),
            moves=tuple(
                MoveRow.from_payload(item)
                for item in (payload.get("moves") or [])
                if isinstance(item, dict)
            ),
            analysis=tuple(
                EngineLine.from_payload(item)
                for item in (analysis.get("lines") or [])
                if isinstance(item, dict)
            ),
            passes=tuple(
                Pass.from_payload(item)
                for item in (analysis.get("passes") or [])
                if isinstance(item, dict)
            ),
            fetched_at=fetched_at,
            raw=payload,
        )


_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    fen           TEXT PRIMARY KEY,
    key           TEXT,
    status        TEXT NOT NULL,
    closure       TEXT,
    score         INTEGER,
    point         INTEGER,
    best_move     TEXT,
    backed_plies  INTEGER,
    nodes         INTEGER,
    visits        INTEGER,
    tier          TEXT,
    trust         TEXT,
    opening       TEXT,
    moves         TEXT NOT NULL,
    analysis      TEXT NOT NULL,
    passes        TEXT NOT NULL,
    raw           TEXT,
    fetched_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_POSITION_COLUMNS = (
    "fen", "key", "status", "closure", "score", "point", "best_move",
    "backed_plies", "nodes", "visits", "tier", "trust", "opening",
    "moves", "analysis", "passes", "raw", "fetched_at",
)


def _retry_after(headers: dict[str, str]) -> float | None:
    for key in ("Retry-After", "retry-after"):
        if key in headers:
            try:
                return max(0.0, float(headers[key]))
            except (TypeError, ValueError):
                return None
    return None


def _default_transport(
    method: str, url: str, body: bytes | None, timeout: float
) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    if body is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                int(response.status),
                dict(response.headers),
                response.read().decode("utf-8", "replace"),
            )
    except urllib.error.HTTPError as exc:
        return (
            int(exc.code),
            dict(exc.headers or {}),
            exc.read().decode("utf-8", "replace"),
        )
    except urllib.error.URLError as exc:
        raise AtomicDBUnavailable(str(exc.reason)) from None


class Client:
    """A polite, caching AtomicDB client.

    ``transport`` is injectable for tests: it takes ``(method, url, body,
    timeout)`` and returns ``(status, headers, text)``. No test may reach the
    network, and none needs to.
    """

    def __init__(
        self,
        *,
        cache_path: Path | str = CACHE_PATH,
        rate: float = DEFAULT_RATE,
        timeout: float = 30.0,
        offline: bool | None = None,
        transport: Callable[[str, str, bytes | None, float], tuple[int, dict[str, str], str]]
        | None = None,
        max_retries: int = 3,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.rate = float(rate or 0.0)
        self.timeout = float(timeout)
        self.offline = (
            bool(os.environ.get("ATOMICDB_OFFLINE")) if offline is None else bool(offline)
        )
        self.transport = transport or _default_transport
        self.max_retries = max(0, int(max_retries))
        self._min_interval = 1.0 / self.rate if self.rate > 0 else 0.0
        self._last_request = 0.0
        self._db: sqlite3.Connection | None = None

    # -- cache ------------------------------------------------------------

    def _cache(self) -> sqlite3.Connection:
        if self._db is None:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(self.cache_path), timeout=30.0)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(_CACHE_SCHEMA)
            self._db.commit()
        return self._db

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _meta_get(self, key: str) -> str | None:
        row = self._cache().execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def _meta_set(self, key: str, value: str) -> None:
        db = self._cache()
        db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        db.commit()

    def cached(self, fen: str) -> Position | None:
        canonical = canonical_fen(fen)
        if canonical is None:
            return None
        row = self._cache().execute(
            "SELECT * FROM positions WHERE fen = ?", (canonical,)
        ).fetchone()
        return _position_from_row(row) if row else None

    def cached_positions(self) -> list[Position]:
        rows = self._cache().execute(
            "SELECT * FROM positions ORDER BY fetched_at DESC"
        ).fetchall()
        return [_position_from_row(row) for row in rows]

    def store(self, position: Position) -> None:
        data = {
            "fen": position.fen,
            "key": position.key,
            "status": position.status,
            "closure": position.closure,
            "score": position.score,
            "point": position.point,
            "best_move": position.best_move,
            "backed_plies": position.backed_plies,
            "nodes": position.nodes,
            "visits": position.visits,
            "tier": position.tier,
            "trust": position.trust,
            "opening": position.opening,
            "moves": json.dumps([asdict(m) for m in position.moves]),
            "analysis": json.dumps([asdict(line) for line in position.analysis]),
            "passes": json.dumps([asdict(item) for item in position.passes]),
            "raw": json.dumps(position.raw) if position.raw is not None else None,
            "fetched_at": position.fetched_at if position.fetched_at is not None else time.time(),
        }
        db = self._cache()
        db.execute(
            f"INSERT OR REPLACE INTO positions ({', '.join(_POSITION_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in _POSITION_COLUMNS)})",
            tuple(data[name] for name in _POSITION_COLUMNS),
        )
        db.commit()

    def status_counts(self) -> dict[str, int]:
        return {
            str(row["status"]): int(row["n"])
            for row in self._cache().execute(
                "SELECT status, COUNT(*) AS n FROM positions GROUP BY status"
            )
        }

    # -- HTTP -------------------------------------------------------------

    def _pace(self) -> None:
        if self._min_interval <= 0:
            return
        wait = self._min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _http(self, method: str, url: str, body: bytes | None = None) -> tuple[int, str]:
        if self.offline:
            raise AtomicDBUnavailable("offline: no network call was made")
        delay = 1.0
        last_status, last_text = 0, ""
        for attempt in range(self.max_retries + 1):
            self._pace()
            try:
                status, headers, text = self.transport(method, url, body, self.timeout)
            except AtomicDBUnavailable:
                if attempt >= self.max_retries:
                    raise
                time.sleep(delay)
                delay *= 2
                continue
            last_status, last_text = status, text
            if status == 429:
                time.sleep(_retry_after(headers) or delay)
                delay *= 2
                continue
            if 500 <= status < 600 and attempt < self.max_retries:
                time.sleep(delay)
                delay *= 2
                continue
            return status, text
        return last_status, last_text

    def get_json(
        self, path: str, params: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        url = f"{API}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        status, text = self._http("GET", url)
        try:
            return status, json.loads(text) if text else None
        except json.JSONDecodeError:
            return status, None

    def post_form(self, path: str, form: dict[str, Any]) -> tuple[int, Any]:
        body = urllib.parse.urlencode(form).encode("utf-8")
        status, text = self._http("POST", f"{API}{path}", body)
        try:
            return status, json.loads(text) if text else None
        except json.JSONDecodeError:
            return status, {"raw": text}

    # -- endpoints --------------------------------------------------------

    def query(self, fen: str, *, refresh: bool = False) -> Position | None:
        """The stored verdict, or None when the position is not in the tree."""
        canonical = canonical_fen(fen)
        if canonical is None:
            raise ValueError(f"not a legal atomic FEN: {fen!r}")
        if not refresh:
            found = self.cached(canonical)
            if found is not None:
                return found
        if self.offline:
            return None
        status, payload = self.get_json("/query", {"fen": canonical})
        if status in (400, 404):
            return None
        if status != 200 or not isinstance(payload, dict):
            raise AtomicDBError(f"query {canonical}: HTTP {status}")
        position = Position.from_payload(canonical, payload, fetched_at=time.time())
        self.store(position)
        return position

    def principal_variations(
        self, fen: str, *, line_count: int = 5, ply_count: int = 5
    ) -> dict[str, Any] | None:
        canonical = canonical_fen(fen)
        if canonical is None:
            raise ValueError(f"not a legal atomic FEN: {fen!r}")
        status, payload = self.get_json(
            "/principal-variations",
            {
                "fen": canonical,
                "line_count": min(max(int(line_count), 1), 5),
                "ply_count": min(max(int(ply_count), 1), 5),
            },
        )
        if status != 200 or not isinstance(payload, dict):
            return None
        return payload

    def roots(self, *, refresh: bool = False) -> dict[str, Any]:
        """The roots page as data: start position, first moves, named openings."""
        if not refresh:
            cached = self._meta_get("roots_json")
            if cached:
                try:
                    return json.loads(cached)
                except json.JSONDecodeError:
                    pass
        if self.offline:
            raise AtomicDBUnavailable("offline: the roots page is not cached")
        status, payload = self.get_json("/roots")
        if status != 200 or not isinstance(payload, dict):
            raise AtomicDBError(f"roots: HTTP {status}")
        self._meta_set("roots_json", json.dumps(payload, sort_keys=True))
        self._meta_set("roots_fetched_at", str(time.time()))
        return payload

    def request(
        self,
        fen: str,
        *,
        budget: int | None = None,
        only_if_missing: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        """Ask for analysis. Opt-in: this queues real work on the community."""
        canonical = canonical_fen(fen)
        if canonical is None:
            raise ValueError(f"not a legal atomic FEN: {fen!r}")
        form: dict[str, Any] = {"fen": canonical}
        if budget is not None:
            form["budget"] = int(budget)
        if only_if_missing:
            form["only_if_missing"] = "1"
        status, payload = self.post_form("/request", form)
        if not isinstance(payload, dict):
            payload = {"raw": payload}
        return status, payload


def _position_from_row(row: sqlite3.Row) -> Position:
    return Position(
        fen=row["fen"],
        key=row["key"],
        status=row["status"],
        closure=row["closure"],
        score=row["score"],
        point=row["point"],
        best_move=row["best_move"],
        backed_plies=row["backed_plies"],
        nodes=row["nodes"],
        visits=row["visits"],
        tier=row["tier"],
        trust=row["trust"],
        opening=row["opening"],
        moves=tuple(
            MoveRow.from_payload(item) for item in json.loads(row["moves"] or "[]")
        ),
        analysis=tuple(
            EngineLine.from_payload(item)
            for item in json.loads(row["analysis"] or "[]")
        ),
        passes=tuple(
            Pass.from_payload(item) for item in json.loads(row["passes"] or "[]")
        ),
        fetched_at=row["fetched_at"],
        raw=json.loads(row["raw"]) if row["raw"] else None,
    )


# -- seed ------------------------------------------------------------------


def _replay(line: Sequence[str]) -> str | None:
    board = chess.variant.AtomicBoard()
    for uci in line:
        try:
            move = chess.Move.from_uci(str(uci))
        except ValueError:
            return None
        if move not in board.legal_moves:
            return None
        board.push(move)
    return board.fen()


def _read_only(db_path: Path | str) -> sqlite3.Connection | None:
    path = Path(db_path)
    if not path.exists():
        return None
    db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def _seed_candidates(
    db_path: Path | str,
    roots: dict[str, Any] | None,
    *,
    book_limit: int,
    analysis_limit: int,
) -> list[str]:
    """Positions worth having, most useful first, deduplicated by FEN.

    The trainer's own actionable corpus comes first. A 500-request seed that
    spent its whole budget on the named opening roots found only a handful of
    puzzle positions, which made the verdict sidecar say almost nothing; the
    roots are still useful, but they are for naming, not for the puzzle/trap
    integration. Book and review-cache positions come last because they are the
    largest and least specific.
    """
    ordered: list[str] = [chess.variant.AtomicBoard().fen()]

    db = _read_only(db_path)
    if db is not None:
        for sql in (
            "SELECT fen FROM repertoire",
            "SELECT fen FROM traps ORDER BY bait DESC",
            "SELECT fen FROM puzzles ORDER BY created_at DESC",
        ):
            for row in db.execute(sql):
                ordered.append(row["fen"])

    if roots:
        for row in roots.get("positions") or []:
            fen = _replay(row.get("line") or [])
            if fen:
                ordered.append(fen)
        for opening in roots.get("openings") or []:
            fen = _replay(opening.get("line") or [])
            if fen:
                ordered.append(fen)

    if db is not None:
        try:
            for sql, params in (
                (
                    "SELECT fen FROM book GROUP BY fen "
                    "ORDER BY SUM(games) DESC LIMIT ?",
                    (max(0, int(book_limit)),),
                ),
                (
                    "SELECT fen FROM positions GROUP BY fen "
                    "ORDER BY MAX(created_at) DESC LIMIT ?",
                    (max(0, int(analysis_limit)),),
                ),
            ):
                for row in db.execute(sql, params):
                    ordered.append(row["fen"])
        finally:
            db.close()

    result: list[str] = []
    seen: set[str] = set()
    for fen in ordered:
        canonical = canonical_fen(fen)
        if canonical is None or canonical in seen:
            continue
        seen.add(canonical)
        result.append(canonical)
    return result


def seed(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    limit: int = 400,
    book_limit: int = 150,
    analysis_limit: int = 150,
    request_missing: bool = False,
) -> dict[str, int]:
    """Fill the cache from the trainer's assets and AtomicDB's roots."""
    try:
        roots = client.roots()
    except (AtomicDBUnavailable, AtomicDBError):
        roots = None
    candidates = _seed_candidates(
        db_path, roots, book_limit=book_limit, analysis_limit=analysis_limit
    )
    if limit:
        candidates = candidates[: max(0, int(limit))]

    stats = {"candidates": len(candidates), "cached": 0, "missing": 0, "errors": 0}
    for index, fen in enumerate(candidates, 1):
        try:
            position = client.query(fen)
        except (AtomicDBUnavailable, AtomicDBError):
            stats["errors"] += 1
            continue
        if position is not None:
            stats["cached"] += 1
        else:
            stats["missing"] += 1
            if request_missing and not client.offline:
                try:
                    client.request(fen, only_if_missing=True)
                except (AtomicDBUnavailable, AtomicDBError):
                    stats["errors"] += 1
        if index % 25 == 0:
            print(
                f"seed: {index}/{len(candidates)} "
                f"(cached {stats['cached']}, missing {stats['missing']})",
                flush=True,
            )
    return stats


# -- calibration / join ----------------------------------------------------


def _trainer_positions(db_path: Path | str = TRAINER_DB) -> dict[str, dict[str, Any]]:
    """Deepest Fairy-Stockfish cache entry per FEN (side-to-move POV lines)."""
    db = _read_only(db_path)
    if db is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    try:
        for row in db.execute("SELECT fen, nodes, lines FROM positions"):
            current = out.get(row["fen"])
            if current is None or row["nodes"] > current["nodes"]:
                try:
                    lines = json.loads(row["lines"])
                except json.JSONDecodeError:
                    continue
                out[row["fen"]] = {"nodes": int(row["nodes"]), "lines": lines}
    finally:
        db.close()
    return out


def _book_games(db_path: Path | str = TRAINER_DB) -> dict[str, int]:
    db = _read_only(db_path)
    if db is None:
        return {}
    try:
        return {
            str(row["fen"]): int(row["games"] or 0)
            for row in db.execute(
                "SELECT fen, SUM(games) AS games FROM book GROUP BY fen"
            )
        }
    finally:
        db.close()


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx and dy else None


def _compare(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    scan_limit: int | None = None,
) -> list[dict[str, Any]]:
    from . import winrate

    model = winrate.load()
    fsf = _trainer_positions(db_path)
    book = _book_games(db_path)
    rows: list[dict[str, Any]] = []
    positions = client.cached_positions()
    if scan_limit:
        # Cache order, not sorted by disagreement: truncating the closest pairs
        # would make the calibration look better than it is.
        positions = positions[: max(0, int(scan_limit))]
    for position in positions:
        cached = fsf.get(position.fen)
        if not cached or not cached["lines"]:
            continue
        best = cached["lines"][0]
        fsf_cp = best.get("cp")
        fsf_mate = best.get("mate")
        if fsf_cp is None and fsf_mate is None:
            continue
        fsf_uci = best.get("uci")
        point_diff = (
            None
            if position.point is None or fsf_cp is None
            else position.point - fsf_cp
        )
        win_fsf = model.score_win_pct(fsf_cp, fsf_mate)
        win_point = (
            model.score_win_pct(position.point, None)
            if position.point is not None
            else None
        )
        win_backed = (
            model.score_win_pct(position.score, None)
            if position.score is not None
            else None
        )
        rows.append(
            {
                "fen": position.fen,
                "pos_key": position_key(position.fen),
                "status": position.status,
                "proven": position.proven,
                "trust": position.trust,
                "atomicdb_best": position.best_move,
                "atomicdb_point": position.point,
                "atomicdb_backed": position.score,
                "backed_plies": position.backed_plies,
                "searched_nodes": position.max_searched_nodes,
                "fsf_best": fsf_uci,
                "fsf_cp": fsf_cp,
                "fsf_mate": fsf_mate,
                "fsf_nodes": cached["nodes"],
                "agree": position.best_move == fsf_uci,
                "point_diff": point_diff,
                "win_fsf": win_fsf,
                "win_point": win_point,
                "win_backed": win_backed,
                "book_games": book.get(position_key(position.fen), 0),
            }
        )
    # Proven positions first, then the largest disagreements. The tables want
    # the notable rows; the calibration statistics use every row.
    rows.sort(key=lambda row: (not row["proven"], -abs(row["point_diff"] or 0)))
    return rows


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}%"


def _num(value: int | float | None) -> str:
    if value is None:
        return "-"
    if abs(value) >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if abs(value) >= 1_000:
        return f"{value / 1_000:.1f}K"
    return str(value)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _calibration_stats(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate agreement and bias, excluding proven sentinels.

    A closed position carries ``+10000``/``-10000`` as a result, not a point
    eval. Comparing that to a Fairy-Stockfish centipawn would inflate the error
    and say nothing about whether the two engines agree on ordinary positions,
    so the cp and win% statistics use only rows with a finite point/backed
    value and a non-mate FSF score. Best-move agreement still uses every row.
    """
    clean = [
        row
        for row in rows
        if row["atomicdb_point"] is not None
        and abs(row["atomicdb_point"]) < 9000
        and row["fsf_cp"] is not None
        and row.get("fsf_mate") is None
    ]
    backed = [
        row
        for row in rows
        if row["atomicdb_backed"] is not None
        and abs(row["atomicdb_backed"]) < 9000
        and row["fsf_cp"] is not None
        and row.get("fsf_mate") is None
    ]
    diffs = [row["atomicdb_point"] - row["fsf_cp"] for row in clean]
    point_pairs = [(row["atomicdb_point"], row["fsf_cp"]) for row in clean]
    win_diffs = [
        row["win_point"] - row["win_fsf"] for row in clean
    ]
    backed_win_diffs = [
        row["win_backed"] - row["win_fsf"] for row in backed
    ]
    return {
        "n": len(rows),
        "proven": sum(1 for row in rows if row.get("proven")),
        "cp_sample": len(clean),
        "backed_sample": len(backed),
        "agree": sum(1 for row in rows if row["agree"]),
        "point_mean": (sum(diffs) / len(diffs)) if diffs else None,
        "point_mae": (sum(abs(d) for d in diffs) / len(diffs)) if diffs else None,
        "point_corr": _pearson(
            [p[0] for p in point_pairs], [p[1] for p in point_pairs]
        ),
        "win_point_mae": (
            sum(abs(d) for d in win_diffs) / len(win_diffs) if win_diffs else None
        ),
        "win_backed_mae": (
            sum(abs(d) for d in backed_win_diffs) / len(backed_win_diffs)
            if backed_win_diffs
            else None
        ),
    }


def calibration_report(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    limit: int | None = None,
    out: Path | str = REPORTS / "atomicdb-calibration.md",
) -> Path:
    rows = _compare(client, db_path=db_path, scan_limit=limit)
    stats = _calibration_stats(rows)
    lines = [
        "# AtomicDB calibration against the repo's Fairy-Stockfish cache",
        "",
        "This is the honesty gate for using AtomicDB anywhere in the trainer. "
        "AtomicDB is **practical, not proven**, and its centipawns come from a "
        "different engine at a different budget, so agreement and bias are "
        "measured here rather than assumed.",
        "",
        f"- positions compared: **{stats['n']}**",
        f"- proven statuses in the sample: **{stats['proven']}** "
        "(excluded from the cp and win% statistics: a closure is a result, "
        "not a centipawn evaluation)",
        f"- best-move agreement: **{stats['agree']}/{stats['n']}** "
        f"({_pct(100.0 * stats['agree'] / stats['n'] if stats['n'] else None)})",
        f"- AtomicDB `point` minus FSF cp: mean "
        f"**{stats['point_mean']:+.1f}** cp, MAE **{stats['point_mae']:.1f}** cp "
        f"({stats['cp_sample']} finite pairs)"
        if stats["point_mean"] is not None and stats["point_mae"] is not None
        else "- AtomicDB `point` minus FSF cp: no comparable pairs",
        f"- correlation of point evals: **{stats['point_corr']:.3f}**"
        if stats["point_corr"] is not None
        else "- correlation of point evals: too few pairs",
        f"- win% MAE (AtomicDB point vs FSF): "
        f"**{stats['win_point_mae']:.1f}** points"
        if stats["win_point_mae"] is not None
        else "- win% MAE (AtomicDB point vs FSF): no pairs",
        f"- win% MAE (AtomicDB backed vs FSF): "
        f"**{stats['win_backed_mae']:.1f}** points "
        f"({stats['backed_sample']} finite pairs)"
        if stats["win_backed_mae"] is not None
        else "- win% MAE (AtomicDB backed vs FSF): no pairs",
        "",
        "## What the numbers mean",
        "",
        "- **Best-move agreement** is the most trustworthy single number. It "
        "compares two concrete moves, not two cp scales.",
        "- **`point`** is AtomicDB's own engine evaluation; **`backed`** is a "
        "minimax backup over the explored tree and is expected to be more "
        "extreme. Neither is the same scale as this repo's FSF cp, so only the "
        "win% column is comparable, and only after this measurement.",
        "- A low agreement rate does **not** mean AtomicDB is wrong; it may be "
        "the deeper judge. It means the two must be labelled, not blended.",
        "",
        "## Largest point disagreements",
        "",
    ]
    ranked = sorted(
        (row for row in rows if row["point_diff"] is not None),
        key=lambda row: abs(row["point_diff"]),
        reverse=True,
    )[:20]
    lines.append(
        _table(
            [
                "FEN",
                "status",
                "AtomicDB best",
                "FSF best",
                "point",
                "FSF cp",
                "backed",
                "nodes",
            ],
            [
                [
                    row["pos_key"],
                    row["status"],
                    row["atomicdb_best"] or "-",
                    row["fsf_best"] or "-",
                    str(row["atomicdb_point"]),
                    str(row["fsf_cp"]),
                    str(row["atomicdb_backed"]),
                    _num(row["searched_nodes"]),
                ]
                for row in ranked
            ],
        )
    )
    lines += [
        "",
        "## Caveats",
        "",
        "- AtomicDB is a community solving effort, labelled *practical*; it is "
        "not a tablebase and it ignores repetition history in position identity.",
        "- The FSF side is whatever this repo's `positions` cache holds, at the "
        "deepest recorded budget per FEN. That is a measurement, not a constant.",
        "- Read this report before letting AtomicDB's cp or win% replace an FSF "
        "number anywhere. Status and provenance are safe to use immediately; "
        "numeric blending needs a calibration that clears its error bar.",
        "",
    ]
    return _write(Path(out), "\n".join(lines))


def join_report(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    limit: int | None = 200,
    out: Path | str = REPORTS / "atomicdb-join.md",
) -> Path:
    rows = _compare(client, db_path=db_path)
    stats = _calibration_stats(rows)
    display = rows[: max(0, int(limit))] if limit else rows
    lines = [
        "# AtomicDB / Fairy-Stockfish join",
        "",
        f"{stats['n']} cached AtomicDB positions that also have a review-cache "
        f"entry. Best-move agreement: **{stats['agree']}**.",
        "",
        "Sorted proven-first, then by the size of the point disagreement. "
        "`book` is the human popularity of the same position. The statistics "
        "above use every compared row; this table shows "
        f"{len(display)} of them.",
        "",
    ]
    lines.append(
        _table(
            [
                "FEN",
                "AtomicDB",
                "AD best",
                "AD point",
                "backed",
                "search",
                "FSF best",
                "FSF cp",
                "agree",
                "book",
            ],
            [
                [
                    row["pos_key"],
                    row["status"],
                    row["atomicdb_best"] or "-",
                    str(row["atomicdb_point"]),
                    str(row["atomicdb_backed"]),
                    _num(row["searched_nodes"]),
                    row["fsf_best"] or "-",
                    str(row["fsf_cp"]),
                    "yes" if row["agree"] else "no",
                    _num(row["book_games"]),
                ]
                for row in display
            ],
        )
    )
    lines += [
        "",
        "## Caveats",
        "",
        "- A disagreement is a *question*, not a verdict. AtomicDB may be the "
        "deeper judge, or the two may be describing different things.",
        "- `backed` is a tree-backed value; do not read it as a point eval.",
        "",
    ]
    return _write(Path(out), "\n".join(lines))


# -- openings --------------------------------------------------------------


def openings_report(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    limit: int | None = None,
    out: Path | str = REPORTS / "atomicdb-openings.md",
    data_out: Path | str = OPENINGS_JSON,
    refresh: bool = False,
) -> Path:
    roots = client.roots(refresh=refresh)
    book = _book_games(db_path)
    records: list[dict[str, Any]] = []
    aliases = 0
    for opening in roots.get("openings") or []:
        line = [str(uci) for uci in (opening.get("line") or [])]
        if not line:
            # Community aliases with no move sequence cannot be replayed to a
            # FEN. Replaying them as the start position would claim every alias
            # is the root, which is what made an earlier version of this report
            # list "Fool's Mate" at the start position with 3.9M book games.
            aliases += 1
            continue
        fen = _replay(line)
        if fen is None:
            continue
        key = position_key(fen)
        records.append(
            {
                "label": opening.get("label"),
                "line": line,
                "line_san": opening.get("line_san") or "",
                "kind": opening.get("kind"),
                "community": bool(opening.get("community", False)),
                "value": opening.get("value"),
                "status": opening.get("status") or "UNKNOWN",
                "best_value": opening.get("best_value"),
                "worst_value": opening.get("worst_value"),
                "changes": opening.get("changes"),
                "fen": fen,
                "pos_key": key,
                "book_games": book.get(key, 0),
            }
        )
    records.sort(
        key=lambda row: (
            row["status"] == "UNKNOWN",
            -int(row["book_games"] or 0),
            str(row["label"] or ""),
        )
    )
    if limit:
        records = records[: max(0, int(limit))]
    _write(
        Path(data_out),
        json.dumps(
            {
                "source": "AtomicDB roots",
                "fetched_at": time.time(),
                "note": (
                    "values are centipawns from White's side; proven wins are "
                    "+10000/-10000 and draws 0. Practical, not proven."
                ),
                "openings": records,
            },
            indent=2,
            sort_keys=True,
        ),
    )

    proven = [row for row in records if row["status"] in PROVEN]
    unknown = [row for row in records if row["status"] not in PROVEN]
    lines = [
        "# AtomicDB named openings",
        "",
        f"{len(records)} named openings replayed to FEN. **{len(proven)}** carry "
        "a proven status; the rest are `UNKNOWN` (explored, not closed). "
        f"{aliases} community aliases with no move sequence were skipped.",
        "",
        "Values are centipawns from **White's** side. A proven win is +10000, "
        "a proven loss -10000, a proven draw 0. `book` is the repo's human game "
        "count for the same position, which AtomicDB does not have.",
        "",
        "## Proven lines",
        "",
    ]
    if proven:
        lines.append(
            _table(
                ["line", "status", "value", "book", "community"],
                [
                    [
                        row["line_san"] or "(start)",
                        row["status"],
                        str(row["value"]),
                        _num(row["book_games"]),
                        "yes" if row["community"] else "no",
                    ]
                    for row in proven
                ],
            )
        )
    else:
        lines.append("None in the current roots payload.")
    lines += ["", "## Most-played named lines (white POV value)", ""]
    top = sorted(records, key=lambda row: -int(row["book_games"] or 0))[:40]
    lines.append(
        _table(
            ["line", "name", "status", "value", "book"],
            [
                [
                    row["line_san"] or "(start)",
                    row["label"] or "-",
                    row["status"],
                    str(row["value"]),
                    _num(row["book_games"]),
                ]
                for row in top
            ],
        )
    )
    lines += [
        "",
        "## Caveats",
        "",
        "- AtomicDB names are community nomenclature, not an ECO. They are a "
        "better starting point than a name coined here, but they are not "
        "authority.",
        "- `UNKNOWN` means *not closed*, not *unanalysed*: many of these "
        "positions have billions of nodes behind them.",
        "- The JSON file is the integration point for `openings.py`; this "
        "report is the human view.",
        "",
    ]
    _write(Path(out), "\n".join(lines))
    return Path(out)


# -- sites -----------------------------------------------------------------


def _safe_json(client: Client, path: str) -> Any:
    try:
        status, payload = client.get_json(path)
    except (AtomicDBUnavailable, AtomicDBError):
        return None
    return payload if status == 200 else None


def sites_report(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    limit: int = 40,
    out: Path | str = REPORTS / "atomicdb-sites.md",
) -> Path:
    book = _book_games(db_path)
    # The cache is keyed by full FEN, and two entries that differ only in the
    # halfmove/fullmove counters are the same atomic position. Keep the hotter
    # one so the table does not look like it has duplicate rows.
    by_key: dict[str, dict[str, Any]] = {}
    proven_skipped = 0
    for position in client.cached_positions():
        if position.proven:
            # A closed position is not being brute-forced; it is finished. Its
            # `backed_plies` is often 0 precisely because a gate closed it.
            proven_skipped += 1
            continue
        moves = [
            move
            for move in position.moves
            if (move.searched_nodes or 0) > 0 and not move.floor
        ]
        if not moves:
            continue
        top = max(moves, key=lambda move: move.searched_nodes or 0)
        searched = top.searched_nodes or 0
        backed = position.backed_plies or 0
        # Nodes per backed ply, log-scaled: the community's own measure of how
        # much brute force is being spent to buy how little proven depth.
        index = math.log10(searched + 1) * (1.0 + max(0, 40 - backed) / 40.0)
        key = position_key(position.fen)
        row = {
            "fen": position.fen,
            "pos_key": key,
            "status": position.status,
            "best_move": top.uci,
            "searched_nodes": searched,
            "backed_plies": backed,
            "visits": top.visits,
            "index": index,
            "book_games": book.get(key, 0),
        }
        if key not in by_key or index > by_key[key]["index"]:
            by_key[key] = row
    scored = list(by_key.values())
    scored.sort(key=lambda row: row["index"], reverse=True)
    scored = scored[: max(0, int(limit))]

    frontier = _safe_json(client, "/frontier")
    queue = _safe_json(client, "/queue")

    lines = [
        "# Where AtomicDB is still brute-forcing",
        "",
        "AtomicDB publishes the search effort behind every move. This report "
        "ranks cached positions by **nodes spent per backed ply** — a position "
        "with billions of nodes and little proven depth is one where the "
        "community is still enumerating. Joined to the repo's book so the hottest "
        "sites are also ones the field actually reaches.",
        "",
        "> Practical, not proven. A hot site is a question, not a result.",
        "",
        f"{proven_skipped} proven positions were skipped: a closed position is "
        "no longer being brute-forced.",
        "",
    ]
    lines.append(
        _table(
            [
                "FEN",
                "status",
                "move",
                "searched",
                "backed",
                "visits",
                "book",
                "index",
            ],
            [
                [
                    row["pos_key"],
                    row["status"],
                    row["best_move"],
                    _num(row["searched_nodes"]),
                    str(row["backed_plies"]),
                    str(row["visits"]),
                    _num(row["book_games"]),
                    f"{row['index']:.2f}",
                ]
                for row in scored
            ],
        )
    )
    lines += ["", "## Live community frontier", ""]
    if frontier is not None:
        summary = (
            json.dumps(frontier, sort_keys=True)[:2000]
            if not isinstance(frontier, dict)
            else json.dumps(
                {key: frontier[key] for key in list(frontier)[:12]},
                sort_keys=True,
            )[:2000]
        )
        lines.append(f"- `/api/frontier` responded; first fields: `{summary}`")
    else:
        lines.append("- `/api/frontier` did not return JSON in this run.")
    if queue is not None:
        lines.append(
            "- `/api/queue` responded; the live queue is the other half of the "
            "same signal and is visible at `/atomicdb/queue/`."
        )
    else:
        lines.append("- `/api/queue` did not return JSON in this run.")
    lines += [
        "",
        "## Caveats",
        "",
        "- Search effort is not importance. A hot line can be a curiosity in an "
        "already-decided position; the book column is the human-relevance check.",
        "- The frontier/queue endpoints are community infrastructure and may "
        "change; the cached-position ranking above does not depend on them.",
        "",
    ]
    return _write(Path(out), "\n".join(lines))


# -- verdicts --------------------------------------------------------------


def _puzzle_rows(db_path: Path | str) -> list[sqlite3.Row]:
    db = _read_only(db_path)
    if db is None:
        return []
    try:
        return list(db.execute("SELECT id, fen, solution, source FROM puzzles"))
    finally:
        db.close()


def _trap_rows(db_path: Path | str) -> list[sqlite3.Row]:
    db = _read_only(db_path)
    if db is None:
        return []
    try:
        return list(db.execute("SELECT id, fen, escapes FROM traps"))
    finally:
        db.close()


def verdicts_report(
    client: Client,
    *,
    db_path: Path | str = TRAINER_DB,
    data_out: Path | str = VERDICTS_JSON,
    out: Path | str = REPORTS / "atomicdb-verdicts.md",
    refresh: bool = False,
) -> Path:
    cache = {position.fen: position for position in client.cached_positions()}
    verdicts: dict[str, dict[str, Any]] = {}
    puzzle_stats = {"total": 0, "known": 0, "proven": 0, "agree": 0, "disagree": 0}
    trap_stats = {"total": 0, "known": 0, "proven": 0, "best_holds": 0, "best_misses": 0}

    for row in _puzzle_rows(db_path):
        puzzle_stats["total"] += 1
        canonical = canonical_fen(row["fen"])
        if canonical is None:
            continue
        position = cache.get(canonical)
        if position is None and refresh and not client.offline:
            try:
                position = client.query(canonical)
            except (AtomicDBUnavailable, AtomicDBError):
                position = None
            if position is not None:
                cache[canonical] = position
        if position is None:
            continue
        puzzle_stats["known"] += 1
        puzzle_stats["proven"] += int(position.proven)
        try:
            solution = json.loads(row["solution"] or "[]")
        except json.JSONDecodeError:
            solution = []
        solver_move = str(solution[0]) if solution else None
        agree = solver_move is not None and position.best_move == solver_move
        puzzle_stats["agree"] += int(agree)
        puzzle_stats["disagree"] += int(not agree)
        entry = verdicts.setdefault(
            canonical,
            {
                "fen": canonical,
                "status": position.status,
                "proven": position.proven,
                "best_move": position.best_move,
                "score": position.score,
                "point": position.point,
                "trust": position.trust,
                "fetched_at": position.fetched_at,
                "source": "atomicdb",
                "puzzle_ids": [],
                "trap_ids": [],
            },
        )
        entry["puzzle_ids"].append(row["id"])

    for row in _trap_rows(db_path):
        trap_stats["total"] += 1
        canonical = canonical_fen(row["fen"])
        if canonical is None:
            continue
        position = cache.get(canonical)
        if position is None and refresh and not client.offline:
            try:
                position = client.query(canonical)
            except (AtomicDBUnavailable, AtomicDBError):
                position = None
            if position is not None:
                cache[canonical] = position
        if position is None:
            continue
        trap_stats["known"] += 1
        trap_stats["proven"] += int(position.proven)
        try:
            escapes = {str(item.get("uci")) for item in json.loads(row["escapes"] or "[]")}
        except json.JSONDecodeError:
            escapes = set()
        holds = position.best_move in escapes if position.best_move else None
        trap_stats["best_holds"] += int(bool(holds))
        trap_stats["best_misses"] += int(holds is False)
        entry = verdicts.setdefault(
            canonical,
            {
                "fen": canonical,
                "status": position.status,
                "proven": position.proven,
                "best_move": position.best_move,
                "score": position.score,
                "point": position.point,
                "trust": position.trust,
                "fetched_at": position.fetched_at,
                "source": "atomicdb",
                "puzzle_ids": [],
                "trap_ids": [],
            },
        )
        entry["trap_ids"].append(row["id"])

    _write(
        Path(data_out),
        json.dumps(
            {
                "source": "AtomicDB",
                "fetched_at": time.time(),
                "note": (
                    "practical, not proven; use for provenance and triage, not "
                    "as a replacement for the repo's own confirming pass."
                ),
                "verdicts": verdicts,
            },
            indent=2,
            sort_keys=True,
        ),
    )

    lines = [
        "# AtomicDB verdicts for the puzzle and trap corpora",
        "",
        "This is the integration hook. It does not modify the trainer schema; it "
        "writes a FEN-keyed sidecar that a generator can consult to label trust.",
        "",
        "## Puzzles",
        "",
        f"- positions checked: **{puzzle_stats['total']}**",
        f"- present in the AtomicDB cache: **{puzzle_stats['known']}**",
        f"- with a proven status: **{puzzle_stats['proven']}**",
        f"- AtomicDB best move equals the stored solution: "
        f"**{puzzle_stats['agree']}**; differs: **{puzzle_stats['disagree']}**",
        "",
        "## Traps",
        "",
        f"- traps checked: **{trap_stats['total']}**",
        f"- present in the AtomicDB cache: **{trap_stats['known']}**",
        f"- with a proven status: **{trap_stats['proven']}**",
        f"- AtomicDB best move is one of the stored escapes: "
        f"**{trap_stats['best_holds']}**; misses: **{trap_stats['best_misses']}**",
        "",
        "> A disagreement is a question. AtomicDB is practical, not proven, and "
        "the repo's 4M-node confirming pass remains the judge for a puzzle.",
        "",
    ]
    if not puzzle_stats["known"] and not trap_stats["known"]:
        lines += [
            "No corpus position is cached yet. Run `seed` with enough depth to "
            "reach the puzzle/trap FENs, then re-run this phase.",
            "",
        ]
    return _write(Path(out), "\n".join(lines))


def load_verdicts(
    path: Path | str = VERDICTS_JSON,
) -> dict[str, dict[str, Any]]:
    """The FEN-keyed verdict sidecar, or an empty map before it is built.

    This is the integration point for generators and the UI: one read, no
    network, no trainer-schema change. A generator can attach
    ``atomicdb_status``/``atomicdb_best`` to a row without importing the client.
    """
    location = Path(path)
    if not location.exists():
        return {}
    try:
        raw = json.loads(location.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    verdicts = raw.get("verdicts")
    return verdicts if isinstance(verdicts, dict) else {}


def verdict_for(
    fen: str, path: Path | str = VERDICTS_JSON
) -> dict[str, Any] | None:
    """The AtomicDB verdict for one position, or None if it is not in the sidecar."""
    canonical = canonical_fen(fen)
    if canonical is None:
        return None
    return load_verdicts(path).get(canonical)


# -- summary ---------------------------------------------------------------


def _sidecar_count(path: Path, key: str) -> int:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    value = raw.get(key)
    return len(value) if isinstance(value, (list, dict)) else 0


def summary_report(
    *,
    out: Path | str = REPORTS / "atomicdb-summary.md",
) -> Path:
    reports = [
        ("Calibration", REPORTS / "atomicdb-calibration.md"),
        ("Join", REPORTS / "atomicdb-join.md"),
        ("Openings", REPORTS / "atomicdb-openings.md"),
        ("Sites", REPORTS / "atomicdb-sites.md"),
        ("Verdicts", REPORTS / "atomicdb-verdicts.md"),
    ]
    cache = Client(cache_path=CACHE_PATH, offline=True)
    try:
        counts = cache.status_counts()
    finally:
        cache.close()
    total = sum(counts.values())
    proven = sum(counts.get(status, 0) for status in PROVEN)
    lines = [
        "# AtomicDB integration summary",
        "",
        f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## Cache",
        "",
        f"- positions cached: **{total}**",
        f"- with a proven status: **{proven}**",
        f"- named openings imported: **{_sidecar_count(OPENINGS_JSON, 'openings')}**",
        f"- puzzle/trap positions with a verdict: "
        f"**{_sidecar_count(VERDICTS_JSON, 'verdicts')}**",
        "",
        "| status | positions |",
        "|---|---:|",
    ]
    for status in sorted(counts, key=lambda key: (-counts[key], key)):
        lines.append(f"| {status} | {counts[status]} |")
    lines += [
        "",
        "## Reports",
        "",
        "| report | present |",
        "|---|---|",
    ]
    for name, path in reports:
        lines.append(f"| {name} | {'yes' if path.exists() else 'no'} |")
    lines += [
        "",
        "## The rule this track keeps",
        "",
        "AtomicDB is a deep, community, **practical** oracle. It is excellent for "
        "status, precedence and provenance, and it is the community's own map of "
        "where atomic is still brute-forced. Its centipawns are not the repo's "
        "centipawns, so numeric blending waits on the calibration report. The "
        "engine remains the measurement instrument; AtomicDB is a second opinion "
        "that must be labelled.",
        "",
        "## Files",
        "",
        f"- openings sidecar: `{OPENINGS_JSON}`",
        f"- verdict sidecar: `{VERDICTS_JSON}`",
        "",
    ]
    return _write(Path(out), "\n".join(lines))


# -- CLI -------------------------------------------------------------------


def _client_from_args(args: argparse.Namespace) -> Client:
    return Client(
        cache_path=args.cache,
        rate=args.rate,
        offline=args.offline,
    )


def _add_client_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache",
        type=Path,
        default=CACHE_PATH,
        help=f"AtomicDB cache SQLite file (default {CACHE_PATH})",
    )
    parser.add_argument(
        "--rate",
        type=float,
        default=DEFAULT_RATE,
        help=f"requests/second; the API allows 5 (default {DEFAULT_RATE})",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="read only the cache; never make a network call",
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trainer.atomicdb",
        description="Query AtomicDB, cache it, and write the integration reports.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_query = sub.add_parser("query", help="print one position as JSON")
    p_query.add_argument("fen")
    p_query.add_argument("--refresh", action="store_true")
    _add_client_args(p_query)

    p_status = sub.add_parser("status", help="what the cache holds")
    p_status.add_argument(
        "--require", type=int, default=0, help="fail if fewer than N positions"
    )
    _add_client_args(p_status)

    p_seed = sub.add_parser("seed", help="fill the cache from trainer assets + roots")
    p_seed.add_argument("--limit", type=int, default=400)
    p_seed.add_argument("--book-limit", type=int, default=150)
    p_seed.add_argument("--analysis-limit", type=int, default=150)
    p_seed.add_argument(
        "--request-missing",
        action="store_true",
        help="queue AtomicDB analysis for positions not in the tree (opt-in)",
    )
    p_seed.add_argument("--db", type=Path, default=TRAINER_DB)
    _add_client_args(p_seed)

    p_cal = sub.add_parser("calibrate", help="calibration vs the FSF cache")
    p_cal.add_argument(
        "--limit",
        type=int,
        default=None,
        help="scan at most N cached positions (default: all)",
    )
    p_cal.add_argument("--db", type=Path, default=TRAINER_DB)
    p_cal.add_argument("--out", type=Path, default=REPORTS / "atomicdb-calibration.md")
    _add_client_args(p_cal)

    p_join = sub.add_parser("join", help="per-position join vs the FSF cache")
    p_join.add_argument("--limit", type=int, default=200)
    p_join.add_argument("--db", type=Path, default=TRAINER_DB)
    p_join.add_argument("--out", type=Path, default=REPORTS / "atomicdb-join.md")
    _add_client_args(p_join)

    p_open = sub.add_parser("openings", help="import names + statuses")
    p_open.add_argument("--limit", type=int, default=None)
    p_open.add_argument("--db", type=Path, default=TRAINER_DB)
    p_open.add_argument("--out", type=Path, default=REPORTS / "atomicdb-openings.md")
    p_open.add_argument("--data-out", type=Path, default=OPENINGS_JSON)
    p_open.add_argument("--refresh", action="store_true")
    _add_client_args(p_open)

    p_sites = sub.add_parser("sites", help="where the community is brute-forcing")
    p_sites.add_argument("--limit", type=int, default=40)
    p_sites.add_argument("--db", type=Path, default=TRAINER_DB)
    p_sites.add_argument("--out", type=Path, default=REPORTS / "atomicdb-sites.md")
    _add_client_args(p_sites)

    p_verdicts = sub.add_parser("verdicts", help="verdict sidecar for puzzles/traps")
    p_verdicts.add_argument("--db", type=Path, default=TRAINER_DB)
    p_verdicts.add_argument("--out", type=Path, default=REPORTS / "atomicdb-verdicts.md")
    p_verdicts.add_argument(
        "--data-out", type=Path, default=VERDICTS_JSON
    )
    p_verdicts.add_argument("--refresh", action="store_true")
    _add_client_args(p_verdicts)

    p_summary = sub.add_parser("summary", help="write the integration summary")
    p_summary.add_argument("--out", type=Path, default=REPORTS / "atomicdb-summary.md")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "summary":
        path = summary_report(out=args.out)
        print(f"wrote {path}")
        return 0

    with _client_from_args(args) as client:
        if args.command == "query":
            position = client.query(args.fen, refresh=args.refresh)
            if position is None:
                print(
                    "not in the AtomicDB tree, or offline and not cached",
                    file=sys.stderr,
                )
                return 2
            print(json.dumps(asdict(position), indent=2, sort_keys=True))
            return 0

        if args.command == "status":
            counts = client.status_counts()
            total = sum(counts.values())
            print(f"AtomicDB cache: {client.cache_path}")
            print(f"positions: {total}")
            for status in sorted(counts, key=lambda key: (-counts[key], key)):
                print(f"  {status}: {counts[status]}")
            positions = client.cached_positions()
            searched = max((p.max_searched_nodes for p in positions), default=0)
            print(f"max searched nodes on one move: {_num(searched)}")
            if args.require and total < args.require:
                print(
                    f"need at least {args.require} cached positions", file=sys.stderr
                )
                return 1
            return 0

        if args.command == "seed":
            stats = seed(
                client,
                db_path=args.db,
                limit=args.limit,
                book_limit=args.book_limit,
                analysis_limit=args.analysis_limit,
                request_missing=args.request_missing,
            )
            print(
                "seed: {candidates} candidates, {cached} cached, "
                "{missing} not in tree, {errors} errors".format(**stats)
            )
            return 0 if stats["cached"] else 1

        if args.command == "calibrate":
            path = calibration_report(
                client, db_path=args.db, limit=args.limit, out=args.out
            )
            print(f"wrote {path}")
            return 0

        if args.command == "join":
            path = join_report(client, db_path=args.db, limit=args.limit, out=args.out)
            print(f"wrote {path}")
            return 0

        if args.command == "openings":
            path = openings_report(
                client,
                db_path=args.db,
                limit=args.limit,
                out=args.out,
                data_out=args.data_out,
                refresh=args.refresh,
            )
            print(f"wrote {path} and {args.data_out}")
            return 0

        if args.command == "sites":
            path = sites_report(
                client, db_path=args.db, limit=args.limit, out=args.out
            )
            print(f"wrote {path}")
            return 0

        if args.command == "verdicts":
            path = verdicts_report(
                client,
                db_path=args.db,
                data_out=args.data_out,
                out=args.out,
                refresh=args.refresh,
            )
            print(f"wrote {path} and {args.data_out}")
            return 0

    parser.error(f"unknown command {args.command!r}")
    return 2


__all__ = [
    "API",
    "AtomicDBError",
    "AtomicDBUnavailable",
    "CACHE_PATH",
    "Client",
    "EngineLine",
    "MoveRow",
    "OPENINGS_JSON",
    "Pass",
    "Position",
    "REPORTS",
    "TRAINER_DB",
    "VERDICTS_JSON",
    "calibration_report",
    "canonical_fen",
    "join_report",
    "load_verdicts",
    "main",
    "openings_report",
    "position_key",
    "seed",
    "sites_report",
    "summary_report",
    "verdict_for",
    "verdicts_report",
]


if __name__ == "__main__":
    raise SystemExit(main())
