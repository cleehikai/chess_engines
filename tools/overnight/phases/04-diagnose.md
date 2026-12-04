# Overnight phase 04 — diagnose the leaks

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/04-diagnose.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §6–§7
- `atomic/docs/explainability-phases.md` phase 04
- `atomic/trainer/review.py` (`my_plies`, `phase_table`, clustering style)
- `atomic/trainer/explain.py` (mechanism classification; reuse it if possible)
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`,
  `atomic/trainer/winrate.py`
- `atomic/trainer/cli.py` (command style)

## Goal

Create `atomic/trainer/diagnose.py`: turn 13k judged moves into a ranked,
measured list of **leaks**. The unit is attributable lost win%, not frequency.
Also produce an FMEA-style table, phase/speed/rating profiles, and a tilt
measure. Write a human-readable report.

## Required API

```python
@dataclass(frozen=True)
class Leak:
    key: str                  # e.g. "mechanism:immediate_king_blast"
    label: str
    n: int                    # mistakes+ matching
    moves: int                # all my moves matching the condition
    error_rate: float         # mistakes+ / moves, percent
    lost: float               # sum of loss
    share: float              # lost / total lost, percent
    avg_loss: float
    example: tuple[str, int] | None   # (game_id, ply)
    mechanism: str | None
    patch: str
```

Functions:

- `load_rows(db, account=None, include_ai=False) -> list[sqlite3.Row]`
  Join `plies`, `games`, and `ply_concepts`. Only the account's moves. Keep
  games with `source='ai'` out by default (same rule as `review.my_plies`).
- `mechanism_of(row) -> str` — reuse `explain`'s classifier if it can run from
  stored data; otherwise implement the same priority order in one place:
  `immediate_king_blast`, `material_win`, `latent_fuse`, `mate_threat`,
  `check`, `quiet_other`, `unknown`.
- `attributable_loss(rows) -> dict[str, Leak]` — at least these groupings:
  - by mechanism,
  - by `phase`,
  - by `fuse_before > 0`,
  - by `d_fuse_units > 0` (played minus best),
  - by `castled` (SAN `O-O`/`O-O-O`),
  - by capture-choice: played capture/best quiet, best capture/played quiet,
    quiet-quiet, capture-capture,
  - by material status: behind (< -200 cp), level, ahead (> +200 cp).
  `share` is `lost / total lost * 100`; shares may overlap across groupings.
- `fmea(rows) -> list[dict]` — for each concept/mechanism:
  - occurrence: number of affected moves,
  - severity: mean loss among mistakes+ matching,
  - detectability: `100 * (1 - mistakes_plus / moves_with_concept)`; document
    that this is a proxy for "how often you handle it", not a puzzle solve
    rate,
  - RPN: occurrence × severity × detectability (or a documented normalisation).
  Sort by RPN descending.
- `phase_profile(rows) -> list[dict]`, `speed_profile(rows)`,
  `rating_profile(rows)` — n, error rate, lost share.
- `tilt(rows) -> dict` — baseline mistake+ rate; rate after a previous
  mistake+; rate after a previous blunder; n for each. Group by game and ply.
- `leak_report(rows, top=8) -> str` — Markdown with:
  1. headline (games/moves/mistakes+/total lost win%),
  2. top leaks table (label, n, error rate, lost share, avg loss, example),
  3. FMEA table,
  4. phase/speed/rating tables,
  5. tilt,
  6. "what is not measured" caveats.
- `main(argv=None)` — CLI:
  `python -m trainer.diagnose --account cbub96326 --out atomic/overnight/reports/leaks.md`
  Also `--json` and `--top N`. Create the reports directory.

## Tests — `atomic/tests/test_diagnose.py`

Self-contained temp DB with synthetic rows. At minimum:

1. Build 10 moves: 2 immediate-king-blast blunders with loss 60, 3 quiet
   mistakes with loss 20, 5 ok. Insert games/plies/ply_concepts.
2. `attributable_loss` returns the blast mechanism with the right `n`, `lost`,
   and `share` (blast share = 120 / 180, etc.).
3. `fmea` sorts the high-severity/high-occurrence concept first.
4. `tilt`: after a synthetic mistake, the next move's error rate is higher than
   baseline; assert the numbers are computed from the sequence, not globally.
5. `leak_report` contains the headline, a table, and the caveat sentence.
6. No crash when `ply_concepts` is empty: fall back to `plies` only and label
   mechanisms `unknown`; the report says concepts were not available.

Use `store.connect(temp_path)` so the schema migration is exercised.

## Real-data report

The harness has backed up the DB. After tests pass, run:

```powershell
python -m trainer.diagnose --account cbub96326 --out atomic/overnight/reports/leaks.md
```

Do not run FSF. Do not modify `positions`. If the account is not present, use
the first account in `games` and say so in the note.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_diagnose.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.diagnose; print('ok')"
```

## Completion note

Write `tools/overnight/done/04-diagnose.md` with files, commands, the top 5
leaks from the real report (or synthetic if no data), and caveats.
