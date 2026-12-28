# What the atomic net represents

Measured on `atomic.nnue` by `python -m trainer.netconcepts`. Replaces `probe.md`, which measured a standard-chess net by mistake.

41,616 positions; the 20,508 from held-out games give every number below.

## Can a concept be read from the first layer?

`control` is the same probe on random weights: what you get just from the pieces being present. The gap is what training added.

| concept | share | AUC | control | gap |
|---|---:|---:|---:|---:|
| your king has a fuse beside it | 7.8% | 0.858 | 0.734 | +0.124 |
| the enemy king has a fuse beside it | 1.5% | 0.846 | 0.657 | +0.189 |
| an enemy piece is beside your king | 18.7% | 0.930 | 0.856 | +0.074 |
| a piece touches both kings | 1.5% | 0.937 | 0.916 | +0.021 |
| it is an endgame | 8.8% | 0.992 | 0.997 | -0.005 |
| it is the opening | 19.9% | 0.982 | 0.988 | -0.006 |
| you are ahead in material | 27.3% | 0.984 | 0.779 | +0.205 |
| you are behind in material | 26.0% | 0.985 | 0.784 | +0.201 |
| the kings are close | 8.5% | 0.998 | 0.980 | +0.018 |

## Sparse autoencoder

- 1024 features, 24 active at a time.
- Rebuilds 95.8% of the layer's variance and 98.3% of the variation in the net's evaluation.
- 994 features ever fire; 546 of them turn up again under a second seed (cosine 0.7 or more).
- 18 are stable, fire on 0.2-40% of positions, and move the evaluation at least 1.5x as much as a random edit of the same size.
- 0 of those follow one input or known concept (|r| of 0.5 or more). The rest are unnamed.

| feature | fires | worth (pawns) | average size | random edit | closest match | r |
|---:|---:|---:|---:|---:|---|---:|
| 563 | 0.6% | -0.72 | 0.72 | 0.31 | unnamed; nearest: enemy queen on d4 | +0.25 |
| 169 | 0.9% | -0.68 | 0.70 | 0.36 | unnamed; nearest: enemy queen on e4 | +0.49 |
| 619 | 0.7% | -0.56 | 0.58 | 0.29 | unnamed; nearest: enemy bishop on a6 | +0.32 |
| 140 | 1.5% | -0.53 | 0.55 | 0.28 | unnamed; nearest: enemy pawn on h2 | +0.28 |
| 222 | 0.9% | -0.51 | 0.52 | 0.31 | unnamed; nearest: enemy rook on c8 | +0.26 |
| 756 | 0.5% | +0.50 | 0.51 | 0.32 | unnamed; nearest: enemy king on a1 | +0.26 |
| 122 | 3.4% | -0.49 | 0.49 | 0.29 | unnamed; nearest: enemy bishop on b4 | +0.44 |
| 7 | 1.1% | -0.47 | 0.48 | 0.32 | unnamed; nearest: enemy queen on h4 | +0.48 |
| 780 | 2.2% | -0.42 | 0.42 | 0.25 | unnamed; nearest: enemy knight on h6 | +0.22 |
| 271 | 1.0% | +0.37 | 0.41 | 0.24 | unnamed; nearest: own queen on f3 | +0.33 |
| 304 | 2.1% | +0.39 | 0.40 | 0.26 | unnamed; nearest: enemy knight on f6 | +0.20 |
| 573 | 1.4% | -0.33 | 0.40 | 0.24 | unnamed; nearest: no own rook on the board | +0.20 |
| 945 | 2.3% | -0.32 | 0.39 | 0.26 | unnamed; nearest: enemy pawn on a3 | +0.30 |
| 736 | 0.8% | -0.37 | 0.38 | 0.24 | unnamed; nearest: enemy king on a1 | +0.26 |
| 35 | 0.4% | -0.34 | 0.38 | 0.14 | unnamed; nearest: enemy rook on g8 | +0.19 |
| 802 | 0.9% | -0.37 | 0.37 | 0.24 | unnamed; nearest: enemy knight on g4 | +0.37 |
| 831 | 0.6% | +0.28 | 0.31 | 0.19 | unnamed; nearest: enemy queen on a5 | +0.43 |
| 416 | 0.6% | +0.24 | 0.25 | 0.15 | unnamed; nearest: enemy knight on b4 | +0.34 |

## Limits

- A probe shows a concept can be read, not that the net uses it.
- Worth is the effect of deleting one feature with everything else held still, on the static evaluation only. Search is not involved.
- Stability is measured between two seeds of one autoencoder size. Another size would cut the layer up differently.
- The positions come from one account's games.
