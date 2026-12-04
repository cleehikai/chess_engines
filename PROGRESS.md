# Project Progress

A variant-first chess lab: **Atomic** and **3-Check** engines, trainers, and one
shared local UI. Standard chess was removed from this repository in this pass.

Last updated: 2026-11-12

---

## Status

| Track | What | State |
|---|---|---|
| Atomic engine | Rust core, blast-aware eval/search, perft-verified | ✅ existing, kept |
| Atomic trainer | 744 puzzles, analysis cache, openings/traps/repertoire | ✅ existing, kept |
| 3-Check engine | Rust core on shakmaty `ThreeCheck`, check-native eval/search | ✅ built |
| 3-Check rules gate | perft vs Fairy-Stockfish, 8 positions | ✅ all match |
| 3-Check lab | FSF adapter, ladder, arena, rating, ablations, CLI | ✅ built |
| 3-Check trainer | Lichess game miner + 104-puzzle corpus | ✅ built; expanding |
| Shared UI | Play / Puzzles / Learn / Progress, variant toggle | ✅ built |
| Learning material | 6 atomic + 7 three-check skills, diagrams, quizzes | ✅ written |
| Ladder calibration | 3-check FSF rung Elos | ⏳ not run yet |
| NNUE (3-check) | from-scratch variant net | ⏳ deliberately later |

---

## 3-Check — what was built

### Rules and correctness

`threecheck/core` is a Rust/PyO3 extension built on
`shakmaty::variant::ThreeCheck`, the same implementation Lichess runs. It
exposes the board, legal moves, remaining checks, checking moves, perft, and the
search.

The correctness gate is `threecheck/tests/perft_positions.json`, generated from
Fairy-Stockfish under `UCI_Variant=3check`. All **33 depth checks across 8
positions** match, including:

- the start position to depth 5 (4,865,609 nodes),
- a king already in check on the board,
- a position where White needs one check and a checking move ends the game
  immediately (the branching factor *falls* at depth 2 because the game ends),
- castling, en passant, and promotion.

### Engine

`M1-alphabeta` is alpha-beta over a handcrafted three-check eval:

- `check_progress` (3/2/1 checks → 0/+190/+520 cp),
- `king_pressure` (our sliders aligned with the enemy king through ≤2
  blockers),
- `open_lines` (the same geometry against our king),
- `pawn_shield`, `material`, `mobility`, `pst`.

Search specialisations: immediate final-check detection, one-ply check
extensions (capped), check-inclusive quiescence, check-first ordering, no
null-move pruning.

Throughput on this machine: **~1.4 Mnps** on a middlegame position (depth 7 in
0.35 s at a 500k-node budget), so a method that loses is losing on ideas
rather than on move generation. The Rust perft core itself runs at 150–250
Mnps.

First smoke match: **M1 4-0 M0-greedy** at 3,000 nodes. Against the gold
standard, **M1@5k scored 2.5/20 vs FSF@4k** (−338 ± 240 on the internal scale):
the handcrafted engine is not close to the NNUE yardstick, which is expected
and is why the project measures deltas rather than pretending to beat FSF.
Absolute Elo is not yet measured; the ladder has not been calibrated.

### Lab

`threecheck/lab` mirrors the atomic measurement harness:

- `fsf.py` — Fairy-Stockfish 14 + `3check-cb5f517c228b.nnue` (+200 Elo over its
  own HCE), throttled to a node ladder.
- `arena.py` — colour-balanced pairs over shared random openings.
- `rating.py` — anchored Elo with likelihood-profile intervals.
- `methods.py` — M0-random, M0-greedy, M1-alpha-beta, and a term-by-term
  ablation registry.
- `perft.py` — the gate above.
- `cli.py` — bench / calibrate / rate / match / ablate / perft / play.

### Trainer

`threecheck/trainer/mine.py` streams rated Lichess 3-check games, analyses every
position with FSF at a fixed node budget (MultiPV 5), and keeps positions where:

- the best move gives check,
- for ordinary checks, the best **non-checking** move is at least ~7 win%
  worse and the position is not already decided,
- for a final check or mate, the move ends the game.

Puzzles are deduplicated on position and solution, spread across themes, and
stored in `threecheck/data/puzzles.json`. Every stored line is replayed and
legality-checked by the tests.

First corpus: **104 puzzles** mined from 100 rated games at 60k nodes
(MultiPV 5). It is checks-first and terminal-heavy — 81 are one-move mates or
third checks, 23 are three-move build-up lines — with 28 `check`, 23
`forcing-checks`, 8 `opening-lines`, 28 `queen-check`, and 4
`counter-management` tags. That is a real drill corpus, not a full curriculum;
re-run `mine.py` with more users or a lower `--min-gap` to grow it. The
`forcing-checks` and `check` themes are the build-up practice; the Learn tab
says so explicitly.

### Shared UI

`python run_ui.py` serves one page from `web/` and both engines from
`variants/server.py`. The header toggle switches Atomic and 3-Check without a
restart. The server is the referee for every move, puzzle answer, and engine
move.

Views:

- **Play** — board, level selector, move list, check pips / explosion marks,
  radar.
- **Puzzles** — server-validated solving, hints, answer reveal, theme filters,
  attempt recording.
- **Learn** — skill cards with cues, mistakes, diagrams, quizzes, radar, and
  glossary; drills link to the matching theme.
- **Progress** — first-attempt rate by theme/phase/goal/source with Wilson
  intervals.

### Learning material

`variants/curriculum.py` contains the hand-written material:

- Atomic: fuse-box king safety, blast forks, defensive diffusion, quiet moves,
  opening mines, conversion.
- 3-Check: counters are score, close the diagonals, consecutive checks, the
  queen gets two, answer check with check, mate still wins, converting a check
  lead.

Each skill has a "why", checkable cues, common mistakes, diagram FENs (validated
by the server), and a drill theme. `LEARNING.md` is the reader's guide.

---

## Trainer parity (2026-11-12)

The first hub pass only exposed Play / Puzzles / Learn / Progress. The original
atomic trainer's tabs were missing, and 3-check had no games/openings/traps
tooling. Both are now in the hub's **Trainer** tab:

- **Atomic** — the full original trainer is embedded from its own loopback
  server: Overview, Puzzles, Improvement, Games, Review, Play, Patterns,
  Openings, Traps, Repertoire. No atomic feature was reimplemented or dropped.
- **3-Check** — a compact trainer with its own SQLite database:
  - **Overview** — import a Lichess account, analyse pending games, build the
    book, scan traps, and see mistake buckets.
  - **Improvement** — puzzle first-attempt rates by theme (from the shared
    progress DB) plus game mistakes by phase and by the move that was missed.
  - **Games / Review** — game list, eval graph, move-by-move best move and loss,
    board seek; the review board is server-fed.
  - **Openings** — a counted book from the imported games, navigable by clicking
    moves, with field frequency and White-perspective score.
  - **Traps** — book positions where the best move holds and the second-best is
    at least 15 win% worse, with the share of the imported field that walks in.
  - **Repertoire** — a draft derived from the book for White or Black, then
    validated move-by-move by Fairy-Stockfish.
  - **Patterns** — mistakes grouped by phase, mover, judgement, and the type of
    move that was missed (check / capture / quiet).

The trainer stores games, plies, book counts, traps and repertoire nodes in
`threecheck/data/trainer.sqlite` (git-ignored). A sample run with 3 imported
games and 1 analysed game completed the full pipeline; the numbers are a smoke
test, not a study. The suite is now **29 three-check tests** (including every
accepted puzzle line) plus the **283 atomic tests**.

### Seeing a stale UI (fixed)

The first report after the trainer work was "I don't see the new tabs". Two
things caused that, and both are now fixed:

- On Windows, `http.server`'s default `SO_REUSEADDR` lets a **second**
  `run_ui.py` bind a port another process already owns. The old process keeps
  the connections, so a restart appears to succeed while still serving the old
  UI. The hub now disables address reuse on Windows and exits with the port and
  the version the running server reports.
- The header now shows the build (`2026-11-12+trainer`), the script and style
  URLs carry a build query, and the page compares its own build with
  `/api/version` and offers a Reload button if they differ. Static files were
  already `no-store`, but this makes a stale page obvious instead of silent.

The `ConnectionAbortedError` traceback from the embedded atomic trainer was a
double fault: the browser closed a request (switching tabs or reloading), the
handler tried to answer with a 500, and that write failed too. Both trainer
servers now ignore writes to a dead socket.

### Puzzle answers

The single-line puzzle model was wrong for positions with several equally good
solutions. It is now multi-line:

- `alternatives.py` analyses every puzzle with FSF (MultiPV 6) and stores every
  move within tolerance, with a legal continuation.
  - 3-Check: 66 of 104 puzzles have more than one accepted line.
  - Atomic: 23 of 744 (atomic puzzles are mostly unique by construction; the
    atomic win% scale is compressed, so the tolerance is 150 cp there).
- The solver accepts any stored line. If a move is not stored, `variants/judge.py`
  asks FSF at solve time: within **5 win%** of the best is accepted, and a fresh
  legal continuation is played. The "Why?" panel lists the other accepted lines.
- Tests replay every stored line for both variants, not just the primary.

The main lesson from the fix: a puzzle is a *set of good moves*, not one move.
The trainer now models that explicitly instead of treating engine taste as
truth.

## What was removed

Standard chess was removed rather than left dormant: `engine/`, `style/`, the
pygame `ui/`, `run.py`, the standard-chess tools (`match`, `rate`, `watch`,
`dedup`, `estimate`), the Stockfish labeler, the NNUE nets/data, and the
standard-chess sections of `requirements.txt` and `.gitignore`.

The atomic trainer, its 744-puzzle database, its analysis cache, its openings,
traps, repertoire, and its own UI are kept: they are variant tools. One
optional research path in `atomic/trainer/probe.py` used the standard NNUE
feature extractor; it is now dormant, while the pure-NumPy probe tests remain
green (283 atomic tests pass).

## What the research says (short version)

See `threecheck/docs/research-notes.md` for the long version and sources.

- A double check counts as **one** check.
- One check is worth roughly two pawns early; two checks can approach a queen.
- The first defensive rule is to keep the diagonals to your king closed; open
  files are second.
- Consecutive checks are the practical forced win; material is often worth
  sacrificing to stop a sequence.
- A queen almost always gets a second check unless captured, absolutely pinned,
  or answered by a cross-check that also blocks.
- Checkmate still wins, and a mating move also counts as a check.

## Next

1. Calibrate the 3-check FSF ladder (`lab.cli calibrate`) so absolute numbers
   mean something.
2. Run the term ablations at a fixed budget; the key prediction is that
   `check_progress` is the most valuable single term.
3. Expand the puzzle corpus, especially `cross-check` and defensive positions.
4. A/B the check extension against an extra ply of ordinary depth.
5. Only then consider a from-scratch 3-check NNUE.

