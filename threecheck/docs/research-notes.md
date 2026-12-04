# 3-Check: research notes

What is actually known about three-check chess, and what each fact implies for
an engine, a trainer, and a learning plan. Sources are listed at the bottom.

## 1. The rules that matter

Three-check chess is standard chess plus a counter. Each side starts with
**three checks to give**. A move that leaves the opponent in check reduces the
mover's counter by one. When a counter reaches zero, that player wins
immediately.

The details that are easy to get wrong:

- **A double check counts once.** A move that attacks the king with two pieces
  is one check, not two. This is the most common rules misunderstanding.
- **The check is counted on the move that gives it**, not when the opponent
  replies. The counter belongs to the giver.
- **Checkmate and stalemate still apply.** Checkmate wins; stalemate draws.
  A checkmating move also counts as a check, so it can be the third check.
- **You must still answer check.** A counter-check is legal only if it also
  resolves the check — by capturing the checker, blocking the line, or moving
  the king. "Checks can be blocked by checks" is a real resource, not a rules
  exception.
- **The counters are part of the position.** They belong in the FEN (`w+b`),
  the Zobrist key, repetition detection, and therefore the transposition table.
  Two positions with identical pieces but different counters are different
  positions.

Implementation note: the lab uses `shakmaty::variant::ThreeCheck` in the Rust
core and `chess.variant.ThreeCheckBoard` in Python. Their perft counts agree
with Fairy-Stockfish on every reference position in `tests/perft_positions.json`.

## 2. Strategy: what strong players actually do

The best short account is IM Daniel Rensch's beginner guide, and it is worth
taking literally because the engine measurements agree with it.

### 2.1 Keep the diagonals to your king closed

The fastest way to lose is an open diagonal. Bishops and queens give checks
without needing a capture, and a check is permanent progress. Rensch's example:
`1.d4?` is already looser than it looks because `1...e5!` opens the a5-e1
diagonal; after `2.dxe5 Bb4+` Black has a check on move two.

The Sicilian is popular in three-check because it keeps Black's diagonals
closed, but it has a trap: `1.e4 c5 2.Bc4 Nc6?? 3.Bxf7+! Kxf7 4.Qh5+` and White
has two checks with the initiative. Black must play `2...e6`.

**Engine implication:** a line-pressure term is not a nice-to-have. The eval
should price a queen or bishop aligned with a king through at most one blocker
before the search finds the tactic.

### 2.2 Open files are the second warning

Files take longer to open than diagonals (they need pawn trades), so they are
slightly less urgent — but a rook on an open file that reaches the third rank
can deliver an unstoppable series of checks. Rensch calls open files "the
quickest way for a winning position to become a lost one".

**Engine implication:** rook lines matter, and the defensive term should treat
an open file to the king as dangerous even when no check is legal yet.

### 2.3 Never allow consecutive checks

This is the practical form of "checks are a forced win". A single check is a
tempo; two in a row usually force the third. It is commonly worth material to
stop the sequence, and almost never worth material to allow it.

Rensch's nuance is important for a trainer: being *down* checks is not the same
as being lost. If the opponent gave up too much material or has no follow-up,
two "random" checks may not convert. The problem is the **consecutive** nature,
not the count alone.

### 2.4 A queen always gets her two

Unless the queen can be captured immediately, is absolutely pinned with no
checking square on the pin line, or is answered by a cross-check that also
blocks, a queen that gives one check can give a second. She can move closer,
capture the blocker, or check from another angle.

So an unopposed queen near your king is a **two-check threat**, and a queen
sacrifice for checks is often correct. Chess.com's informal rule of thumb:
one check is roughly two pawns, two checks almost a queen.

**Engine implication:** queen presence is worth more than its material value in
positions where checks are live; the eval's material values reflect that
lightly, and `king_pressure` prices the line geometry.

### 2.5 Checks beat material, but not blindly

The variant rewards sacrifices that open lines or give checks. It does not
reward a check that can be captured or a sequence with no follow-up. The
practical rule is: **count the replies**. A check with one legal answer is
nearly a forced move; a check with five answers is often just a tempo.

### 2.6 Endgames

Checks can come from anywhere, so "simplify into a safe endgame" is weaker than
in standard chess. A lone queen can often force two checks against a bare king.
Pawns remain useful because they can promote and because they can close lines;
but a king with no checks left to give is still a king that can be checked.
There is no public 3-check tablebase endpoint comparable to the atomic one, so
endgame work here is engine analysis plus constructed positions, not exact
tablebase verdicts.

## 3. What this means for the engine

### Evaluation

The atomic lab's central lesson was that a standard-chess king-safety term
measures the wrong quantity. Three-check has an analogous but different
lesson: **a check is score**. The eval therefore has a term (`check_progress`)
that is large, explicit, and symmetric:

| checks still to give | value (cp) |
|---|---|
| 3 | 0 |
| 2 | +190 |
| 1 | +520 |

On top of that it prices line pressure:

- `king_pressure`: our sliders aligned with the enemy king through zero, one,
  or two blockers. This is the cheap, leaf-friendly version of "how many checks
  do I have?".
- `open_lines`: the same geometry in the defensive direction, weighted
  separately so "keep the diagonals closed" can be ablated as its own idea.
- `pawn_shield`: the ordinary shield, still real because a pawn in front of the
  king blocks a check line.
- `material`, `mobility`, `pst`: standard terms with three-check-adjusted
  piece values (bishop and queen slightly up, knight slightly down).

### Search

- **Final-check detection.** If we need one more check and any legal move gives
  check, the game is over. Return it without searching.
- **Check extensions.** Every checking move is extended by one ply, capped.
  This is the search-side equivalent of the eval's `check_progress` term.
- **Check-aware quiescence.** A capture-only quiescence would evaluate a
  position just before a forcing check sequence and call it quiet. Quiescence
  includes checks as well as captures.
- **Check-first move ordering**, then captures by MVV-LVA, then killers and
  history.
- **No null-move pruning.** Passing is a poor model in a variant where one
  quiet queen move can start an unstoppable sequence.

### Data and measurement

- Games are short, so self-play throughput is cheap and endgames are
  under-represented.
- The gold standard is Fairy-Stockfish 14 with the `3check` NNUE net
  (`3check-cb5f517c228b.nnue`, +200 Elo over its handcrafted eval). As in the
  atomic lab, we throttle it to a node ladder rather than trying to beat it at
  full strength.
- All comparisons use colour-balanced pairs over shared random openings and a
  single budget currency (nodes or depth). The Elo scale is internal: the
  64k-node FSF rung is pinned at 2000 by definition, and only differences are
  meaningful.

## 4. State of the art and prior art

- **Fairy-Stockfish** is the reference implementation and the strongest
  publicly available engine. Its `3check` NNUE net is trained specifically for
  the variant.
- **Lichess** runs the variant with a deep player pool and an annual 3-check
  world championship; top ratings are in the 2500–2600 range. Games are short
  and the opening tree is narrow.
- **python-chess / shakmaty** provide independent, perft-checkable rules
  implementations. The lab uses both: python-chess for orchestration and
  training data, shakmaty for the Rust search.
- **No public 3-check tablebase endpoint** was found at the time of writing
  (`tablebase.lichess.ovh` serves standard and atomic, not three-check), so
  exact endgame verdicts are not available; the trainer uses engine lines and
  constructed positions instead.

## 5. Open questions worth measuring

1. How much Elo is `check_progress` worth, head-to-head, at a fixed budget?
2. Does the pair `king_pressure` + `open_lines` beat `check_progress` alone in
   sharp positions, or are they redundant with the search's check extensions?
3. Is the check extension worth more than an extra ply of ordinary depth?
4. Does including checks in quiescence pay for itself, or does it explode?
5. What is the practical value of a check at different material counts? The
   190/520 table is a hypothesis, not a fitted curve.
6. How do human puzzle themes map to engine difficulty? The corpus tags
   `third-check`, `mate`, `queen-check`, `cross-check`, `king-lines`, and
   `conversion`; the Progress tab measures your first-attempt rate per theme.

## 6. Sources

- Lichess 3-check rules: <https://lichess.org/variant/threeCheck>
- Three-check chess, Wikipedia: <https://en.wikipedia.org/wiki/Three-check_chess>
- Daniel Rensch, "3-Check Chess Tips For Beginners":
  <https://www.chess.com/article/view/3-check-chess-tips-for-beginners>
- Fairy-Stockfish NNUE downloads: <https://fairy-stockfish.github.io/nnue/>
- Fairy-Stockfish (source and variant definitions):
  <https://github.com/fairy-stockfish/Fairy-Stockfish>
- shakmaty (Rust rules library): <https://github.com/niklasf/shakmaty>
- python-chess (Python rules library): <https://python-chess.readthedocs.io/>
