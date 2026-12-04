# Atomic explainability — implementation report

Status: built and validated, 2026-11-10.

This is the honest write-up of the explainability track designed in
[`explainability-research.md`](explainability-research.md) and planned in
[`explainability-phases.md`](explainability-phases.md). Every number below was
measured on the account's cached corpus; nothing was re-analysed with a new
engine pass. Where a measurement is weak or absent, it says so.

Corpus: `atomic/data/trainer.sqlite`, schema **10**, **742 games**,
**27,360 plies**, **37,223 positions**. The leak and mining reports use the
**733 non-AI games / 13,594 account moves / 685 mistakes+ / 435 blunders**
subset, because games against the Lichess AI are excluded by default. Total
lost win% in that subset: **43,498** (cached 1,000,000-node verdicts,
`fsf14-nnue-atomic`).

---

## 1. What was built

### Core concepts — `atomic/trainer/concepts.py`

Pure, dependency-free queries over a `chess.variant.AtomicBoard`; no search, no
engine, no mutation of the caller's board.

- `ConceptVector` (frozen dataclass) and `concept_vector`, `concept_dict`.
- Fuse calculus: `king_ring`, `fuse_moves`, `fuses`, `latent_fuses`,
  `intruders`, `shared_fuses`, `fuse_pressure`.
- Mechanics: `blast_see` (explosion-aware static exchange), `material`,
  `activity`, `pawn_structure`, `king_distance`, `phase`.
- Integration helpers: `after_concepts`, `refutation_type` / `REF_TYPES`,
  `concept_record`, `backfill_ply_concepts`.
- CLI: FEN mode and `--backfill`.

### Store and analysis integration — `atomic/trainer/store.py`, `analysis.py`

- Schema **v9 → v10**. v9 added `ply_concepts` (`ply_concepts_game` index);
  v10 added `practice_items` (`practice_due`, `practice_concept` indexes). Both
  are derived and rebuildable; `positions`, authored repertoire and attempt
  history are never touched.
- `Judged.concepts`; `judge_game` builds before/played/best records; `write_plies`
  deletes stale derived rows and upserts new ones in one transaction.
- `backfill_ply_concepts` filled **27,360** rows with pure Python, no engine.
- Refutation types in the real corpus: `quiet 21,948`, `capture 2,931`,
  `check 1,739`, `unknown 742`. The 742 unknowns are the last ply of each game,
  where no next-ply refutation exists by definition.

### Explanation contract — `atomic/trainer/explain.py`

`explain_ply(db, game_id, ply)` loads the cached judgement and concept row (or
recomputes the row), takes the refutation from the next ply's cached best move,
classifies the mechanism, and returns a `MoveExplanation` with claim, evidence,
mechanism, contrast, counterfactual, principle, prevalence, patch and
confidence. `render` prints the human-readable contract; the CLI adds `--json`.

### Diagnosis — `atomic/trainer/diagnose.py`

`load_rows`, `mechanism_of`, `attributable_loss`, `fmea`, `phase_profile`,
`speed_profile`, `rating_profile`, `tilt`, `leak_report`, CLI. Leaks are ranked
by **attributable lost win%**, not frequency, and the report carries FMEA
(occurrence × severity × miss rate).

### Mining — `atomic/trainer/mining.py`

Pure-Python beam-search subgroup discovery (support, confidence, lift, lost
share) and sequence mining of 2–4 event tokens, both validated on a held-out
newest 20% of games. `render_report`, CLI, and
`atomic/overnight/reports/mining.md`.

### Minimal pairs — `atomic/trainer/minimal.py`

`generate_edits`, `evaluate_fen`, `find_minimal_pair`, `is_usable`, `render`,
CLI. Candidates: engine best move, one-square relocations of fused/attacking
units and kings, pawn-blocker add/remove on key squares, and a labelled
side-to-move toggle. The default evaluator is cached-first, then a live budget
(default 50,000 nodes per uncached position).

### Practice queue — `atomic/trainer/practice.py`

Concept-signature case retrieval (`signature`, `nearest`), `build_items`,
`due`, `grade`, `stats`, and a deterministic SM-2-lite scheduler (no
dependencies). Built **154 items**; a second build reported `built 0 new`
(idempotent). The scheduler is explicitly *not* FSRS.

### UI — `atomic/trainer/server.py`, `atomic/ui/*`

`GET /api/explain?game=...&ply=...` returns the explanation JSON plus king-ring,
fuse, intruder and `best`/`ref` highlights, computed from the stored FEN with no
engine call. The review view has a collapsed "Why?" card with the claim,
mechanism and confidence, a compact concept table, the refutation and best
moves, the principle and patch, a board overlay toggle and "Train this". Only
shown for the account's moves with `loss >= 10`. The server remains the
referee; a missing game is 404 and a bad ply is 400.

### Optional layers

- **Surrogate** — `atomic/trainer/surrogate.py`: additive binned GAM over atomic
  concepts, PAVA-monotone on `fuse_units`, `latent_fuses`, `intruders`, ridge
  L2=1.0, no interactions in v1. Fitted model at `atomic/data/surrogate.json`.
- **Probe** — `atomic/trainer/probe.py`: ridge probes on the NNUE
  feature-transformer accumulator, one-vs-rest for multiclass concepts, plus an
  exploratory perturbation test of the fuse direction through the dense head.
  Reads `data/nnue.pt` and the store read-only; trains nothing.
- **Policy** — `atomic/trainer/policy.py`: conditional-logit choice model over
  every legal move with concept-delta features, fitted by full-batch numpy
  gradient descent with L2.

All three optional modules exist and ran. There is no separate "optional module
missing" case to report.

---

## 2. Concepts as implemented

Measured from the mover's point of view. Units: `fuse_value`, `blast_see`,
`material`, `pawn_structure` in centipawns (Pav atomic values via
`lab.methods.ATOMIC_PIECE_VALUES`, pawn = 100); everything else a count or
Chebyshev distance.

| Field | As implemented |
|---|---|
| `fuse_units` | Count of unique friendly victim squares on the king ring that the opponent has a legal capture of |
| `fuse_pawns`, `fuse_pieces` | The pawn and non-pawn parts of `fuse_units` |
| `fuse_value` | Sum of the atomic values of those fused units |
| `latent_fuses` | Enemy **quiet** moves after which at least one fuse exists; one ply only, no recursion (checks and promotions included) |
| `intruders` | Enemy units standing on your king ring |
| `ring_empty` | Empty squares on the king ring |
| `shared_fuses` | Your units on both kings' rings (capturing them kills both kings) |
| `fuse_pressure` | Your fuses on the **opponent's** ring, i.e. what you can capture |
| `blast_see` | Explosion-aware static exchange; every destroyed unit counted, capturer always dies; `+100,000` / `-100,000` for exploding the enemy / own king |
| `material` | Your material minus the opponent's |
| `activity` | Legal captures plus legal checks, each move counted once |
| `pawn_structure` | Small documented score: `+20` passed, `-10` isolated, `-10` doubled, `-15` friendly pawn on your king ring |
| `king_distance` | Chebyshev king distance; **0 if adjacent** or a king is gone |
| `phase` | `opening` / `middlegame` / `endgame`, reusing the trainer's definition |

Deviations from the research brief, stated plainly:

- **Material is the only learned-value term.** The brief floated more nuanced
  activity and pawn terms; the implementation keeps `activity` as a raw
  capture-plus-check count and `pawn_structure` as a small hand-written score, so
  it can be audited rather than tuned into existence.
- **`king_distance` folds adjacency to 0.** The probe report reads its bands from
  this folded value, so "0 = adjacent kings, 1 = two squares, 2+ = three or
  more".
- **`latent_fuses` is one ply, not a search.** It counts enemy quiet replies
  that create an immediate fuse; deeper latent chains are not modelled.
- **`blast_see` is a static exchange, not a quiescence search.** Fuse chains
  that require further forcing moves are not resolved.
- **Fuses use `explosion_squares`, not the victim square**, so en passant is
  handled correctly; the en-passant victim is still recorded as the fused unit.

---

## 3. What was measured on the real corpus

### Leaks (`atomic/overnight/reports/leaks.md`)

685 mistakes+ of 13,594 moves (**5.0%**) and 435 blunders, costing
**43,498 win%**.

Top leaks by attributable lost win%:

| Leak | n | Error rate | Lost win% | Share | Avg loss |
|---|---:|---:|---:|---:|---:|
| Quiet move, quiet refutation | 484 | 4.3% | 31,536 | 72.5% | 41 |
| Quiet move, quiet punishment | 325 | 2.9% | 22,776 | 52.4% | 35 |
| Ahead (> +200 cp) | 127 | 3.7% | 9,744 | 22.4% | 49 |
| Latent fuse | 167 | 17.4% | 9,510 | 21.9% | 45 |
| You captured, a quiet move was best | 103 | 12.9% | 6,617 | 15.2% | 42 |

FMEA leaders are the rare high-precision triggers: move added a fuse the best
move avoided (occurrence 45, severity 63.9, RPN 1,797), latent fuse
(167 / 44.8 / 1,300), immediate king blast (39 / 61.5 / 1,264). The common
quiet-move buckets dominate raw lost share; the rare fuse-creation trigger
dominates risk per occurrence. Tilt: baseline 5.0% mistakes+, **16.0%** after a
mistake+ (n = 569), **15.5%** after a blunder (n = 329).

### Mining (`atomic/overnight/reports/mining.md`)

Held-out split: newest 146 games / 2,823 moves are test. The strongest robust
subgroup is **"move added a fuse the best move avoided"**: support 72,
confidence 62.5%, lift 12.40, and it holds on test (11 / 72.7% / 16.42). Most
conjunctions are labelled `low n` or `overfit?` and should be read as
hypotheses, not facts. Sequence rules are weaker: the best non-overfit pattern
`fuse- → quiet → fuse-` has support 91, confidence 16.5%, lift 2.25; the top
patterns by lift (`quiet → material+ → castle`, 29.4% / 4.02) disappear on the
test split. Association is not causation.

### Surrogate (`atomic/overnight/reports/surrogate.md`)

20,000 cached positions, 16,034 train / 3,966 validation (hash split by FEN):

| split | n | R² | MAE (win% points) |
|---|---:|---:|---:|
| train | 16,034 | 0.4377 | 18.590 |
| validation | 3,966 | 0.4158 | 18.727 |

Intercept 52.674 win%. Decile calibration is within a few points. The fuse curve
is non-increasing (2 bins after merging < 2%: `+0.27` at zero fuses, `-1.67` at
one or more), consistent in sign with the theory but small. Move agreement with
FSF is **not measured**: only 2 sampled positions had every MultiPV after-FEN
cached at the same budget (need 10), and the report says so rather than quoting
a biased handful.

### Probes (`atomic/overnight/reports/probe.md`)

2,000 positions, deterministic SHA-1 split; exploratory only. Fuse is decodable
despite 8.4% prevalence: AUC **0.734** (STM), 0.642 (NSTM), 0.753 (both).
Material macro-AUC 0.852, phase 0.979, king-distance 0.970, but thresholded
macro accuracy for the rare `king_distance` classes sits below the majority
baseline. Causal steering was **mixed/opposite**: adding the fuse direction
slightly *raised* the mean eval at all three alphas, contrary to the expected
sign. That is reported as measured, not tuned away. Decodability is not
causality.

### Policy (`atomic/overnight/reports/policy.md`)

5,000 positions / 294 games, 3,896 train / 1,104 validation by game id.

| model | split | n | log-loss | top-1 |
|---|---|---:|---:|---:|
| personal | val | 1,104 | 2.6332 | 0.2482 |
| engine | val | 1,104 | 2.6054 | 0.2717 |

The engine's best moves are modestly more predictable than the player's on the
same features. Coefficients (standardised): the player weights `material_delta`
more than the engine (+0.118 vs +0.043), `capture` more (+0.322 vs +0.254), and
`blast_see` less (+0.280 vs +0.409); `fuse_after` is negative for both
(−1.114 vs −1.225). Those differences are in the theorised direction but small
relative to the reported standard errors. The fit hit the 200-epoch cap, so
early stopping never fired; `latent_after` was omitted because
`concepts.latent_fuses` costs 8–40 ms per candidate, far over the extraction
budget; the three phase dummies are nearly constant within a position and are
noise.

---

## 4. What was not built or was skipped

- **No new corpus analysis.** All of the above reads cached 1M-node verdicts.
- **No human / A-B transfer study.** The track cannot claim that an explanation
  improves the next move; that remains the outstanding evaluation.
- **No tablebase or cross-engine stability layer.** The research's stability
  layer (nodes/depth/engine/tablebase flips) was not built.
- **Surrogate interactions are absent in v1**, and its split is by FEN, so
  positions from one game can land on both sides; it is within-corpus fidelity,
  not held-out-game generalisation.
- **Probe steering is exploratory and mixed**, not a causal circuit claim.
- **Policy omits `latent_after`** and has no position-difficulty control; the
  fit is at the epoch cap.
- **Practice scheduling is SM-2-lite, not FSRS.**
- **Minimal pairs depend on the evaluator.** Cached-first plus a small live
  budget: a pair is only as trustworthy as the engine opinion behind it.
- **`ref_type` is a proxy**: the "refutation" is the opponent's cached best
  reply, not a proof that it was the only or best punishment.
- **No clock data**, so tilt is inferred from move sequences.

---

## 5. How to run every new CLI

Set the path once (the harness normally does):

```powershell
$env:PYTHONPATH='atomic'
```

```powershell
# concepts: one FEN, or backfill ply_concepts from stored analysis (no engine)
python -m trainer.concepts "4k3/8/8/8/1b6/8/3P4/4K3 w - - 0 1" --ply 10
python -m trainer.concepts --backfill [--limit N]

# explain one played move from the stored analysis
python -m trainer.explain <game-id> --ply <n> [--json]

# ranked leaks + FMEA; writes the markdown report
python -m trainer.diagnose [--account <name>] [--out <path>] [--json] [--top N]
                          [--include-ai] [--db <path>]

# subgroup and sequence mining, held-out validated
python -m trainer.mining [--account <name>] [--out <path>] [--json] [--top N]
                        [--min-support N] [--beam N] [--include-ai] [--db <path>]

# smallest board edit that flips a flagged move
python -m trainer.minimal <game-id> --ply <n> [--nodes N] [--json]

# practice queue
python -m trainer.practice --build [--account <name>] [--per-concept N] [--db <path>]
python -m trainer.practice --due [--limit N]
python -m trainer.practice --grade <id> <0-3>
python -m trainer.practice --stats

# optional layers
python -m trainer.surrogate --fit [--limit N] [--out <path>] [--model <path>]
python -m trainer.surrogate --explain <fen> [--json]
python -m trainer.probe --fit [--limit N] [--out <path>] [--model <path>]
python -m trainer.policy --fit [--limit N] [--account <name>] [--out <path>]
```

The server (`trainer/server.py`) exposes `GET /api/explain?game=...&ply=...`.

---

## 6. Validation evidence

Run on 2026-11-10 from `C:\Users\caleb\chess`:

| Check | Result |
|---|---|
| `python -m pytest atomic/tests -q` | **267 passed** in 25.07s |
| `node --check atomic/ui/trainer.js` | exit 0 |
| `node --check atomic/ui/board.js` | exit 0 |
| Import smoke (`concepts`, `explain`, `diagnose`, `mining`, `minimal`, `practice`, `surrogate`, `probe`, `policy`) | `ok` |
| `python -m trainer.concepts --help` / `--explain` / `--diagnose --help` | all run |
| Real explain `fU9Ys1jg` ply 110 | renders the contract (Qxe2# refutation, Qf1 contrast, high confidence) |
| Real concepts FEN | returns the 15-field JSON vector |
| Real diagnose | 733 games / 13,594 moves / 685 mistakes+ headline |
| Data integrity | schema 10, games **742**, plies **27,360**, positions **37,223** |
| `git diff --check` | clean (only Git's LF→CRLF notices) |

Data integrity note: the latest backup
(`tools/overnight/backup/07-practice-20261110-015830.sqlite`) also has 742 games,
27,360 plies and 37,223 positions; `positions` was not dropped or rebuilt. The
earlier 02 backup shows 37,119 positions because it predates a normal positions
backfill, not because anything was deleted.

UI syntax was checked only with `node --check`; no browser test was run.

---

## 7. Known limitations and next steps

1. **Fidelity is coarse.** Surrogate R² ≈ 0.42 / MAE ≈ 18.7 win% points is a
   translator of broad concept effects, not a precise score. Add interactions and
   a split by game before trusting per-concept curves.
2. **Probe steering is negative.** Adding the fuse direction did not lower the
   eval. Either the direction is not monosemantic or the dense head does not use
   it linearly; do not present probing as a causal explanation yet.
3. **Policy is at the epoch cap** and confounded by correlated features and
   position difficulty. Check with a longer fit or a Newton step, and add the
   omitted `latent_after` once its cost is acceptable.
4. **Mining rules need held-out replication.** Most conjunctions are `low n`;
   treat only the `fuse created` rule (lift 12.4, test lift 16.4) as a candidate
   habit until it replicates on more recent games.
5. **Explanations are engine opinions**, not truth: every claim carries the
   node budget and engine id, and confidence falls when the concept row has to
   be recomputed.
6. **No outcome study.** The next real test is a pre/post or A-B study on
   held-out games: do the fuse-creation drills reduce the 63% quiet-refutation
   share of lost win%?
7. **Stability layer is missing.** Vary nodes/depth/engine/tablebase and report
   flips before any leak is called a fact.
8. **Clock data is absent.** Tilt is a sequence proxy; do not over-read it.

---

## 8. Reports and provenance

- Research: `atomic/docs/explainability-research.md`
- Phase plan: `atomic/docs/explainability-phases.md`
- Leaks: `atomic/overnight/reports/leaks.md`
- Mining: `atomic/overnight/reports/mining.md`
- Surrogate: `atomic/overnight/reports/surrogate.md`
- Probes: `atomic/overnight/reports/probe.md`
- Policy: `atomic/overnight/reports/policy.md`
- Phase notes: `tools/overnight/done/*.md`
- Engine: `fsf14-nnue-atomic`, cached at 1,000,000 nodes; concept version is the
  schema-10 implementation in `atomic/trainer/concepts.py`; report date
  2026-11-10.
