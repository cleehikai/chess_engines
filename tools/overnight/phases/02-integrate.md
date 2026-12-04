# Overnight phase 02 — integrate concepts into analysis and store

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/02-integrate.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §2–§5
- `atomic/docs/explainability-phases.md` phase 02
- `atomic/trainer/concepts.py` (from phase 01)
- `atomic/trainer/store.py` (schema, `SCHEMA_VERSION`, `_SCHEMA`, `_migrate`)
- `atomic/trainer/analysis.py` (`Judged`, `judge_game`, `write_plies`)
- `atomic/tests/test_trainer.py` (store/test style)

## Goal

Make every judged ply carry its atomic concept vector, so later phases can
explain and diagnose without re-deriving concepts. Compute during analysis and
backfill the existing corpus. Pure Python, no engine calls.

## Required changes

### 1. `concepts.py` perspective support

Add an optional `perspective: chess.Color | None = None` to
`concept_vector(board, ply=None, perspective=None)`. Default is
`board.turn`. Use it for positions after a move, where the side to move has
flipped but the vector must stay from the mover's point of view. Also add:

```python
def after_concepts(board, move, ply=None, perspective=None) -> ConceptVector
```

which copies, pushes, and returns the vector for `perspective` (default: the
mover before the push). Keep the rest of the API stable.

### 2. Store schema v9

In `atomic/trainer/store.py`:

- Bump `SCHEMA_VERSION` to `9`.
- Add to `_SCHEMA`:

```sql
CREATE TABLE IF NOT EXISTS ply_concepts (
    game_id        TEXT NOT NULL,
    ply            INTEGER NOT NULL,
    fuse_before    INTEGER NOT NULL,
    fuse_after     INTEGER NOT NULL,
    fuse_best      INTEGER,
    latent_before  INTEGER NOT NULL,
    latent_after   INTEGER NOT NULL,
    intruders      INTEGER NOT NULL,
    shared_fuses   INTEGER NOT NULL,
    fuse_pressure  INTEGER NOT NULL,
    blast_see_played REAL,
    blast_see_best   REAL,
    material_before  REAL,
    material_after   REAL,
    material_best    REAL,
    ref_uci          TEXT,
    ref_type         TEXT NOT NULL,   -- capture / check / quiet / unknown
    concepts_json    TEXT NOT NULL,   -- full before/after/best vectors + deltas
    PRIMARY KEY (game_id, ply),
    FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ply_concepts_game ON ply_concepts(game_id);
```

- Add a v8→v9 comment in `_migrate`. The table is derived and may be rebuilt;
  `positions` must never be touched.
- Add `def write_ply_concepts(db, game_id, records)` and
  `def cached_ply_concepts(db, game_id, ply)` (or equivalent) near the other
  store helpers. Use `INSERT OR REPLACE` and one transaction.

### 3. Compute in `analysis.judge_game` / `write_plies`

- For each judged ply, reconstruct the board from `fen`, the played move from
  `uci`, and the engine best move from `best_uci`.
- Record:
  - `fuse_before`, `latent_before`, `intruders`, `shared_fuses`,
    `fuse_pressure`, `material_before` from the before position;
  - `fuse_after`, `latent_after`, `material_after` after the played move;
  - `fuse_best`, `material_best` after the best move;
  - `blast_see_played` (played move) and `blast_see_best`;
  - the refutation: the next ply's `best_uci` (the opponent's engine-best
    reply), and `ref_type` in `capture / check / quiet / unknown`;
  - `concepts_json`: a JSON object with `before`, `played`, `best`, and
    `delta` (played minus best) dictionaries.
- Do not change the existing `plies` columns or judgement semantics.
- Compute only when the needed data is present; never crash a whole analysis
  because one position is malformed. Record `unknown` and continue.

### 4. Idempotent backfill

Add `def backfill_ply_concepts(db, limit=None) -> int`:

- Iterate `plies` ordered by `game_id, ply`.
- Reconstruct each board from `fen`; use the stored `uci`, `best_uci`, and the
  next ply's `best_uci` from the **same game**.
- Compute and `INSERT OR REPLACE` the `ply_concepts` row.
- Do not re-run FSF. Do not delete `plies` or `positions`.
- Return the number of rows written. `limit` is for tests/smoke runs.
- Add `python -m trainer.concepts --backfill [--limit N]` and print progress
  every 1,000 rows.

### 5. Tests — `atomic/tests/test_concepts_store.py`

Use a temporary SQLite DB and the real `store.connect(path)` (or an in-memory
connection with the schema). At minimum:

1. `store.SCHEMA_VERSION == 9` and `ply_concepts` exists after `connect`.
2. Insert a tiny game and two plies; run backfill; assert a row with the right
   `fuse_before/after/best`, `ref_type`, and valid `concepts_json`.
3. Run backfill twice; assert the row count is unchanged and no duplicate error.
4. Assert `positions` is untouched by the migration/backfill (insert a row,
   run backfill, assert it is still there).
5. A malformed/illegal `uci` row does not abort the whole backfill; it is
   skipped or marked `unknown`.

Use a real atomic position (e.g. the `fU9Ys1jg` shape or the Nxf7 mate) so the
fuse numbers are meaningful.

## Real-data backfill

The harness has backed up `atomic/data/trainer.sqlite`. After the tests pass,
run:

```powershell
python -m trainer.concepts --backfill
```

Then verify:

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); from trainer import store; db=store.connect(); print(db.execute('select count(*) from ply_concepts').fetchone()[0])"
```

Do not run FSF. Do not delete or rebuild `plies`/`positions`. If the backfill
fails, restore nothing yourself; the harness will restore the backup. Write the
failure in the completion note.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_concepts_store.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts, trainer.store; print('ok')"
```

## Completion note

Write `tools/overnight/done/02-integrate.md` with files changed, commands,
row counts before/after, test results, and any judgement calls (especially how
`ref_type` is defined and how en passant is handled).
