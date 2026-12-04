# Atomic explainability: research and design brief

Status: research complete, implementation tracked by
[`explainability-phases.md`](explainability-phases.md) and driven by
`python -m tools.overnight`.

This document answers three questions:

1. **How should atomic chess be understood positionally?**
2. **How can the engine's judgement be made understandable without pretending
   the engine is truth?**
3. **How can repeated personal mistakes be identified, explained, and patched
   rather than merely counted?**

The short answer is that atomic positional theory is a theory of **fuses**:
friendly units on the eight squares around your king that the opponent can
capture. Capturing one explodes the king. That single object replaces the
standard-chess notion of king safety, inverts the meaning of a pawn shield and
castling, and predicts personal errors better than material does.

The second short answer is that the useful unit of analysis is not the exact
position (too sparse) or the exact move (too specific), but the **concept
signature** — a vector of fuse, intruder, material, phase, and mechanism
features — plus the **contrast** between what you played and what the engine
would have played.

---

## 1. Method

Sources:

- The two papers in `atomic_docs/`: Pav (2025) on atomic piece values and the
  Chalmers/Gothenburg self-play thesis (Adolfsson et al. 2025).
- The repo's own measured findings: `PROGRESS.md`, `method-catalog.md`,
  `research-notes.md`, `trainer-plan.md`.
- Lichess atomic rules and learning studies, Wikipedia's atomic strategy
  section, Andy Tockman's guide, and Illion's *Ars Atomica* resources.
- The explainability and adjacent-field literature listed in §11.
- A pilot measurement over the account's 742 analysed atomic games
  (`atomic/data/trainer.sqlite`): 13,703 of the account's moves, 438 blunders,
  690 mistakes-or-worse. The pilot is a hypothesis generator, not a paper; see
  §6 for caveats.

The pilot used only the existing cached 1M-node Fairy-Stockfish analysis. It
computed fuse/king-ring features from `python-chess`'s `AtomicBoard` and the
repo's `lab.rules.explosion_squares`, then compared the played move with the
engine's best move. No new engine passes were run.

---

## 2. The mechanistic reframe: atomic is a game of fuses

### 2.1 The rules that matter

Lichess/Fairy-Stockfish rules, as implemented by `lab/rules.py`:

- A capture removes the victim, the capturer, and every **non-pawn** on the
  eight adjacent squares.
- Pawns are immune to blast damage but can be captured directly.
- Kings cannot capture.
- A capture that explodes your own king is illegal.
- Win = enemy king exploded, or ordinary checkmate.
- Kings may be adjacent; when connected, checks do not apply.
- En passant explodes around the **landing** square.

### 2.2 The vocabulary

Let `K` be your king's square and `R(K)` its eight neighbours.

| Term | Definition | Why it matters |
|---|---|---|
| **Fuse** | A friendly unit on `R(K)` that the opponent has a legal capture of | Capturing it explodes `K`; this is the atomic king-safety primitive |
| **Latent fuse** | A unit that is not a fuse now, but becomes one after one opponent move | Most personal lost win% is here; quiet moves create it |
| **Defusion** | A move that removes all fuses: move the unit off the ring, capture the attacker, block the line, or create a counter-threat | The correct response to a fuse |
| **Intruder** | An enemy unit on `R(K)` | You cannot capture it (capturing would explode your king); it must be driven away |
| **Shared fuse** | A unit on both kings' rings | Capturing it would explode both kings, so it is safe; the micro-mechanism of connected-kings draws |
| **Fuse pressure** | Enemy units on the opponent's king ring that *you* can capture | Your attacking potential; queen, bishop and rook project it from safety |
| **Explosion SEE** | The material swing of a capture including every blast victim | Standard SEE is wrong; captures are multi-piece swings |
| **Fuse chain** | A capture removes a blocker, making a second unit capturable, leading to a king blast | Explains deep forced wins; requires quiescence |

A minimal detector:

```python
def king_ring(board, color):
    k = board.king(color)
    return chess.SquareSet(chess.BB_KING_ATTACKS[k]) if k is not None else chess.SquareSet()

def fuses(board, color):
    """Friendly units on the king ring that an enemy legal capture destroys."""
    ring = king_ring(board, color)
    enemy = board.copy(stack=False)
    enemy.turn = not color
    out = []
    for move in enemy.legal_moves:
        if not enemy.is_capture(move):
            continue
        if board.king(color) in explosion_squares(enemy, move):
            out.append(move)
    return out
```

The important detail is the last test: use `explosion_squares`, not the victim
square, so en passant is handled correctly.

### 2.3 The consequences

1. **A fuse is not a defended piece.** In standard chess, a defended piece is
   safe. In atomic, the explosion kills the king before any recapture. Defence
   does not help.
2. **A pawn next to your king is a liability, not a shield.** It is a common
   capture target; capturing it explodes the king. This is why `Nxf7` and
   `Bxd2` are such common mates.
3. **An enemy intruder on your ring is invulnerable to you.** Capturing it
   explodes your own king. It must be driven away, blocked, or answered with a
   counter-blast.
4. **A shared fuse is a fortress.** Put a unit where both kings are adjacent to
   it and neither can take it. This is why connected kings draw, and why king
   proximity is a defensive resource as well as a liability.
5. **King safety is a capture-availability problem, not an attack-count
   problem.** Empty squares around the king are safe; occupied squares are
   fuses if capturable. "King mobility" and "ring emptiness" matter.
6. **Standard tactical vocabulary fails.** A fork assumes the forking piece
   collects one target next move; in atomic the forking piece dies with the
   capture, so a fork is two threats, not two pieces to collect. A pin assumes
   the pinned piece may not move; here it may, gladly, if moving explodes the
   enemy king.

### 2.4 "Positional" in atomic

Pav's phrase that atomic is "more positional" than standard chess means
**material is a weaker signal**, not that long-term manoeuvring dominates.
Atomic games are short (median ~30 ply), forcing, and tactically dense. The
positional content is the geometry of capture and explosion:

- fuse geometry around both kings,
- piece activity and fuse pressure,
- pawn structure as promotion resource and blast-immune survivor,
- king distance and connected kings,
- endgame conversion (KQ v KP, connected-kings draws, pawnitisation).

This is the theory the trainer should teach. It is not Silman's imbalances.

---

## 3. An atomic positional lexicon

These are the detectors worth building. Each is a hypothesis: measure firing
rate, validate against outcomes, delete what does not fire.

| Concept | Definition | Typical error |
|---|---|---|
| **King-ring fuse** | Friendly unit on `R(K)` capturable by the opponent | Leaving a queen/pawn next to your king |
| **Latent fuse** | A unit that becomes a fuse after one opponent move | Playing a quiet plan move without scanning quiet replies |
| **Defusion** | A move that removes all fuses | "Defending" the fused piece; defence does not help |
| **Ring intruder** | Enemy unit on `R(K)` | Ignoring it because it is not currently checking |
| **Shared fuse** | Unit on both kings' rings | Trading into a lost position instead of aiming for the draw |
| **Fuse fork** | One capture threatens two or more king-ring captures | Standard fork logic (expecting to collect a piece) |
| **Fuse chain** | Capture removes a blocker, making a second unit capturable | Stopping calculation at the first capture |
| **Counter-fuse / regicidal** | Ignoring a check or pin because your capture explodes the enemy king first | Resigning to a check when you have a winning blast |
| **Pawn immunity** | Pawns survive blasts but can be captured directly | Treating pawns as standard shields; missing pawn-fuse mates |
| **No-capture fortress** | No legal captures, so no explosions | Trading into a position where the opponent forces a capture |
| **Explosion SEE** | Material swing including all blast victims | Recapturing by standard logic |
| **Fuse pressure** | Enemy king-ring units you can capture | Attacking the king directly instead of the ring |
| **King distance** | Chebyshev distance; adjacent kings | Standard king opposition; trying to check with the king |
| **Pawnitisation** | Pawns + wrong-colour bishop; zugzwang | Assuming material wins; missing the drawing technique |
| **King walk / corner** | Force the enemy king to the corner, separate the kings | Random checks; stalemate; failing to convert |

Two further terms are useful for the diagnostic layer:

- **Self-fuse creation**: a move that puts a friendly unit on your king ring
  while the opponent can capture it, or makes an existing ring unit capturable.
- **Quiet refutation**: the opponent's punishing move is not a capture and not
  a check. It creates a latent fuse or a mate threat instead.

---

## 4. Why standard-chess priors fail: negative transfer

The errors are not random ignorance. They are often **overgeneralised
standard-chess rules**. In second-language acquisition this is negative
transfer; in chess cognition it is the Einstellung effect: a familiar solution
blocks a better one.

| Standard-chess prior | Atomic reality | Consequence |
|---|---|---|
| King safety = attacked squares | King safety = capturable units on the ring | Attack maps mislead |
| Pawns shield the king | Pawns on the ring are capture points | Castling/pawn shelter can be a liability |
| Castling improves safety | Castling creates a pawn ring | Pilot: 6.0% blunder on castling moves vs 3.1% baseline (n=232; suggestive) |
| Knight ≈ bishop ≈ 3 | Knight 1.9, bishop 2.5, queen 10.2 (Pav 2025) | You overvalue knights, undervalue queens/bishops |
| Pins and forks collect material | Capturer dies; pins do not bind if the move explodes the king | Standard tactics vocabulary fails |
| Don't trade when behind | Material is compressed; a single pawn can be winning (KQ v KP) | Open question; test, don't assume |
| King cannot move into check | Check is weaker; connected kings; some attacked squares are safe | Standard check logic overconstrains |
| Develop toward the centre | Develop away from your own king ring; long-range pieces project fuses | A "good" developing move can be a self-fuse |
| Passed pawns are strong | Passed pawns are huge (rank-7 ≈ 87; 284 in the 10–19 ply bucket) | Endgame planning revolves around pawns |
| Material advantage predicts outcome | Material is a weaker signal; geometry dominates | Static material eval misleads |

The pedagogical move is **contrastive repair**: "In standard chess X; in atomic
Y; here is the position where they diverge; here is the rule that resolves it."

---

## 5. Making the engine understandable

Raw centipawns are not an explanation. Four different questions need four
different answers:

1. **What does the engine think?** Concept-level evaluation.
2. **Why this move?** Principal variation plus refutation mechanism.
3. **Where is the engine wrong?** Tablebase, stability, engine disagreement.
4. **Why is the position good or bad?** Concept vector, plans, analogies.

### 5.1 Seven layers, cheapest first

| Layer | What it does | Why it beats brute force |
|---|---|---|
| **Symbolic concept extractor** | Computes fuses, intruders, shared fuses, latent fuses, fuse pressure, explosion SEE | Human-checkable; generalises across positions; cheap |
| **Contrastive concept delta** | Compares concepts after your move with concepts after the engine's move | Explains "why this, not that"; matches how humans explain |
| **Refutation / proof graph** | Reconstructs the forced line or the latent threat from MultiPV/PV | Turns a number into a mechanism |
| **Concept-bottleneck surrogate** | EBM/GAM trained to predict FSF win% from atomic concepts, with interactions | Translates a black box into auditable terms; can abstain when fidelity is low |
| **NNUE probing** | Linear probes or sparse autoencoders on the net's accumulator for fuse, intruder, material, king distance | Tests what the net internally represents; can expose blind spots |
| **Stability and disagreement** | Vary nodes/depth/engine (FSF vs M1 vs tablebase); report flips | Prevents confident wrong explanations |
| **Language and interaction** | Templates, minimal pairs, "what if" board edits | Makes the explanation usable and testable |

### 5.2 The explanation contract

Every flagged move must satisfy this contract:

1. **Claim** — "This move loses X win% because Y."
2. **Evidence** — engine lines, node budget, stability, tablebase if available.
3. **Mechanism** — capture/blast/refutation chain.
4. **Contrast** — best move plus concept delta.
5. **Counterfactual** — the smallest board edit that flips the verdict.
6. **Principle** — the general rule, with a concept id.
7. **Prevalence** — how often you make this mistake, and how much it costs.
8. **Patch** — the trigger/checklist item and practice positions.
9. **Confidence** — fidelity/stability; abstain if low.

### 5.3 An example

`fU9Ys1jg`, ply 110:

```
Position: White Kd2, Qe2; Black Kc1, Qe3; White to move.
You played 56.b6?  Engine: 56.Qf1.
Loss: 58.7 win% (winning -> lost).

Why: your queen on e2 is one square from your king on d2.
Black's Qxe2 is legal: the explosion at e2 kills your king;
Black's king on c1 is two squares away and survives.
e2 is a fuse, not a defender. b6 ignored it.
Qf1 moves the queen off the king ring; fuse count 1 -> 0.

Principle: a friendly non-pawn on your king ring that the opponent
can capture is a fuse, not a shield. Before a quiet move, scan the
ring and defuse.
```

### 5.4 Why the surrogate is not the engine

The concept-bottleneck surrogate explains the engine's opinion, not truth. It
must report fidelity (R², MAE, move agreement) and abstain where it disagrees
with FSF. The explanation layer is a translator; the engine remains the
measurement instrument.

---

## 6. Pilot: what the account's own games show

Pilot over 742 games / 13,703 account moves / 438 blunders / 690 mistakes+.
Cached 1M-node FSF verdicts. Caveats in §6.2.

| Finding | n | Rate / effect |
|---|---|---|
| Blunders | 438 / 13,703 | 3.2% |
| Mistakes+ | 690 / 13,703 | 5.0% |
| **Quiet-quiet blunders** | 303 / 438 | **69%** |
| Best quiet, you captured | 72 / 438 | 16% |
| Best capture, you played quiet | 49 / 438 | 11% |
| Capture-capture | 14 / 438 | 3% |
| **Punished by a quiet move** | 268 / 438 | **61%** |
| Punished by a capture | 112 / 438 | 26% |
| Punished by a check | 66 / 438 | 15% |
| Immediate king blast | 38 / 438 | 9% |
| **Quiet-refutation share of lost win%** | 18,000 / 28,508 | **63%** |
| Refutation sets up a mate threat | 255 / 690 | 41% of lost win% |
| Refutation sets up a fuse | 177 / 690 | 28% of lost win% |
| **Move leaves a fuse the best move avoids** | 44 / 72 | **61% blunder rate** |
| Allows immediate king blast | 44 / 438 | 10% |
| Castling moves | 14 / 232 | 6.0% vs 3.1% baseline |
| After a blunder | 40 / 330 | 12.1% vs 3.2% baseline |
| Middlegame, ply 20–29 | 2,132 moves | 4.5% blunder, 7.0% mistake+ |
| Endgame | 1,028 moves | 1.4% blunder |

### 6.1 The state-versus-delta finding

- A dangerous **state** (`opp_win_now > 0`) is common and weakly predictive:
  you usually defuse it.
- A dangerous **transition** (`d_fuse_units = +1`: your move left a fuse the
  engine's move would have removed/avoided) is rare but **61% blunder**.
- Predictive AUC: state features 0.629; delta features alone 0.527; combined
  0.657.

The right model is two-tier:

- **Rare high-precision triggers**: you just created/allowed a fuse; you just
  allowed mate-in-1; you just moved a pawn next to your king.
- **Common low-precision risk factors**: capture-rich middlegame, castling,
  bullet, tilt, lower-rated opponents.

This is why explanations should be **contrastive deltas**, not absolute
evaluations or static concept counts.

### 6.2 Caveats

- One account, self-selected games.
- Engine verdicts at 1M nodes, not truth.
- No clock data in the store; "tilt" is inferred from move sequence.
- Castling and tilt are correlational: the position may already be worse.
- Small n for endgames and some subgroups; multiple comparisons.
- The pilot is a hypothesis generator. Validate on held-out games before
  treating any effect size as a fact.

---

## 7. Finding what is common: the diagnostic stack

Exact-FEN clustering is too sparse (the top repeated position occurs three
times). SAN-at-ply is too specific. The right unit is a **concept signature**.

| Question | Method | Output |
|---|---|---|
| What do I do often? | Concept frequency + clustering | Personal concept signature |
| What costs me most? | **Attributable win% loss** | Ranked leaks, not just counts |
| What is causal? | Case-control matching, minimal pairs | Effect sizes that survive controls |
| What conditions co-occur? | **Subgroup discovery / exceptional model mining** | Rules with support, confidence, lift |
| What sequence leads to it? | **Sequence mining / process mining** | Error trajectories, not points |
| What skill is missing? | **Q-matrix + DINA/IRT + knowledge tracing** | Mastery per concept |
| What am I optimising for? | **Inverse RL / conditional logit** | Your implicit weights vs engine |
| When am I vulnerable? | HMM / survival analysis / tilt model | Latent states, hazard |
| What do I do right? | Positive deviance / prototypes & criticisms | Templates and contrasts |
| What should I practise next? | Adaptive testing / bandits | Next item with maximum information |

### 7.1 Inverse RL of your policy

Fit a conditional-logit/softmax model to your moves: choice set = legal moves,
features = concept deltas (material, self-fuse, latent fuse, fuse pressure,
king distance, activity). The coefficients are your revealed preferences.
Compare them with a model trained on engine best moves or high-rated games.

This answers "why do I keep doing this?" in a measurable way: "You weight
material heavily and king-ring safety lightly; the engine does the opposite.
Your blunders are the predictable consequence of your weights, not noise."

### 7.2 Sequence mining of error trajectories

Define concept events per move: `capture`, `quiet`, `check`, `fuse+`, `fuse-`,
`intruder+`, `material+`, `king move`, `castle`. Mine subsequences that precede
blunders with high lift versus non-blunder windows (PrefixSpan/SPADE with gap
constraints). Validate on held-out games.

This captures the process of an error: "quiet move → opponent quiet move →
fuse created → blunder", or "castle → pawn ring → self-fuse". Static position
clustering misses that.

### 7.3 Other high-value imports

- **FMEA** from reliability engineering: rank each concept by occurrence ×
  severity × detectability (how often you find the right move).
- **Attributable risk** from epidemiology: "what share of my lost win% is
  explained by this concept?" — not "how often does it happen?"
- **Performance attribution** from finance: decompose lost win% by mechanism,
  like Brinson factor attribution.
- **Q-matrix / DINA / IRT** from cognitive diagnostic assessment: estimate
  mastery per concept; choose the next practice item by maximum information.
- **Knowledge space theory**: model prerequisites among concepts.
- **Case-based reasoning / prototypes and criticisms**: retrieve representative
  cases and near-misses; show a solved case next to a failed one.
- **Safety-II / positive deviance**: study comebacks and best games, not only
  failures.
- **Self-explanation**: ask the learner to explain "why Qf1, not b6?" before
  revealing the answer; compare with the concept graph.

---

## 8. Patching the mistakes

Diagnosis is not the fix. The patch must make the concept recognisable
in-game, retrievable under pressure, and transferable to new positions.

| Leak | Patch | Metric |
|---|---|---|
| Self-fuse | Implementation intention: "If I am about to play a quiet move, then scan the eight squares around my king for capturable units." | Fuse-created blunders per 100 moves |
| Latent fuse | Minimal pairs plus quiet-move scan: "what does this quiet move allow?" | Quiet-refutation share of lost win% |
| Castling into a pawn ring | Contrastive rule plus repertoire check | Castling blunder rate |
| Tilt after a mistake | Reset ritual; short break; checklist | Post-error blunder rate |
| Opening trap | Repertoire drill with opponent variety; book/trap coverage | Line score, deviation rate |
| Endgame technique | Tablebase drills: KQ v KP, connected kings, pawnitisation, queen walk | Conversion/draw rate |
| Calculation | Targeted puzzles; explosion SEE | Solve rate |
| Over-capture | Explosion SEE training; "what does this capture leave behind?" | Capture-choice errors |

Learning-science stack:

- **Implementation intentions** (Gollwitzer): simple if-then plans.
- **Retrieval practice** (Roediger & Karpicke): test before feedback.
- **Interleaving** (Rohrer & Taylor): mix concepts; blocked practice transfers
  worse.
- **Spaced repetition** (FSRS): schedule personal error positions.
- **Minimal pairs**: train discrimination between near-identical positions.
- **Metacognitive calibration**: predict before feedback; track confidence.
- **Transfer test**: pre/post on held-out games, difference-in-differences.

---

## 9. Implementation plan

The concrete build is in `explainability-phases.md`; the overnight runner is
`python -m tools.overnight`. In order:

- **P0.1** `trainer/concepts.py`: the fuse calculus and tests.
- **P0.2** integrate concepts into `analysis.judge_game` and store them.
- **P0.3** `trainer/explain.py`: the explanation contract and CLI.
- **P1.1** `trainer/diagnose.py`: attributable loss and FMEA.
- **P1.2** subgroup and sequence mining.
- **P2.1** minimal-pair counterfactuals.
- **P2.2** case retrieval and practice queue.
- **P2.3** UI "Why?" panel.
- **P3.1** glassbox concept surrogate.
- **P3.2** NNUE probing.
- **P3.3** inverse-RL policy weights.
- **Final** full validation and report.

The phases are sequential where they depend on each other, but the harness
runs as many as the time and cost budgets allow and skips dependants of a
failed phase.

---

## 10. Validation and honesty

The repo's own rule applies: **analysis quality ≠ truth**.

- **Fidelity**: surrogate vs FSF (R², MAE, move agreement); abstain where
  fidelity is low.
- **Stability**: nodes 100k/1M/4M; depth; engine variants; tablebase. Report
  flips instead of hiding them.
- **Causality**: a minimal pair must flip the engine verdict; a concept
  explanation must survive the change-the-move-and-re-run test.
- **Held-out**: split by game date; validate subgroup rules and inverse-RL
  weights on unseen games.
- **Human evaluation**: does the explanation improve the next move, solve rate,
  retention, and transfer? A/B test.
- **Provenance**: every claim carries node count, engine id, concept version,
  and date.
- **Negative results**: a concept that never fires, or does not transfer, gets
  deleted. That is the repo's culture and it applies to explanations too.

---

## 11. Sources

**Atomic**

- Pav, S. E. (2025). *Inferring Piece Value in Chess and Chess Variants.*
  arXiv:2509.04691.
- Adolfsson et al. (2025). *A Self-Trained Chess Engine for Atomic Chess.*
  Chalmers/Gothenburg. `atomic_docs/AtomicChess2025.pdf`.
- Lichess atomic rules and learning resources: <https://lichess.org/variant/atomic>
- Wikipedia, *Atomic chess*: <https://en.wikipedia.org/wiki/Atomic_chess>
- Andy Tockman, *Atomic chess guide*: <https://tck.mn/atomicguide/>
- Illion, *Ars Atomica resources*: <https://illion-atomic.netlify.app/resources/>
- Repo docs: `atomic/docs/research-notes.md`, `method-catalog.md`,
  `trainer-plan.md`; `PROGRESS.md`.

**Explainability**

- Miller, T. (2019). *Explanation in AI: Insights from the Social Sciences.*
  arXiv:1706.07269.
- Wachter, Mittelstadt, Russell (2018). *Counterfactual Explanations without
  Opening the Black Box.* arXiv:1711.00399.
- Dhurandhar et al. (2018). *Contrastive Explanations with Pertinent Negatives.*
  arXiv:1802.07623.
- Koh et al. (2020). *Concept Bottleneck Models.* arXiv:2007.04612.
- Kim et al. (2018). *TCAV.* arXiv:1711.11279.
- Nori et al. (2019). *InterpretML / Explainable Boosting Machine.*
  arXiv:1909.09223.
- Li et al. (2023). *Emergent World Representations (Othello-GPT).*
  arXiv:2210.13382.
- McIlroy-Young et al. (2020). *Aligning Superhuman AI with Human Behavior
  (Maia).* arXiv:2006.01855.
- Halpern & Pearl (2005). *Causes and Explanations: A Structural-Model
  Approach.*
- Lundberg & Lee (2017). *SHAP.*
- Ribeiro et al. (2018). *Anchors.*

**Diagnosis, learning and adjacent fields**

- Corbett & Anderson (1994). *Knowledge Tracing.*
- Junker & Sijtsma (2001). *DINA / cognitive assessment models.*
- Tatsuoka (1983). *Rule space / Q-matrix.*
- Doignon & Falmagne (1985). *Knowledge spaces.*
- Duivesteijn, Feelders, Knobbe (2016). *Exceptional Model Mining.*
- Atzmueller (2015). *Subgroup Discovery.*
- Bay & Pazzani (2001). *Contrast Set Mining.*
- Pei et al. (2001). *PrefixSpan.*
- Brinson, Hood, Beebower (1986). *Performance attribution.*
- Reason (2000). *Human error: models and management (Swiss cheese).*
- Croskerry (2003). *Cognitive forcing strategies in clinical decisionmaking.*
- Hollnagel (2014). *Safety-I and Safety-II.*
- Ericsson, Krampe, Tesch-Römer (1993). *Deliberate practice.*
- Gollwitzer (1999). *Implementation intentions.*
- Roediger & Karpicke (2006). *Retrieval practice.*
- Rohrer & Taylor (2007). *Interleaving.*
- Bilalić, McLeod, Gobet (2008). *Einstellung effect in chess.*
- Chase & Simon (1973). *Perception in chess.*
- Corder (1967) / Selinker (1972). *Error analysis / interlanguage.*
- Rissanen (1978). *Minimum description length.*

---

## 12. One-sentence thesis

Atomic positional understanding is the theory of **fuses and latent fuses** —
which friendly units on your king's ring are capturable, which quiet moves
create new ones, and which moves defuse them — and the pilot says this, not
missed captures, is where most of the account's lost win% comes from.
