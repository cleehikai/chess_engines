/* Atomic, 3-check and standard rules, from chessops, in the shape board.js wants. */
import {
  makeFen, makeSan, makeSquare, normalizeMove, parseFen, parseSan, parseUci, setupPosition,
} from "./vendor/chessops.js";

export const position = (variant, fen) =>
  setupPosition(variant, parseFen(fen).unwrap()).unwrap();

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -";
export const startFen = (variant) => `${START}${variant === "3check" ? " 3+3" : ""} 0 1`;

/** A pasted FEN, PGN or list of moves, as {variant, fen, moves}. */
export function readGame(text, variant) {
  const tags = Object.fromEntries(
    [...text.matchAll(/\[(\w+)\s+"([^"]*)"\]/g)].map((m) => [m[1].toLowerCase(), m[2]]));
  const named = (tags.variant || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  const known = { atomic: "atomic", threecheck: "3check", "3check": "3check", standard: "chess", chess: "chess" };
  if (named) variant = known[named];
  let body = text.replace(/\[\w+\s+"[^"]*"\]/g, " ").replace(/\{[^}]*\}|;[^\n]*/g, " ").trim();
  let fen = tags.fen || startFen(variant);
  if (/^([1-8pnbrqkPNBRQK]+\/){7}/.test(body)) { fen = body; body = ""; }
  while (/\([^()]*\)/.test(body)) body = body.replace(/\([^()]*\)/g, " ");
  let pos = position(variant, fen);
  const moves = [];
  for (const raw of body.split(/\s+/)) {
    const token = raw.replace(/^\d+\.+/, "").replace(/[!?]+$/, "");
    if (!token || /^(\$\d+|1-0|0-1|1\/2-1\/2|\*)$/.test(token)) continue;
    const all = Object.values(legal(pos)).flat();
    const uci = all.includes(token) ? token : all.find((candidate) => {
      const want = parseSan(pos, token), have = normalizeMove(pos, parseUci(candidate));
      return want && want.from === have.from && want.to === have.to && want.promotion === have.promotion;
    });
    if (!uci) throw new Error(`cannot read ${token}`);
    moves.push(uci);
    pos = play(pos, uci).pos;
  }
  if (!text.trim()) throw new Error("nothing pasted");
  return { variant, fen, moves };
}

/** {square: [uci]}. Castling is the king's two-square move, as in the corpus. */
export function legal(pos) {
  const out = {};
  if (pos.isEnd()) return out;
  for (const [from, dests] of pos.allDests()) {
    const piece = pos.board.get(from), moves = [];
    for (const to of dests) {
      const base = makeSquare(from) + makeSquare(to);
      const last = to >> 3;
      if (piece.role === "pawn" && (last === 0 || last === 7)) {
        for (const role of "qnrb") moves.push(base + role);
      } else if (piece.role === "king" && pos.board[pos.turn].has(to)) {
        moves.push(makeSquare(from) + (to > from ? "g" : "c") + base[1]);
      } else moves.push(base);
    }
    if (moves.length) out[makeSquare(from)] = moves;
  }
  return out;
}

function capture(pos, move) {
  const own = pos.board[pos.turn];
  if (own.has(move.to)) return false;
  return pos.board.occupied.has(move.to)
    || (pos.board.pawn.has(move.from) && (move.from & 7) !== (move.to & 7));
}

function blast(before, move) {
  const out = [makeSquare(move.to)];
  for (let df = -1; df <= 1; df++) for (let dr = -1; dr <= 1; dr++) {
    const f = (move.to & 7) + df, r = (move.to >> 3) + dr, sq = r * 8 + f;
    if (f < 0 || f > 7 || r < 0 || r > 7 || sq === move.to) continue;
    if (before.board.occupied.has(sq) && !before.board.pawn.has(sq)) out.push(makeSquare(sq));
  }
  return out;
}

export function view(pos, last = null, boom = []) {
  return {
    fen: makeFen(pos.toSetup()), turn: pos.turn, legal: legal(pos),
    check: pos.isCheck(), over: pos.isEnd(), last, blast: boom,
    checks: pos.remainingChecks,
  };
}

/** Play `uci`; returns the new position, its SAN, its view and who won. */
export function play(pos, uci) {
  const move = normalizeMove(pos, parseUci(uci));
  const san = makeSan(pos, move), next = pos.clone();
  const boom = pos.rules === "atomic" && capture(pos, move) ? blast(pos, move) : [];
  next.play(move);
  return { pos: next, san, view: view(next, uci, boom), winner: next.outcome()?.winner };
}
