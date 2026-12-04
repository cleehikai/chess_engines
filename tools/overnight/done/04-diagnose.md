# 04-diagnose — attributable loss + FMEA

## Files

- `atomic/trainer/diagnose.py` — `Leak`, `load_rows`, `mechanism_of`,
  `attributable_loss`, `fmea`, `phase_profile`, `speed_profile`,
  `rating_profile`, `tilt`, `leak_report`, `main`.
- `atomic/tests/test_diagnose.py` — 6 tests on a temp store opened with
  `store.connect`, including the empty-`ply_concepts` fallback.
- `atomic/overnight/reports/leaks.md` — report from the real cache.
- `tools/overnight/done/04-diagnose.md` — this note.

## Commands

```powershell
python -m pytest atomic/tests/test_diagnose.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.diagnose; print('ok')"
python -m trainer.diagnose --account cbub96326 --out atomic/overnight/reports/leaks.md
```

Both checks pass (6 tests). The real run used the cached 1M-node verdicts and
did not call FSF or touch `positions`.

## Real report headline

733 games, 13,594 moves, 685 mistakes+ (5.0%), 435 blunders, 43,498 win% lost.
Games with `source='ai'` are excluded, matching `review.my_plies`; the 9 AI
games account for the difference from the pilot's 742 / 13,703.

## Top 5 leaks by attributable lost win%

| Leak | n | Error rate | Lost win% | Share | Avg loss |
|---|---|---|---|---|---|
| Quiet move, quiet refutation | 484 | 4.3% | 31,536 | 72.5% | 41 |
| Quiet move, quiet punishment | 325 | 2.9% | 22,776 | 52.4% | 35 |
| Ahead (> +200 cp) | 127 | 3.7% | 9,744 | 22.4% | 49 |
| Latent fuse | 167 | 17.4% | 9,510 | 21.9% | 45 |
| You captured, a quiet move was best | 103 | 12.9% | 6,617 | 15.2% | 42 |

FMEA top three: fuse delta vs best (occurrence 45, severity 63.9, RPN 1,797),
latent fuse (167 / 44.8 / 1,300), immediate king blast (39 / 61.5 / 1,264).
The rare high-precision triggers (fuse created, immediate blast) lead the
risk ranking; the common quiet-move buckets dominate raw lost share.

Tilt: baseline 5.0% mistakes+; after a mistake+ 16.0% (n=569); after a blunder
15.5% (n=329). Both are sequence-inferred, not clock measurements.

## Caveats

- Engine verdicts are opinions at a node budget, not truth.
- AI games are excluded by default.
- No clock data is stored; tilt is inferred from the move sequence.
- Castling, speed and rating buckets are correlational.
- Leak shares overlap; only the phase/speed/rating profiles partition moves.
- FMEA detectability is a handling-rate proxy, not a puzzle solve rate.
- Baseline/complement buckets (`castled:no`, `fuse_before:none`,
  `material:level`, phase) are kept in `attributable_loss` but omitted from the
  report's top-leak and FMEA tables: they cover almost every move and would
  otherwise head any table ranked by raw lost win%.
