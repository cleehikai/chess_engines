# Handoff: stronger atomic engine, on the RTX 5070 laptop

Goal: an atomic engine that beats the best public ones, Varifish and
Atomic-Stockfish. Reasons, evidence and ranked ideas are in
`docs/stronger-engine-plan.md`. This file is how to set up and what to do next.

## Is a 5070 (12 GB) with 16 GB of RAM enough?

| Job | Enough? |
|---|---|
| Baseline, weakness tests, search ideas | Yes. These use the CPU only. |
| Confirming gains of +10 Elo or more | Yes, hours per test |
| Confirming gains of +3 to +5 Elo | Slow: 10,000-25,000 games, a night to several days |
| Training a net | GPU yes: Stockfish's trainer asks for 8 GB, and 12 GB clears it |
| Training, system RAM | Only just: the same guide's minimum is 16 GB. Close other programs and use one trainer at a time |
| Stockfish's full 800 GB data recipe | No, and not needed. Use tens of GB of atomic data |
| Generating 1 billion training positions | Possible but likely a week or more; the real bottleneck |

The engines play on the CPU, so **the GPU does nothing until stage 4**.

## Setup (Windows, PowerShell)

Needs Git, Python 3.13, a recent NVIDIA driver and about 5 GB of disk.

```powershell
git clone https://github.com/cleehikai/chess_engines.git
cd chess_engines\atomic
py -3.13 -m pip install "chess>=1.11" "pytest>=8.0" "zstandard>=0.22" "numpy>=1.26"
py -3.13 -m lab.setup_engines
```

If the repo is already there, `git pull` instead of cloning. Do not run it inside
WSL. `setup_engines` downloads Fairy-Stockfish, Varifish 0.10, Atomic-Stockfish,
the nets and one month of Lichess games, checks the SHA-256 of the champions and
games, runs all three engines and prints the GPU. It should end with three
`Mnps` lines. If Windows blocks an engine, that is SmartScreen or antivirus
reacting to an unsigned program.

Not in git, and not needed here: `data/lichess_token`, `data/trainer.sqlite` and
the other dumps. Copy them by hand if you want the trainer app there too.

## Stage 1: prove the setup

```powershell
py -3.13 -m pytest -q tests/test_horizon.py tests/test_rules.py
py -3.13 -m lab.baseline --quick
```

Pass: no test failures, and every step prints a result (about a minute in all).
`test_rules.py` shows as skipped unless the Rust core is built, which this work does
not need. The quick numbers mean
nothing; they only prove the pipeline.

## Stage 2: the real baseline (plug in, leave it alone; allow one to three hours)

```powershell
py -3.13 -m lab.baseline
```

It can be interrupted and re-run; finished steps are kept in `results/baseline/`.
Set Windows to "Best performance" and turn sleep off. Use fewer `--workers` if the
match results list `time` among the endings more than once or twice.

| Step | Question |
|---|---|
| `match-varifish-fairy` | How far ahead is the champion here? Expect +100 or more |
| `match-varifish-asf` | Is Varifish ahead of November's Atomic-Stockfish? Expect yes |
| `depth-fairy`, `depth-varifish` | Same positions, same neutral judge: are the champion's misses still few, quiet and not forced wins? |
| `blast-varifish` | Is its error still larger with more quiet blast threats? |

**Decision.** If error still clearly rises from `0-0` to `3-5` and `6-99`, go to
stage 3. If it is flat, idea 1 has lost its basis: skip to stage 4. Write the
numbers into `docs/stronger-engine-plan.md` either way.

## Stage 3: first improvement, no GPU

1. Install [MSYS2](https://www.msys2.org), then in its **UCRT64** shell:
   `pacman -S --needed git make curl mingw-w64-ucrt-x86_64-gcc`
2. `git clone https://github.com/Belzedar94/Atomic-Stockfish`, check out
   `5701bce1`, and in `src` run `make -j4 build ARCH=x86-64-bmi2 COMP=mingw`.
   `./atomic-stockfish.exe bench` must report 741199 nodes (checked on the first
   laptop). That is the base: tuned search plus Varifish's 0.9 net. Keep the executable.
3. Check whether Varifish's 0.10 net is better in it: same executable on both
   sides of `lab.duel`, with `--a-net` set to `data/atomic-73d9477660ed.nnue`.
   The better one becomes the base.
4. On a branch, widen the futility margin with the number of quiet moves that
   newly attack a piece next to the king. In `src/search.cpp`, start from the
   block guarded by `!pos.under_blast_threat()`. Compute it only where that
   pruning is considered: it costs speed, and speed is Elo.
5. Same number of positions searched in `bench` with the new term set to zero
   proves the patch is otherwise neutral. Then play it against the base:

```powershell
py -3.13 -m lab.duel --a NEW.exe --b BASE.exe --pairs 2000 --tc 8+0.08 --workers 6
```

Accept only if the whole Elo interval is above zero, then confirm at 40+0.4.
Decide `--pairs` beforehand: stopping when it looks good produces false wins. For
many patches, use [fastchess](https://github.com/Disservin/fastchess) with SPRT,
which is faster and may stop early safely. Drop the idea after three failures.

## Stage 4: training on the 5070

**Not built yet.** I found no public trainer for the champion's atomic net
format: it is Stockfish's SFNNv20 inputs under atomic rules, and Stockfish's own
[nnue-pytorch](https://github.com/official-stockfish/nnue-pytorch) knows only
chess. In order:

1. Ask aiorla (Varifish) and Belzedar (Atomic-Stockfish) whether they will share
   the trainer. It could save weeks.
2. Otherwise port the inputs, using `src/nnue/sfnn_v20/` in Atomic-Stockfish as
   the reference. **Gate:** load the published net into the trainer and match the
   engine's evaluation exactly on 1,000+ positions, including blasts, en passant
   and promotions, before training anything.
3. Generate data with Atomic-Stockfish's `make data-generator`, starting from
   positions where shallow and deep search disagree (`depth-*.json` shows the
   method).
4. Fine-tune the champion net rather than starting from nothing. Train **two**
   nets on equal amounts of data, hard positions against ordinary ones. That
   comparison is the experiment; one net alone proves nothing.
5. Test with `lab.duel` as in stage 3.

On 16 GB of RAM, WSL takes only half by default. If the trainer runs there, set
`memory=12GB` under `[wsl2]` in `%UserProfile%\.wslconfig`. If the GPU runs out of
memory, halve the batch size.

## Rules that keep results honest

- Never compare raw scores between engines; their centipawns differ by 1.58x.
- Never run anything else during a clock match.
- "Strongest" means beating the current release of *both* engines at 40+0.4. They
  change weekly: check their release pages, then update the pins in
  `lab/setup_engines.py`.
- Both engines and their nets are GPL-3. Publish derived work the same way, with
  credit.

## To continue with Claude Code there

Open it in `chess_engines` and say: *Read atomic/HANDOFF.md, run the setup and
stages 1 and 2, record the results in the plan, and start stage 3 if the decision
rule says so.*
