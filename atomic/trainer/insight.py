"""Short, checked sentences about a position: what matters, and what each line does.

The analysis page shows engine lines. A line on its own says *what* to play and
nothing about *why*, so this module reads the position and the lines and says it
in a handful of words: who threatens what, which square is the target, what the
first move of each line accomplishes.

Everything here is a fact about the board, tested by the atomic rules, never a
guess from a pattern:

- atomic captures leave nothing behind to recapture with, so one explosion's
  material count is exact rather than an estimate;
- "threatens X" means: if the other side passed, X would be a legal capture;
- "stops X" means: X was such a threat before the move and is not one after it.

When none of the tests fire the text says the move is quiet and looks further
down the engine's own line for what it was preparing. It never invents a plan.

No engine is started here. The caller passes lines it already has.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import chess
import chess.variant

from lab.methods import ATOMIC_PIECE_VALUES
from lab.rules import explosion_squares

from .concepts import _passed_pawn

#: Net centipawns (atomic values: pawn 100, knight 190) before an explosion is
#: worth calling a threat. Just under a pawn, so a clean pawn still counts.
WORTHWHILE = 90.0
#: Within this of zero, an exchange is a trade rather than a win or a sacrifice.
EVEN = 65.0
#: Win% between first and second choice that makes a move "the only move".
ONLY_MOVE_GAP = 15.0
MAX_IDEAS = 3
MAX_STEPS = 12

Board = chess.variant.AtomicBoard


@dataclass
class Text:
    """What one move does. `kind` is "" when nothing checkable stands out."""

    kind: str
    text: str
    zone: list[str] = field(default_factory=list)     # squares in the blast
    arrows: list[dict[str, str]] = field(default_factory=list)
    #: The point of the move alone, for "Prepares X, which ...".
    point: str = ""


@dataclass
class Idea:
    """One thing worth knowing about the position, before any line is read."""

    kind: str          # win | danger | only | target | guard | kings
    side: str          # whose opportunity it is
    title: str
    text: str
    zone: list[str] = field(default_factory=list)
    focus: list[str] = field(default_factory=list)
    arrows: list[dict[str, str]] = field(default_factory=list)


# -- small helpers ---------------------------------------------------------


def _colour(color: chess.Color) -> str:
    return "white" if color == chess.WHITE else "black"


def _name(color: chess.Color) -> str:
    return _colour(color).capitalize()


def _value(piece: chess.Piece) -> int:
    return ATOMIC_PIECE_VALUES.get(piece.piece_type, 0)


def _arrow(move: chess.Move, kind: str) -> dict[str, str]:
    return {
        "from": chess.square_name(move.from_square),
        "to": chess.square_name(move.to_square),
        "kind": kind,
    }


def _zone(square: int) -> list[str]:
    """The 3x3 an explosion on `square` covers."""
    cover = chess.SquareSet(chess.BB_KING_ATTACKS[square] | chess.BB_SQUARES[square])
    return [chess.square_name(sq) for sq in cover]


def _join(items: Sequence[str], word: str = "and") -> str:
    if len(items) < 2:
        return "".join(items)
    return f"{', '.join(items[:-1])} {word} {items[-1]}"


def _pieces(pieces: Sequence[chess.Piece]) -> str:
    """`a queen and two knights`, most valuable first."""
    counts = Counter(piece.piece_type for piece in pieces)
    words = []
    for kind in sorted(counts, key=lambda k: -ATOMIC_PIECE_VALUES.get(k, 0)):
        name, n = chess.piece_name(kind), counts[kind]
        words.append(f"a {name}" if n == 1 else
                     f"{ {2: 'two', 3: 'three', 4: 'four'}.get(n, n) } {name}s")
    return _join(words)


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _bare(san: str) -> str:
    """SAN without its check mark: these are spoken of, not played."""
    return san.rstrip("#+")


def _exchange(
    gain: Sequence[chess.Piece], cost: Sequence[chess.Piece]
) -> tuple[list[chess.Piece], list[chess.Piece]]:
    """Both sides of an exchange with like cancelled against like.

    "Wins a queen and a pawn for a pawn" is a queen.
    """
    left = Counter(p.piece_type for p in gain)
    right = Counter(p.piece_type for p in cost)
    def pieces(counts: Counter) -> list[chess.Piece]:
        return [chess.Piece(kind, chess.WHITE) for kind in counts.elements()]
    return pieces(left - right), pieces(right - left)


def _for(gain: Sequence[chess.Piece], cost: Sequence[chess.Piece]) -> str:
    """`a queen for a knight`, or just `a queen` when nothing is left to pay."""
    won, paid = _exchange(gain, cost)
    return f"{_pieces(won)} for {_pieces(paid)}" if paid else _pieces(won)


def _passed(board: Board, color: chess.Color) -> Board:
    """The same position with `color` to move, as if the other side passed."""
    out = board.copy(stack=False)
    if out.turn != color:
        out.turn = color
        out.ep_square = None   # an en-passant right does not survive a pass
    return out


def _dead(board: Board, move: chess.Move) -> tuple[list[chess.Piece], list[chess.Piece]]:
    """(enemy units, own units) destroyed by the capture `move`, kings aside."""
    mover = board.color_at(move.from_square)
    theirs, ours = [], []
    for square in explosion_squares(board, move):
        piece = board.piece_at(square)
        if piece is None or square == move.from_square:
            continue
        if piece.piece_type != chess.KING:
            (ours if piece.color == mover else theirs).append(piece)
    capturer = board.piece_at(move.from_square)
    if capturer is not None:
        ours.append(capturer)
    return theirs, ours


def _net(board: Board, move: chess.Move) -> float:
    theirs, ours = _dead(board, move)
    return float(sum(map(_value, theirs)) - sum(map(_value, ours)))


# -- threats ---------------------------------------------------------------


def king_blasts(board: Board, attacker: chess.Color) -> list[chess.Move]:
    """Captures by `attacker` whose explosion reaches the enemy king.

    Direct captures of the king are left out: those are ordinary checks, and
    the page calls them that. Only enemy units beside the king can be the
    victim (or an en-passant pawn), so this looks at attackers of those few
    squares instead of generating every move.
    """
    king = board.king(not attacker)
    if king is None:
        return []
    side = _passed(board, attacker)
    ring = chess.SquareSet(chess.BB_KING_ATTACKS[king] & side.occupied_co[not attacker])
    moves: list[chess.Move] = []
    for victim in ring:
        for origin in side.attackers(attacker, victim):
            promotes = (
                side.piece_type_at(origin) == chess.PAWN
                and chess.square_rank(victim) in (0, 7)
            )
            move = chess.Move(origin, victim, chess.QUEEN if promotes else None)
            if side.is_legal(move):
                moves.append(move)
    if side.ep_square is not None and king in chess.SquareSet(
        chess.BB_KING_ATTACKS[side.ep_square]
    ):
        moves += [move for move in side.generate_legal_ep()]
    # Cheapest attacker first: it is the one the reader will look for.
    return sorted(moves, key=lambda m: _value(side.piece_at(m.from_square)))


def best_blast(board: Board, attacker: chess.Color) -> tuple[chess.Move | None, float]:
    """The most profitable ordinary capture `attacker` would have, and its net."""
    side = _passed(board, attacker)
    enemy_king = side.king(not attacker)
    best: tuple[chess.Move | None, float] = (None, 0.0)
    for move in side.generate_legal_captures():
        if enemy_king is not None and enemy_king in explosion_squares(side, move):
            continue
        net = _net(side, move)
        if net > best[1]:
            best = (move, net)
    return best


def _reachable(board: Board, attacker: chess.Color) -> dict[int, list[chess.Move]]:
    """Squares by the enemy king that `attacker` can hit after one quiet move.

    A preparatory move only counts if it survives: the piece must not simply be
    blown up for profit, and it must not hang the attacker's own king.
    """
    side = _passed(board, attacker)
    if king_blasts(board, attacker):
        return {}        # there is a direct threat already; that is the story
    found: dict[int, list[chess.Move]] = {}
    for move in side.legal_moves:
        if side.is_capture(move):
            continue
        after = side.copy(stack=False)
        after.push(move)
        hits = {blast.to_square for blast in king_blasts(after, attacker)}
        if not hits or king_blasts(after, not attacker):
            continue
        if any(
            _net(after, reply) > -EVEN
            for reply in after.generate_legal_captures(
                to_mask=chess.BB_SQUARES[move.to_square])
        ):
            continue
        for square in hits:
            found.setdefault(square, []).append(move)
    return found


def _kings_touch(board: Board) -> bool:
    white, black = board.king(chess.WHITE), board.king(chess.BLACK)
    return (
        white is not None and black is not None
        and chess.square_distance(white, black) == 1
    )


# -- one move --------------------------------------------------------------


def _capture_text(board: Board, move: chess.Move) -> str:
    theirs, ours = _dead(board, move)
    net = sum(map(_value, theirs)) - sum(map(_value, ours))
    if net > EVEN:
        return f"Wins {_for(theirs, ours)}"
    if net < -EVEN:
        return f"Gives up {_for(ours, theirs)}"
    won, paid = _exchange(theirs, ours)
    if not won and not paid:
        kinds = {piece.piece_type for piece in ours}
        if len(kinds) == 1:
            return f"Trades {chess.piece_name(kinds.pop())}s"
        return f"Trades {_pieces(ours)} for the same"
    return f"Trades {_pieces(ours)} for {_pieces(theirs)}"


def _blast_result(side: Board, move: chess.Move) -> str:
    """`winning a queen for a knight`: the gerund form, after a threat."""
    theirs, ours = _dead(side, move)
    return f"winning {_for(theirs, ours)}"


def _new_threat(before: Board, after: Board, mover: chess.Color) -> Text | None:
    """What `mover` would do next if the opponent passed, if that is new."""
    side = _passed(after, mover)
    blasts = king_blasts(after, mover)
    if blasts:
        move = blasts[0]
        return Text(
            "threat", f"threatens {_bare(side.san(move))}, exploding the king",
            _zone(move.to_square), [_arrow(move, "best")],
        )
    move, net = best_blast(after, mover)
    if move is None or net < WORTHWHILE:
        return None
    if net <= best_blast(before, mover)[1] + WORTHWHILE / 2:
        return None      # it was already available before the move
    return Text(
        "threat",
        f"threatens {_bare(side.san(move))}, {_blast_result(side, move)}",
        _zone(move.to_square), [_arrow(move, "best")],
    )


def _parried(before: Board, after: Board, mover: chess.Color) -> Text | None:
    """Which threat against `mover` existed before the move and is gone after."""
    enemy = not mover
    side = _passed(before, enemy)
    blasts = king_blasts(before, enemy)
    if blasts:
        if king_blasts(after, enemy):
            return None
        move = blasts[0]
        return Text(
            "defence",
            f"stops {_bare(side.san(move))}, which would explode the king",
            _zone(move.to_square), [_arrow(move, "bad")],
        )
    move, net = best_blast(before, enemy)
    if move is None or net < WORTHWHILE or best_blast(after, enemy)[1] > net / 2:
        return None
    lost, _spent = _dead(side, move)
    return Text(
        "defence",
        f"stops {_bare(side.san(move))}, which would win {_pieces(lost)}",
        _zone(move.to_square), [_arrow(move, "bad")],
    )


def _point(text: str) -> str:
    return text[:1].lower() + text[1:]


def describe_move(board: Board, move: chess.Move) -> Text:
    """What `move` does, in one short sentence without a full stop."""
    mover = board.turn
    after = board.copy(stack=False)
    after.push(move)

    if board.is_capture(move):
        zone = _zone(move.to_square)
        if after.king(not mover) is None:
            return Text("king", "Explodes the king", zone, point="explodes the king")
        text = _capture_text(board, move)
        if after.is_checkmate():
            return Text("king", f"{text}, with checkmate", zone, point="is checkmate")
        blasts = king_blasts(after, mover)
        if after.is_check():
            text += ", with check"
        elif blasts:
            san = _bare(_passed(after, mover).san(blasts[0]))
            text += f" and threatens {san}, exploding the king"
            return Text("blast", text, zone, [_arrow(blasts[0], "best")], _point(text))
        # An even trade is worth saying when it happens, not worth preparing.
        point = _point(text) if _net(board, move) > EVEN else ""
        return Text("blast", text, zone, point=point)

    if after.is_checkmate():
        return Text("king", "Checkmate", point="is checkmate")
    if move.promotion:
        text = f"Promotes to a {chess.piece_name(move.promotion)}"
        return Text("promotion", text, point=_point(text))

    parts: list[str] = []
    zone: list[str] = []
    arrows: list[dict[str, str]] = []
    kind = ""
    if board.is_check():
        kind, parts = "defence", ["gets out of check"]
    else:
        parried = _parried(board, after, mover)
        if parried:
            kind, zone, arrows = "defence", parried.zone, parried.arrows
            parts.append(parried.text)
    if after.is_check():
        kind = "check"
        parts.append("gives check")
    threat = _new_threat(board, after, mover)
    if threat:
        kind, zone, arrows = "threat", threat.zone, threat.arrows
        parts.append(threat.text)
    if not parts and _kings_touch(after) and not _kings_touch(board):
        kind, parts = "kings", ["puts the kings side by side, so checks stop working"]
    if not parts and board.is_castling(move):
        kind, parts = "castle", ["castles"]
    if not parts:
        return Text("", "")
    if len(parts) > 1 and parts[0].startswith("stops"):
        # Two full clauses is a paragraph; keep the shorter half of the defence.
        parts[0] = parts[0].split(",")[0]
    point = parts[-1] if after.is_check() or threat else ""
    return Text(kind, _upper(_join(parts[-2:])), zone, arrows, point)


def _quiet_text(board: Board, move: chess.Move) -> str:
    """The prophylactic or developing point of a move with no direct threat."""
    mover = board.turn
    after = board.copy(stack=False)
    after.push(move)
    before = _reachable(board, not mover)
    gone = {sq: hits for sq, hits in before.items() if sq not in _reachable(after, not mover)}
    if gone:
        square = max(gone, key=lambda sq: len(gone[sq]))
        side = _passed(board, not mover)
        sans = _join([_bare(side.san(hit)) for hit in gone[square][:2]], "and")
        return f"Takes the sting out of {sans} against {chess.square_name(square)}"
    had = _reachable(board, mover)
    new = {sq: hits for sq, hits in _reachable(after, mover).items() if sq not in had}
    if new:
        square = max(new, key=lambda sq: len(new[sq]))
        san = _bare(_passed(after, mover).san(new[square][0]))
        return f"Makes {san} possible, aiming at {chess.square_name(square)}"
    piece = board.piece_at(move.from_square)
    if piece is None:
        return ""
    if piece.piece_type == chess.PAWN and _passed_pawn(board, move.from_square, mover):
        return "Pushes the passed pawn"
    back = 0 if mover == chess.WHITE else 7
    if (
        piece.piece_type in (chess.KNIGHT, chess.BISHOP)
        and chess.square_rank(move.from_square) == back
        and chess.square_rank(move.to_square) != back
    ):
        return f"Develops the {chess.piece_name(piece.piece_type)}"
    return ""


# -- a line ----------------------------------------------------------------


def describe_line(fen: str, pv: Sequence[str]) -> dict[str, Any]:
    """Walk a variation: one step per move, and one sentence for the whole line.

    Each step carries the FEN after it and the explosion it caused, so the page
    can play the line out without asking the server for every position.
    """
    board = Board(fen)
    mover = board.turn
    steps: list[dict[str, Any]] = []
    lost: dict[chess.Color, list[chess.Piece]] = {chess.WHITE: [], chess.BLACK: []}
    for uci in pv[:MAX_STEPS]:
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            break
        if not board.is_legal(move):
            break     # a node-limited search can leave a variation unfinished
        said = describe_move(board, move)
        if board.is_capture(move):
            theirs, ours = _dead(board, move)
            lost[not board.turn] += theirs
            lost[board.turn] += ours
        step = {
            "uci": uci,
            "san": board.san(move),
            "side": _colour(board.turn),
            "number": board.fullmove_number,
            "blast": [chess.square_name(sq) for sq in explosion_squares(board, move)],
            "note": said.text,
            "kind": said.kind,
            "point": said.point,
            "zone": said.zone,
            "arrows": said.arrows,
        }
        board.push(move)
        step["fen"] = board.fen()
        step["check"] = board.is_check()
        steps.append(step)

    return {
        "steps": steps,
        "idea": _line_idea(fen, steps),
        "outcome": _outcome(board, mover, lost),
    }


def _line_idea(fen: str, steps: Sequence[dict[str, Any]]) -> str:
    if not steps:
        return ""
    if steps[0]["note"]:
        return steps[0]["note"]
    # A quiet first move: what does the same side do next in this line that is
    # worth naming? Two further own moves is as far as "prepares" is honest.
    for step in steps[2:5:2]:
        if step["point"]:
            return f"Prepares {_bare(step['san'])}, which {step['point']}"
    said = _quiet_text(Board(fen), chess.Move.from_uci(steps[0]["uci"]))
    return said or "Quiet move, no immediate threat"


def _outcome(
    board: Board, mover: chess.Color, lost: dict[chess.Color, list[chess.Piece]]
) -> str:
    """Where the line ends up, in material: counted, not evaluated."""
    if board.king(not mover) is None:
        return f"{_name(not mover)}'s king explodes"
    if board.king(mover) is None:
        return f"{_name(mover)}'s king explodes"
    if board.is_checkmate():
        return f"{_name(not board.turn)} checkmates"
    mine, theirs = lost[mover], lost[not mover]
    if not mine and not theirs:
        return ""
    net = sum(map(_value, theirs)) - sum(map(_value, mine))
    if abs(net) <= EVEN:
        return "Material stays level"
    winner, gain, cost = (mover, theirs, mine) if net > 0 else (not mover, mine, theirs)
    return f"{_name(winner)} comes out ahead: {_for(gain, cost)}"


# -- the position ----------------------------------------------------------


def verdict(win: float | None, mate: int | None, turn: chess.Color) -> dict[str, Any]:
    """One phrase for the position from the best line's win% and mate score."""
    if win is None:
        return {"text": "", "white": None}
    white = win if turn == chess.WHITE else 100.0 - win
    side = _name(chess.WHITE if white >= 50 else chess.BLACK)
    edge = max(white, 100.0 - white)
    if mate is not None:
        winner = turn if mate > 0 else not turn
        text = f"{_name(winner)} wins by force in {abs(mate)}"
    elif edge >= 85:
        text = f"{side} is winning"
    elif edge >= 65:
        text = f"{side} is better"
    elif edge >= 55:
        text = f"{side} is slightly better"
    else:
        text = "Roughly equal"
    return {"text": text, "white": white}


def _targets(
    board: Board, attacker: chess.Color, prefer: Sequence[str]
) -> tuple[int, list[chess.Move]] | None:
    """The best single target, preferring moves the engine also likes."""
    found = _reachable(board, attacker)
    if not found:
        return None
    rank = {uci: index for index, uci in enumerate(prefer)}

    def order(move: chess.Move) -> int:
        return rank.get(move.uci(), len(rank))

    square = max(
        found, key=lambda sq: (-min(map(order, found[sq])), len(found[sq]))
    )
    return square, sorted(found[square], key=order)[:3]


def position_ideas(board: Board, lines: Sequence[dict[str, Any]]) -> list[Idea]:
    """Up to three things to know here, the most urgent first."""
    if board.is_game_over():
        return []
    me, them = board.turn, not board.turn
    ideas: list[Idea] = []

    wins = king_blasts(board, me)
    if wins:
        move = wins[0]
        square = chess.square_name(move.to_square)
        ideas.append(Idea(
            "win", _colour(me), f"{_bare(board.san(move))} wins on the spot",
            f"The blast on {square} reaches the king.",
            _zone(move.to_square), [square], [_arrow(move, "best")],
        ))
        return ideas     # nothing else in the position matters

    if board.is_check():
        checkers = [chess.square_name(sq) for sq in board.checkers()]
        if checkers:
            king = chess.square_name(board.king(me))
            ideas.append(Idea(
                "danger", _colour(them), f"{_name(me)} is in check",
                f"The {_join([chess.piece_name(board.piece_type_at(sq)) for sq in board.checkers()])}"
                f" on {_join(checkers)} attacks the king directly.",
                [], [king, *checkers],
            ))

    other = _passed(board, them)
    threats = king_blasts(board, them)
    if threats:
        move = threats[0]
        square = chess.square_name(move.to_square)
        ideas.append(Idea(
            "danger", _colour(them),
            f"{_name(them)} threatens {_bare(other.san(move))}",
            f"The blast on {square} would explode {_name(me)}'s king.",
            _zone(move.to_square), [square], [_arrow(move, "bad")],
        ))
    else:
        move, net = best_blast(board, them)
        if move is not None and net >= WORTHWHILE:
            gain, cost = _dead(other, move)
            ideas.append(Idea(
                "danger", _colour(them),
                f"{_name(them)} threatens {_bare(other.san(move))}",
                f"It would win {_for(gain, cost)}.",
                _zone(move.to_square), [chess.square_name(move.to_square)],
                [_arrow(move, "bad")],
            ))

    if len(lines) > 1:
        first, second = lines[0], lines[1]
        gap = first["win"] - second["win"]
        if gap >= ONLY_MOVE_GAP and first["win"] >= 35:
            holds = "keeps the win" if first["win"] >= 75 else "holds"
            ideas.append(Idea(
                "only", _colour(me), f"Only {first['san']} {holds}",
                f"The next best, {second['san']}, is {gap:.0f}% worse.",
                arrows=[_arrow(chess.Move.from_uci(first["uci"]), "best")],
            ))

    prefer = [line["uci"] for line in lines]
    if not board.is_check():
        target = _targets(board, me, prefer)
        # Skipped when the lines below already open with every one of these
        # moves: they say the same thing and can be played out.
        if target and not all(move.uci() in prefer for move in target[1]):
            square, moves = target
            name = chess.square_name(square)
            sans = _join([_bare(board.san(move)) for move in moves], "or")
            ideas.append(Idea(
                "target", _colour(me), f"{_name(me)} can aim at {name}",
                f"{sans} would threaten to blow up the king there.",
                _zone(square), [name], [_arrow(move, "best") for move in moves],
            ))
    if not threats and not board.is_check():
        target = _targets(board, them, ())
        if target:
            square, moves = target
            name = chess.square_name(square)
            sans = _join([_bare(other.san(move)) for move in moves], "or")
            ideas.append(Idea(
                "guard", _colour(them), f"{_name(me)} should watch {name}",
                f"{sans} next would threaten to blow up the king there.",
                _zone(square), [name], [_arrow(move, "bad") for move in moves],
            ))

    if _kings_touch(board):
        ideas.append(Idea(
            "kings", _colour(me), "The kings are touching",
            "Checks don't count while they stay side by side.",
            [], [chess.square_name(board.king(color)) for color in chess.COLORS],
        ))
    return ideas[:MAX_IDEAS]


def _forced(line: dict[str, Any], told: dict[str, Any]) -> str:
    """The idea of a line, letting a forced result outrank a quiet remark."""
    mate, steps, idea = line.get("mate"), told["steps"], told["idea"]
    if mate is None or not steps:
        return idea
    if mate < 0:
        end = next((step for step in reversed(steps) if step["kind"] == "king"), None)
        if end is None:
            return "Loses by force"
        return f"Loses to {_bare(end['san'])}, which {end['point']}"
    return idea if steps[0]["note"] else f"Forces the win in {mate}"


def analyse(fen: str, lines: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The page's payload: a verdict, the ideas, and every line described.

    `lines` are dicts with `uci`, `san`, `win`, `mate`, `cp`, `depth` and
    `pv_uci`, best first, as `Api.evaluate` returns them.
    """
    board = Board(fen)
    top = lines[0] if lines else None
    return {
        "verdict": verdict(
            top["win"] if top else None, top["mate"] if top else None, board.turn
        ),
        "ideas": [asdict(idea) for idea in position_ideas(board, lines)],
        "lines": [describe(fen, line) for line in lines],
    }


def describe(fen: str, line: dict[str, Any]) -> dict[str, Any]:
    """One engine line with its idea, outcome and playable steps."""
    # A cached line from before variations were stored has no `pv_uci`; its
    # first move is still a line of one.
    told = describe_line(fen, line.get("pv_uci") or [line["uci"]])
    told["idea"] = _forced(line, told)
    return {
        **{k: line.get(k) for k in ("uci", "san", "cp", "mate", "depth", "win")},
        **told,
    }


__all__ = [
    "Idea", "Text", "analyse", "best_blast", "describe", "describe_line", "describe_move",
    "king_blasts", "position_ideas", "verdict",
]
