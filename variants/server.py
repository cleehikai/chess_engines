"""The one local server for both variants.

    python run_ui.py                 # opens on 3-check
    python run_ui.py --variant atomic
    python run_ui.py --port 8780 --no-browser

Stdlib only: `http.server`, python-chess, and the two variant cores. There is
one rule, inherited from the atomic lab and worth keeping: **the server owns
the position**. Every move — yours, the engine's, and every puzzle answer — is
validated here against a perft-checked implementation. The browser renders
what the server sends and nothing else.
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess
import chess.variant

from . import analysis, curriculum, puzzles, wolfrandom

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

#: Bumped whenever the hub gains a view or changes enough that an old page
#: would be misleading. Shown in the header so a stale tab is obvious.
HUB_VERSION = "2026-12-04+takebacks"


def ui_build() -> str:
    """A cache-busting token for the static files.

    The file mtime means editing `app.js` while the server is running also
    busts the browser cache on the next page load, without a version bump.
    """
    newest = 0.0
    for pattern in ("*.js", "*.css", "*.html"):
        for path in WEB.glob(pattern):
            try:
                newest = max(newest, path.stat().st_mtime)
            except OSError:
                pass
    return f"{HUB_VERSION}.{int(newest)}" if newest else HUB_VERSION


VARIANTS = {
    "atomic": {
        "name": "Atomic",
        "tagline": "Every capture is an explosion.",
    },
    "3check": {
        "name": "3-Check",
        "tagline": "Give check three times to win.",
    },
}

LEVELS = (
    ("Casual", 2_000),
    ("Club", 16_000),
    ("Strong", 64_000),
    ("Full strength", 1_024_000),
)

_LEVEL_FILES = {
    "atomic": ROOT / "atomic" / "results" / "method_levels.json",
    "3check": ROOT / "threecheck" / "results" / "method_levels.json",
}


# --------------------------------------------------------------------------
# Engines
# --------------------------------------------------------------------------


class EngineHolder:
    """One engine per variant, guarded by a lock.

    The Rust searchers own a transposition table and are not safe to call from
    two requests at once. A lock is simpler than a pool and the UI is
    single-user by construction.
    """

    def __init__(self, variant: str) -> None:
        self.variant = variant
        self._lock = threading.Lock()
        self.fallback = False
        self.name = "unavailable"
        self.terms: tuple[str, ...] = ()
        self._method = None
        self._build()

    def _build(self) -> None:
        try:
            if self.variant == "atomic":
                from atomic.lab.methods import AlphaBetaMethod
            else:
                from threecheck.lab.methods import AlphaBetaMethod
            self._method = AlphaBetaMethod()
            self.name = self._method.name
            self.terms = tuple(getattr(self._method, "terms", ()))
            return
        except (Exception, SystemExit):
            self.fallback = True

        # Graceful fallback: the UI stays usable before the Rust core is
        # built. It is deliberately honest about being weaker.
        try:
            if self.variant == "atomic":
                from atomic.lab.methods import GreedyMaterialMethod
                self._method = GreedyMaterialMethod()
            else:
                from threecheck.lab.methods import GreedyCheckMethod
                self._method = GreedyCheckMethod()
            self.name = f"{self._method.name} (fallback: core not built)"
        except Exception:
            self._method = None
            self.name = "unavailable"

    def reset(self) -> None:
        if self._method is not None:
            with self._lock:
                try:
                    self._method.reset()
                except Exception:
                    pass

    def choose(self, board: chess.Board, nodes: int) -> chess.Move:
        if self._method is None:
            return next(iter(board.legal_moves))
        with self._lock:
            if self.variant == "atomic":
                from atomic.lab.methods import Budget
            else:
                from threecheck.lab.methods import Budget
            return self._method.choose(board, Budget(nodes=nodes))


_HOLDERS: dict[str, EngineHolder] = {}


def holder(variant: str) -> EngineHolder:
    if variant not in _HOLDERS:
        _HOLDERS[variant] = EngineHolder(variant)
    return _HOLDERS[variant]


# --------------------------------------------------------------------------
# Levels and metadata
# --------------------------------------------------------------------------


def levels_for(variant: str) -> list[dict]:
    path = _LEVEL_FILES.get(variant)
    measured: dict[str, dict] = {}
    if path is not None and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            measured = data.get("levels", {})
        except (OSError, ValueError):
            measured = {}
    out = []
    for label, nodes in LEVELS:
        level = measured.get(str(nodes))
        out.append({
            "label": label,
            "nodes": nodes,
            "measured": level is not None,
            "elo": (
                f"{level['elo']:.0f} +/- {level['span']:.0f} Elo"
                if level else "not yet measured"
            ),
        })
    return out


def info(variant: str) -> dict:
    if variant not in VARIANTS:
        raise KeyError(f"unknown variant {variant!r}")
    engine = holder(variant)
    themes = puzzles.CORPUS.themes(variant)
    return {
        "variant": variant,
        "name": VARIANTS[variant]["name"],
        "tagline": VARIANTS[variant]["tagline"],
        "engine": engine.name,
        "fallback": engine.fallback,
        "terms": list(engine.terms),
        "levels": levels_for(variant),
        "calibrated": any(level["measured"] for level in levels_for(variant)),
        "puzzles": puzzles.CORPUS.count(variant),
        "wolfrandom": variant == "atomic",
        "version": HUB_VERSION,
        "build": ui_build(),
        "themes": [{"key": key, "count": count} for key, count in themes],
        "variants": [
            {"key": key, "name": value["name"], "tagline": value["tagline"]}
            for key, value in VARIANTS.items()
        ],
    }


# --------------------------------------------------------------------------
# Board state
# --------------------------------------------------------------------------


def start_board(variant: str) -> chess.Board:
    if variant == "atomic":
        return chess.variant.AtomicBoard()
    return chess.variant.ThreeCheckBoard()


def _blast(board: chess.Board, move: chess.Move) -> list[str]:
    return puzzles.blast_squares(board, move)


def play_move(variant: str, fen: str, uci: str) -> dict:
    board = puzzles.board_for(variant, fen)
    move = chess.Move.from_uci(uci)
    if move not in board.legal_moves:
        raise ValueError(f"illegal move {uci} in {fen}")
    san = board.san(move)
    gave_check = board.gives_check(move)
    blast = _blast(board, move)
    board.push(move)
    state = puzzles.state_for(
        board, variant, last=move, last_blast=blast, last_gave_check=gave_check
    )
    state["san"] = san
    return state


def position_state(variant: str, uci_moves: list[str]) -> dict:
    """Replay a game from the normal start and return the display state.

    Review navigation needs the position after any prefix of the move list.
    The browser keeps the SAN history and asks for the state it wants; the
    server still validates and replays every move, so a rewind cannot invent a
    position the rules would not allow.
    """
    if not isinstance(uci_moves, list) or len(uci_moves) > 2_000:
        raise ValueError("moves must be a list of at most 2000 UCI moves")
    board = start_board(variant)
    last: chess.Move | None = None
    san: str | None = None
    blast: list[str] = []
    gave_check = False
    for raw in uci_moves:
        try:
            move = chess.Move.from_uci(str(raw))
        except ValueError:
            raise ValueError(f"bad UCI move {raw!r}") from None
        if move not in board.legal_moves:
            raise ValueError(f"illegal move {move.uci()} in {board.fen()}")
        san = board.san(move)
        gave_check = board.gives_check(move)
        blast = _blast(board, move)
        board.push(move)
        last = move
    state = puzzles.state_for(
        board, variant, last=last, last_blast=blast, last_gave_check=gave_check
    )
    state["san"] = san
    return state


def engine_move(variant: str, fen: str, nodes: int) -> dict:
    board = puzzles.board_for(variant, fen)
    if board.is_game_over(claim_draw=True):
        return puzzles.state_for(board, variant)
    move = holder(variant).choose(board, nodes)
    san = board.san(move)
    gave_check = board.gives_check(move)
    blast = _blast(board, move)
    board.push(move)
    state = puzzles.state_for(
        board, variant, last=move, last_blast=blast, last_gave_check=gave_check
    )
    state["san"] = san
    return state


# --------------------------------------------------------------------------
# Learning radar
# --------------------------------------------------------------------------


def radar(variant: str, fen: str) -> dict:
    board = puzzles.board_for(variant, fen)
    if variant == "atomic":
        return _radar_atomic(board)
    return _radar_threecheck(board)


def _radar_atomic(board: chess.variant.AtomicBoard) -> dict:
    from atomic.lab.rules import explosion_squares

    us = board.turn
    their_king = board.king(not us)

    def fuses(color: chess.Color) -> list[dict]:
        king = board.king(color)
        if king is None:
            return []
        ring = chess.BB_KING_ATTACKS[king]
        out = []
        for sq in chess.scan_reversed(ring & board.occupied):
            piece = board.piece_at(sq)
            if piece is None or piece.piece_type == chess.KING:
                continue
            attackers = board.attackers(not color, sq)
            out.append({
                "square": chess.square_name(sq),
                "piece": piece.symbol(),
                "pawn": piece.piece_type == chess.PAWN,
                "lit": bool(attackers),
                "attackers": [chess.square_name(a) for a in attackers],
            })
        return out

    captures = []
    winning = []
    for move in board.legal_moves:
        if not board.is_capture(move):
            continue
        blast = [chess.square_name(sq) for sq in explosion_squares(board, move)]
        entry = {
            "uci": move.uci(),
            "san": board.san(move),
            "blast": blast,
            "wins": their_king in explosion_squares(board, move) if their_king is not None else False,
        }
        captures.append(entry)
        if entry["wins"]:
            winning.append(entry)

    return {
        "variant": "atomic",
        "your_fuses": fuses(us),
        "their_fuses": fuses(not us),
        "captures": captures[:24],
        "winning": winning,
    }


def _radar_threecheck(board: chess.variant.ThreeCheckBoard) -> dict:
    checks = [
        {"uci": move.uci(), "san": board.san(move)}
        for move in board.legal_moves
        if board.gives_check(move)
    ]

    # What checks would the other side have? Flip the turn on a copy. This is
    # deliberately labelled "potential": if the side to move is in check, the
    # flipped position is not one that can legally arise, but the list is still
    # useful as a threat radar.
    swapped = board.copy(stack=False)
    swapped.turn = not swapped.turn
    their_checks = [
        {"uci": move.uci(), "san": swapped.san(move)}
        for move in swapped.generate_pseudo_legal_moves()
        if swapped.gives_check(move) and swapped.is_legal(move)
    ]

    return {
        "variant": "3check",
        "checks": checks,
        "their_checks": their_checks,
        "checks_remaining": {
            "white": board.remaining_checks[chess.WHITE],
            "black": board.remaining_checks[chess.BLACK],
        },
        "in_check": board.is_check(),
    }


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    default_variant = "3check"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        pass

    # -- plumbing ---------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            # The page navigated or was closed mid-request. There is nobody
            # left to answer; trying to send a 500 would raise again.
            pass

    def _json(self, payload, status: int = 200) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length) or b"{}")

    def _static(self, name: str) -> None:
        path = (WEB / name).resolve()
        if not path.is_file() or WEB.resolve() not in path.parents:
            self._json({"error": "not found"}, 404)
            return
        kind, _ = mimetypes.guess_type(path.name)
        self._send(200, path.read_bytes(), kind or "application/octet-stream")

    def _query(self) -> dict[str, list[str]]:
        from urllib.parse import parse_qs, urlparse

        return parse_qs(urlparse(self.path).query)

    # -- routes -----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        route = self.path.split("?", 1)[0]
        if route in ("/", "/index.html"):
            html = (WEB / "index.html").read_text(encoding="utf-8")
            html = html.replace("__DEFAULT_VARIANT_VALUE__", self.default_variant)
            html = html.replace("__UI_BUILD__", ui_build())
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if route == "/app.js":
            # Template the build into the module so its own imports are
            # cache-busted too. Otherwise a stale `board.js` can survive an
            # `app.js` refresh and the page fails in a confusing way.
            js = (WEB / "app.js").read_text(encoding="utf-8")
            js = js.replace("__UI_BUILD__", ui_build())
            self._send(200, js.encode("utf-8"), "application/javascript; charset=utf-8")
            return
        if route == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if route.startswith("/api/"):
            try:
                self._api_get(route, self._query())
            except (KeyError, ValueError) as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:  # pragma: no cover - surfaced to the page
                self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self._static(route.lstrip("/"))

    def _api_get(self, route: str, query: dict[str, list[str]]) -> None:
        if route == "/api/version":
            self._json({"version": HUB_VERSION, "build": ui_build()})
            return
        variant = query.get("variant", [self.default_variant])[0]

        if route == "/api/info":
            self._json(info(variant))
            return
        if route == "/api/curriculum":
            self._json(curriculum.get(variant))
            return
        if route == "/api/trainer":
            if variant == "atomic":
                from . import atomic_trainer

                url = atomic_trainer.start()
                note = (
                    "The atomic trainer keeps its own SQLite database and all of "
                    "its original views: improvement, games, review, openings, "
                    "traps, repertoire, and the analysis board."
                )
            else:
                from . import trainer3

                url = trainer3.start()
                note = (
                    "3-check trainer: import Lichess games, analyse them with "
                    "Fairy-Stockfish, review, count a book, scan traps, derive a "
                    "repertoire, and see repeated mistake patterns."
                )
            self._json({"variant": variant, "url": url, "note": note})
            return
        if route == "/api/progress":
            self._json(puzzles.progress(variant))
            return
        if route == "/api/puzzles":
            tried, solved = puzzles.attempted(variant)
            exclusion: set[str] | None = None
            if query.get("unsolved", ["0"])[0] == "1":
                exclusion = solved
            if query.get("failed", ["0"])[0] == "1":
                exclusion = tried - solved
            items = puzzles.CORPUS.list(
                variant,
                theme=query.get("theme", [None])[0],
                phase=query.get("phase", [None])[0],
                motive=query.get("motive", [None])[0],
                source=query.get("source", [None])[0],
                order=query.get("order", ["default"])[0],
                limit=min(int(query.get("limit", ["40"])[0]), 200),
                exclude=exclusion,
            )
            self._json({
                "puzzles": [p.to_json() for p in items],
                "total": puzzles.CORPUS.count(variant),
                "themes": [
                    {"key": key, "count": count}
                    for key, count in puzzles.CORPUS.themes(variant)
                ],
            })
            return
        if route.startswith("/api/puzzle/"):
            _, _, _, vid, puzzle_id = route.split("/", 4)
            state = puzzles.puzzle_start(vid, puzzle_id)
            if state is None:
                raise KeyError(f"unknown puzzle {puzzle_id!r}")
            self._json(state)
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        try:
            payload = self._read_json()
            self._api_post(self.path, payload)
        except (KeyError, ValueError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def _api_post(self, route: str, payload: dict) -> None:
        if route == "/api/new":
            variant = payload.get("variant", self.default_variant)
            holder(variant).reset()
            self._json(puzzles.state_for(start_board(variant), variant))
            return
        if route == "/api/move":
            variant = payload["variant"]
            self._json(play_move(variant, payload["fen"], payload["move"]))
            return
        if route == "/api/engine":
            variant = payload["variant"]
            self._json(engine_move(variant, payload["fen"], int(payload.get("nodes", 64_000))))
            return
        if route == "/api/radar":
            self._json(radar(payload["variant"], payload["fen"]))
            return
        if route == "/api/wolfrandom":
            if payload.get("variant", "atomic") != "atomic":
                raise ValueError("WolfRandom is an atomic mode")
            window = abs(float(payload.get("window", wolfrandom.DEFAULT_WINDOW)))
            self._json(wolfrandom.generate(-window, window))
            return
        if route == "/api/wolfrandom/import":
            if payload.get("variant", "atomic") != "atomic":
                raise ValueError("WolfRandom is an atomic mode")
            self._json(wolfrandom.from_pgn(payload.get("pgn", "")))
            return
        if route == "/api/position":
            self._json(position_state(
                payload["variant"], payload.get("moves", [])
            ))
            return
        if route == "/api/analysis":
            self._json(analysis.analyse(
                payload["variant"],
                payload["fen"],
                nodes=int(payload.get("nodes", analysis.DEFAULT_NODES)),
                multipv=int(payload.get("multipv", analysis.DEFAULT_MULTIPV)),
            ))
            return
        if route == "/api/puzzle/move":
            state = puzzles.puzzle_move(
                payload["variant"], payload["id"], int(payload["step"]),
                payload["move"], int(payload.get("line", 0)),
            )
            self._json(state)
            return
        if route == "/api/puzzle/hint":
            puzzle = puzzles.CORPUS.get(payload["variant"], payload["id"])
            if puzzle is None:
                raise KeyError("unknown puzzle")
            step = int(payload.get("step", 0))
            line = int(payload.get("line", 0))
            moves = puzzle.line(line)
            if step >= len(moves):
                self._json({"done": True})
                return
            uci = moves[step]
            sans = puzzle.line_san(line)
            san = sans[step] if step < len(sans) else uci
            self._json({
                "from": uci[:2],
                "to": uci[2:4],
                "uci": uci,
                "san": san,
                "line": line,
            })
            return
        if route == "/api/puzzle/solution":
            puzzle = puzzles.CORPUS.get(payload["variant"], payload["id"])
            if puzzle is None:
                raise KeyError("unknown puzzle")
            line = int(payload.get("line", 0))
            self._json({
                "solution": list(puzzle.line(line)),
                "solution_san": list(puzzle.line_san(line)),
                "themes": list(puzzle.themes),
                "phase": puzzle.phase,
                "motive": puzzle.motive,
                "line": line,
                "lines_count": puzzle.lines_count,
                "all_san": [list(sans) for sans in puzzle.line_sans],
            })
            return
        if route == "/api/puzzle/replay":
            state = puzzles.puzzle_replay(
                payload["variant"], payload["id"], int(payload.get("line", 0))
            )
            if state is None:
                raise KeyError("unknown puzzle")
            self._json(state)
            return
        if route == "/api/puzzle/attempt":
            puzzles.record_attempt(
                payload["variant"],
                payload["id"],
                solved=bool(payload.get("solved")),
                hints=int(payload.get("hints", 0)),
                wrong=int(payload.get("wrong", 0)),
                ms=payload.get("ms"),
            )
            self._json({"ok": True, "progress": puzzles.progress(payload["variant"])["overall"]})
            return
        self._json({"error": "not found"}, 404)


class HubServer(ThreadingHTTPServer):
    #: On Windows, SO_REUSEADDR lets a second process bind a port that another
    #: process is already listening on. The old process keeps receiving the
    #: connections, so a restart appears to succeed while still serving the
    #: old UI. Refuse the second bind instead, loudly. On POSIX, reuse is what
    #: allows an immediate restart while the old socket is in TIME_WAIT.
    allow_reuse_address = os.name != "nt"


def serve(
    host: str = "127.0.0.1",
    port: int = 8780,
    open_browser: bool = True,
    variant: str = "3check",
) -> int:
    if variant not in VARIANTS:
        raise SystemExit(f"unknown variant {variant!r}; choose {', '.join(VARIANTS)}")
    Handler.default_variant = variant
    url = f"http://{host}:{port}/"
    try:
        httpd = HubServer((host, port), Handler)
    except OSError as exc:
        print(f"cannot listen on {url}: {exc}")
        print("Something is already using that port; it is probably an older")
        print("hub still running with the old UI. Close it, or start on another")
        print(f"port:  python run_ui.py --port {port + 1}")
        try:
            import urllib.request

            with urllib.request.urlopen(f"{url}api/version", timeout=1) as reply:
                print(f"  the server answering there reports: {reply.read().decode()}")
        except Exception:
            pass
        return 1

    print(f"chess variant hub on {url}")
    print(f"  version: {HUB_VERSION}")
    print(f"  default variant: {VARIANTS[variant]['name']}")
    for key in VARIANTS:
        engine = holder(key)
        count = puzzles.CORPUS.count(key)
        print(f"    {VARIANTS[key]['name']:<10} {engine.name:<36} {count} puzzles")
    print("\nCtrl-C to stop.")

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
        try:
            analysis.close()
        except Exception:
            pass
        try:
            from . import judge

            judge._close_engines()
        except Exception:
            pass
    return 0

