# Overnight phase 06 — minimal-pair counterfactuals

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/06-minimal.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §5 (counterfactual layer)
- `atomic/docs/explainability-phases.md` phase 06
- `atomic/trainer/explain.py` (phase 03), `atomic/trainer/concepts.py`,
  `atomic/trainer/analysis.py` (`evaluate_now`, `LiveEngines`),
  `atomic/trainer/winrate.py`
- `atomic/trainer/store.py`

## Goal

Create `atomic/trainer/minimal.py`: given a flagged move, find the **smallest
board edit** that flips the verdict. This is the counterfactual explanation:
“the mistake is not the move, it is the queen being on e2; on f1 it is safe.”

Do not run deep analysis. Use the cached position if available, or a small live
budget (default 50k nodes). Tests must use a fake evaluator and make no engine
calls.

## Required API

```python
@dataclass(frozen=True)
class Edit:
    kind: str          # "best_move" / "relocate" / "add" / "remove" / "turn"
    description: str  # human sentence
    fen: str
    move_uci: str | None
    edits: int        # 0 for best_move, 1 for a one-piece/one-square edit
    win_before: float
    win_after: float
    improvement: float
    concepts: dict

@dataclass(frozen=True)
class MinimalPair:
    game_id: str
    ply: int
    played_san: str
    best_san: str | None
    played_fen: str
    best: Edit | None
    alternatives: tuple[Edit, ...]
    threshold: float
    note: str
```

Functions:

- `generate_edits(board, played_move, best_move, perspective, *, max_edits=1)`
  - Always include `best_move` (0 edits) as the first candidate.
  - One-square relocations of:
    * the fused unit(s) on the mover's king ring,
    * the enemy attacker(s) whose capture explodes the king,
    * the mover's king,
    * the enemy king (to test shared-fuse/connected-kings alternatives),
    to empty squares only. Reject positions where `board.is_valid()` is false or
    the side to move has no king.
  - Add/remove a pawn or a blocker on the key squares (the fuse square, the
    attacker's line, the king ring). Keep the edit count at 1.
  - Optionally toggle the side to move, clearly labelled as a thought
    experiment, not a legal continuation.
  - Deduplicate by FEN.
- `evaluate_fen(db, fen, nodes=50_000) -> tuple[float, list]` — use
  `analysis.evaluate_now` if the FEN is not cached; otherwise read the cache.
  Return win% from the perspective of the side to move **in the original
  position** (flip as needed). Keep this function injectable.
- `find_minimal_pair(db, game_id, ply, *, evaluator=None, nodes=50_000,
  threshold=20.0, max_edits=1) -> MinimalPair`
  - Load `plies` for the played move and its best move.
  - Baseline: `winrate` of the played move (stored `win_after` or evaluator).
  - Evaluate candidates; compute `improvement = candidate_win - played_win`.
  - Keep candidates with `improvement >= threshold`; sort by
    `(edits, -improvement)`. `best` is the smallest edit that clears the
    threshold. If none, `best=None` and a note says so.
  - `alternatives` are the next few candidates (for UI).
  - `note` explains what the edit changes in concept terms, e.g. “moves the
    queen off the king ring; fuse 1 -> 0”.
- `main(argv=None)` — CLI:
  `python -m trainer.minimal <game-id> --ply 110 [--nodes 50000] [--json]`.
  Print the best edit and alternatives. Create no directories outside the repo.

## Tests — `atomic/tests/test_minimal.py`

Use a fake evaluator; **no FSF**. Suggested fake: a dict from FEN to a score,
or a function that returns +600 if the white queen is not adjacent to the white
king and -600 otherwise. Build the `fU9Ys1jg` position:

- FEN `8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1`
- played `b5b6`, best `e2f1`.

Assert:

1. `generate_edits` includes the best move and at least one one-square
   relocation of the queen.
2. `find_minimal_pair` returns `best.kind == "best_move"` (0 edits) when the
   fake evaluator scores Qf1 higher.
3. If you force the best move to be unavailable, a one-square relocation is
   returned and its `edits == 1`.
4. If the evaluator gives every candidate the same score, `best is None` and
   the note says no flip was found.
5. Deduplication: no duplicate FENs in `alternatives`.
6. The `asdict` output is JSON-serialisable.

Also test an illegal candidate is rejected (e.g. relocating the king into an
impossible position).

## Real-data smoke test

After tests pass, run the CLI on a real analysed game if available:

```powershell
python -m trainer.minimal fU9Ys1jg --ply 110 --nodes 20000
```

This is allowed to use the cache/live engine for a single position. Keep it
under ~60 seconds. If the game is not present, say so in the note.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_minimal.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.minimal; print('ok')"
```

## Completion note

Write `tools/overnight/done/06-minimal.md` with files, commands, the real or
synthetic minimal pair, and the caveat that a legal best move is always the
first counterfactual and the edit search is explanatory, not a proof.
