# Overnight phase 01 — concepts core

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify `tools/overnight/manifest.json`,
`tools/overnight/runner.py`, or this prompt to make the check pass. Do not weaken
tests. If blocked, write `tools/overnight/done/01-concepts.blocked.md` with the
blocker and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` (§2–§3 especially)
- `atomic/docs/explainability-phases.md` (phase 01)
- `atomic/lab/rules.py`
- `atomic/lab/methods.py` (`ATOMIC_PIECE_VALUES`)
- `atomic/trainer/themes.py` (style for atomic-native detectors)
- `atomic/tests/test_rules.py` (test style)

## Goal

Create `atomic/trainer/concepts.py`: a pure-Python, dependency-free (stdlib +
`python-chess` only) concept extractor for atomic chess. This is the foundation
for every later explanation. It must be correct on en passant, pawn immunity,
connected kings, and shared fuses.

## Required API

Use a frozen dataclass and plain functions. Scores may be ints/floats; document
units.

```python
@dataclass(frozen=True)
class ConceptVector:
    fuse_units: int
    fuse_pawns: int
    fuse_pieces: int
    fuse_value: float          # centipawns, using ATOMIC_PIECE_VALUES
    latent_fuses: int          # enemy quiet moves that create a fuse
    intruders: int             # enemy units on my king ring
    ring_empty: int            # empty squares on my king ring (0..8)
    shared_fuses: int          # my units on both kings' rings
    fuse_pressure: int         # enemy ring units I can capture
    blast_see: float           # best explosion-SEE gain available to me
    material: float            # my material minus opponent, centipawns
    activity: int              # legal captures + checks available to me
    pawn_structure: int        # simple atomic pawn score (see below)
    king_distance: int         # Chebyshev distance between kings; 0 if adjacent
    phase: str                 # opening / middlegame / endgame
```

Functions:

- `king_ring(board, color) -> chess.SquareSet`
- `fuse_moves(board, color) -> list[chess.Move]` — enemy legal captures whose
  explosion contains `color`'s king. Use `lab.rules.explosion_squares`.
- `fuses(board, color) -> list[int]` — the captured/victim squares of those
  moves that lie on `color`'s king ring; for ordinary captures that is
  `move.to_square`; for en passant use the pawn's square (the blast centre is
  still the landing square, so test the king with `explosion_squares`).
- `latent_fuses(board, color) -> list[chess.Move]` — enemy **quiet** moves
  (non-captures, non-checks may be included; document) such that after the move
  there is at least one enemy legal capture whose explosion contains
  `color`'s king. This is a one-ply threat scan; do not recurse.
- `intruders(board, color) -> list[int]` — enemy units on `color`'s king ring.
- `shared_fuses(board, color) -> list[int]` — `color`'s units on both kings'
  rings.
- `fuse_pressure(board, color) -> int` — `len(fuses(board, not color))`.
- `blast_see(board, move) -> float` — material swing for the mover in
  centipawns, including every destroyed piece; `+100000` if the move explodes
  the enemy king, `-100000` if it explodes the mover's king. Use
  `ATOMIC_PIECE_VALUES`.
- `material(board, color) -> float` — `color`'s material minus opponent's.
- `activity(board, color) -> int` — legal captures plus legal checks.
- `pawn_structure(board, color) -> int` — start simple and document: passed
  pawns bonus, doubled/isolated penalty, and a penalty for pawns on the king
  ring (they are fuses, not shields). Keep the scale small (centipawns, roughly
  ±100) and test it.
- `king_distance(board, color) -> int` — Chebyshev distance; 0 if adjacent or
  either king missing.
- `phase(board, ply=None) -> str` — reuse `themes.phase_of` if convenient.
- `concept_vector(board, ply=None) -> ConceptVector`.

Convenience:

- `concept_dict(board, ply=None) -> dict` for JSON/CLI.
- `if __name__ == "__main__":` a small CLI:
  `python -m trainer.concepts "<fen>"` prints a JSON object.
  Support `--ply N`.

## Tests — `atomic/tests/test_concepts.py`

Use `pytest`, `chess.variant.AtomicBoard`, and explicit FENs. At minimum:

1. **Nxf7 mate.** Position before `3.Nxf7#` in `1.Nf3 f6 2.Ne5 d6` (build by
   pushing UCI moves). Assert `fuse_moves` includes `e5f7`, `fuses` is non-empty,
   and `blast_see` for `e5f7` is a king-kill.
2. **Bxd2 mate.** White Ke1, Pd2; Black Bb4, Ke8; White to move. Assert `fuses`
   includes d2 and `fuse_moves` includes `b4d2`.
3. **Connected kings / shared fuse.** Kings adjacent, one friendly unit on both
   rings (e.g. a white pawn between them); assert `shared_fuses` includes it and
   `fuses` is empty (capturing it would explode both kings).
4. **Pawn immunity.** A capture whose blast is adjacent to a pawn does not
   destroy the pawn; assert via `blast_see` that the pawn is not counted.
5. **En passant.** Build a legal ep FEN; assert `fuse_moves`/`blast_see` use the
   landing square and that a king adjacent to the landing square is in the
   blast.
6. **No captures.** A quiet position; assert `activity` captures are zero and
   `blast_see` for a non-capture is zero.
7. **Intruder invulnerability.** Enemy unit on my king ring; assert it is counted
   as an intruder and that my legal captures of it are absent (or that
   `fuse_moves` for me is empty).
8. **King distance.** Adjacent kings -> 0; otherwise Chebyshev.

Also add a test that `concept_vector` is JSON-serialisable and that
`concept_dict` keys match the dataclass fields.

## Acceptance check

The harness will run:

```powershell
python -m pytest atomic/tests/test_concepts.py -q
```

and then:

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts; print('ok')"
```

Make both pass. Also run the CLI yourself on one FEN and paste the output into
the completion note.

## Completion note

Write `tools/overnight/done/01-concepts.md` with:

- files added/changed,
- the exact commands you ran and their result,
- one example `concept_dict` output,
- any judgement calls (e.g. how `latent_fuses` treats checks),
- blockers, if any.

Do not claim success unless the tests pass.
