# The learning track

The Learn tab is the part of the hub that answers "why". Puzzles give you a
position and a right answer; a lesson gives you a rule you can apply in the
next game. The two are joined by **theme tags**: every skill lists the tags its
drills use, and every puzzle carries tags emitted by the miner.

The source of truth is `variants/curriculum.py`. This file is the editorial
guide for extending it.

## How a skill is structured

```python
{
  "id": "counters",
  "name": "Counters are score",
  "level": "Core",                 # Core / Intermediate / Advanced
  "summary": "one sentence",
  "why": "the explanation, with the variant-specific reasoning",
  "cues": ["what to say at the board", ...],
  "mistakes": ["the common error", ...],
  "themes": ["counter-management", "third-check"],
  "diagrams": [{"fen", "caption", "note", "marks"?}],
  "drill": {"theme": "third-check", "label": "Drill third checks"},
}
```

The Learn view renders the lesson, creates a static board for each diagram, and
turns the drill into a link to the puzzle view filtered by the theme. The
Progress view then measures your first-attempt rate on that same theme.

## Atomic: the six skills

| Skill | Themes | What it teaches |
|---|---|---|
| Your king is a fuse box | `own-king-in-blast`, `king-blast` | non-local king safety; count your own non-pawns on the ring |
| Blast forks | `blast-fork`, `sacrifice`, `king-blast` | score the whole blast radius, not victim-minus-attacker |
| Defensive diffusion | `defensive-diffusion`, `own-king-in-blast` | move the fuse, block the capture square, or win first |
| Quiet moves | `quiet`, `no-capture-fortress` | the best move is often not a capture |
| Opening mines | `opening-trap`, `king-blast` | fuse patterns in the first ten moves |
| Conversion | `tb-conversion`, `long`, `promotion` | winning safely means removing your own fuses |

The atomic corpus already tags all of these (744 puzzles), so every drill has
material.

## 3-Check: the seven skills

| Skill | Themes | What it teaches |
|---|---|---|
| Counters are score | `counter-management`, `third-check` | track both counters; a one-check lead is winning |
| Close the diagonals | `opening-lines`, `king-lines` | keep lines to your king closed; open files second |
| Consecutive checks | `forcing-checks`, `check` | plan the second check before the first |
| The queen gets her two | `queen-check`, `forcing-checks` | an unopposed queen is a two-check threat |
| Answer check with check | `forcing-checks`, `check` | a block that checks is a better block |
| Mate still wins | `mate` | mating nets are often faster than check-chasing |
| Converting a check lead | `conversion`, `counter-management` | trade checking resources, not just material |

The 3-check corpus is mined checks-first, so `third-check`, `mate`,
`queen-check`, `king-lines`, `forcing-checks`, `opening-lines` and `conversion`
appear from the first run. `cross-check` is rarer in the wild; the skill
deliberately falls back to `forcing-checks` drills when the corpus has none.

## How to use it

1. Read one skill. Do not read all seven in a sitting.
2. Say its cues out loud before a game.
3. Drill the skill for ten minutes (the button goes straight to the matching
   puzzles).
4. Check Progress. A wide interval means the sample is small, not that you are
   bad at the skill. A theme is only called weak when its interval clears your
   overall rate.
5. Re-read the lesson after the drill; the diagram usually means something
   different once you have missed it in a game.

## Adding a skill

1. Add the entry to `variants/curriculum.py` under the right variant.
2. Give it at least one theme that already exists in the corpus (check the
   theme counts in the Learn or Puzzles tab).
3. Add a diagram FEN and verify it loads in both the server and the page. A
   broken diagram is a content bug; the server validates FENs before serving.
4. Add a cue that is a *checkable action*, not an adjective. "Name the
   non-pawn pieces on the eight squares around your king" is a cue; "be
   careful" is not.

## Why this is hand-written

A model can generate chess advice; it cannot be trusted to know which advice
survives the variant's rules. The atomic lesson "pawns are armour" is false in
standard chess and true here. The 3-check lesson "a queen gets two checks" has
specific exceptions (capture, absolute pin, cross-check block) that a generic
tip would miss. Each sentence in `curriculum.py` is therefore tied to a
rule-level fact or a measured engine term, and the sources are listed in the
Learn tab.
