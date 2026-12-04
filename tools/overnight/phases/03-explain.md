# Overnight phase 03 — explain a move

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/03-explain.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §5 (the explanation contract and the
  `fU9Ys1jg` example)
- `atomic/docs/explainability-phases.md` phase 03
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`,
  `atomic/trainer/analysis.py`, `atomic/trainer/winrate.py`
- `atomic/trainer/cli.py` (CLI style)

## Goal

Create `atomic/trainer/explain.py`, implementing the explanation contract for
one played move. It must be honest: every claim comes from stored analysis or
computed concepts, and it must abstain when the evidence is missing.

## Required API

```python
@dataclass(frozen=True)
class MoveExplanation:
    game_id: str
    ply: int
    san: str
    best_san: str | None
    loss: float
    judgement: str
    mechanism: str          # immediate_king_blast / material_win / latent_fuse /
                            # mate_threat / check / quiet_other / unknown
    ref_san: str | None
    ref_uci: str | None
    claim: str
    evidence: str
    contrast: str
    counterfactual: str | None
    principle: str
    prevalence: str
    patch: str
    confidence: str
    concepts: dict          # before/played/best/delta
    mechanisms: dict        # diagnostic details, e.g. ref blast, fuse delta
```

Functions:

- `explain_ply(db, game_id, ply, *, nodes=None) -> MoveExplanation`
  - Load the `plies` row. If missing, raise a clear `KeyError`.
  - Load the `ply_concepts` row if present; otherwise recompute concepts from
    the FEN/uci/best_uci (import `concepts`; do not re-run FSF).
  - Load the next ply's `best_uci`/`best_san` in the same game if present; that
    is the refutation.
  - Classify the mechanism in this priority order (document the order):
    1. `immediate_king_blast` — refutation is a capture whose explosion
       contains the mover's king.
    2. `material_win` — refutation is a capture with explosion SEE ≥ +300 cp.
    3. `mate_threat` — after the refutation, the opponent has at least one
       legal capture that would explode the mover's king on their next turn.
    4. `latent_fuse` — after the refutation, the mover's king-ring fuse count
       is higher than before the refutation.
    5. `check` — refutation gives check.
    6. `quiet_other` — a quiet move that does none of the above.
    7. `unknown` — no refutation available.
  - `claim`: one sentence with the win% loss and the mechanism, e.g.
    "56.b6 loses 58.7 win% because it leaves a king-ring fuse."
  - `evidence`: engine verdict, node count, whether the refutation came from
    the next ply's cached best move, and whether the position is tablebase-exact
    (if you can tell; otherwise say "engine opinion, not tablebase").
  - `contrast`: compare played vs best; name the top two concept deltas. Use a
    fixed normalisation (fuse_units 1.0, material 100.0, activity 1.0,
    king_distance 1.0) and say which direction is worse.
  - `counterfactual`: for now, the engine best move and its effect ("Qf1 moves
    the queen off the king ring; fuse 1 -> 0"). A full minimal-pair search is
    phase 06; leave a clear extension point.
  - `principle`: map the mechanism to one atomic principle, e.g.
    "A friendly unit on your king ring that the opponent can capture is a fuse,
    not a shield."
  - `prevalence`: query the account's mistakes+ for the same mechanism and
    report count and share of lost win% (or "not measured" if the table is
    empty). Keep the SQL simple and indexed by `game_id`/`ply`.
  - `patch`: one actionable if-then cue, e.g. "If I am about to play a quiet
    move, scan the eight squares around my king for capturable units."
  - `confidence`: `high` only if the refutation and concept rows exist and the
    node count is ≥ the stored depth; `medium` if concepts were recomputed;
    `low` if no refutation. Never claim high without evidence.
- `render(explanation, *, width=88) -> str` — the human-readable contract,
  in the style of the `fU9Ys1jg` example. Include the board? No; the UI renders
  the board. Include the best/refutation SANs and the concept numbers.
- `main(argv=None)` — CLI:
  `python -m trainer.explain <game-id> --ply 110 [--json]`.
  Print the rendered text by default; `--json` prints `asdict`.
- Add a `@classmethod from_row` or equivalent if useful; keep it simple.

## Tests — `atomic/tests/test_explain.py`

Self-contained, no engine calls. Create a temporary DB with
`store.connect(path)` and insert a synthetic game matching the `fU9Ys1jg`
shape:

- Game id `test-fuse`, account `test`, my_color `white`, moves `b6`.
- Ply 0: FEN `8/8/8/1P6/5p2/4q1P1/3KQ3/2k5 w - - 0 1`, mover white,
  uci `b5b6`, san `b6`, best_uci `e2f1`, best_san `Qf1`, judgement `blunder`,
  loss 58.7, nodes 1_000_000.
- Ply 1: FEN `8/8/1P6/8/5p2/4q1P1/3KQ3/2k5 b - - 0 1`, mover black,
  uci `e3e2`, san `Qxe2#`, best_uci `e3e2`, best_san `Qxe2#`, judgement `ok`.
- Run `backfill_ply_concepts` or insert a `ply_concepts` row manually if phase
  02 is present. If not, `explain_ply` must recompute.

Assert:

1. `mechanism == "immediate_king_blast"`.
2. `ref_san == "Qxe2#"`.
3. The rendered text contains `b6`, `Qf1`, `Qxe2`, `fuse`, and the loss.
4. `confidence` is not `high` when the refutation is missing; make a second
   fixture without ply 1 and assert `mechanism == "unknown"` and a warning.
5. `asdict` is JSON-serialisable.
6. No claim says "tablebase" unless a tablebase flag is present; use the phrase
   "engine opinion" by default.

Also add a test for `material_win` or `check` classification with a simple
synthetic refutation, so the priority order is exercised.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_explain.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.explain; print('ok')"
```

Then run the CLI on a real analysed game if available, e.g.:

```powershell
python -m trainer.explain fU9Ys1jg --ply 110
```

Paste the rendered output into the completion note. If the real game is not in
the DB, use the synthetic fixture and say so.

## Completion note

Write `tools/overnight/done/03-explain.md` with files, commands, the rendered
example, mechanism classification notes, and any blockers.
