# Training: spec

Goal: get better at finding quiet moves, and find out honestly whether the
practice did it. Written before any answers were collected.

## Why quiet moves, and why not single squares

When one move is clearly best and it is quiet, you find it 63% of the time
(3,159 chances) and your opponents 65% (3,071): no real difference. No piece and
no single square is worse for you than for them by more than luck, so there is
no personal "blind spot" to drill. What there is: a hard skill where you lose
twice as much win% (29,700) as on captures and checks together (14,200). Six
families: quiet **pawn, knight, bishop, rook, queen,
king** moves.

## The bank: `trainer/gym_bank.py`

Positions nobody here has seen: rated Lichess games already in `data/dumps`,
both players 1700+, one position per game, none from
your own games or your puzzles.

A position qualifies when the same move is best at 20k, 400k and 2M nodes and
beats the second choice by 8, 10 and 10 win%. Every legal move is then
scored, so a wrong answer can be priced without waiting for an engine. If that
wider look finds a second good move, the position is thrown out.

About one position in five is a **mixer**: the best move is a capture or a
check. Without them the answer would always be quiet, and the drill would teach
that instead of chess.

## The experiment: `trainer/gym.py`

The six families are paired by how well you do now (queen/bishop, rook/knight,
pawn/king). A coin toss puts one of each pair in **practice** and leaves the
other as **comparison**. Both get tested. Only practice families get answers
explained. If you improve in both equally, it was not the practice on those
moves, though it may still be the practice in general; the page says which.

- **Checkup**: 30 new positions, 4 per family and 6 mixers. No feedback, only a
  score. One before any practice, then one after every 100 practice answers.
- **Practice**: endless, 20 to a round. New positions from your practice
  families, up to 5 old misses that are due, 3 mixers, and 2 comparison
  positions that give no feedback. A miss comes back after 1, 3, 7, then 21
  days.

A correct answer is the best move or one within 5 win% of it.

In practice you also say whether you are winning, equal or losing, and list up
to three moves, before anything is shown. The first move listed is the answer;
the call and the other two never change the score. Winning means 65 win% or
more with best play, losing 35 or less, and within 5 points of either line both
calls are accepted. Checkups stay one move, so the first (taken on 2026-12-26,
before this was added) can still be compared with the rest. Comparison
positions ask the same questions but show nothing, not even the links to
Analysis and X-ray.

## What counts as evidence

Three measures. Each compares practice with comparison families, before with
after, as a difference of differences with a 95% interval.

1. **Real games** (the one that decides): clear quiet chances in your own
   games, before and after the day you started. Judged only once both groups
   have 150 chances since then: roughly 200 to 300 games, imported and
   analysed. Even then only a gain of about 16 points or more would show.
2. **Checkups**: the first against all later ones.
3. **First looks in practice**: the first 60 new positions against the last 60.

A verdict of "helped" needs the interval above zero. Checkups alone cannot give
one quickly: with 12 positions a side, only a gain of about 55 points would
show. The page says "too early" instead of showing an encouraging number.

## Rules

- The page never receives an answer before you give yours.
- A position is answered once in each mode; reviews are never evidence.
- The bank and your answers live in `data/gym.sqlite`, apart from
  `trainer.sqlite`, so nothing here can touch your games.
- Rebuilding the bank adds positions. It never removes or moves one.
