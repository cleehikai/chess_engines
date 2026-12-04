# Atomic subgroup and sequence mining

**733 games, 13,594 moves, 685 mistakes+ (5.0% base error rate); 43,498 win% lost in total** (cached verdicts at 1,000,000 nodes).

Held-out validation: the 146 most recent games (2,823 moves) are the test set; the rest are train. A rule with no test moves is labelled `overfit?`; below 10 test moves the verdict is `low n`; otherwise it is `yes` when the same thresholds fail on test.

## Subgroup rules (top 15)

| Conditions | Support | Confidence | Lift | Train (n / rate / lift) | Test (n / rate / lift) | Lost share | Example | Overfit? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| move added a fuse the best move avoided AND latent fuse already existed AND phase is opening | 24 | 87.5% | 17.36 | 19 / 89.5% / 17.21 | 5 / 80.0% / 18.07 | 2.7% | `TkT6EtIN` ply 15 | low n |
| move added a fuse the best move avoided AND phase is opening | 24 | 87.5% | 17.36 | 19 / 89.5% / 17.21 | 5 / 80.0% / 18.07 | 2.7% | `TkT6EtIN` ply 15 | low n |
| move added a fuse the best move avoided AND material level | 36 | 77.8% | 15.44 | 27 / 77.8% / 14.96 | 9 / 77.8% / 17.57 | 3.8% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND latent fuse already existed AND material level | 34 | 76.5% | 15.18 | 25 / 76.0% / 14.62 | 9 / 77.8% / 17.57 | 3.5% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND material level AND phase is opening | 22 | 86.4% | 17.14 | 17 / 88.2% / 16.97 | 5 / 80.0% / 18.07 | 2.5% | `TkT6EtIN` ply 15 | low n |
| move added a fuse the best move avoided AND king ring already had a fuse AND material level | 24 | 83.3% | 16.54 | 16 / 81.2% / 15.63 | 8 / 87.5% / 19.76 | 2.7% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided | 72 | 62.5% | 12.40 | 61 / 60.7% / 11.67 | 11 / 72.7% / 16.42 | 6.9% | `rJgVwJjk` ply 41 | no |
| move added a fuse the best move avoided AND king ring already had a fuse | 47 | 66.0% | 13.09 | 38 / 60.5% / 11.64 | 9 / 88.9% / 20.07 | 4.8% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND king ring already had a fuse AND latent fuse already existed | 47 | 66.0% | 13.09 | 38 / 60.5% / 11.64 | 9 / 88.9% / 20.07 | 4.8% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND latent fuse already existed | 68 | 60.3% | 11.97 | 57 / 57.9% / 11.14 | 11 / 72.7% / 16.42 | 6.2% | `g4shyXp2` ply 31 | no |
| move added a fuse the best move avoided AND material level AND speed is blitz | 22 | 77.3% | 15.33 | 14 / 78.6% / 15.11 | 8 / 75.0% / 16.94 | 2.2% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND speed is bullet | 26 | 73.1% | 14.50 | 24 / 75.0% / 14.43 | 2 / 50.0% / 11.29 | 3.2% | `TkT6EtIN` ply 15 | low n |
| move added a fuse the best move avoided AND latent fuse already existed AND speed is bullet | 24 | 70.8% | 14.06 | 22 / 72.7% / 13.99 | 2 / 50.0% / 11.29 | 2.8% | `TkT6EtIN` ply 15 | low n |
| move added a fuse the best move avoided AND material level AND opponent 1700-1999 | 25 | 68.0% | 13.49 | 20 / 70.0% / 13.46 | 5 / 60.0% / 13.55 | 2.4% | `g4shyXp2` ply 31 | low n |
| move added a fuse the best move avoided AND opponent 1700-1999 | 43 | 58.1% | 11.54 | 37 / 56.8% / 10.92 | 6 / 66.7% / 15.06 | 3.9% | `rJgVwJjk` ply 41 | low n |

## Sequence rules (top 15)

| Pattern | Support | Confidence | Lift | Train (n / rate / lift) | Test (n / rate / lift) | Overfit? |
| --- | --- | --- | --- | --- | --- | --- |
| quiet → material+ → castle | 34 | 29.4% | 4.02 | 34 / 29.4% / 3.89 | 0 / 0.0% / 0.00 | yes |
| material+ → castle | 47 | 23.4% | 3.20 | 46 / 23.9% / 3.16 | 1 / 0.0% / 0.00 | low n |
| quiet → castle → fuse- | 29 | 24.1% | 3.30 | 21 / 23.8% / 3.15 | 8 / 25.0% / 3.89 | low n |
| check → quiet → fuse- | 32 | 21.9% | 2.99 | 25 / 20.0% / 2.65 | 7 / 28.6% / 4.45 | low n |
| fuse- → quiet → fuse- | 91 | 16.5% | 2.25 | 72 / 13.9% / 1.84 | 19 / 26.3% / 4.10 | no |
| king → quiet → quiet → capture | 32 | 18.8% | 2.56 | 26 / 23.1% / 3.05 | 6 / 0.0% / 0.00 | low n |
| king → fuse- | 92 | 14.1% | 1.93 | 66 / 16.7% / 2.21 | 26 / 7.7% / 1.20 | yes |
| quiet → capture → fuse- | 241 | 11.6% | 1.59 | 192 / 8.3% / 1.10 | 49 / 24.5% / 3.81 | no |
| fuse- → quiet → fuse- → quiet | 42 | 16.7% | 2.28 | 33 / 15.2% / 2.00 | 9 / 22.2% / 3.46 | low n |
| quiet → quiet → capture → fuse- | 114 | 13.2% | 1.80 | 89 / 7.9% / 1.04 | 25 / 32.0% / 4.98 | no |
| quiet → capture → castle | 78 | 14.1% | 1.93 | 68 / 16.2% / 2.14 | 10 / 0.0% / 0.00 | yes |
| fuse- → capture → capture | 20 | 20.0% | 2.73 | 14 / 7.1% / 0.95 | 6 / 50.0% / 7.78 | low n |
| quiet → fuse- → quiet → fuse- | 36 | 16.7% | 2.28 | 28 / 10.7% / 1.42 | 8 / 37.5% / 5.84 | low n |
| quiet → quiet → capture → castle | 37 | 16.2% | 2.21 | 33 / 18.2% / 2.41 | 4 / 0.0% / 0.00 | low n |
| castle → fuse- | 64 | 14.1% | 1.92 | 51 / 13.7% / 1.82 | 13 / 15.4% / 2.40 | no |

## Most common kept pattern per token

| Token | Most common pattern | Support | Lift |
| --- | --- | --- | --- |
| fuse- | quiet → capture → fuse- | 241 | 1.59 |
| material+ | fuse- → material+ | 163 | 1.34 |
| material- | quiet → material- → fuse- | 30 | 1.82 |
| castle | capture → castle | 125 | 1.31 |
| king | quiet → capture → king | 134 | 1.33 |
| capture | quiet → capture → fuse- | 241 | 1.59 |
| check | fuse- → check → quiet | 96 | 1.42 |
| quiet | quiet → capture → fuse- | 241 | 1.59 |

## How to read this

- **Support** is the number of moves (subgroups) or windows (sequences) matching the rule.
- **Confidence** is the mistake+ rate inside the rule; **base rate** is the mistake+ rate over the whole sample. **Lift** is confidence divided by the base rate of its own split.
- **Train / test** repeat the same three numbers on the older 80% and the most recent 20% of games. A rule with no test moves is marked `overfit?` because it only exists in train; `low n` means too few test moves to decide; `yes` means it has enough test support and still fails the hold-out thresholds. Overfit rules stay in the table, because a habit that stopped is information.
- **Lost share** weights the rule by how much win% it actually cost. Subgroup shares overlap: one move can belong to several conjunctions, so the column does not sum to 100.
- Sequence windows are the up-to-four moves before a reference move. They describe *what preceded* an error, not what caused it. The pattern is an association, validated on held-out games.
- A move can carry several event labels (`quiet` and `fuse+`, say); a pattern element matches if its label is present.

## What this does not prove

- **Association is not causation.** A conjunction that precedes errors does not mean the condition caused them; the position was often already worse, and the engine's verdict is an opinion at a node budget.
- **Multiple comparisons.** Many conditions and patterns were scored. At these counts a lift of 1.3 can be noise; read the train/test columns before believing a small rule.
- **The conditions are coarse on purpose.** Exact FENs and SAN are deliberately excluded because they do not generalise; the price is that a rule can mix several mechanisms.
- **`my_captures` is cumulative in the game**, including the current move. It is a proxy for how capture-heavy the game has become, not a measure of captures available in the position.
- **A sequence window excludes windows that contain an error**, so a pattern cannot be credited as both error and control. It still cannot see the opponent's moves or your clock.
- **Do not tune leaks into existence.** A rule that disappears on held-out games is a hypothesis to test, not a fact to drill.

