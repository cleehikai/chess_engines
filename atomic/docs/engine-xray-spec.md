# Engine X-ray: spec

Goal: show *why* Fairy-Stockfish likes a move, in terms that carry over to the
next game, and test each explanation by cause and effect instead of by looking
at neurons. Five tools share one net reader.

Correction this builds on: `trainer/probe.py` probed `data/nnue.pt`, an old
standard-chess net. It never saw `atomic.nnue`. Its report is withdrawn.

## 0. Net reader: `trainer/fsfnet.py`

Reads `atomic.nnue` (HalfKAv2, 45056 -> 512x2 -> 16 -> 32 -> 1, 8 buckets) into
NumPy. Batched. Exposes the evaluation, the accumulators, and the head on its
own, so an activation can be edited and re-scored.
**Gate:** within 0.02 pawn of the engine's own `eval` table.

## 1. Why this move: `trainer/xray.py`, `POST /api/xray`

For move *m*, `edge(m) = score(m) - score(alternatives)`. Remove each piece in
turn and measure the edge again. The drop is that piece's importance *to this
move*, not to the position.

- **Net layer** (instant): static score, against the median alternative.
- **Search layer** (about a second): the same test with real searches, in win%,
  against the best alternative. This is the one to believe when they disagree.
- **Cross-check:** also move the piece to harmless squares. If the drop
  survives, it matters that the piece stands *there*.
- A piece whose removal makes the position or the move illegal is reported as
  untestable, never as unimportant.

- **Jobs** (search layer): each piece that matters gets one job, read off the
  lines the search found: target, threat, helper, blocker (in its own side's
  way), pinned in front of a king, at stake, rules out another move, or counts
  against the move. A piece with no line to show for it is listed as having no
  clear job, usually only material. An untestable piece still gets a job if the
  reason it cannot be removed is one (it shields a king, or is captured).

**Gate:** on a constructed position the captured/attacked piece ranks first.

## 2. Hotspot atlas: `trainer/atlas.py`, `GET /api/atlas`

Where best moves land relative to the enemy king, against how often such moves
were available: `lift = best / expected`. By piece, kind (quiet, check,
capture), phase and king shelter. Beside it, your own moves: how often you
found the move when it was *clearly* best (the second choice at least 8 win%
worse), what missing cost, and how your opponents did in the same games.

The first version counted every time you did not play the engine's exact move,
with no comparison. It named quiet pawn moves near a sheltered king as your
biggest gap. That was wrong: most of those "misses" were equally good moves, and
opponents miss them as often. A weakness is now reported only if you do worse
than your opponents by more than luck, allowing for how many cells were looked
at. None currently qualifies.

- Unique positions; games split in half by id. A cell is *reliable* only if
  it holds up in both halves.
- Checks and captures are separate kinds, or they swamp quiet moves.

**Gate:** log-lift correlation between halves above 0.8 for quiet moves.

## 3. What does it want: `POST /api/xray/plans`

- **Free moves:** let one side move up to three times running. For the side
  not to move this is the threat; for the mover it is the plan.
- **Standing ideas:** play a different good move, let the opponent answer, and
  ask whether the idea is still good. Ideas that survive are plans; ideas that
  vanish were one-move chances.
- **Your missed plans** (atlas): moves that stayed best for two or more of your
  turns and were never played.

## 4. Pattern or calculation: `POST /api/xray/split`

Rank every move by the net alone and compare with search. Record the node count
at which search settled on its move. Net rank 1-3 = **pattern** (learn it by
sight). Otherwise **calculation** (find it by analysis).

## 5. Concepts inside the net: `trainer/netconcepts.py`, `GET /api/concepts`

- Probes for fuse, material, phase and king distance on the *right* net, split
  by game, always beside a **random-weights control**.
- A sparse autoencoder on the accumulators. For each feature: example
  positions, the closest known concept, and the **causal effect** of deleting
  it on the evaluation.
- Features that match nothing known are candidates, labelled *unnamed*. No
  name is invented.

**Gate:** report reconstruction, evaluation recovered, and seed stability. A
feature that does not reappear under a second seed is not shown.

## Page

One new tab, **X-ray**, plus "X-ray this position" on the Analysis menu:
pieces grouped by job, with the numbers and *Wants / Pattern or calculation*
folded under them. From a training round or a puzzle, X-ray and Analysis open
over the page, with a button back to it (`openBeside` in `ui/trainer.js`).
The atlas and concepts are sub-pages. Every example opens on the board.

## Rules for all five

- It explains this engine's opinion, not the truth about atomic.
- Show the sample size, or say there is too little data.
- Perturbed positions are never written to the analysis cache.
- Generated files (`data/hotspots.json`, `data/net_concepts.json`) contain
  personal game data and are not committed.

## Does it help you play better?

That is tested by the Training tab: [`training-spec.md`](training-spec.md).
