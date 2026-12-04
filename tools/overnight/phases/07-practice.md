# Overnight phase 07 — case retrieval and practice queue

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/07-practice.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §7–§8
- `atomic/docs/explainability-phases.md` phase 07
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`,
  `atomic/trainer/diagnose.py`, `atomic/trainer/explain.py`,
  `atomic/trainer/review.py`
- `atomic/trainer/puzzles.py` and `atomic/trainer/difficulty.py` for existing
  puzzle/attempt conventions (do not duplicate them)

## Goal

Create `atomic/trainer/practice.py`: turn diagnosed leaks into a small,
scheduled practice queue of personal positions, with nearest-case retrieval and
a deterministic spaced-repetition scheduler. No new dependencies.

## Schema (v10 or a later phase migration)

If phase 02 already bumped to 9, bump to 10 and add:

```sql
CREATE TABLE IF NOT EXISTS practice_items (
    id          TEXT PRIMARY KEY,   -- stable hash of (fen, solution_uci)
    concept     TEXT NOT NULL,      -- leak key / concept id
    label       TEXT NOT NULL,
    fen         TEXT NOT NULL,      -- 4-field FEN
    solution_uci TEXT,              -- the move to find, if known
    solution_san TEXT,
    source      TEXT NOT NULL,      -- own_game / minimal_pair / tablebase
    game_id     TEXT,
    ply         INTEGER,
    due_at      REAL NOT NULL,
    stability   REAL NOT NULL,
    ease        REAL NOT NULL,
    reps        INTEGER NOT NULL,
    lapses      INTEGER NOT NULL,
    last_grade  INTEGER,
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS practice_due ON practice_items(due_at);
CREATE INDEX IF NOT EXISTS practice_concept ON practice_items(concept);
```

Add a v9→v10 comment in `store._migrate`. The table is derived and may be
rebuilt; do not touch `puzzles`, `puzzle_attempts`, `positions`, or authored
repertoire notes.

## Required API

```python
@dataclass(frozen=True)
class Item:
    id: str
    concept: str
    label: str
    fen: str
    solution_uci: str | None
    solution_san: str | None
    source: str
    game_id: str | None
    ply: int | None
    due_at: float
    stability: float
    ease: float
    reps: int
    lapses: int
```

- `signature(row) -> tuple[float, ...]` — a normalised concept signature from
  `ply_concepts`: fuse_before, latent_before, intruders, shared_fuses,
  fuse_pressure, material/100, ply/40, plus one-hot phase. Missing values -> 0.
- `nearest(rows, target_row, k=5) -> list[tuple[float, sqlite3.Row]]` —
  Euclidean distance; return the nearest, including whether the row was a
  mistake+ (solved/failed contrast). Exclude the target itself.
- `build_items(db, account, *, limit_per_concept=20, now=None) -> int`:
  - Use diagnosed leak conditions (or accept a list of leaks); for each concept,
    select positions from `plies`/`game`/`ply_concepts` where the condition
    holds and the move was a mistake+ (the position **before** the mistake is
    the practice position; the solution is the engine best move).
  - Also include any `puzzles` rows with `source='tablebase'` if their themes
    overlap; do not duplicate.
  - Skip positions without a `best_uci`.
  - Stable id: `sha1(fen4 + "|" + solution_uci)[:16]`; `INSERT OR IGNORE`.
  - `due_at = now` for new items; `source`/`game_id`/`ply` populated.
  - Cap per concept to avoid a 10k-item queue.
- `due(db, now=None, limit=20) -> list[Item]` — ordered by `due_at`, then
  `lapses` descending, then id.
- `grade(db, item_id, grade, now=None) -> Item` — grade 0..3:
  - 0 again, 1 hard, 2 good, 3 easy.
  - `grade < 2`: `lapses += 1`, `reps = 0`, `stability = max(0.5, stability *
    0.5)`, interval = 1 day.
  - else: `reps += 1`; `ease = clamp(ease + 0.1 - (3 - grade) * 0.08, 1.3,
    2.8)`; interval = `1` if reps == 1, `3` if reps == 2, else
    `round(interval * ease)`; cap at 365 days.
  - Update `due_at`, `last_grade`, `stability` (use interval as a simple
    stability proxy) and persist. Document that this is SM-2-lite, not true
    FSRS; a later phase can swap in FSRS.
- `stats(db) -> dict` — counts by concept, due today, lapses, retention proxy.
- `main(argv=None)` — CLI:
  - `python -m trainer.practice --build --account cbub96326`
  - `python -m trainer.practice --due [--limit 20]`
  - `python -m trainer.practice --grade <id> <0-3>`
  - `--stats`

## Tests — `atomic/tests/test_practice.py`

Self-contained temp DB. At minimum:

1. Schema v10 exists; `practice_items` created.
2. `grade` scheduling: grade 0 resets reps and schedules +1 day; grade 2 on a
   new item schedules +1 day, then +3 days, then interval*ease; grade 3
   increases ease; clamp works.
3. `due` ordering and limit.
4. `build_items` is idempotent (same id, count unchanged) and caps per concept.
5. `nearest` returns the closest synthetic signature and excludes the target.
6. `stats` counts.
7. No crash with an empty DB.

Use a fixed `now` timestamp for determinism; do not depend on the wall clock.

## Real-data build

After tests pass, build a small queue (cap 10 per concept) from the real DB:

```powershell
python -m trainer.practice --build --account cbub96326
python -m trainer.practice --stats
```

Do not run FSF. Do not delete existing puzzle attempts. If the account is not
present, use the first account and say so.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_practice.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.practice; print('ok')"
```

## Completion note

Write `tools/overnight/done/07-practice.md` with files, commands, queue counts
by concept, scheduler notes, and any blockers.
