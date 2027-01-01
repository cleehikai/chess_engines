"""Why the engine wants a move, answered by changing the board and asking again.

Three questions about one position, all in `docs/engine-xray-spec.md`:

`why`    Which pieces make this move good? Remove each piece and see whether
         the move still beats its alternatives. The unit is the move's *edge*,
         never the position's score: taking a queen off the board changes every
         score, and only an edge says whether it changed this decision.
`plans`  What would each side do with free moves, and which ideas are still
         good if you play something else first?
`split`  Does the net like the move on sight, or did search have to find it?

`why` has two layers. The net layer is instant and says what the evaluation
sees. The search layer repeats the experiment with real searches, and is the
one to believe when the two disagree, because most of an atomic move's point is
tactical.

Removing a piece often makes a position no game would reach, so the pieces that
matter most are also *moved* somewhere harmless. And some pieces cannot be
tested at all (the move needs them, or the other king is left in check). Those
are listed as untested: silence would read as "does not matter".

Nothing here writes to the analysis cache. These positions were never played.
"""

from __future__ import annotations

import functools
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import chess
import chess.engine
import chess.variant
import numpy as np

from . import analysis, fsfnet, insight, winrate

Board = chess.variant.AtomicBoard

SESSIONS = 4
#: Separate from `analysis.LIVE`, whose hash belongs to the board the user is
#: looking at. One thread each, so a given experiment repeats exactly.
ENGINES = analysis.LiveEngines(size=SESSIONS, threads=1, hash_mb=32)

WHY_NODES = 30_000
PLAN_NODES = 60_000
SPLIT_NODES = 600_000

#: Win% a piece's removal must cost the move's edge before it is worth saying.
#: Thirty thousand nodes is a quick look, and small differences are noise.
MATTERS_WIN = 5.0
#: The same for the net layer, in pawns.
MATTERS_NET = 0.5
#: An edge smaller than this means several moves do the job.
THIN_EDGE = 5.0
#: An idea is still good if it is within this many win% of the best move.
STILL_GOOD = 5.0
#: Another first move is a fair test of patience only if it is not a blunder.
FAIR_DELAY = 10.0
#: Net rank at or under which a move counts as visible on sight.
ON_SIGHT = 3


# -- experiments on a board ------------------------------------------------


def _leaves_check(board: Board) -> bool:
    """The side that just moved is in check: no legal game stands here.

    Written out because python-chess's atomic `status()` never reports it.
    Kings that touch cancel every check, as in the rules proper.
    """
    king, other = board.king(not board.turn), board.king(board.turn)
    if king is None or other is None or chess.square_distance(king, other) == 1:
        return False
    return bool(board.attackers_mask(board.turn, king))


def _settle(board: Board) -> Board | None:
    """Tidy a hand-edited board, or None if no legal game could stand there."""
    board.ep_square = None
    board.castling_rights = board.clean_castling_rights()
    board.clear_stack()
    if board.king(chess.WHITE) is None or board.king(chess.BLACK) is None:
        return None
    if _leaves_check(board):
        return None
    return board


def without(board: Board, square: int) -> Board | None:
    """The same position with one piece taken off."""
    out = board.copy(stack=False)
    out.remove_piece_at(square)
    return _settle(out)


def elsewhere(board: Board, square: int, move: chess.Move, limit: int = 4) -> list[Board]:
    """The same position with one piece moved somewhere it should not matter.

    Away from both kings and from the move itself, and never giving check.
    """
    piece = board.piece_at(square)
    kings = [board.king(chess.WHITE), board.king(chess.BLACK)]
    out = []
    # A fixed stride visits the board in a scattered but repeatable order.
    for step in range(64):
        target = (square + 27 * (step + 1)) % 64
        if board.piece_at(target) or target in (move.from_square, move.to_square):
            continue
        if piece.piece_type == chess.PAWN and chess.square_rank(target) in (0, 7):
            continue
        if any(chess.square_distance(target, king) <= 2 for king in kings):
            continue
        if chess.square_distance(target, move.to_square) <= 1:
            continue
        moved = board.copy(stack=False)
        moved.remove_piece_at(square)
        moved.set_piece_at(target, piece)
        settled = _settle(moved)
        if settled and move in settled.legal_moves and settled.is_check() == board.is_check():
            out.append(settled)
            if len(out) == limit:
                break
    return out


def _side(color: chess.Color) -> str:
    return "white" if color else "black"


def parse(fen: str, uci: str | None = None) -> tuple[Board, chess.Move | None]:
    board = Board(fen)
    if board.king(chess.WHITE) is None or board.king(chess.BLACK) is None:
        raise ValueError("this position has no king to talk about")
    move = None
    if uci:
        move = chess.Move.from_uci(uci)
        if move not in board.legal_moves:
            raise ValueError(f"{uci} is not legal here")
    return board, move


# -- the engine ------------------------------------------------------------


def _search(
    board: Board, nodes: int, multipv: int = 1, only: chess.Move | None = None
) -> list[analysis.Line]:
    """A fresh search. `game=object()` clears the hash, so order cannot matter.

    The board goes without its history: python-chess sends a position as the
    root plus the moves played, so a board whose turn was flipped by hand would
    otherwise reach the engine as a different position.
    """
    board = board.copy(stack=False)
    with ENGINES.session() as engine:
        infos = engine.analyse(
            board, chess.engine.Limit(nodes=nodes), multipv=multipv,
            root_moves=[only] if only else None, game=object(),
        )
    return analysis._read_infos(infos)[0]


def _parallel(function, items: Iterable) -> list:
    with ThreadPoolExecutor(SESSIONS) as pool:
        return list(pool.map(function, items))


def best_move(board: Board, nodes: int = 200_000) -> chess.Move:
    lines = _search(board, nodes)
    if not lines:
        raise ValueError("the game is over here")
    return chess.Move.from_uci(lines[0].uci)


# -- 1. why this move ------------------------------------------------------


def net_edge(board: Board, move: chess.Move) -> float | None:
    """How far the net prefers `move` to a typical alternative, in pawns."""
    if board.is_check():
        return None
    moves = list(board.legal_moves)
    if move not in moves or len(moves) < 3:
        return None
    scores = fsfnet.score_moves(board, moves)
    at = moves.index(move)
    return float(scores[at] - np.median(np.delete(scores, at)))


def search_lines(
    board: Board, move: chess.Move, nodes: int = WHY_NODES
) -> tuple[analysis.Line, analysis.Line] | None:
    """The line starting with `move`, and the best line that does not."""
    if move not in board.legal_moves or board.legal_moves.count() < 2:
        return None
    lines = _search(board, nodes, multipv=2)
    if len(lines) < 2:
        return None
    if lines[0].uci == move.uci():
        return lines[0], lines[1]
    own = _search(board, nodes, only=move)
    return (own[0], lines[0]) if own else None


def search_pair(
    board: Board, move: chess.Move, nodes: int = WHY_NODES
) -> tuple[float, float] | None:
    """Win% of `move` and of the best alternative, by search."""
    lines = search_lines(board, move, nodes)
    return lines and _wins(lines)


def _wins(lines: tuple[analysis.Line, analysis.Line]) -> tuple[float, float]:
    model = winrate.load()
    return lines[0].win_pct(model), lines[1].win_pct(model)


def search_edge(board: Board, move: chess.Move) -> float | None:
    """How far `move` beats the best alternative, in win%. Negative if it does not."""
    pair = search_pair(board, move)
    return pair and pair[0] - pair[1]


def _effect(before: tuple[float, float], after: tuple[float, float]) -> str:
    """An edge can go because the move got worse or because the others caught up.

    Those are opposite lessons (this piece makes the move work, or this piece
    is what stops everything else), so they are never reported as one.
    """
    return "fails" if before[0] - after[0] >= after[1] - before[1] else "others work too"


def _relations(board: Board, move: chess.Move, square: int) -> list[str]:
    """Checkable facts tying a piece to the move. Facts, not reasons."""
    me = board.turn
    piece = board.piece_at(square)
    after = board.copy(stack=False)
    after.push(move)
    out = []
    survived = after.piece_at(square) == piece
    if not survived:
        out.append("destroyed by the move")
    elif after.color_at(move.to_square) == me and after.piece_at(move.to_square):
        if square in after.attacks(move.to_square):
            out.append("attacked by the moved piece" if piece.color != me
                       else "protected by the moved piece")
    if move.to_square in board.attacks(square) and piece.color == me:
        out.append(f"covers {chess.square_name(move.to_square)}")
    elif move.to_square in board.attacks(square):
        out.append(f"could capture on {chess.square_name(move.to_square)}")
    for color in (not me, me):
        if chess.square_distance(square, board.king(color)) == 1:
            out.append(f"next to the {_side(color)} king")
    return out


def _piece_row(board: Board, square: int) -> dict[str, Any]:
    piece = board.piece_at(square)
    return {
        "square": chess.square_name(square),
        "piece": chess.piece_name(piece.piece_type),
        "color": _side(piece.color),
        "name": f"{_side(piece.color)} {chess.piece_name(piece.piece_type)} "
                f"on {chess.square_name(square)}",
    }


# What part a piece plays. The removal says *that* it matters; the group and the
# sentence say *how*, and both come from the lines the search actually found.

Role = dict[str, Any]

#: Removing it changes the numbers but no line shows it doing anything in
#: particular. Usually that is only the material balance shifting.
NO_JOB: Role = {"group": "material", "text": "", "arrow": None}


def _role(group: str, text: str, arrow: chess.Move | None = None) -> Role:
    return {"group": group, "text": text, "arrow": arrow and {
        "from": chess.square_name(arrow.from_square), "to": chess.square_name(arrow.to_square)}}


def _pushed(board: Board, *moves: chess.Move) -> Board:
    out = board.copy(stack=False)
    for move in moves:
        out.push(move)
    return out


def _reply(board: Board, line: analysis.Line) -> chess.Move | None:
    """The answer to a line's first move. A cut-off line is searched again."""
    if len(line.pv) > 1:
        return chess.Move.from_uci(line.pv[1])
    after = _pushed(board, chess.Move.from_uci(line.uci))
    if after.is_game_over():
        return None
    found = _search(after, WHY_NODES)
    return chess.Move.from_uci(found[0].uci) if found else None


def _blown_up(board: Board, move: chess.Move, square: int) -> bool:
    return board.is_capture(move) and square in insight.explosion_squares(board, move)


def _target_role(board: Board, move: chess.Move, square: int) -> Role | None:
    """An enemy piece the move destroys, or attacks to threaten the king."""
    after = _pushed(board, move)
    side = insight._passed(after, board.turn)
    if _blown_up(board, move, square):
        return _role("target", "The move blows it up.", move)
    for blast in insight.king_blasts(after, board.turn):
        if blast.to_square == square:
            san = insight._bare(side.san(blast))
            return _role("target", f"The threat is {san}: it stands next to the king, so taking "
                                   "it explodes the king too.", blast)
    blast, net = insight.best_blast(after, board.turn)
    if blast and blast.to_square == square and net >= insight.WORTHWHILE:
        return _role("target", f"The threat is {insight._bare(side.san(blast))}, "
                               f"{insight._blast_result(side, blast)}.", blast)
    # A king attacks nothing in atomic: it may never capture.
    if (after.color_at(move.to_square) == board.turn
            and after.piece_type_at(move.to_square) != chess.KING
            and square in after.attacks(move.to_square)):
        return _role("target", "The moved piece attacks it.",
                     chess.Move(move.to_square, square))
    return None


def _threat_role(board: Board, square: int) -> Role | None:
    """An enemy piece that already threatens something, before the move."""
    enemy = not board.turn
    if square in board.checkers():
        return _role("threat", "It is giving check, so the move has to deal with it.",
                     chess.Move(square, board.king(board.turn)))
    side = insight._passed(board, enemy)
    for blast in insight.king_blasts(board, enemy):
        if blast.from_square == square:
            return _role("threat", f"It threatens {insight._bare(side.san(blast))}, which would "
                                   "explode the king.", blast)
    blast, net = insight.best_blast(board, enemy)
    if blast and blast.from_square == square and net >= insight.WORTHWHILE:
        return _role("threat", f"It threatens {insight._bare(side.san(blast))}, "
                               f"{insight._blast_result(side, blast)}.", blast)
    return None


def _fails_role(
    board: Board, move: chess.Move, square: int, own: analysis.Line,
    base: analysis.Line,
) -> Role:
    """The move itself gets worse without this piece."""
    mine = board.color_at(square) == board.turn
    if not mine and (role := _target_role(board, move, square)):
        return role
    if mine:
        line = board.copy(stack=False)
        for step, uci in enumerate(base.pv[:5]):
            later = chess.Move.from_uci(uci)
            if step in (2, 4) and later.from_square == square:
                return _role("helper", f"It plays the follow-up {insight._bare(line.san(later))} "
                                       "in the main line.", later)
            line.push(later)
    group = "helper" if mine else "blocker"
    enemy = _side(not board.turn).capitalize()
    changed = without(board, square)
    reply = _reply(changed, own)
    if reply is None:
        return NO_JOB
    san = insight._bare(_pushed(changed, move).san(reply))
    after = _pushed(board, move)
    if not after.is_pseudo_legal(reply):
        return _role(group, f"It stops {enemy} answering {san}." if mine else
                     f"It blocks its own side: without it, {enemy} could answer {san}.", reply)
    if not mine and reply.from_square != square and _blown_up(after, reply, square):
        return _role(group, f"{enemy} would lose it by answering {san}: the blast takes it too.",
                     reply)
    if mine and reply.to_square in after.attacks(square):
        return _role(group, f"It guards {chess.square_name(reply.to_square)}. Without it, "
                            f"{enemy} has a better answer in {san}.", reply)
    return NO_JOB


def _rival_role(
    board: Board, move: chess.Move, square: int, rival: analysis.Line,
    refute: Any,
) -> Role:
    """Without this piece some other move becomes as good."""
    mine = board.color_at(square) == board.turn
    if not mine and (role := _threat_role(board, square)):
        return role
    if not mine and _blown_up(board, move, square):
        return _role("target", "The move blows it up. Once it is gone, other moves work as well.",
                     move)
    other = chess.Move.from_uci(rival.uci)
    me, enemy = _side(board.turn).capitalize(), _side(not board.turn).capitalize()
    san = insight._bare(without(board, square).san(other))
    if other not in board.legal_moves:
        return _role("rival", f"It rules out {san}, which would otherwise be about as good.",
                     other)
    reply = refute(other)
    if reply is None:
        return NO_JOB
    answer = insight._bare(_pushed(board, other).san(reply))
    if reply.from_square == square:
        return _role("threat", f"If {me} plays {san} instead, it answers {answer}.", reply)
    if mine and _blown_up(_pushed(board, other), reply, square):
        return _role("stake", f"If {me} plays {san} instead, {enemy} plays {answer} and it is lost.",
                     reply)
    if not mine and reply.to_square in _pushed(board, other).attacks(square):
        return _role("rival", f"It backs up {answer}, the answer to {san}.", reply)
    return NO_JOB


def _against_role(
    board: Board, move: chess.Move, square: int, own_gain: float, rival_gain: float,
    reply: chess.Move | None,
) -> Role:
    """The move stands out more without this piece."""
    if -rival_gain > own_gain:
        return NO_JOB      # it props up the alternatives; this move is no better or worse
    if board.color_at(square) == board.turn:
        if _blown_up(board, move, square):
            return _role("against", "The move blows it up as well, which is part of the price.",
                         move)
        if reply and _blown_up(_pushed(board, move), reply, square):
            san = insight._bare(_pushed(board, move).san(reply))
            return _role("against", f"It is lost to the answer {san}.", reply)
        return NO_JOB
    if reply and reply.from_square == square:
        san = insight._bare(_pushed(board, move).san(reply))
        return _role("against", f"It gives the best answer to the move: {san}.", reply)
    return NO_JOB


def _untested_role(board: Board, move: chess.Move, square: int) -> Role | None:
    """Why a piece could not be taken off is often the most useful fact about it."""
    color = board.color_at(square)
    if square == move.to_square or (color != board.turn and _blown_up(board, move, square)):
        return _role("target", "The move blows it up.", move)
    if board.is_castling(move) and board.piece_type_at(square) == chess.ROOK and color == board.turn:
        return None
    bare = board.copy(stack=False)
    bare.remove_piece_at(square)
    for king_side in chess.COLORS:
        king = bare.king(king_side)
        # Touching kings cancel check, so nothing is being shielded then.
        if chess.square_distance(king, bare.king(not king_side)) == 1:
            continue
        opened = bare.attackers(not king_side, king) - board.attackers(not king_side, king)
        if not opened:
            continue
        line = min(opened)
        attacker = _piece_row(board, line)["name"]
        shot = chess.Move(line, king)
        if color == king_side:
            return _role("pinned", f"It shields its king from the {attacker}, so it is not free "
                                   "to move.", shot)
        return _role("helper", f"It stands between the {attacker} and the king. Moving it gives "
                               "check.", shot)
    return None


def _headline(san: str, edge: float, unit: str, rows: list[dict], thin: bool) -> str:
    helps = [row for row in rows if row["matters"] and row["drop"] > 0]
    # A piece with a job we can name explains more than one that is only material.
    helps = [row for row in helps if row.get("group") != "material"] or helps
    if thin:
        text = f"{san} is not clearly better than the next choice here."
        needs = next((row for row in helps if row.get("effect") == "fails"), None)
        return text + (
            f" It does rely on the {needs['name']}: without it, the move gets worse."
            if needs else " There is no single reason to find.")
    if not helps:
        return f"No single piece explains {san}. Its edge survives every removal."
    works = next((row for row in helps if row.get("effect") == "fails"), None)
    urgent = next((row for row in helps if row.get("effect") == "others work too"), None)
    if works and urgent:
        return (f"{san} works because of the {works['name']}. It beats the other moves "
                f"because of the {urgent['name']}: without that, they catch up.")
    if urgent:
        return (f"{san} stands out because of the {urgent['name']}. Without it, other "
                "moves catch up.")
    top = helps[0]
    text = f"{san} depends most on the {top['name']}. Without it, "
    if edge - top["drop"] <= 0.1 * edge:
        return text + "the move is no better than the alternatives."
    return text + f"its edge drops from {edge:.1f} to {edge - top['drop']:.1f} {unit}."


@functools.lru_cache(maxsize=256)
def why(fen: str, uci: str, layer: str = "net") -> dict[str, Any]:
    """How much of the move's edge each piece is responsible for."""
    if layer not in ("net", "search"):
        raise ValueError(f"unknown layer {layer!r}")
    board, move = parse(fen, uci)
    if move is None:
        raise ValueError("which move?")
    measure = net_edge if layer == "net" else search_edge
    unit = "pawns" if layer == "net" else "win%"
    limit = MATTERS_NET if layer == "net" else MATTERS_WIN
    out: dict[str, Any] = {
        "fen": board.fen(), "uci": uci, "san": board.san(move), "layer": layer,
        "unit": unit, "edge": None, "thin": False, "pieces": [], "untested": [],
    }
    base = search_lines(board, move) if layer == "search" else None
    before = base and _wins(base)
    edge = measure(board, move) if layer == "net" else before and before[0] - before[1]
    if edge is None:
        out["headline"] = (
            "The net does not score positions where a king is in check. Use the search test."
            if board.is_check() and layer == "net"
            else "There are too few legal moves here to compare."
        )
        return out

    squares = [
        square for square in chess.scan_forward(board.occupied)
        if square != move.from_square and not board.kings & chess.BB_SQUARES[square]
    ]

    def test(square: int) -> Any:
        changed = without(board, square)
        if changed is None or changed.is_game_over() or move not in changed.legal_moves:
            return None
        return search_lines(changed, move) if layer == "search" else measure(changed, move)

    # The net layer is pure Python and NumPy, so threads would only queue.
    found: dict[int, tuple[analysis.Line, analysis.Line]] = {}
    if layer == "search":
        found = {square: lines for square, lines
                 in zip(squares, _parallel(test, squares), strict=True) if lines}
        pairs = [_wins(found[square]) if square in found else None for square in squares]
        edges = [pair and pair[0] - pair[1] for pair in pairs]
        effects = [pair and _effect(before, pair) for pair in pairs]
    else:
        edges, effects = [test(square) for square in squares], [None] * len(squares)
    rows = []
    for square, left, effect in zip(squares, edges, effects, strict=True):
        row = _piece_row(board, square)
        if left is None:
            role = _untested_role(board, move, square) if layer == "search" else None
            out["untested"].append({**row, **(role or {"group": None})})
            continue
        drop = edge - left
        rows.append({**row, "drop": drop, "matters": abs(drop) >= limit, "placed": None,
                     "effect": effect if drop > 0 else None,
                     "relations": _relations(board, move, square)})
    rows.sort(key=lambda row: -abs(row["drop"]))

    def placed(row: dict[str, Any]) -> bool | None:
        """Does it matter that the piece stands *there*, or only that it exists?"""
        tried = [
            left for changed in elsewhere(board, chess.parse_square(row["square"]), move)
            if (left := measure(changed, move)) is not None
        ]
        if len(tried) < 2:
            return None
        drop = edge - float(np.median(tried))
        return drop * row["drop"] > 0 and abs(drop) >= abs(row["drop"]) / 3

    leading = [row for row in rows if row["matters"]][:3]
    verdicts = _parallel(placed, leading) if layer == "search" else map(placed, leading)
    for row, verdict in zip(leading, verdicts, strict=True):
        row["placed"] = verdict

    if layer == "search":
        replies: dict[str, chess.Move | None] = {}

        def refute(other: chess.Move) -> chess.Move | None:
            if other.uci() not in replies:
                after = _pushed(board, other)
                best = [] if after.is_game_over() else _search(after, WHY_NODES)
                replies[other.uci()] = chess.Move.from_uci(best[0].uci) if best else None
            return replies[other.uci()]

        answer = _reply(board, base[0])
        for row in rows:
            if not row["matters"]:
                continue
            square = chess.parse_square(row["square"])
            own, rival = found[square]
            if row["drop"] < 0:
                now = _wins(found[square])
                role = _against_role(board, move, square, now[0] - before[0],
                                     now[1] - before[1], answer)
            elif row["effect"] == "fails":
                role = _fails_role(board, move, square, own, base[0])
            else:
                role = _rival_role(board, move, square, rival, refute)
            row.update(role)

    thin = edge < (THIN_EDGE if layer == "search" else MATTERS_NET)
    out.update(edge=edge, thin=thin, pieces=rows,
               headline=_headline(out["san"], edge, unit, rows, thin))
    return out


# -- 3. what it wants ------------------------------------------------------


def free_moves(board: Board, side: chess.Color, count: int = 3) -> dict[str, Any]:
    """The moves `side` would play if the other side kept passing."""
    out: dict[str, Any] = {"side": _side(side), "moves": [], "ends": "", "start": None}
    now = board.copy(stack=False)
    for step in range(count):
        if now.turn != side:
            now.turn = side
            now.ep_square = None
        if _leaves_check(now):
            out["ends"] = "check" if step else "blocked"
            break
        if step == 0:
            out["start"] = now.fen()
        lines = _search(now, PLAN_NODES)
        if not lines:
            out["ends"] = "stuck"
            break
        move = chess.Move.from_uci(lines[0].uci)
        san = now.san(move)
        now.push(move)
        out["moves"].append({"uci": move.uci(), "san": san, "fen": now.fen()})
        if now.king(not side) is None or now.is_checkmate():
            out["ends"] = "wins"
            break
    return out


def standing_ideas(board: Board, multipv: int = 6) -> dict[str, Any]:
    """Which good moves are still good after you play a different good move?"""
    model = winrate.load()
    lines = _search(board, PLAN_NODES * 2, multipv=multipv)
    if not lines:
        return {"ideas": [], "forcing": True}
    best = lines[0].win_pct(model)
    fair = [line for line in lines if best - line.win_pct(model) <= FAIR_DELAY]
    if len(fair) < 3:
        # With one or two playable moves there is no waiting, so no plans.
        return {"ideas": [], "forcing": True}

    def delay(line: analysis.Line) -> tuple[str, dict[str, float]] | None:
        """Play this instead, let them answer, and see what is good now."""
        after = board.copy(stack=False)
        after.push(chess.Move.from_uci(line.uci))
        if after.is_game_over():
            return None
        reply = _search(after, PLAN_NODES)
        if not reply:
            return None
        after.push(chess.Move.from_uci(reply[0].uci))
        if after.is_game_over():
            return None
        found = _search(after, PLAN_NODES, multipv=multipv)
        if not found:
            return None
        top = found[0].win_pct(model)
        return line.uci, {item.uci: top - item.win_pct(model) for item in found}

    delays = [result for result in _parallel(delay, fair) if result]
    ideas = []
    for line in fair:
        # Moving the same piece first changes the idea instead of delaying it.
        trials = [found for first, found in delays
                  if first != line.uci and first[:2] != line.uci[:2]]
        kept = sum(found.get(line.uci, 100.0) <= STILL_GOOD for found in trials)
        ideas.append({
            "uci": line.uci, "san": board.san(chess.Move.from_uci(line.uci)),
            "cost": best - line.win_pct(model), "kept": kept, "trials": len(trials),
            "kind": ("untested" if len(trials) < 2 else
                     "plan" if kept * 2 > len(trials) else "now or never" if not kept
                     else "sometimes"),
        })
    return {"ideas": ideas, "forcing": False}


@functools.lru_cache(maxsize=128)
def plans(fen: str) -> dict[str, Any]:
    board, _ = parse(fen)
    if board.is_game_over():
        raise ValueError("the game is over here")
    me = board.turn
    return {
        "fen": board.fen(), "turn": _side(me),
        "mine": free_moves(board, me), "theirs": free_moves(board, not me),
        **standing_ideas(board),
    }


# -- 4. pattern or calculation ---------------------------------------------


@functools.lru_cache(maxsize=128)
def split(fen: str) -> dict[str, Any]:
    """The net's ranking of every move beside the move search settles on."""
    board, _ = parse(fen)
    if board.is_game_over():
        raise ValueError("the game is over here")
    changes: list[dict[str, Any]] = []
    with ENGINES.session() as engine, engine.analysis(
        board, chess.engine.Limit(nodes=SPLIT_NODES), game=object()
    ) as stream:
        for info in stream:
            line = info.get("pv")
            if line and "upperbound" not in info and "lowerbound" not in info and (
                not changes or changes[-1]["uci"] != line[0].uci()
            ):
                changes.append({
                    "uci": line[0].uci(), "san": board.san(line[0]),
                    "nodes": int(info.get("nodes", 0)), "depth": info.get("depth"),
                })
    if not changes:
        raise ValueError("the engine gave no line here")
    chosen = changes[-1]
    out: dict[str, Any] = {
        "fen": board.fen(), "best": chosen, "changes": changes, "budget": SPLIT_NODES,
        "rank": None, "moves": [], "legal": board.legal_moves.count(),
    }
    if board.is_check():
        out.update(kind="check", text="The net does not score positions in check, so this "
                                      "one is all search.")
        return out
    moves = list(board.legal_moves)
    scores = fsfnet.score_moves(board, moves)
    order = np.argsort(-scores, kind="stable")
    ranked = [moves[i].uci() for i in order]
    rank = ranked.index(chosen["uci"]) + 1
    out["rank"] = rank
    out["moves"] = [
        {"uci": moves[i].uci(), "san": board.san(moves[i]), "score": float(scores[i])}
        for i in order[:6]
    ]
    if rank <= ON_SIGHT:
        out.update(kind="pattern", text=(
            f"{chosen['san']} is number {rank} of {len(moves)} for the net before any "
            "search. This is a shape to recognise."))
    else:
        out.update(kind="calculation", text=(
            f"On sight the net ranks {chosen['san']} number {rank} of {len(moves)}. Search "
            f"settled on it after {chosen['nodes']:,} positions. This one has to be "
            "calculated."))
    return out
