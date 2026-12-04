# Overnight phase 05 — subgroup and sequence mining

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/05-mining.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md` §7.1–§7.3
- `atomic/docs/explainability-phases.md` phase 05
- `atomic/trainer/diagnose.py` (phase 04; reuse `load_rows`, `Leak`)
- `atomic/trainer/concepts.py`, `atomic/trainer/store.py`

## Goal

Find **interpretable conjunctions** and **error trajectories** that are common
across positions, with held-out validation. This is the “what is common” layer
that exact-FEN clustering cannot provide.

Create `atomic/trainer/mining.py` (pure Python + stdlib; no new deps).

## 1. Subgroup discovery

Discretise rows into interpretable conditions only:

- `phase in {opening, middlegame, endgame}`
- `ply_band in {0-9, 10-19, 20-29, 30-39, 40+}`
- `fuse_before > 0`, `d_fuse_units > 0`, `latent_before > 0`, `intruders > 0`
- `my_captures >= 2`
- `material_band in {behind, level, ahead}` (±200 cp)
- `castled` (SAN `O-O`/`O-O-O`)
- `kings_adjacent`
- `speed in {bullet, blitz, correspondence}` (if available)
- `opp_band in {<1400, 1400-1699, 1700-1999, 2000+}` (if available)

Target: `judgement in ('mistake','blunder')`.

Algorithm (simple and deterministic):

- Start with every single condition that has support ≥ `MIN_SUPPORT` (default
  20).
- Beam search: keep the top `BEAM` (default 40) conjunctions by
  `lift * log1p(support)`, expand each with conditions not already present,
  deduplicate by frozenset, and keep up to 3 conditions.
- Metrics for a subgroup: `support` (moves), `errors`, `confidence`
  (error rate %), `base_rate`, `lift = confidence / base_rate`, `lost`
  (sum of loss), `share` (lost / total lost %), `avg_loss`.
- Keep rules with `support >= MIN_SUPPORT`, `lift >= 1.25`, and
  `confidence >= base_rate + 5` points (or a documented alternative).
- Held-out validation: sort games by `created_at`; the most recent 20% are the
  test set. Report train and test metrics separately. A rule that only exists
  in train is labelled `overfit?`.
- Return `list[Rule]` best-first. Include the condition list as a human string.

Do not use exact FEN or SAN as a condition; those do not generalise. Do not
mine unbounded continuous thresholds.

## 2. Sequence mining

Build per-game token sequences over **your** moves only, ordered by ply. Tokens:

- `quiet` / `capture` / `check`
- `fuse+` if `fuse_after > fuse_before`, `fuse-` if lower
- `material+` if the played move's explosion SEE > 0, `material-` if < 0
- `castle` if SAN is castling, `king` if SAN starts with `K`
- `intruder+` if `intruders` increases

Windows:

- For each mistake+ at index `i`, the **error window** is the 4 tokens before
  it (or fewer at the start of a game).
- Control windows are all other 4-token windows not followed by a mistake+.
- Count contiguous subsequences of length 2–4. With ~13k moves this is cheap.
- For each pattern: `support` (windows containing it), `errors` (windows
  followed by a mistake+), `confidence`, `lift` versus the base error rate.
- Keep `support >= 20`, `lift >= 1.3`; report the top 15.
- Also report the single most common pattern per mechanism, if useful.

Do not claim causality. Label this “association, validated on held-out games”.

## 3. Output

`mine_subgroups(rows) -> list[Rule]`
`mine_sequences(rows) -> list[SequenceRule]`
`render_report(subgroups, sequences, rows) -> str` — Markdown with:

- headline: base error rate, n moves, n games;
- subgroup table: conditions, support, confidence, lift, train/test, lost
  share, example `(game_id, ply)`;
- sequence table: pattern, support, confidence, lift, train/test;
- a short “how to read this” and “what this does not prove” section.

CLI: add `--mining` to `trainer.diagnose` **or** create
`python -m trainer.mining --account ... --out atomic/overnight/reports/mining.md`.
Either is fine; document it. Create the reports directory.

## Tests — `atomic/tests/test_mining.py`

Self-contained temp DB. At minimum:

1. **Planted subgroup**: 100 synthetic rows; 30 have `fuse_before>0` and
   `my_captures>=2`, of which 24 are mistakes; baseline error 10%. Assert the
   miner returns a rule containing both conditions with lift > 2 and support
   ≥ 20.
2. **Held-out**: put the planted rows in older games and a null distribution in
   the newest 20%; assert the rule is marked `overfit?` or its test lift is
   reported honestly. Then create a rule that holds in both and assert it is
   kept.
3. **Planted sequence**: a game sequence `quiet, quiet, fuse+, blunder` repeated
   enough times; assert the miner finds `quiet, quiet, fuse+` with lift > 2.
4. **No data**: empty rows returns empty lists and a report that says so.
5. Determinism: running twice returns the same top rule (sort by a stable key).

## Real-data report

After tests pass:

```powershell
python -m trainer.mining --account cbub96326 --out atomic/overnight/reports/mining.md
```

(or the diagnose `--mining` equivalent). Do not run FSF. Do not modify
`positions`.

## Acceptance check

```powershell
python -m pytest atomic/tests/test_mining.py -q
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.mining; print('ok')"
```

## Completion note

Write `tools/overnight/done/05-mining.md` with files, commands, the top 5
subgroup rules and top 5 sequences from the real report (or synthetic if no
data), and the overfit caveats.
