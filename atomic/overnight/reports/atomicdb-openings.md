# AtomicDB named openings

356 named openings replayed to FEN. **2** carry a proven status; the rest are `UNKNOWN` (explored, not closed). 128 community aliases with no move sequence were skipped.

Values are centipawns from **White's** side. A proven win is +10000, a proven loss -10000, a proven draw 0. `book` is the repo's human game count for the same position, which AtomicDB does not have.

## Proven lines

| line | status | value | book | community |
| --- | --- | --- | --- | --- |
| 1. Nh3 g5 | WHITE_WIN | 10000 | 15.9K | no |
| 1. e4 d5 2. d4 e5 3. Bh6 Nxh6 4. exd5 Bf5 | WHITE_WIN | 10000 | 0 | no |

## Most-played named lines (white POV value)

| line | name | status | value | book |
| --- | --- | --- | --- | --- |
| 1. Nf3 | King's Knight Opening | UNKNOWN | 1161 | 1.98M |
| 1. Nf3 f6 | King's Knight | UNKNOWN | 1161 | 1.39M |
| 1. e4 | Vlasov-Seberg Opening | UNKNOWN | 412 | 574.1K |
| 1. e3 | Rekursiv-Hooby Opening | UNKNOWN | 469 | 545.8K |
| 1. Nf3 f6 2. Nc3 | Two Knights | UNKNOWN | 1161 | 418.5K |
| 1. Nf3 f6 2. e3 | Atomic Attack | UNKNOWN | 803 | 346.7K |
| 1. Nf3 f6 2. Nd4 | King Knight, Kamikaze Attack | UNKNOWN | 120 | 324.5K |
| 1. Nf3 f6 2. Nc3 c6 | Two Pawns Defence | UNKNOWN | 1161 | 253.8K |
| 1. e3 e6 | Rekursiv-Hooby, Symmetric Variation | UNKNOWN | 469 | 245.1K |
| 1. Nh3 | Trojan Horse | UNKNOWN | 778 | 244.2K |
| 1. Nf3 e5 | King Knight, Max Attack | UNKNOWN | 1285 | 234.9K |
| 1. d4 | Queen Pawn | UNKNOWN | 444 | 194.3K |
| 1. Nc3 | Queen's Knight Opening | UNKNOWN | 276 | 172.9K |
| 1. Nf3 f6 2. Nd4 Nh6 | King Knight, Kamikaze Attack | UNKNOWN | 120 | 160.5K |
| 1. e4 d5 | Scandinavian Defence | UNKNOWN | 419 | 141.5K |
| 1. Nf3 f6 2. Nc3 Nh6 | King's Knight, Three Knights | UNKNOWN | 1243 | 138.5K |
| 1. Nf3 f6 2. e3 e6 | Classical Defence | UNKNOWN | 822 | 129.7K |
| 1. Nf3 f6 2. e3 d5 | Atomic Defence | UNKNOWN | 803 | 118.7K |
| 1. Nh3 h6 | TrojanKnight Opening: Modern Defence | UNKNOWN | 778 | 114.7K |
| 1. Nf3 f6 2. e4 | Center Attack | UNKNOWN | 799 | 114.0K |
| 1. e4 e6 | French Defence | UNKNOWN | 436 | 111.6K |
| 1. e4 Nf6 | Vlasov Opening Mainline | UNKNOWN | 412 | 109.1K |
| 1. Nf3 e5 2. Ng5 f5 | Vlasov Defence | UNKNOWN | 949 | 108.0K |
| 1. Nf3 f6 2. Nd4 Nh6 3. Nf5 | Pfiffigunde Attack | UNKNOWN | 80 | 75.9K |
| 1. Nc3 c6 | Tipau, Old Defence | UNKNOWN | 916 | 75.7K |
| 1. Nf3 f6 2. e3 e6 3. Nd4 | Atomic Attack, Nightrider Defence, 3.Nd4 | UNKNOWN | 822 | 74.2K |
| 1. e3 e6 2. Qf3 | Loopy Attack | UNKNOWN | 0 | 73.2K |
| 1. Nf3 f6 2. Nd4 Nh6 3. Nf5 Nxf5 | Exchange Variation | UNKNOWN | 80 | 72.3K |
| 1. Nf3 f6 2. d4 | Center Attack, Queen Pawn Variation | UNKNOWN | 512 | 71.0K |
| 1. e3 Nf6 2. Qf3 | Reversed Boat | UNKNOWN | 788 | 66.5K |
| 1. d4 d5 | Queen Pawn 1...d5 | UNKNOWN | 476 | 59.5K |
| 1. Nh3 f6 | TrojanKnight, Old Defence | UNKNOWN | 870 | 56.9K |
| 1. Nf3 f6 2. e3 d5 3. Ng5 | Atomic Attack, Modern, 3.Ng5 | UNKNOWN | 802 | 55.2K |
| 1. e3 e6 2. Nf3 | Inverse Atomic Attack | UNKNOWN | 469 | 54.1K |
| 1. e4 d5 2. d4 | Graukater Opening | UNKNOWN | 35 | 49.9K |
| 1. Nf3 d6 | Villager Defense | UNKNOWN | 1314 | 48.2K |
| 1. Nf3 f6 2. e4 d5 | Center Attack | UNKNOWN | 799 | 43.7K |
| 1. e3 e6 2. Qh5 | Wayward Queen | UNKNOWN | 94 | 42.1K |
| 1. Nh3 h6 2. e3 e6 | TrojanKnight, Modern with 2.e3 | UNKNOWN | 180 | 38.7K |
| 1. Nf3 e5 2. Ng5 f5 3. d4 | King Knight, Mrundersuns Defence 3.d4 | UNKNOWN | 949 | 37.5K |

## Caveats

- AtomicDB names are community nomenclature, not an ECO. They are a better starting point than a name coined here, but they are not authority.
- `UNKNOWN` means *not closed*, not *unanalysed*: many of these positions have billions of nodes behind them.
- The JSON file is the integration point for `openings.py`; this report is the human view.
