# Phase 01 — concepts core

Status: complete. Tests and import smoke pass.

## Files added

- `atomic/trainer/concepts.py` — frozen `ConceptVector`, the fuse calculus, explosion SEE, material/activity/pawn/phase helpers, `concept_dict`, and `python -m trainer.concepts`.
- `atomic/tests/test_concepts.py` — 16 tests on explicit atomic positions.
- `tools/overnight/done/01-concepts.md` — this note.

No existing files were changed.

## Commands and results

Run from `C:\Users\caleb\chess`:

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_concepts.py -q
```

Result: `16 passed in 0.29s`

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts; print('ok')"
```

Result: `ok`

Also ran the neighbouring rule suite as a regression check:

```powershell
$env:PYTHONPATH='atomic'
python -m pytest atomic/tests/test_rules.py -q
```

Result: `33 passed in 2.89s`

## CLI example

Command:

```powershell
$env:PYTHONPATH='atomic'
python -m trainer.concepts "4k3/8/8/8/1b6/8/3P4/4K3 w - - 0 1" --ply 10
```

Output:

```json
{
  "activity": 0,
  "blast_see": 0.0,
  "fuse_pawns": 1,
  "fuse_pieces": 0,
  "fuse_pressure": 0,
  "fuse_units": 1,
  "fuse_value": 100.0,
  "intruders": 0,
  "king_distance": 7,
  "latent_fuses": 7,
  "material": -152.0,
  "pawn_structure": -5,
  "phase": "endgame",
  "ring_empty": 4,
  "shared_fuses": 0
}
```

This is the Bxd2 test position (`White Ke1, Pd2; Black Bb4, Ke8`): White's d2 pawn is a live fuse for Black's `Bxd2`.

## Judgement calls

- **Nxf7 test line.** The prompt says the position before `3.Nxf7#` comes from `1.Nf3 f6 2.Ne5 d6`. Pushing those exact UCI moves leaves f7 empty (`...f6` vacates it), so `e5f7` is a quiet knight move, not a capture, and no fuse exists. The test instead uses `1.Nf3 Nc6 2.Ne5 d6`, which keeps the f7 pawn and makes `e5f7` the capture/blast the test is about. This is documented in the test itself.
- **`latent_fuses` and checks.** It scans every enemy non-capture, including checks and quiet promotions; only captures are excluded. It is exactly one ply (no recursion) and returns the enemy moves that leave at least one immediate king-exploding capture.
- **`fuses` uniqueness.** It returns unique, sorted victim squares. Two enemy captures can share a victim square; counting it twice would overstate `fuse_units`/`fuse_value`.
- **En passant.** `fuse_moves` always tests the king with `explosion_squares` (the landing square is the blast centre). `fuses` reports the captured pawn's square (`to_square - 8` for a White mover, `+ 8` for Black), as the prompt specifies.
- **`blast_see` mover and king order.** The mover is the colour of the piece on `move.from_square`, so the query also works for the side not to move (needed for Black's `Bxd2` in a White-to-move FEN). The capturing piece always dies and is subtracted explicitly. If a move somehow explodes both kings, `-100_000` (own-king loss) takes precedence; legal atomic moves cannot do this. Enemy-king explosion is `+100_000`.
- **`ring_empty`.** Counts empty squares among the king's actual neighbours, so a corner king has at most 3 empty ring squares even though the field's overall possible range is 0..8.
- **`activity`.** Counts legal captures plus legal checks, with a move that is both counted once.
- **`blast_see` in `concept_vector`.** It is the maximum over legal captures, defaulting to `0.0` when there are no captures. If captures exist, the best (possibly negative) value is reported.
- **Pawn structure scale.** Passed pawn `+20`; isolated pawn `-10`; each extra pawn on a file `-10`; friendly pawn on the king ring `-15`. Documented in the module and tested for passed, ring, doubled and isolated cases.
- **`phase`.** Delegates to `trainer.themes.phase_of`, as suggested, and therefore follows its rule: endgame at <= 8 occupied squares, opening only when `ply` is supplied and <= 16.

## Blockers

None. The only issue was the prompt's Nxf7 line leaving f7 empty; resolved by using a valid setup and documenting it above.
