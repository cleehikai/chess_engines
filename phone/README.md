# Phone puzzles

All atomic and 3-check puzzles as one web page, playable with the PC off.
The rules run in the browser (`src/vendor/chessops.js`, GPL-3.0-or-later).

```powershell
python -m threecheck.trainer.difficulty      # only after changing 3-check puzzles
python -m phone.build                        # writes phone/dist/
python -m http.server 8790 -d phone/dist     # try it locally
```

**Where it lives.** Static files on GitHub Pages, from the `gh-pages` branch:
<https://cleehikai.github.io/chess_engines/>. `python -m phone.deploy` rebuilds
and publishes; Pages must be on once (repo Settings, Pages, branch `gh-pages`).
After the first visit `src/sw.js` keeps the whole app on the phone, so it opens
offline. The same folder works on any static host over https.

**Progress** is in the browser's storage on that device, separate from the PC
trainer. "Back up or restore" moves it. Moving the app to another address
starts from zero, so back up first.

**Analysis** runs Fairy-Stockfish 14 on the device: `src/engine/fsf_14.*` from
`@lichess-org/stockfish-web` 0.6.1 (AGPL-3.0-or-later, licence beside it,
source at <https://github.com/lichess-org/stockfish-web>). It uses the built-in
evaluation, not the 47 MB nets the PC trainer loads. The engine needs shared
memory, so `src/sw.js` adds the two headers GitHub Pages cannot send; the page
reloads itself once the first time the engine is opened.

**Scoring** matches the PC trainer and Lichess: Glicko-2; the first wrong move
or asking for the solution is a loss; a hint first, or a puzzle tried before,
is not rated. `src/glicko.js` and `atomic/trainer/glicko.py` are tested against
each other in `atomic/tests/test_glicko.py`.

3-check difficulties are estimates (`threecheck/trainer/difficulty.py`). The
atomic ones are measured, but on four engine levels only.
