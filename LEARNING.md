# Learning guide

The Learn tab is the teaching surface for both variants. This file is the
reader's map: what each skill is for, which puzzle theme drills it, and how to
use the Progress tab without over-reading small samples.

## How the loop works

1. **Learn** — read one skill. It has a short summary, a "why", cues you can
   say at the board, common mistakes, and one or two diagram positions.
2. **Drill** — the button at the bottom of the skill opens Puzzles filtered to
   the same theme tags the corpus uses.
3. **Measure** — Progress counts your *first* attempt at each puzzle. A theme is
   only labelled strong or weak when its 95% interval clears your overall rate.
   With fewer than five attempts it reports an interval and no verdict.
4. **Re-read** — the diagram usually means something different after you have
   missed it in a game.

## Atomic skills

| Skill | Drill theme(s) | The one-sentence version |
|---|---|---|
| Your king is a fuse box | `own-king-in-blast`, `king-blast` | Every non-pawn next to your king is a fuse; count them before every move. |
| Blast forks | `blast-fork`, `sacrifice` | Score the whole blast radius, not victim-minus-attacker. |
| Defensive diffusion | `defensive-diffusion` | Move the fuse, block the capture square, or win first — defending it is often not enough. |
| Quiet moves | `quiet`, `no-capture-fortress` | If every capture loses, the best move is not a capture. |
| Opening mines | `opening-trap` | The first ten moves are fuse patterns, not a standard-chess book. |
| Conversion | `tb-conversion`, `long`, `promotion` | Winning safely means removing your own fuses before collecting. |

Key atomic facts the lessons rely on:

- Pawns are immune to *blast damage*, but a pawn on the king's ring can still
  be captured, and that capture explodes the king. A ring pawn is a cheaper
  fuse and a line blocker, not armour.
- A capture removes the victim, the capturer, and every non-pawn on the eight
  neighbouring squares.
- You may ignore check or a pin if your move explodes the enemy king first.
- Two kings may sit adjacent; neither checks the other.

## 3-Check skills

| Skill | Drill theme(s) | The one-sentence version |
|---|---|---|
| Counters are score | `counter-management`, `third-check` | Track both counters; a one-check lead is a winning advantage. |
| Close the diagonals | `opening-lines`, `king-lines` | Every open diagonal to your king is a highway for a check. |
| Consecutive checks | `forcing-checks`, `check` | Plan the second check before you play the first. |
| The queen gets her two | `queen-check` | An unopposed queen near the king is a two-check threat. |
| Answer check with check | `forcing-checks`, `check` | A block that checks is usually better than a passive block. |
| Mate still wins | `mate` | Mating nets are often faster than chasing the third check. |
| Converting a check lead | `conversion` | Trade checking resources, not just material. |

Key 3-check facts the lessons rely on:

- Each side starts with three checks to give; the third wins immediately.
- A double check counts once.
- Checkmate and stalemate still apply; a mating move also counts as a check.
- You must still answer check; a counter-check must also resolve it.
- The counters are in the FEN and the Zobrist key, so they are part of the
  position.

## The warm-up questions

Each variant's Learn tab has a few multiple-choice positions and a **board
radar**:

- **Atomic radar** lists the non-pawns next to each king, marks the lit fuses
  (capturable now), and shows every capture with its blast radius.
- **3-Check radar** lists every check available to both sides, plus the two
  counters.

Use the radar when a diagram's caption is not enough. It asks the server, which
uses the same perft-checked rules as the game, so it cannot drift from the
engine.

## Targeting a specific skill

From Progress, click a theme row. That opens Puzzles filtered to the theme with
the current variant selected. The theme counts in the Learn tab tell you whether
the corpus has enough material: a theme with 10 puzzles is a drill, a theme
with 100 is a curriculum.

If a theme is not in the corpus yet, the skill falls back to a related theme
(for example, `cross-check` falls back to `forcing-checks`). The drill label
always names the theme it will use.

## Why the material is hand-written

A generated tip can be confidently wrong about a variant. "Pawns are armour" is
false in standard chess and true in atomic. "A queen gets two checks" has
specific exceptions. Each lesson is tied to a rule-level fact or a measured
engine term, and the sources are listed in the Learn tab and in
`threecheck/docs/research-notes.md`.

## Extending it

The source of truth is `variants/curriculum.py`. The editorial rules (checkable
cues, at least one existing theme, validated FENs) are in
`threecheck/docs/learning-curriculum.md`.
