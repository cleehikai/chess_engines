# Phase 03 — explain a move

Status: complete. `atomic/trainer/explain.py` implements the §5.2 contract on
stored analysis only; no engine calls.

## Files

- `atomic/trainer/explain.py` (new)
  - `MoveExplanation` frozen dataclass (all required fields plus
    `concepts`/`mechanisms`).
  - `explain_ply(db, game_id, ply, *, nodes=None)` — loads the ply; uses the
    cached `ply_concepts` row or recomputes it with
    `concepts.concept_record`; takes the refutation from the next ply's
    `best_uci`/`best_san`; classifies the mechanism; builds claim, evidence,
    contrast, counterfactual, principle, prevalence, patch, confidence.
  - `render(explanation, width=88)` — the human-readable contract (no board).
  - `main(argv=None)` — `python -m trainer.explain <game-id> --ply N [--json]`.
- `atomic/tests/test_explain.py` (new, 8 tests)
  - synthetic `fU9Ys1jg`-shaped `test-fuse` game (fuse blow-up);
  - no-refutation fixture (unknown + warning + low confidence);
  - JSON round-trip of `asdict`;
  - default evidence is "engine opinion, not tablebase";
  - recomputation when `ply_concepts` is deleted (medium confidence);
  - `material_win` and `check` fixtures exercising the priority order;
  - clear `KeyError` for a missing ply.

## Commands run

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_explain.py -q        # 8 passed
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.explain; print('ok')"  # ok
python -m pytest atomic/tests -q                        # 206 passed
python -m trainer.explain fU9Ys1jg --ply 110
python -m trainer.explain fU9Ys1jg --ply 110 --json     # valid JSON
```

## Rendered example (real game, `fU9Ys1jg` ply 110)

```
fU9Ys1jg  ply 110  56.b6??
You played 56.b6??.  Engine: Qf1.
Loss: 58.7 win%.

Why: 56.b6 loses 58.7 win% because it lets Qxe2# capture a unit on your king ring and
     explode your king.

Refutation: Qxe2# (e3e2).
Contrast: played vs best: fuse value 1018 vs 0 (played worse, +1018); latent fuse 11 vs
  1 (played worse, +10).
Counterfactual: Qf1 moves a unit off the king ring; fuse 1 -> 0
Evidence: engine verdict: blunder; 1,000,000 nodes; win% 58.7 -> 0.0; refutation from
  the next ply's cached best move; engine opinion, not tablebase.
Principle: A friendly unit on your king ring that the opponent can capture is a fuse,
  not a shield.
Prevalence: 39 of 690 mistakes+ (5.7%) carry this mechanism, and they are 8.4% of your
  lost win%.
Patch: If I am about to play a quiet move, scan the eight squares around my king for
  capturable units before I move.
Confidence: high
```

The fixture renders the same shape with `b6`, `Qf1`, `Qxe2`, `fuse` and the loss,
which the tests assert.

## Mechanism classification notes

Priority is implemented literally in this order, and documented in the module
docstring:

1. `immediate_king_blast` — refutation capture whose `explosion_squares`
   contains the mover's king (`fU9Ys1jg`: ...Qxe2 explodes Kd2).
2. `material_win` — refutation capture with `concepts.blast_see >= +300`.
3. `mate_threat` — a standing king-exploding capture after the refutation
   (non-check position), where the refutation did not itself create the fuse.
4. `latent_fuse` — the refutation increased the mover's king-ring fuse count,
   in particular a quiet move that lights a fuse.
5. `check` — the refutation gives check.
6. `quiet_other` — residual: a quiet move, or a capture below the material
   threshold, with no other effect.
7. `unknown` — no stored/legal refutation (last ply of a game, missing data).

Judgement call: steps 3 and 4 are split explicitly. A literal standing-fuse
test would make `latent_fuse` unreachable, because a newly lit quiet fuse is
also a standing capture. `mate_threat` therefore means a threat the refutation
merely leaves in place; `latent_fuse` means the refutation itself raised the
ring count. This is stated in the module docstring.

Other honesty rules:

- `immediate_king_blast` and `material_win` never fire on a malformed FEN or an
  illegal refutation; the result is `unknown` with a reason in
  `mechanisms.reason`.
- Concepts come from `ply_concepts` when present, otherwise from
  `concepts.concept_record` (pure Python, no FSF). Recomputation yields
  `confidence == "medium"`.
- `confidence == "high"` requires a stored refutation, a cached concept row,
  a stored best vector, and a node budget at least as large as the cached
  search depth. A missing refutation is always `low`.
- Evidence says "engine opinion, not tablebase" unless `puzzles.tb_category`
  proves the position exact; the claim itself never says "tablebase".
- Prevalence is a simple indexed query over the account's mistakes+ with the
  next ply's cached best move as the refutation, classified by the same
  function. An empty table reports "not measured", not zero.
- `counterfactual` is the engine best move plus its fuse/material effect. The
  docstring marks it as the phase 06 minimal-pair extension point.

## Blockers

None. `fU9Ys1jg` is present in `data/trainer.sqlite`, so the real example above
is from the analysed corpus (not the synthetic fixture).
