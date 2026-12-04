# Phase 06 — minimal-pair counterfactuals

Status: complete. No commits, no data deleted.

## Files

- `atomic/trainer/minimal.py` — `Edit`, `MinimalPair`, `generate_edits`,
  `evaluate_fen`, `find_minimal_pair`, `is_usable`, `render`, `main`.
- `atomic/tests/test_minimal.py` — 8 tests, all with a fake evaluator; no FSF.

## What it does

Given a judged ply, the module emits unevaluated counterfactual candidates in
this order:

1. the legal engine best move (0 edits, always first);
2. one-square relocations to empty squares of the fused friendly units, the
   enemy attackers, the mover's king and the enemy king (distance-ordered,
   capped at 24 destinations per source for cost);
3. adding a friendly pawn blocker or removing a non-king unit on a key square
   (fuse square, attacker line, king ring);
4. a clearly labelled side-to-move toggle (thought experiment, not a legal
   continuation).

Candidates are deduplicated by FEN and filtered by `is_usable`, which requires
`AtomicBoard.is_valid()` **and** a king for the side to move. The king check
matters: an atomic king-explosion position reports `is_valid() == True` with
`status() == 0` even though the side to move has no king.

`find_minimal_pair` uses the stored `win_after` as the baseline, evaluates
candidates with the injected evaluator (default `evaluate_fen`, cached-first via
`analysis.cached_lines` / `analysis.evaluate_now`), keeps improvements at or
above the threshold, and sorts by `(edits, -improvement)`. `best` is the
smallest edit that clears the threshold; up to five alternatives follow. The
note names the edit and the fuse-count change. `evaluate_fen` returns win% for
the original mover and flips the side-to-move score when the candidate's turn
has changed. The CLI closes `analysis.LIVE` so the non-daemon engine threads do
not hang interpreter shutdown.

## Commands

```powershell
python -m pytest atomic/tests/test_minimal.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.minimal; print('ok')"
$env:PYTHONPATH='atomic'; python -m trainer.minimal fU9Ys1jg --ply 110 --nodes 20000
$env:PYTHONPATH='atomic'; python -m pytest atomic/tests -q
```

Results: `8 passed in 0.85s`; import `ok`; full suite `227 passed in 14.75s`.

## Synthetic minimal pair (tests)

FEN `8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1`, played `b5b6`, engine `e2f1`.

With the fake evaluator (100 when White's queen is off White's king ring, else
0), `find_minimal_pair` returns `best.kind == "best_move"`, `edits == 0`,
`improvement == +100.0`, note `fuse 1 -> 0`. With the best move removed from the
store, a one-square queen relocation is returned with `edits == 1`. A constant
evaluator returns `best is None` and the note `no flip found ...`. Illegal and
kingless FENs are rejected.

## Real-data smoke test

`python -m trainer.minimal fU9Ys1jg --ply 110 --nodes 20000` (about 2 s, cache +
small live budget, single position):

- played `b6`, engine best `Qf1`, baseline win 0.0%.
- best counterfactual: `best_move` (0 edits), win 0.0 -> 63.1 (+63.1), note
  `the engine's move Qf1 is the smallest counterfactual (fuse 1 -> 0)`.
- alternatives: one-edit king relocations at +100.0 at this shallow budget.

The 100% alternatives are a warning about the 20k budget, not a claim: the
search is explanatory and the numbers are engine opinion.

## Caveat

A legal engine best move is always the first counterfactual and always has zero
edits, so whenever it clears the threshold it is returned as `best` by
construction. The one-edit search explains *why* that move works (here: the
queen leaves the king ring, fuse 1 -> 0); it is not a proof that no other
explanation exists, and the relocation set is distance-ordered and capped rather
than exhaustive. Tests make no engine calls; the only live searches were the
single-position real-data smoke run above.
