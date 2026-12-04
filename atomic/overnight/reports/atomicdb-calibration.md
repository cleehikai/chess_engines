# AtomicDB calibration against the repo's Fairy-Stockfish cache

This is the honesty gate for using AtomicDB anywhere in the trainer. AtomicDB is **practical, not proven**, and its centipawns come from a different engine at a different budget, so agreement and bias are measured here rather than assumed.

- positions compared: **756**
- proven statuses in the sample: **58** (excluded from the cp and win% statistics: a closure is a result, not a centipawn evaluation)
- best-move agreement: **532/756** (70.4%)
- AtomicDB `point` minus FSF cp: mean **-7.4** cp, MAE **83.1** cp (629 finite pairs)
- correlation of point evals: **0.972**
- win% MAE (AtomicDB point vs FSF): **2.4** points
- win% MAE (AtomicDB backed vs FSF): **3.7** points (629 finite pairs)

## What the numbers mean

- **Best-move agreement** is the most trustworthy single number. It compares two concrete moves, not two cp scales.
- **`point`** is AtomicDB's own engine evaluation; **`backed`** is a minimax backup over the explored tree and is expected to be more extreme. Neither is the same scale as this repo's FSF cp, so only the win% column is comparable, and only after this measurement.
- A low agreement rate does **not** mean AtomicDB is wrong; it may be the deeper judge. It means the two must be labelled, not blended.

## Largest point disagreements

| FEN | status | AtomicDB best | FSF best | point | FSF cp | backed | nodes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| rnbqkbnr/pppppp1p/8/6p1/8/7N/PPPPPPPP/RNBQKB1R w KQkq - | WHITE_WIN | e2e3 | e2e3 | 10000 | 2394 | 10000 | 128.00M |
| rnbqkb1r/pp1p2pp/2p2p2/4p3/3P4/2N5/PPP1PP1P/R1BQKB1R w KQkq - | WHITE_WIN | f1h3 | f1h3 | 9988 | 2545 | 10000 | 128.00M |
| rnbqkbnr/ppppp1pp/5p2/8/8/7N/PPPPPPPP/RNBQKB1R w KQkq - | UNKNOWN | b1c3 | b1c3 | 836 | 312 | 870 | 2.00B |
| r1bqk1nr/pp1p2pp/2n1pp2/1B6/1b1PP3/5N2/PPP2PPP/R1BQK2R w KQkq - | UNKNOWN | c2c3 | c2c3 | 747 | 228 | 1286 | 10.00B |
| rnbqkbnr/ppppp1pp/5p2/8/8/7N/PPPPPPPP/RNBQKB1R w KQkq - | UNKNOWN | b1c3 | e2e3 | 836 | 356 | 870 | 2.00B |
| rnbqkbnr/pppp2pp/4pp2/8/8/2N4N/PPPPPPPP/R1BQKB1R w KQkq - | UNKNOWN | c3b5 | c3b5 | 996 | 638 | 952 | 512.00M |
| rnbqkbnr/pppppppp/8/8/8/5N2/PPPPPPPP/RNBQKB1R b KQkq - | UNKNOWN | f7f6 | f7f6 | -541 | -191 | -1161 | 10.00B |
| rnb1kbnr/pp1p2pp/4p3/1N3p2/7q/4P3/PPPP1PPP/R1BQKB1R w KQkq - | UNKNOWN | g2g3 | g2g3 | 706 | 357 | 639 | 10.00B |
| rnbqkb1r/ppppp1pp/5p1n/8/8/2N2N2/PPPPPPPP/R1BQKB1R w KQkq - | UNKNOWN | g2g4 | g2g4 | 671 | 324 | 1274 | 10.00B |
| rn1qkbnr/ppp1p1pp/5p2/3p4/8/4PQ2/PPPP1PPP/RNB1KB1R w KQkq - | UNKNOWN | - | f1d3 | 969 | 1312 | 969 | 0 |
| rnbqkbnr/pppp3p/4p1p1/8/8/5Q2/PPPP1PPP/RNB1KBNR b KQkq - | UNKNOWN | f8h6 | f8h6 | 1022 | 1363 | 1022 | 8.00M |
| rnbqkbnr/pppppppp/8/8/8/5N2/PPPPPPPP/RNBQKB1R b KQkq - | UNKNOWN | f7f6 | f7f6 | -541 | -209 | -1161 | 10.00B |
| rnbqkb1r/ppppp1pp/8/8/6n1/2N1PP2/PPPP2PP/R1BQKB1R b KQkq - | UNKNOWN | g4f2 | g4f2 | 1483 | 1808 | 1483 | 8.00M |
| rnbqkbnr/pppp3p/4p1p1/5p2/8/4PQ2/PPPP1PPP/RNB1KBNR b KQkq - | UNKNOWN | g8f6 | g8f6 | 850 | 1175 | 850 | 0 |
| rnbqk1nr/pppp2pp/8/5pN1/1b1Pp3/4P3/PPP2PPP/RNBQKB1R w KQkq - | UNKNOWN | c2c3 | c2c3 | 1211 | 890 | 1035 | 512.00M |
| rnbqkbnr/pp1p1ppp/2p1p3/8/2B1P3/8/PPPP1PPP/RNBQK1NR b KQkq - | UNKNOWN | g8h6 | g8h6 | 423 | 743 | 423 | 8.00M |
| rnbqkbnr/pp1p1p1p/2p1p1p1/8/4P3/3Q4/PPPP1PPP/RNB1KBNR b KQkq - | UNKNOWN | d7d5 | d7d5 | 953 | 1270 | 1050 | 128.00M |
| rnbqkbnr/pp1p1p1p/2p1p1p1/1B6/4P3/5Q2/PPPP1PPP/RNB1K1NR b KQkq - | UNKNOWN | g8f6 | g8f6 | 699 | 1014 | 761 | 32.00M |
| rnbqkbnr/pppp2pp/4pp2/8/3N4/4P3/PPPP1PPP/RNBQKB1R b KQkq - | UNKNOWN | f8b4 | f6f5 | -597 | -284 | -822 | 2.00B |
| rnbqkb1r/ppppp1pp/5p1n/8/8/2N4N/PPPPPPPP/R1BQKB1R w KQkq - | UNKNOWN | c3d5 | e2e3 | 537 | 225 | 870 | 512.00M |

## Caveats

- AtomicDB is a community solving effort, labelled *practical*; it is not a tablebase and it ignores repetition history in position identity.
- The FSF side is whatever this repo's `positions` cache holds, at the deepest recorded budget per FEN. That is a measurement, not a constant.
- Read this report before letting AtomicDB's cp or win% replace an FSF number anywhere. Status and provenance are safe to use immediately; numeric blending needs a calibration that clears its error bar.
