# 3-Check method catalog

The project's question is not "can I build a three-check engine" — it is
**"which way of thinking about three-check buys the most strength per unit of
compute?"** This file records the methods under test and what each experiment
would falsify.

## The interface

A method receives a position and a compute budget and returns a move. The
budget is exactly one of `nodes`, `depth`, or `seconds`; a method that cannot
honour a currency says so rather than silently overspending. Every measurement
uses colour-balanced pairs over shared random openings and one budget currency.

## M0 — the floor

### `M0-random`

Uniformly random legal move. Not an engine; it exercises the arena,
adjudication, rating, and reporting end to end, and gives every later number a
known floor.

### `M0-greedy`

One ply, but *three-check*-shallow: win now, else give check, else take
material. It knows:

- its last check wins,
- any check advances a win condition,
- material is a tiebreaker.

A standard-chess greedy engine would miss all three. Its purpose is to show
how much of the variant is already captured by "checks are good".

## M1 — three-check-native handcrafted eval + alpha-beta

`M1-alphabeta` runs on the Rust core (`threecheck_core`), built on shakmaty's
`ThreeCheck`. The evaluation terms, each independently switchable:

| term | what it measures | hypothesis |
|---|---|---|
| `material` | standard values, adjusted for check ability | necessary baseline |
| `check_progress` | checks still to give (3/2/1 → 0/+190/+520) | the flagship term; a one-check lead should be worth more than most material |
| `king_pressure` | our sliders aligned with the enemy king through ≤2 blockers | latent checks matter before they are legal |
| `open_lines` | the same geometry against our king | "keep the diagonals closed" is measurable |
| `pawn_shield` | pawns next to and in front of the king | the ordinary shield still blocks check lines |
| `mobility` | pseudo-legal destinations | weakly positive, mostly a tiebreaker |
| `pst` | shallow centralisation + pawn advance | weakly positive |

The search adds three variant-specific mechanisms:

1. **Immediate final-check detection** (a legal move that delivers the third
   check wins without searching).
2. **Check extensions** (checking moves search one ply deeper, capped).
3. **Check-inclusive quiescence** (captures *and* checks at the horizon).

## Ablations

Each `M1-no-<term>` removes exactly one evaluation term; `M1-material-only` is
the control. The interesting number is the **delta against the full method**,
not the absolute rating, because two near-equal opponents produce a mix of
results and that is where the information is. A gauntlet against a much
stronger ladder produces a wall of losses that constrains almost nothing.

Predictions worth testing:

- `M1-no-check_progress` loses the most Elo of any single ablation. If it does
  not, the search's check extensions are doing all the work and the eval term
  is redundant.
- `M1-no-king_pressure` loses more in sharp, balanced positions than in
  already-decided ones. If the loss is uniform, the term is just noise.
- `M1-no-open_lines` matters most in the opening and least in the endgame.
- `M1-noqs` (quiescence off) loses more than in standard chess, because checks
  are the tactical space. If it does not, the quiescence is not finding the
  checks it claims to.

The 2x2 `M1-noqs` / `M1-no-check_progress` / `M1-noqs-no-check_progress` /
full separates "the term is worthless" from "the search already covers it".

## Measurement protocol

1. **Colour-balanced pairs** over shared random openings. Three-check is sharp
   and the first move matters; an unbalanced sample measures the colour.
2. **One budget currency** across compared methods.
3. **Anchored to the calibrated FSF ladder**, with likelihood-profile
   confidence intervals. Shutouts are reported as bounds, never as point
   estimates.
4. **Ablations, not just totals.** The finding is the delta.

The scale is internal: the 64k-node FSF rung is pinned at 2000 Elo. Only
*differences* mean anything; do not compare these numbers to Lichess or CCRL.

## What is deliberately not here yet

- An NNUE trained for three-check from this project's own data. FSF's net is
  the yardstick, not a starting point for a from-scratch training run; that is
  a later track once the handcrafted baseline is measured.
- A policy/MCTS method. The atomic lab concluded that search speed decided its
  experiments; the same is true here, and alpha-beta is the honest baseline.
- Tablebase puzzles. No public 3-check tablebase endpoint was found, so exact
  endgame verdicts are unavailable.
