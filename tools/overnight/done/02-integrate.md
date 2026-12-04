# Phase 02 — integrate concepts into analysis and store

Status: complete.

## Files changed

- `atomic/trainer/concepts.py`
  - `concept_vector(board, ply=None, perspective=None)`; `perspective` defaults to
    `board.turn`. Capture activity / best blast now use a side-to-move copy for
    the requested perspective.
  - `concept_dict(board, ply=None, perspective=None)`.
  - `after_concepts(board, move, ply=None, perspective=None)`: copies, pushes,
    and returns the mover's vector (mover = side to move before the push).
  - `refutation_type(board_after, ref_uci)` and `REF_TYPES`.
  - `concept_record(fen, uci, best_uci, ref_uci, ply)`: pure-Python row builder.
  - `backfill_ply_concepts(db, limit=None)`: idempotent `INSERT OR REPLACE`
    upsert over `plies`, using `LEAD(best_uci)` per game for the refutation.
  - CLI: `python -m trainer.concepts --backfill [--limit N]`, plus the existing
    FEN mode; progress every 1,000 plies.
- `atomic/trainer/store.py`
  - `SCHEMA_VERSION = 9`.
  - Added `ply_concepts` table and `ply_concepts_game` index to `_SCHEMA`.
  - v8→v9 migration comment (derived, rebuildable, never touches `positions`).
  - `write_ply_concepts(db, game_id, records)` (one transaction, `INSERT OR
    REPLACE`) and `cached_ply_concepts(db, game_id, ply)`.
- `atomic/trainer/analysis.py`
  - `Judged.concepts` optional field.
  - `judge_game` reconstructs before/played/best via `concepts.concept_record`,
    with the refutation taken from the next ply's stored best move; failures are
    caught per ply.
  - `write_plies` deletes stale derived concept rows and upserts the new ones;
    `plies` columns and judgement semantics are unchanged.
- `atomic/tests/test_concepts_store.py` (new, 7 tests).

## Concept record semantics

- `fuse_before`, `latent_before`, `intruders`, `shared_fuses`, `fuse_pressure`,
  `material_before`: from the before position, mover POV.
- `fuse_after`, `latent_after`, `material_after`: after the played move, mover POV.
- `fuse_best`, `material_best`: after the engine's best move, mover POV.
- `blast_see_played` / `blast_see_best`: explosion SEE of the played / best move
  on the before board.
- `ref_uci`: the next ply's `best_uci` in the **same game** (the opponent's
  engine-best reply after the played move). Last ply of a game → NULL.
- `ref_type`:
  - `capture` — the reply is a capture (en passant counts as a capture);
  - `check` — a non-capture reply that gives check after being pushed;
  - `quiet` — neither capture nor check;
  - `unknown` — no refutation stored, or its UCI is absent/illegal in the after
    position. Also the fallback for a malformed FEN/played move, which is
    skipped by the backfill rather than aborting the corpus.
- `concepts_json`: JSON `{before, played, best, delta}`, where `delta` is
  played minus best over all numeric concept fields (not `phase`).

Malformed rows: `concept_record` returns `None` when the FEN or played move is
unusable; the backfill skips that row and continues. `analysis.judge_game`
also wraps the call so one bad position cannot fail a game.

En passant: `fuses`/`blast_see` already use `explosion_squares` and the
en-passant victim square, so a pawn captured en passant is recorded as a fuse
and the blast is centred on the landing square. `refutation_type` treats en
passant as `capture`, since `AtomicBoard.is_capture` is true for it.

## Commands run

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_concepts.py -q          # 16 passed
python -m pytest atomic/tests/test_concepts_store.py -q    # 7 passed
python -m pytest atomic/tests/test_trainer.py -q           # 67 passed
python -m pytest atomic/tests -q                           # 198 passed
python -m trainer.concepts --backfill --limit 500          # smoke, ~26s
python -m trainer.concepts --backfill                      # full corpus
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts, trainer.store; print('ok')"  # ok
```

## Corpus before / after

| Item | Before | After |
|---|---|---|
| schema version | 8 | 9 |
| `plies` | 27,360 | 27,360 (untouched) |
| `positions` | 37,119 | 37,119 (untouched) |
| `ply_concepts` | absent | 27,360 |

Backfill result: `ply_concepts: wrote 27360 rows` (every stored ply parsed and
written; no engine calls).

Refutation type distribution in the real corpus:
`quiet 21,948`, `capture 2,931`, `check 1,739`, `unknown 742`. The 742
`unknown` rows are exactly the last ply of each of the 742 analysed games,
where no next-ply refutation exists by definition.

Sanity check of the research example: `fU9Ys1jg` ply 110 now stores
`fuse_before=1`, `fuse_after=1`, `fuse_best=0`, `latent_before=11`,
`ref_uci=e3e2`, `ref_type=capture`, matching the documented Qxe2 refutation and
Qf1 defusion.

## Judgement calls

- `limit` in `backfill_ply_concepts` caps plies *processed* (the useful smoke
  semantics); the return value is rows actually written.
- `concepts_json` stores the full before/played/best vectors so later phases can
  read richer fields without recomputation; `delta` is played-minus-best.
- The last ply of a game has `ref_uci` NULL and `ref_type='unknown'`. That is
  honest: there is no next stored ply to name as the refutation.
- Backfill writes per game in one transaction each, so an interrupted full run
  keeps completed games and is safe to rerun; `INSERT OR REPLACE` makes reruns
  idempotent.
