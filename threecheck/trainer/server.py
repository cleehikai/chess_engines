"""The 3-check trainer server.

A compact counterpart to the atomic trainer: games, review, a counted book,
traps, a derived repertoire, and the mistake patterns that link them. It runs
on its own loopback port and the shared hub embeds it in the Trainer tab.

The UI is `threecheck/ui/trainer.html`; shared board/CSS assets are served
from the hub's `web/` directory.
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import chess
import chess.variant

from ..lab import config, methods
from . import analysis, book, ingest, jobs, patterns, repertoire, store, traps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
UI = HERE.parent / "ui"
WEB = ROOT / "web"


def _state(
    board: chess.Board,
    *,
    last: chess.Move | None = None,
    gave_check: bool = False,
    san: str | None = None,
) -> dict:
    legal: dict[str, list[str]] = {}
    for move in board.legal_moves:
        legal.setdefault(chess.square_name(move.from_square), []).append(move.uci())
    over = board.is_game_over(claim_draw=True)
    return {
        "fen": board.fen(),
        "turn": "white" if board.turn == chess.WHITE else "black",
        "legal": legal,
        "check": board.is_check(),
        "over": over,
        "result": board.result(claim_draw=True) if over else None,
        "last": last.uci() if last else None,
        "san": san,
        "checks": {
            "white": board.remaining_checks[chess.WHITE],
            "black": board.remaining_checks[chess.BLACK],
            "last_gave_check": gave_check,
        },
        "ply": board.ply(),
    }


def _board(fen: str | None = None) -> chess.variant.ThreeCheckBoard:
    return chess.variant.ThreeCheckBoard(fen) if fen else chess.variant.ThreeCheckBoard()


class EngineHolder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._method = None
        try:
            self._method = methods.AlphaBetaMethod()
        except (Exception, SystemExit):
            try:
                self._method = methods.GreedyCheckMethod()
            except Exception:
                self._method = None

    @property
    def name(self) -> str:
        return getattr(self._method, "name", "unavailable")

    def choose(self, board: chess.Board, nodes: int) -> chess.Move:
        if self._method is None:
            return next(iter(board.legal_moves))
        with self._lock:
            return self._method.choose(board, methods.Budget(nodes=nodes))

    def reset(self) -> None:
        if self._method is not None:
            with self._lock:
                try:
                    self._method.reset()
                except Exception:
                    pass


def _summary() -> dict:
    with store.open_db() as db:
        counts = store.counts(db)
        last_import = store.get_meta(db, "last_import")
        last_analysis = store.get_meta(db, "last_analysis")
        last_book = store.get_meta(db, "book_built")
    pattern = patterns.summary()
    return {
        **counts,
        "last_import": last_import,
        "last_analysis": last_analysis,
        "last_book": last_book,
        "patterns": pattern,
    }


def _games(limit: int = 80) -> list[dict]:
    with store.open_db() as db:
        rows = db.execute(
            "SELECT g.*, "
            "(SELECT COUNT(*) FROM plies p WHERE p.game_id=g.id AND p.judgement IN ('mistake','blunder')) AS mistakes "
            "FROM games g ORDER BY g.imported_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]


def _game(game_id: str) -> dict | None:
    with store.open_db() as db:
        game = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
        if game is None:
            return None
        plies = db.execute(
            "SELECT * FROM plies WHERE game_id = ? ORDER BY ply", (game_id,)
        ).fetchall()
        replay = chess.variant.ThreeCheckBoard()
        for row in plies:
            try:
                replay.push(chess.Move.from_uci(row["uci"]))
            except ValueError:
                break
        return {
            "game": dict(game),
            "plies": [dict(row) for row in plies],
            "final_fen": replay.fen(),
        }


def _book_for_line(line: str) -> dict:
    board = chess.variant.ThreeCheckBoard()
    replay = chess.variant.ThreeCheckBoard()
    moves = [move for move in line.split() if move]
    sans: list[str] = []
    for uci in moves:
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            break
        if move not in board.legal_moves:
            break
        sans.append(replay.san(move))
        board.push(move)
        replay.push(move)
    data = book.line(board.fen())
    data["line"] = moves
    data["san"] = sans
    return data


def _improvement() -> dict:
    pattern = patterns.summary()
    try:
        from variants import puzzles as hub_puzzles

        puzzle = hub_puzzles.progress("3check")
    except Exception:
        puzzle = None
    return {"patterns": pattern, "puzzles": puzzle}


class Handler(BaseHTTPRequestHandler):
    engine: EngineHolder

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _json(self, payload, status: int = 200) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length) or b"{}")

    def _static(self, name: str) -> None:
        for base in (UI, WEB):
            path = (base / name).resolve()
            if path.is_file() and base.resolve() in path.parents:
                kind, _ = mimetypes.guess_type(path.name)
                self._send(200, path.read_bytes(), kind or "application/octet-stream")
                return
        self._json({"error": "not found"}, 404)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route, query = parsed.path, parse_qs(parsed.query)
        try:
            if route in ("/", "/index.html"):
                self._send(200, (UI / "trainer.html").read_bytes(), "text/html; charset=utf-8")
                return
            if route.startswith("/api/"):
                self._json(self._api_get(route, query))
                return
            self._static(route.lstrip("/"))
        except KeyError as exc:
            self._json({"error": str(exc)}, 404)
        except (ValueError, TypeError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def _api_get(self, route: str, query: dict[str, list[str]]) -> object:
        if route == "/api/summary":
            return _summary()
        if route == "/api/games":
            return {"games": _games(int(query.get("limit", ["80"])[0]))}
        if route.startswith("/api/game/"):
            game = _game(route.rsplit("/", 1)[-1])
            if game is None:
                raise KeyError("no such game")
            return game
        if route == "/api/book":
            if "line" in query:
                return _book_for_line(query["line"][0])
            fen = query.get("fen", [chess.variant.ThreeCheckBoard().fen()])[0]
            return book.line(fen)
        if route == "/api/openings":
            return {"openings": book.top_openings(int(query.get("limit", ["20"])[0]))}
        if route == "/api/traps":
            return {"traps": traps.listing(int(query.get("limit", ["100"])[0]))}
        if route == "/api/repertoire":
            color = query.get("color", ["white"])[0]
            return repertoire.view(color)
        if route == "/api/patterns":
            return patterns.summary()
        if route == "/api/improvement":
            return _improvement()
        if route == "/api/jobs":
            return {"jobs": jobs.listing()}
        if route.startswith("/api/job/"):
            job = jobs.get(route.rsplit("/", 1)[-1])
            if job is None:
                raise KeyError("no such job")
            return job.public()
        if route == "/api/state":
            fen = query.get("fen", [None])[0]
            return _state(_board(fen))
        raise KeyError("not found")

    def do_POST(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        try:
            payload = self._read_json()
            self._json(self._api_post(route, payload))
        except KeyError as exc:
            self._json({"error": str(exc)}, 404)
        except (ValueError, TypeError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def _api_post(self, route: str, payload: dict) -> object:
        if route == "/api/import":
            account = str(payload.get("account", "")).strip()
            if not account:
                raise ValueError("account is required")
            max_games = int(payload.get("max_games", 40))

            def run(progress):
                progress(0, 1, f"fetching {account}")
                result = ingest.import_account(account, max_games=max_games)
                progress(1, 1, "done")
                return result

            return jobs.start(f"import {account}", run).public()
        if route == "/api/analyse":
            nodes = int(payload.get("nodes", 120_000))
            limit = payload.get("limit")
            return jobs.start(
                "analyse", lambda progress: analysis.analyse_pending(
                    nodes=nodes,
                    limit=int(limit) if limit else None,
                    progress=progress,
                )
            ).public()
        if route == "/api/book/build":
            return jobs.start("book", lambda progress: book.build()).public()
        if route == "/api/traps/scan":
            return jobs.start(
                "traps", lambda progress: traps.scan(
                    nodes=int(payload.get("nodes", 60_000)),
                    min_games=int(payload.get("min_games", 3)),
                    ply_max=int(payload.get("ply_max", 16)),
                    limit=int(payload.get("limit", 120)),
                )
            ).public()
        if route == "/api/repertoire/build":
            color = payload.get("color", "white")
            return jobs.start(
                f"repertoire {color}", lambda progress: repertoire.build(color)
            ).public()
        if route == "/api/repertoire/validate":
            color = payload.get("color", "white")
            return jobs.start(
                f"validate {color}", lambda progress: repertoire.validate(
                    color, nodes=int(payload.get("nodes", 60_000))
                )
            ).public()
        if route == "/api/new":
            self.engine.reset()
            return _state(_board())
        if route == "/api/move":
            board = _board(payload["fen"])
            move = chess.Move.from_uci(payload["move"])
            if move not in board.legal_moves:
                raise ValueError(f"illegal move {payload['move']}")
            san = board.san(move)
            gave = board.gives_check(move)
            board.push(move)
            return _state(board, last=move, gave_check=gave, san=san)
        if route == "/api/engine":
            board = _board(payload.get("fen"))
            if board.is_game_over(claim_draw=True):
                return _state(board)
            move = self.engine.choose(board, int(payload.get("nodes", 64_000)))
            san = board.san(move)
            gave = board.gives_check(move)
            board.push(move)
            return _state(board, last=move, gave_check=gave, san=san)
        raise KeyError("not found")


class _Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"


def serve(host: str = "127.0.0.1", port: int = 8782, open_browser: bool = False) -> int:
    Handler.engine = EngineHolder()
    url = f"http://{host}:{port}/"
    try:
        httpd = _Server((host, port), Handler)
    except OSError as exc:
        print(f"cannot listen on {url}: {exc}")
        print(f"Another trainer process is probably still running. Try --port {port + 1}.")
        return 1
    print(f"3-check trainer on {url}")
    print(f"  engine: {Handler.engine.name}")
    print("\nCtrl-C to stop.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Serve the 3-check trainer.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8782)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    raise SystemExit(serve(args.host, args.port, args.open))
