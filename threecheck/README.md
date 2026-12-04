# 3-Check Lab

An offshoot of the atomic lab for **three-check chess**: give check three times
to win. The board rules come from `shakmaty::variant::ThreeCheck` (the
implementation Lichess runs), the engine is a Rust alpha-beta with a
three-check-native evaluation, and the trainer is a puzzle corpus mined from
rated Lichess games.

The UI is shared with atomic at the repository root: `python run_ui.py` starts
one server and the header toggle switches variants. `threecheck/lab/cli.py
play` opens the same hub with the 3-check tab selected.

## Quick start

```powershell
# from the repository root
python run_ui.py --variant 3check

# build/verify the Rust core (once)
python -m threecheck.lab.build_core
python -m threecheck.lab.perft --backend rust --max-depth 5

# the lab
python -m threecheck.lab.cli bench
python -m threecheck.lab.cli match M1-alphabeta M0-greedy --nodes 3000 --games 10
python -m threecheck.lab.cli ablate --nodes 3000 --games 40

# the trainer
python -m threecheck.trainer.mine --top 100 --games 2 --nodes 60000
python -m threecheck.trainer.alternatives --variant 3check   # accept every good answer
python -m pytest threecheck/tests -q
```

### Fetch the yardstick (once)

`*.exe` and `*.nnue` are not committed. Reuse the atomic lab's
Fairy-Stockfish binary (it supports every variant) and download the official
3-check net:

```powershell
Copy-Item ..\atomic\bin\fairy-stockfish.exe bin\
Invoke-WebRequest `
  -Uri 'https://drive.google.com/u/0/uc?id=1z5oUQbqiE0ZIoQ8Z64y2lF91Rz1rUoWP&export=download' `
  -OutFile data\3check.nnue
```

`python -m threecheck.lab.cli setup` reports whether both files are present.

## The trainer

The shared hub's **Trainer** tab starts this server and embeds it. To run it
standalone:

```powershell
python -m threecheck.trainer.server --port 8782
```

Then:

1. **Overview** — import a Lichess account (public games, no token), set an
   analysis node budget, analyse the first N pending games, build the book, and
   scan traps. Each is a background job with a progress bar.
2. **Improvement** — puzzle first-attempt rates by theme plus game mistakes by
   phase and by the move type that was missed.
3. **Games / review** — click a game; the eval graph and move table show the
   loss, best move, and judgement. Click the graph or the arrows to seek.
4. **Openings** — walk the counted book by clicking moves; each row shows the
   imported sample, field share, and White-perspective score.
5. **Traps** — book positions where the best move holds and the second-best is
   at least 15 win% worse. The field column says how many imported games take
   the bait.
6. **Repertoire** — derive a draft for White or Black from the book, then
   validate each move with Fairy-Stockfish.
7. **Patterns** — repeated mistakes by phase, mover, judgement, and the type of
   move that was missed.
8. **Analysis** — a board for any FEN with the Rust engine's move button.

The trainer database is `threecheck/data/trainer.sqlite` (git-ignored). It is
empty on a fresh clone; import your own games. The book is built from those
games, not from a global dump, so it answers the pool you actually meet.

## What is here

```
threecheck/
  core/                 Rust: shakmaty ThreeCheck + PyO3
    src/eval.rs         check_progress, king_pressure, open_lines, ...
    src/search.rs       final-check detection, check extensions, qsearch
  lab/
    fsf.py              Fairy-Stockfish adapter + node ladder
    methods.py          M0-random, M0-greedy, M1-alpha-beta + ablations
    arena.py            colour-balanced match runner
    rating.py           anchored Elo with likelihood-profile intervals
    perft.py            correctness gate against FSF
    rules.py            three-check helpers and rule facts
    cli.py              bench / calibrate / rate / match / ablate / perft / play
    build_core.py       builds and installs the wheel
  trainer/
    mine.py             mine puzzles from rated Lichess 3-check games
    alternatives.py     store every equally good puzzle line
    store.py            SQLite: games, plies, book, traps, repertoire
    ingest.py           import a Lichess account's 3-check games
    analysis.py         deep FSF pass and win% judgements
    book.py             counted opening book from the imported games
    traps.py            book positions where one move holds
    repertoire.py       derive a repertoire, then validate it
    patterns.py         repeated mistake groupings
    server.py           the trainer web server and API
    jobs.py             background import/analysis/book/trap jobs
  ui/                   the 3-check trainer page
  tests/                rule, perft, engine, puzzle and trainer tests
  docs/
    research-notes.md   what is known about three-check, with sources
    method-catalog.md   the methods under test and what falsifies them
    learning-curriculum.md
  data/puzzles.json     the mined corpus (committed; regenerate with mine.py)
  results/              measured output (git-ignored)
```

## The engine in one paragraph

The evaluation's flagship term is `check_progress`: needing one check while the
opponent needs three is worth +520 cp, needing two is +190. `king_pressure` and
`open_lines` price latent slider checks — a queen or bishop aligned with a king
through at most one blocker — because "keep the diagonals closed" is the first
human rule and the search should know it before the tactic appears. The search
detects a final check immediately, extends every checking move by one ply, and
includes checks in quiescence. Null-move pruning is deliberately absent.

## Measurement

The scale is internal. `REFERENCE_RUNG` (64k nodes) is pinned at 2000 Elo, and
only differences are meaningful. Calibrate the FSF ladder once with
`python -m threecheck.lab.cli calibrate --games 40`, then `rate` a method or
`ablate` a term. The full protocol is in `docs/method-catalog.md`.

## Capabilities and gaps

| Capability | Atomic | 3-Check |
|---|---|---|
| Rust rules + search core | `atomic_core` | `threecheck_core` |
| Perft gate vs Fairy-Stockfish | yes | yes |
| FSF ladder, arena, rating, ablations | yes | yes |
| Server-owned puzzle solving | yes | yes |
| Puzzle corpus | 744 | 104 (mined, expanding) |
| Skill-by-skill learning track | 6 skills | 7 skills |
| First-attempt progress + intervals | yes | yes |
| Game import / deep review | full atomic trainer | **compact trainer: yes** |
| Opening book / traps / repertoire | full atomic trainer | **compact trainer: yes** |
| Exact endgame tablebase | Lichess atomic | **no public endpoint** |

The shared hub's Trainer tab embeds the full atomic trainer and starts the
3-check trainer described below. The 3-check versions are intentionally
compact: one SQLite schema, a counted book from your imported games, FSF
analysis, a trap scan, and a derived/validated repertoire. They are not a port
of the atomic explainability stack.

## Honest status

- Rules: perft matches Fairy-Stockfish on all reference positions, including a
  position where a single checking move ends the game.
- Engine: M1 beats M0-greedy 4-0 at 3k nodes; no ladder calibration has been
  run yet, so its absolute Elo is unmeasured.
- Trainer: **104 puzzles** mined from rated Lichess games; every stored line is
  replayed and legality-checked by the tests. It is intentionally checks-first
  and terminal-heavy (81 one-move mates/third checks, 23 three-move build-up
  lines), not a complete endgame curriculum.
- No 3-check tablebase endpoint was found, so exact endgame puzzles are not
  available.

## Sources

See `docs/research-notes.md`. The short version: Lichess rules, Rensch's
beginner guide, the Fairy-Stockfish NNUE page, and the shakmaty/python-chess
implementations.
