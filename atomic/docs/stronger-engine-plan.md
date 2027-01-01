# Building a stronger atomic engine: research and plan

2027-01-01. Everything marked *measured* was run on this machine; *published*
means the project's own test server or release notes; *estimate* means neither.

## 1. The target is not the engine this project uses

`docs/research-notes.md` calls Fairy-Stockfish 14 + `atomic-2cf13ff256cc.nnue`
the state of the art. That is out of date. Two engines passed it in 2026:

| Engine | What it is | Latest |
|---|---|---|
| [Atomic-Stockfish](https://github.com/Belzedar94/Atomic-Stockfish) | C++, modern Stockfish specialised to atomic, atomic-tuned search | main, 30 Dec 2026 |
| [Varifish](https://github.com/aiorla/varifish) | Rust port of Stockfish, trains the strongest atomic net | 0.10.0, 29 Dec 2026 |

Published steps, 1 thread:

| Step | Long time control | Short |
|---|---|---|
| Fairy-Stockfish (Sep 2025) + official net -> Atomic-Stockfish 1.0 | +87 +-32 (30+0.3) | +157 +-32 (10+0.1) |
| 1.0 -> Nov 2026 main ([531](https://belzedar.duckdns.org/test/531/), [532](https://belzedar.duckdns.org/test/532/)) | +58 +-3 (40+0.4) | +87 +-3 (8+0.08) |
| Nov main -> Varifish 0.9 net ([536](https://belzedar.duckdns.org/test/536/), [538](https://belzedar.duckdns.org/test/538/)) | +54 +-10 | +87 +-12 |

Adding these gives **very roughly +200 Elo at long time controls** over the
Fairy-Stockfish line. Sums of separate matches are not exact, the first row
used endgame tables, and our copy (version 14) is older than the one tested.
With the same net, Atomic-Stockfish and Varifish 0.9 are about equal
(-3.4 +-3.4, [537](https://belzedar.duckdns.org/test/537/)). Varifish 0.10 has a
newer net again; its authors report it is stronger but give no number.

There is also a dedicated atomic proof solver
([provari](https://github.com/aiorla/provari)) and five-piece distance-to-win
tables ([varibases](https://github.com/aiorla/varibases)).

## 2. What does the engine get wrong without deep analysis? (measured)

`py -3.13 -m lab.horizon depth`: 400 positions, one per game, from October 2026
Lichess games with both players 1900+. Fairy-Stockfish 14, judged by its own
600,000-node search. Win% uses this project's human conversion curve.

| Nodes | Same move | Mean loss, win% | Moves losing 10+ win% |
|---|---|---|---|
| 4,000 | 61% | 2.60 [1.93, 3.38] | 7.8% (31) |
| 16,000 | 70% | 1.19 [0.87, 1.56] | 4.0% (16) |
| 64,000 | 78% | 0.70 [0.48, 0.95] | 1.8% (7) |

1. **The weakness is concentrated.** The worst 5% of positions carry 56-70% of
   all the loss. The engine is not vaguely weak; it is badly wrong in few places.
2. **The missed moves are quiet.** 27 of 31 serious misses at 4k, 13 of 16 at
   16k, and 7 of 7 at 64k had a non-capture as the best move.
3. **They are mostly not missed forced wins.** At 64k only 1 of the 7 involved a
   forced result. Bolting a mate solver onto the engine is the obvious idea, and
   this says it would fix little of what goes wrong in ordinary play.

`py -3.13 -m lab.horizon blast`: 3,000 positions, depth-1 score against a
60,000-node search.

4. **Forced results dominate evaluation error.** The 11% of positions that turn
   out to be forced carry 57% of the squared error.
5. **Error size depends on quiet blast threats**, that is, quiet moves that
   would newly attack a piece next to the enemy king:

   | Opponent's quiet blast threats | n | RMS error, win% | Bias |
   |---|---|---|---|
   | 0 | 1590 | 10.5 | 0.0 +-0.5 |
   | 1-2 | 989 | 12.1 | +0.6 +-0.8 |
   | 3-5 | 305 | 15.5 | -2.9 +-1.7 |
   | 6+ | 64 | 16.7 | -7.3 +-3.7 |

6. Blast relations remove only **4.6% [2.5, 6.5]** of the leftover error out of
   sample (linear model). Real, but small.

**Not yet repeated on the champions.** Varifish 0.10 and Atomic-Stockfish run
here, but the comparison was stopped to move machines. So far: a 16-game warm-up
against Fairy-Stockfish (+10 =5 -1, far too few to quote an Elo), and the score
scale: one Varifish centipawn is worth 1.58 [1.53, 1.63] Fairy-Stockfish ones, so
raw scores must never be compared. `py -3.13 -m lab.baseline` runs all of it.

**Limits.** This is the older engine with a net that has no threat inputs; the
champions must be measured before money is spent. An engine judged by its own
deeper search cannot reveal what it never sees. Seven cases is a small sample.

## 3. Gaps in the current champions (read from source)

- **Threat inputs do not know where the king is.** `threat_index` takes the
  attacker, victim, squares and a left/right mirror only. "This capture is next
  to the king" must be pieced together in the small later layers.
- **Varifish's search is almost untuned for atomic.** Its source says every
  constant except the futility scale is standard chess's.
- **Safety margins are one fixed scale.** Pruning is switched off under a direct
  blast check, but does not react to a *quiet* threat of one. Finding 5 says the
  evaluation is about 1.5x less reliable exactly there.
- **Atomic-Stockfish's constants were tuned for the previous net.**

## 4. Ideas, in the order to try them

| # | Idea | Borrowed from | Evidence | Needs GPU |
|---|---|---|---|---|
| 1 | Prune less where evaluation is unreliable | risk-sensitive decisions, error-predicting nets | findings 2, 5 | no |
| 2 | Retune the search for the new net | standard SPSA practice | +9.9 LTC from block 1 | no |
| 3 | Train on the positions it gets wrong | regret-guided self-play | finding 1 | yes |
| 4 | Labels from proofs, not opinions | label noise, curriculum learning | finding 4 | yes |
| 5 | King-zone threat inputs | feature design | finding 6, weak | yes |

**1. Volatility-aware pruning (start here; the most novel).** Engines prune when
the static score beats a margin, which is only safe if the score is reliable.
Scale the futility margin and late-move reductions by the predicted error:
first by the count of quiet blast threats, later by a second net output trained
to predict |deep - static|. Precedent: the crude on/off version, no futility
under a blast check, gained +9.7 STC and +12.1 LTC. Warning: the same guard
applied to late-move pruning was heading negative when stopped.
*Drop it if* three variants fail STC.

**2. Retune.** Least original, most dependable. Earlier blocks gave +10.9 then
+3.5 then +2.3 STC, the last failing to pass LTC, so returns fall quickly until
the net changes. It just did. Cost: about 250,000 games per block.

**3. Regret-guided data.** Start self-play from positions where shallow and deep
search disagree. [RGSC (ICLR 2026)](https://arxiv.org/abs/2602.20809) reports
+77 and +89 Elo over two AlphaZero baselines in 9x9 Go, Othello and Hex; those
are small nets on small games, so do not expect that size here.
Atomic-Stockfish has already built and archived a "match-mining" harness, so
read that first. Keep normal positions in the mix: a net trained only on
tactics misjudges quiet play.
*Drop it if* the new net fails STC against one trained on the same number of
ordinary positions. That control is the experiment.

**4. Proof labels.** Use provari and the tables to replace estimated scores with
proven results in training data. provari's net already learned from its own
proof searches in order to *solve*; using proofs to train the *playing* net
appears untried in what is public.

**5. King-zone threats.** A few thousand inputs: capture square x position in the
enemy king's ring. Atomic-Stockfish's larger version of this (V3) never beat its
champion, and an encouraging +106 figure was not reproduced. Ours would be
smaller and added to a net that already has threats. Expect little.

**Rejected:** AlphaZero from scratch (the Chalmers attempt reached 1729); a new
engine from scratch (years of search tuning to recover); a mate solver running
beside the search (finding 3).

## 5. Hardware

For the RTX 5070 laptop, see `HANDOFF.md`. This section is the original machine.

This laptop: i7-1355U (2 fast + 8 slow cores), 64 GB RAM, no NVIDIA GPU.

| Job | Where | Cost |
|---|---|---|
| Ideas 1, 2: code and first tests | laptop | roughly 1,000 STC games/hour at 6 at once (*estimate*) |
| Confirm +10 to +15 Elo | laptop | 2,500-4,000 games, 3-4 h |
| Confirm +3 to +5 Elo | many-core rental or shared server | 10,000-25,000 games |
| One SPSA block | same | 250,000 games, about 10 days on the laptop |
| Train a net | rented RTX 4090, about $0.45/h median | $10-20 per full run (*estimate*) |
| Training data | rented CPU | the real cost: 1B positions is over a week on the laptop (*estimate*) |

The GPU is for training only; these engines play on the CPU. It is the cheap
part. Data and testing are the expensive part. The training estimate assumes
1.5M positions/s, between the
[published 3080 Ti and 5090 figures](https://github.com/SH11235/tatara) for a
similar size of net, and 80B positions seen.

**Lichess is the wrong benchmark.** Bot ratings mix hardware, time controls and
opponents, and take thousands of games to settle. The right test is a direct
match against both champions on equal hardware from the same opening book with
colours swapped, at 8+0.08 then 40+0.4, stopped by SPRT. Use Lichess as a
showcase afterwards.

## 6. Plan

1. Run `py -3.13 -m lab.baseline` (see `HANDOFF.md`).
   *If the findings vanish on the champions, re-rank section 4.*
2. Fork Atomic-Stockfish and load Varifish's 0.10 net. Confirm the starting
   strength.
3. Idea 1 on the laptop. No spending.
4. Only if that passes: rent compute for 2, then 3 with its control.
5. Claim "strongest" only after beating the *then-current* release of both
   engines at 40+0.4.

**Odds.** Beating today's releases by 10-30 Elo is realistic. Staying ahead is
harder: two active developers improved this by 50+ Elo in December alone.
Offering passing patches to them may be worth more than a rival fork, and their
test server already has the machines.

**Licence.** Both engines and their nets are GPL-3. A derived engine must be
published under the same licence, with source and credit.
