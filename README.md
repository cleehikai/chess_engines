# Chess Variant Lab

Two variant engines, two trainers, one local UI. Standard chess is gone.

- **Atomic** — every capture is an explosion; a king dies if it is caught in
  one. Built on a Rust core (`atomic_core`, shakmaty) with a blast-aware
  evaluation and search, a measured Elo ladder, and a 744-puzzle trainer.
- **3-Check** — give check three times to win. Built on a Rust core
  (`threecheck_core`, shakmaty) with a check-native evaluation, a check-aware
  search, a perft gate against Fairy-Stockfish, and a mined puzzle corpus.

The shared UI runs both:

```powershell
python run_ui.py                    # starts on 3-Check; toggle in the header
python run_ui.py --variant atomic   # starts on Atomic
python run_ui.py --port 8780 --no-browser
```

The **Trainer** tab embeds the full original atomic trainer for Atomic -
improvement, games, review, openings, traps, repertoire, and the analysis
board - and a purpose-built 3-Check trainer for 3-Check: import Lichess games,
analyse them with Fairy-Stockfish, review, count a book, scan traps, derive a
repertoire, and see repeated mistake patterns. Both run on their own loopback
port and are started lazily by the hub.

The header shows the build (`2026-12-04+takebacks`). If it shows anything older,
you are looking at an old process or a cached page:

- stop every `python run_ui.py`, then start it once. On Windows the server now
  refuses a port that another process owns instead of silently binding it and
  leaving the old UI in place, and it says which version is answering there.
- hard-refresh once (Ctrl+Shift+R). Static files are served `no-store` and the
  script/style URLs carry a build query, so later edits need no cache clearing.

The toggle changes the engine, the puzzle corpus, the trainer, the learning
material, and the progress records without restarting the server. It remembers
your choice in `localStorage`; `?variant=atomic` or `?variant=3check` forces a
variant for one load. There are five views:

- **Play** — a perft-checked board, node-budget difficulty levels, move list,
  check counters (3-check) or explosion marks (atomic), and a board radar.
  Arrow keys step back and forward through the game at any time (Home/End jump
  to the ends), and clicking a move jumps to it. **Takebacks** (the button or
  `T`) makes an earlier human-turn position playable: step back with ←, make a
  different move, and the rest of the old line is replaced. `F` flips the board
  and the evaluation bar, and the fullscreen button expands the same layout to
  the viewport. Once the game is over, **Analyse game** opens a Lichess-style
  Fairy-Stockfish panel: eval bar, MultiPV lines with win%, principal
  variations, and board arrows for whichever position is on the board. Atomic
  also has **WolfRandom**:
  three random moves for each side, rejected unless the atomic engine scores
  the resulting position inside a chosen window, then a normal game. The
  opening panel shows that starting score and whether it is inside the window.
  Lines can be copied for a challenge or pasted back from the public generator;
  the full game copies as PGN for analysis.
- **Puzzles** — server-validated positions with theme filters. The answer never
  reaches the browser. Atomic puzzles are read from the existing
  `atomic/data/trainer.sqlite` (not committed; the trainer that built it is in
  `atomic/`); 3-check puzzles come from the committed
  `threecheck/data/puzzles.json`. Puzzles with more than one good answer store
  every accepted line (`atomic/data/puzzle_alternatives.json` for atomic, the
  `lines` field in the 3-check JSON), and a move outside the stored lines is
  judged by Fairy-Stockfish at solve time: within 5 win% of the best is
  accepted and a fresh continuation is played. The panel lists the other
  accepted lines. Regenerate the stored lines with
  `python -m threecheck.trainer.alternatives --variant both`.
- **Trainer** — the full atomic trainer, or the 3-Check trainer's Overview,
  Improvement, Games, Openings, Traps, Repertoire, and Patterns views.
- **Learn** — curated skills, cues, common mistakes, static diagrams, warm-up
  questions, a radar tool, and a glossary. Every skill links to the matching
  puzzle theme.
- **Progress** — first-attempt solve rate by theme, phase, goal, and source,
  with honest intervals.

## Quick start

```powershell
python -m pip install -r requirements.txt

# 3-check core (once)
python -m threecheck.lab.build_core
python -m threecheck.lab.perft --backend rust --max-depth 5

# run the hub
python run_ui.py
```

The atomic core is already built in this environment (`atomic_core`). If it is
missing, run `python -m lab.build_core` from `atomic/`.

## The variants in one paragraph each

**Atomic.** A capture destroys the victim, the capturer, and every non-pawn on
the eight neighbouring squares. Pawns are immune to blast damage but can still
be captured — and a pawn on the king's ring is a fuse, not armour. Kings cannot
capture, two kings may sit adjacent, and a move that explodes your own king is
illegal — unless it explodes the enemy king first. The engine's flagship term
is `king_blast`: count your own non-pawns next to your king, then ask whether
the opponent can capture one.

**3-Check.** Each side starts with three checks to give. A move that leaves the
opponent in check decrements the giver's counter; a double check still counts
once; the third check wins immediately. Checkmate and stalemate still apply.
The engine's flagship term is `check_progress`: needing one check while the
opponent needs three is worth more than most material. Latent slider checks
(`king_pressure`, `open_lines`) price the "keep the diagonals closed" rule
before the tactic appears.

## Learning

The Learn tab is the main teaching surface. Each variant has a skill track:

- Atomic: fuse-box king safety, blast forks, defensive diffusion, quiet moves,
  opening mines, conversion.
- 3-Check: counters are score, close the diagonals, consecutive checks, the
  queen gets two, answer check with check, mate still wins, converting a check
  lead.

Read one skill, say its cues before a game, drill the matching theme, then
check Progress. The editorial guide and the mapping to puzzle themes are in
[`LEARNING.md`](LEARNING.md) and
[`threecheck/docs/learning-curriculum.md`](threecheck/docs/learning-curriculum.md).

## Layout

```
run_ui.py             the one server entry point
variants/             the shared hub
  server.py           HTTP routes, engines, puzzle referee, radar, trainer launcher
  puzzles.py          atomic SQLite + 3-check JSON corpora, accepted lines, progress
  judge.py            solve-time FSF judge for alternative moves
  wolfrandom.py       balanced three-move-each atomic openings, plus PGN import
  analysis.py         warm Fairy-Stockfish sessions for the review panel
  curriculum.py       the hand-written learning material for both variants
  atomic_trainer.py   starts the full atomic trainer for the Trainer tab
  trainer3.py         starts the 3-check trainer for the Trainer tab
web/                  the shared UI (no framework, no build step)
  index.html app.js board.js app.css pieces/
atomic/               the atomic lab and trainer (kept intact)
threecheck/           the 3-check lab and trainer
  core/               Rust: shakmaty ThreeCheck + PyO3
  lab/                FSF adapter, methods, arena, rating, perft, CLI
  trainer/            import, analysis, book, traps, repertoire, patterns, server
    mine.py           Lichess 3-check puzzle miner
    alternatives.py   accept every equally good puzzle answer
  ui/                 the 3-check trainer page
  docs/               research notes, method catalog, learning guide
  tests/              rules, perft, engine, puzzle and trainer tests
tools/                atomic research harnesses (atomicdb, overnight)
atomic_docs/          atomic research PDFs
```

## Tests

```powershell
python -m pytest threecheck/tests -q     # 36 tests, including the perft gate, every accepted puzzle line, and the shared-hub review/radar
cd atomic; python -m pytest tests -q     # the atomic trainer/engine suite
```

## Measurement

Both labs use the same protocol: colour-balanced pairs, one budget currency,
an FSF node ladder pinned at 2000 Elo at 64k nodes, and ablations rather than
only totals. See `atomic/PROGRESS.md`,
`threecheck/docs/research-notes.md`, and
`threecheck/docs/method-catalog.md`.

## Sources

- Lichess atomic: <https://lichess.org/variant/atomic>
- WolfRandom (atomic, by @Wolfram_EP): <https://honey-motel.bnr.la/wolfrandom/>
- Lichess 3-check: <https://lichess.org/variant/threeCheck>
- Three-check (Wikipedia): <https://en.wikipedia.org/wiki/Three-check_chess>
- Rensch, 3-Check Tips: <https://www.chess.com/article/view/3-check-chess-tips-for-beginners>
- Fairy-Stockfish NNUE: <https://fairy-stockfish.github.io/nnue/>
- shakmaty: <https://github.com/niklasf/shakmaty>
- python-chess: <https://python-chess.readthedocs.io/>

The atomic lab's original research notes remain in `atomic/docs/`.



