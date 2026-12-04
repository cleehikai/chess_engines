# Phase 07 — case retrieval and practice queue

Status: complete. All phase checks pass; no blockers.

## Files

- Added `atomic/trainer/practice.py`
  - `Item`, `signature`, `nearest`
  - `build_items`, `due`, `grade`, `stats`
  - CLI: `--build`, `--due`, `--grade <id> <0-3>`, `--stats`
- Added `atomic/tests/test_practice.py` (11 tests, fixed `now`)
- Updated `atomic/trainer/store.py`
  - `SCHEMA_VERSION` 9 -> 10
  - `practice_items` table plus `practice_due` and `practice_concept` indexes
  - v9 -> v10 migration note in `store._migrate`
- Updated `atomic/tests/test_concepts_store.py` schema assertions from 9 to 10.

## Commands run

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_practice.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.practice; print('ok')"
python -m pytest atomic/tests -q
python -m trainer.practice --build --account cbub96326
python -m trainer.practice --stats
python -m trainer.practice --due --limit 2
```

Results:

- Phase tests: `11 passed`
- Import smoke: `ok`
- Full atomic suite: `238 passed`
- Real build: 154 items, `cbub96326` was present
- Second real build: `built 0 new items` (idempotent)
- Real DB schema moved from v9 to v10

## Real queue by concept (cap 10 per concept)

| Concept | Items |
|---|---:|
| capture:best_capture_played_quiet | 10 |
| capture:capture_capture | 10 |
| capture:played_capture_best_quiet | 10 |
| capture:quiet_quiet | 10 |
| castled:yes | 10 |
| d_fuse:positive | 10 |
| fuse_before:positive | 10 |
| material:ahead | 10 |
| material:behind | 10 |
| mechanism:check | 10 |
| mechanism:immediate_king_blast | 10 |
| mechanism:latent_fuse | 10 |
| mechanism:mate_threat | 4 |
| mechanism:material_win | 10 |
| mechanism:quiet_other | 10 |
| mechanism:unknown | 10 |
| **Total** | **154** |

Due now: 154. Lapses: 0. Retention proxy: 0.0 (no reviews yet).

## Scheduler notes

`grade` is SM-2-lite, not FSRS:

- grade 0/1: `lapses += 1`, `reps = 0`, `stability = max(0.5, stability * 0.5)`, interval 1 day.
- grade 2/3: `reps += 1`, `ease = clamp(ease + 0.1 - (3 - grade) * 0.08, 1.3, 2.8)`,
  interval 1 day at `reps == 1`, 3 days at `reps == 2`, then
  `round(stability * ease)`, capped at 365 days.
- `stability` stores the interval in days as a simple proxy.
- `due` filters `due_at <= now`, then orders `due_at`, `lapses DESC`, `id`.
- All scheduling uses a caller-supplied `now` for deterministic tests.

## Retrieval and build notes

- `signature` is fuse_before, latent_before, intruders, shared_fuses,
  fuse_pressure, material/100, ply/40 and one-hot phase; missing values are 0.
- `nearest` uses Euclidean distance, returns the rows themselves (so the
  mistake+/solved contrast is visible through `loss`), and excludes the target
  by `(game_id, ply)` identity or object identity.
- Item ids are `sha1(fen4 + "|" + solution_uci)[:16]`, so rebuilding is
  idempotent and preserves scheduler state via `INSERT OR IGNORE`.
- Because the id covers only position + answer, one position belongs to one
  concept. Build assigns the narrowest matching leak first (`d_fuse`,
  `fuse_before`, `capture`, `material`, `mechanism`, `castled`, `phase`) and
  falls through to the next condition when that concept is capped.
- Tablebase puzzles are included when their themes overlap a diagnosed concept;
  on the real build the per-concept caps were already filled by own games, so
  the queue is currently all `own_game`.

## Blockers

None. No FSF analysis was run, no puzzle attempts were deleted, and no git
state was changed.
