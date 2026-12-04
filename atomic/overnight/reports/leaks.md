# Atomic leak report

**733 games, 13,594 moves, 685 mistakes+ (5.0%), 435 blunders; 43,498 win% lost in total** (cached verdicts at 1,000,000 nodes).

## Top 8 leaks by attributable lost win%

Shares are exposure-weighted: a large share can simply mean the condition is common. The error rate is the per-move risk, and the FMEA table below adds severity.

| Leak | n | Error rate | Lost win% | Share | Avg loss | Example |
| --- | --- | --- | --- | --- | --- | --- |
| Quiet move, quiet refutation | 484 | 4.3% | 31536 | 72.5% | 41 | `1gedQTMw` ply 28 |
| Quiet move, quiet punishment | 325 | 2.9% | 22776 | 52.4% | 35 | `CBjLgWP9` ply 59 |
| Ahead (> +200 cp) | 127 | 3.7% | 9744 | 22.4% | 49 | `TPfc7G60` ply 47 |
| Latent fuse | 167 | 17.4% | 9510 | 21.9% | 45 | `1gedQTMw` ply 28 |
| You captured, a quiet move was best | 103 | 12.9% | 6617 | 15.2% | 42 | `iV0chsii` ply 61 |
| Behind (< -200 cp) | 64 | 3.7% | 5037 | 11.6% | 39 | `XHIsRbS9` ply 31 |
| Check | 79 | 12.0% | 4890 | 11.2% | 48 | `XHIsRbS9` ply 31 |
| You played quiet, a capture was best | 81 | 15.6% | 4306 | 9.9% | 37 | `rJgVwJjk` ply 41 |

## FMEA: occurrence x severity x miss rate

| Item | Occurrence | Severity (win%) | Detectability | RPN |
| --- | --- | --- | --- | --- |
| Move added a fuse the best move avoided | 45 | 63.9 | 37.5% | 1797 |
| Latent fuse | 167 | 44.8 | 82.6% | 1300 |
| Immediate king blast | 39 | 61.5 | 47.3% | 1264 |
| Quiet move, quiet refutation | 484 | 41.5 | 95.7% | 867 |
| You captured, a quiet move was best | 103 | 42.3 | 87.1% | 561 |
| You played quiet, a capture was best | 81 | 37.3 | 84.4% | 471 |
| Check | 79 | 47.7 | 88.0% | 450 |
| Material win | 55 | 37.1 | 80.2% | 403 |
| Quiet move, quiet punishment | 325 | 35.4 | 97.1% | 335 |
| Ahead (> +200 cp) | 127 | 49.5 | 96.3% | 231 |
| King ring had a fuse | 66 | 50.7 | 93.6% | 216 |
| Behind (< -200 cp) | 64 | 38.7 | 96.3% | 92 |
| Castled on this move | 19 | 43.4 | 91.7% | 68 |
| Unknown mechanism | 15 | 56.9 | 96.3% | 32 |
| Mate threat | 5 | 37.7 | 84.8% | 29 |
| Capture, capture refutation | 17 | 47.0 | 98.4% | 13 |

Detectability is a proxy for how often the condition is handled (`100 * (1 - mistakes+ / moves`), not a puzzle solve rate. RPN uses its complement, the miss rate.

## By phase

| Phase | Moves | Mistakes+ | Error rate | Lost win% | Share |
| --- | --- | --- | --- | --- | --- |
| Opening | 5576 | 279 | 5.0% | 16723 | 38.4% |
| Middlegame | 6990 | 374 | 5.4% | 24936 | 57.3% |
| Endgame | 1028 | 32 | 3.1% | 1839 | 4.2% |

## By game speed

| Speed | Moves | Mistakes+ | Error rate | Lost win% | Share |
| --- | --- | --- | --- | --- | --- |
| Bullet | 2981 | 177 | 5.9% | 11398 | 26.2% |
| Blitz | 10514 | 501 | 4.8% | 31702 | 72.9% |
| Rapid | 95 | 7 | 7.4% | 398 | 0.9% |
| Classical | 4 | 0 | 0.0% | 0 | 0.0% |

## By opponent rating

| Rating | Moves | Mistakes+ | Error rate | Lost win% | Share |
| --- | --- | --- | --- | --- | --- |
| <1000 | 145 | 13 | 9.0% | 806 | 1.9% |
| 1000-1299 | 609 | 35 | 5.7% | 2244 | 5.2% |
| 1300-1599 | 2072 | 121 | 5.8% | 7166 | 16.5% |
| 1600-1899 | 8521 | 414 | 4.9% | 26165 | 60.2% |
| 1900-2199 | 2049 | 97 | 4.7% | 6640 | 15.3% |
| 2200+ | 198 | 5 | 2.5% | 476 | 1.1% |

## Tilt: mistakes+ after a previous mistake or blunder

| Window | Moves | Mistakes+ | Error rate |
| --- | --- | --- | --- |
| baseline | 13594 | 685 | 5.0% |
| after a mistake+ | 569 | 91 | 16.0% |
| after a blunder | 329 | 51 | 15.5% |

## What is not measured

- Engine verdicts are opinions at a node budget, not truth; a deeper search can relabel any move here.
- Games against Lichess AI are excluded by default; losing to a bot is not a habit worth drilling.
- No clock data is stored, so tilt is inferred from the move sequence, not from time pressure.
- Castling, speed and rating buckets are correlational: the position may already have been worse for reasons this report cannot see.
- Leak shares overlap because one move can carry several conditions; only the phase, speed and rating profiles partition the moves.
- FMEA detectability is a proxy for handling rate from stored judgements, not a puzzle solve rate.
- Multiple comparisons across many small buckets: treat single-digit n as a hypothesis, not an effect size.

