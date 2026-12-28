/* The phone page. Scoring follows Lichess: the first wrong move, or asking for
 * the solution, is a loss; a hint before any mistake makes the go casual. */
import { Analysis } from "./analysis.js";
import { Board } from "./board.js";
import { memory, Progress, VARIANTS } from "./progress.js";
import { play, position, view } from "./rules.js";

const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const words = (key) => key.replaceAll("-", " ");
const cap = (text) => text[0].toUpperCase() + text.slice(1);

const prefs = {
  variant: "atomic", rated: true, set: { atomic: "new", "3check": "new" }, open: {},
  ...memory.read("variant-puzzles.prefs", {}),
};
const save = () => memory.write("variant-puzzles.prefs", prefs);

let all = [], puzzle = null, go = null, loads = 0;
const session = { atomic: [], "3check": [] };

const board = new Board($("board"), {
  onMove: (uci) => (analysis.open ? analysis.move(uci) : tryMove(uci)),
});
const analysis = new Analysis(board);
const progress = new Progress(() => draw());

/* ---- choosing ---- */

function candidates() {
  const { done } = progress.state(prefs.variant), set = prefs.set[prefs.variant];
  const mine = all.filter((p) => p.v === prefs.variant);
  if (set === "missed") {
    return mine.filter((p) => done[p.id] && !done[p.id].w && !done[p.id].f)
      .sort((a, b) => done[a.id].t - done[b.id].t);
  }
  return mine.filter((p) => !done[p.id] && (set === "new" || p.themes.includes(set)));
}

/** One of the unseen puzzles nearest your rating. */
function choose() {
  const found = candidates(), others = found.filter((p) => p !== puzzle);
  const pool = others.length ? others : found;
  if (prefs.set[prefs.variant] === "missed") return pool[0];
  const { rating } = progress.state(prefs.variant);
  const near = pool.map((p) => [Math.abs(p.elo - rating) + Math.random() * 120, p])
    .sort((a, b) => a[0] - b[0]);
  return near[0]?.[1];
}

/* ---- playing ---- */

async function load(next, resumed = {}) {
  const mine = ++loads;
  puzzle = next || null;
  go = null;
  if (!puzzle) {
    delete prefs.open[prefs.variant];
    save();
    board.setFrozen(true);
    say(prefs.set[prefs.variant] === "missed" ? "Nothing left to retry" : "You finished this set",
      "Pick another set of puzzles below.");
    draw();
    return;
  }
  const start = position(puzzle.v, puzzle.fen), last = puzzle.setup?.[1] || null;
  const first = view(start, last);
  go = {
    pos: start, step: 0, played: [], hints: resumed.hints || 0, level: 0,
    over: false, settled: false, busy: true, frames: [{ san: "", view: first }], at: 0,
  };
  prefs.open[puzzle.v] = { id: puzzle.id, hints: go.hints };
  save();
  board.flipped = start.turn === "black";
  draw();
  say(`${cap(start.turn)} to move`, "Find the best move.");
  if (puzzle.setup) {
    board.setState({ ...view(position(puzzle.v, puzzle.setup[0])), legal: {} });
    await wait(450);
    if (mine !== loads) return;
    const made = play(position(puzzle.v, puzzle.setup[0]), last);
    first.blast = made.view.blast;
  }
  go.busy = false;
  board.setFrozen(false);
  board.setState(first);
  first.blast = [];
}

function settle(won) {
  if (go.settled) return;
  go.settled = true;
  const seen = !!progress.state(puzzle.v).done[puzzle.id];
  const rated = prefs.rated && !go.hints && !seen;
  delete prefs.open[puzzle.v];
  save();
  progress.add({ v: puzzle.v, id: puzzle.id, won, rated, elo: puzzle.elo, t: Date.now() });
  const change = rated ? progress.state(puzzle.v).done[puzzle.id]?.d ?? null : null;
  session[puzzle.v].push({ won, change });
  go.change = change;
  if (!rated) {
    go.why = seen ? "Not rated: you have tried this one before."
      : go.hints ? "Not rated: you used a hint." : "Not rated: rated is off.";
  }
}

function push(made) {
  go.pos = made.pos;
  go.frames.push({ san: made.san, uci: made.view.last, view: made.view });
  go.at = go.frames.length - 1;
  board.setState(made.view);
}

async function tryMove(uci) {
  if (!go || go.over || go.busy) return;
  const mine = loads, solver = go.pos.turn, made = play(go.pos, uci);
  const fits = puzzle.lines.filter((line) =>
    line[go.step] === uci && go.played.every((m, i) => line[i] === m));
  const wins = made.winner === solver;
  if (!fits.length && !wins) {
    settle(false);
    board.setState(go.frames.at(-1).view);
    board.mark(uci.slice(2, 4), "wrong");
    say(`${made.san} is not it`, "Keep trying, or see the solution.", "wrong");
    draw();
    return;
  }
  push(made);
  go.played.push(uci);
  go.step += 1;
  go.level = 0;
  const reply = wins ? null : fits[0][go.step];
  if (!reply) { finish(true); return; }
  say(`${made.san} is right`, "Keep going.", "right");
  go.busy = true;
  board.setFrozen(true);
  await wait(450);
  if (mine !== loads) return;
  push(play(go.pos, reply));
  go.played.push(reply);
  go.step += 1;
  go.busy = false;
  board.setFrozen(false);
}

function finish(solved) {
  const clean = solved && !go.settled && !go.hints;
  settle(clean);
  go.over = true;
  board.setFrozen(true);
  say(clean ? "Solved" : solved ? "Solved, with help" : "Solution", go.why || "", clean ? "right" : "");
  draw();
}

const answer = () =>
  puzzle.lines.find((line) => go.played.every((m, i) => line[i] === m)) || puzzle.lines[0];

function hint() {
  if (!go || go.over || go.busy) return;
  go.hints += 1;
  go.level = Math.min(go.level + 1, 2);
  if (!go.settled) { prefs.open[puzzle.v] = { id: puzzle.id, hints: go.hints }; save(); }
  const uci = answer()[go.step], from = uci.slice(0, 2), to = uci.slice(2, 4);
  board.setDecorations({
    marks: { [from]: "hint" }, arrows: go.level > 1 ? [{ from, to, kind: "hint" }] : [],
  });
  say(go.level > 1 ? "Play this move" : "This piece moves",
    go.settled ? "" : "This puzzle is no longer rated.");
}

async function reveal() {
  if (!go || go.over || go.busy) return;
  const mine = loads, rest = answer().slice(go.step);
  finish(false);
  for (const uci of rest) {
    await wait(550);
    if (mine !== loads) return;
    push(play(go.pos, uci));
    board.setFrozen(true);
    draw();
  }
}

function show(at) {
  go.at = Math.max(0, Math.min(at, go.frames.length - 1));
  board.setState({ ...go.frames[go.at].view, blast: [] });
  board.setFrozen(true);
  draw();
}

/* ---- drawing ---- */

function say(title, note, tone = "") {
  $("verdict").textContent = title;
  $("verdict").className = tone;
  $("note").textContent = note;
}

const signed = (n) => (n < 0 ? `−${-n}` : `+${n}`);

function draw() {
  const variant = prefs.variant, state = progress.state(variant), studying = analysis.open;
  if (!studying) document.body.dataset.variant = variant;
  for (const v of VARIANTS) $(`tab-${v}`).setAttribute("aria-pressed", !studying && v === variant);
  $("tab-analysis").setAttribute("aria-pressed", studying);
  $("analysis").hidden = !studying;
  $("puzzle").hidden = $("score").hidden = studying;
  $("a-return").hidden = !go?.over;
  $("rating").textContent = Math.round(state.rating) + (state.rd > 110 ? "?" : "");
  $("delta").textContent = go?.settled && go.change !== null ? signed(go.change) : "";
  const over = !!go?.over;
  $("hint").disabled = $("solution").disabled = !go || over;
  $("next").disabled = !go || !go.settled;
  $("rated").checked = prefs.rated;

  const left = go?.pos.remainingChecks;
  $("checks").hidden = !left;
  if (left) {
    const n = (k) => `${k} more check${k === 1 ? "" : "s"}`;
    $("checks").textContent = `White needs ${n(left.white)}, Black needs ${n(left.black)} to win.`;
  }

  $("steps").hidden = $("about").hidden = $("analyse").hidden = !over;
  if (over) {
    $("line").textContent = go.frames.slice(1).map((f, i) =>
      (i + 1 === go.at ? `[${f.san}]` : f.san)).join("  ");
    $("back").disabled = go.at === 0;
    $("forward").disabled = go.at === go.frames.length - 1;
    $("about").textContent = `Puzzle ${puzzle.elo}${variant === "3check" ? " (estimated)" : ""}. `
      + `${cap(puzzle.themes.map(words).join(", ") || "no theme")}.`;
  }

  $("streak").replaceChildren(...session[variant].slice(-12).map(({ won, change }) => {
    const chip = document.createElement("i");
    chip.className = won ? "won" : "";
    chip.textContent = change === null ? (won ? "✓" : "✗") : signed(change);
    return chip;
  }));
  drawSets(state);
  $("status").textContent = {
    loading: "Loading your progress.",
    synced: `Puzzles tried: ${Object.keys(state.done).length}. Progress saved.`,
    saving: "Saving.",
    waiting: "Can't reach your saved progress. Results are kept on this phone and sent later.",
    local: `Puzzles tried: ${Object.keys(state.done).length}. Progress is kept on this device.`,
  }[progress.status];
}

function drawSets({ done }) {
  const mine = all.filter((p) => p.v === prefs.variant), fresh = mine.filter((p) => !done[p.id]);
  const missed = mine.filter((p) => done[p.id] && !done[p.id].w && !done[p.id].f).length;
  const count = {};
  for (const p of fresh) for (const t of p.themes) count[t] = (count[t] || 0) + 1;
  const options = [["new", `All new (${fresh.length})`], ["missed", `Retry missed (${missed})`],
    ...Object.entries(count).sort((a, b) => b[1] - a[1]).map(([t, n]) => [t, `${cap(words(t))} (${n})`])];
  const chosen = prefs.set[prefs.variant];
  if (!options.some(([key]) => key === chosen)) options.push([chosen, `${cap(words(chosen))} (0)`]);
  const signature = JSON.stringify(options);
  if ($("set").dataset.signature !== signature) {
    $("set").dataset.signature = signature;
    $("set").replaceChildren(...options.map(([key, label]) => new Option(label, key)));
  }
  $("set").value = chosen;
}

/* ---- analysis ---- */

function study() {
  loads += 1;    // drop any puzzle animation still waiting
  memory.write("variant-puzzles.studying", true);
  analysis.enter();
  draw();
}

/** Back from analysis. A puzzle left half-way starts again from its position. */
function leaveStudy() {
  memory.write("variant-puzzles.studying", false);
  analysis.leave();
  board.flipped = false;
}

function backToPuzzle() {
  leaveStudy();
  if (!go?.over) { open(); return; }
  board.flipped = go.frames[0].view.turn === "black";
  show(go.at);
}

/* ---- start ---- */

function open() {
  const kept = prefs.open[prefs.variant];
  const same = kept && all.find((p) => p.id === kept.id);
  const done = progress.state(prefs.variant).done;
  load(same && !done[kept.id] ? same : choose(), same ? kept : {});
}

$("hint").onclick = hint;
$("solution").onclick = reveal;
$("next").onclick = () => load(choose());
$("back").onclick = () => show(go.at - 1);
$("forward").onclick = () => show(go.at + 1);
$("rated").onchange = (event) => { prefs.rated = event.target.checked; save(); };
$("set").onchange = (event) => {
  prefs.set[prefs.variant] = event.target.value;
  save();
  if (!go || go.settled || !candidates().includes(puzzle)) load(choose());
};
$("copy").onclick = async () => {
  const text = progress.backup();
  $("backup").value = text;
  try {
    await navigator.clipboard.writeText(text);
    $("kept").textContent = "Copied. Paste it somewhere safe.";
  } catch {
    $("backup").select();
    $("kept").textContent = "Select the text above and copy it.";
  }
};
$("restore").onclick = () => {
  try {
    progress.restore($("backup").value);
    $("kept").textContent = "Restored.";
    open();
  } catch {
    $("kept").textContent = "That text is not a backup, so nothing changed.";
  }
};
for (const v of VARIANTS) {
  $(`tab-${v}`).onclick = () => {
    if (v === prefs.variant) { if (analysis.open) backToPuzzle(); return; }
    if (analysis.open) leaveStudy();
    prefs.variant = v;
    save();
    open();
  };
}
$("tab-analysis").onclick = () => { if (!analysis.open) study(); };
$("a-return").onclick = backToPuzzle;
$("analyse").onclick = () => {
  analysis.set(puzzle.v, puzzle.fen, go.frames.slice(1).map((f) => f.uci), go.at,
    go.frames[0].view.turn === "black");
  study();
};
board.setState({ fen: "8/8/8/8/8/8/8/8 w - - 0 1", turn: "white", legal: {}, last: null, blast: [] });
draw();
try {
  const [data] = await Promise.all([
    fetch("puzzles.json").then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }),
    progress.start(),
  ]);
  all = data;
  $("keep").hidden = !progress.standalone;
  if (progress.standalone) navigator.serviceWorker?.register("sw.js").catch(() => {});
  if (memory.read("variant-puzzles.studying", false)) study(); else open();
} catch {
  say("The puzzles did not load", "Check your connection and open the page again.");
}
