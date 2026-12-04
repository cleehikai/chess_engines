# 05-mining - subgroup and sequence mining

## Files

- `atomic/trainer/mining.py` - `Rule`, `SequenceRule`, `row_conditions`,
  `event_labels`, `mine_subgroups`, `mine_sequences`, `render_report`, `main`.
  Pure Python + stdlib; reads only the cached `plies` / `ply_concepts` rows
  through `diagnose.load_rows`. No engine, no new dependency.
- `atomic/tests/test_mining.py` - 7 tests on synthetic rows: planted subgroup,
  train-only `overfit?`, a rule that holds in both splits, planted sequence,
  empty input, determinism, report shape.
- `atomic/overnight/reports/mining.md` - report from the real cache.
- `tools/overnight/done/05-mining.md` - this note.

## Commands

```powershell
python -m pytest atomic/tests/test_mining.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.mining; print('ok')"
$env:PYTHONPATH='atomic'
python -m trainer.mining --account cbub96326 --out atomic/overnight/reports/mining.md
```

Both checks pass (7 tests; full `atomic/tests` also passes, 219 tests). The
real run took ~2 s on the cached 1M-node verdicts; it did not run FSF and did
not touch `positions`.

## Method

- **Subgroups**: closed vocabulary of phase, ply band, `fuse_before>0`,
  `d_fuse>0`, `latent_before>0`, `intruders>0`, `my_captures>=2`, material
  band (+/-200 cp), castling, adjacent kings, speed (bullet/blitz/
  correspondence) and opponent band. Deterministic beam search (width 40, up
  to 3 conditions). `my_captures` is cumulative in the game, including the
  current move, because that is the only capture count derivable from the
  store without another engine pass.
- **Sequences**: multi-label per-move events (`quiet`/`capture`/`check`,
  `fuse+`/`fuse-`, `material+`/`material-`, `castle`, `king`, `intruder+`).
  Error windows are the up-to-four moves before a mistake+; controls are full
  four-move windows that contain no mistake, so an error cannot be counted on
  both sides. Patterns of 2-4 labels; support >= 20, lift >= 1.3.
- **Held-out**: games sorted by `created_at`; the newest 20% (146 games,
  2,823 moves) are test. A rule with zero test moves is `overfit?`; 1-9 test
  moves is `low n` (undecidable); with >= 10 test moves the same thresholds
  are applied and failure is `yes`.

## Real report headline

733 games, 13,594 moves, 685 mistakes+ (5.0% base error rate), 43,498 win%
lost. The 9 AI games are excluded, matching `review.my_plies`.

## Top 5 subgroup rules

| Conditions | Support | Confidence | Lift | Test (n / rate / lift) | Verdict |
|---|---|---|---|---|---|
| d_fuse>0 AND latent>0 AND opening | 24 | 87.5% | 17.36 | 5 / 80.0% / 18.07 | low n |
| d_fuse>0 AND opening | 24 | 87.5% | 17.36 | 5 / 80.0% / 18.07 | low n |
| d_fuse>0 AND material level | 36 | 77.8% | 15.44 | 9 / 77.8% / 17.57 | low n |
| d_fuse>0 AND latent>0 AND material level | 34 | 76.5% | 15.18 | 9 / 77.8% / 17.57 | low n |
| d_fuse>0 AND material level AND opening | 22 | 86.4% | 17.14 | 5 / 80.0% / 18.07 | low n |

The single strongest *validated* rule is `d_fuse>0` alone: support 72, 62.5%
confidence, lift 12.40, and 11 test moves at 72.7% / lift 16.42 (`no`
overfit). The narrower top rules are consistent but underpowered on the small
test split, which is why they read `low n`, not `no`.

## Top 5 sequences

| Pattern | Support | Confidence | Lift | Test (n / rate / lift) | Verdict |
|---|---|---|---|---|---|
| quiet → material+ → castle | 34 | 29.4% | 4.02 | 0 / 0.0% / 0.00 | overfit? |
| material+ → castle | 47 | 23.4% | 3.20 | 1 / 0.0% / 0.00 | low n |
| quiet → castle → fuse- | 29 | 24.1% | 3.30 | 8 / 25.0% / 3.89 | low n |
| check → quiet → fuse- | 32 | 21.9% | 2.99 | 7 / 28.6% / 4.45 | low n |
| fuse- → quiet → fuse- | 91 | 16.5% | 2.25 | 19 / 26.3% / 4.10 | no |

`fuse- → quiet → fuse-` is the cleanest sequence result: it reproduces on 19
held-out windows at more than four times the held-out base rate. The
`quiet → material+ → castle` pattern is a train-only artifact and is labelled
`overfit?` rather than sold.

## Overfit and interpretation caveats

- **Association, not causation.** A rule describes what preceded or co-occurred
  with a mistake+, validated on held-out games; it does not show the condition
  caused the error. The engine verdict is an opinion at 1M nodes.
- **The test split is small.** 2,823 moves is enough to reject a train-only
  pattern but not to certify a 20-move rule. Hence the explicit `low n`
  verdict instead of a binary pass.
- **Multiple comparisons.** Many conjunctions and patterns were scored; a lift
  near 1.3 can be noise. Prefer the rules with real held-out support.
- **Coarse conditions by design.** Exact FEN and SAN are deliberately excluded
  because they do not generalise. `my_captures` is cumulative, not a count of
  captures available in the position.
- **No causality, no clock, no opponent moves in sequence windows.** Windows
  describe your moves only; the opponent's replies and time pressure are not
  in the store.
