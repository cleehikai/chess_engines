# AtomicDB verdicts for the puzzle and trap corpora

This is the integration hook. It does not modify the trainer schema; it writes a FEN-keyed sidecar that a generator can consult to label trust.

## Puzzles

- positions checked: **744**
- present in the AtomicDB cache: **156**
- with a proven status: **28**
- AtomicDB best move equals the stored solution: **102**; differs: **54**

## Traps

- traps checked: **258**
- present in the AtomicDB cache: **237**
- with a proven status: **2**
- AtomicDB best move is one of the stored escapes: **178**; misses: **0**

> A disagreement is a question. AtomicDB is practical, not proven, and the repo's 4M-node confirming pass remains the judge for a puzzle.
