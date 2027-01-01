/* X-ray: why the engine wants a move, where its moves tend to land, and what
 * its net has learned to notice. See docs/engine-xray-spec.md.
 *
 * The page keeps the module's own caution. Two tests of one move are shown
 * side by side and named; a cell with too few games is drawn faint; a feature
 * nobody has a name for is called unnamed. Nothing here is worked out in the
 * browser except a colour.
 */

import { Board, parseFen, pieceNode, staticState } from "/board.js";

const PAGES = [["position", "This position"], ["atlas", "Hotspots"], ["net", "Inside the net"]];
const PIECES = ["pawn", "knight", "bishop", "rook", "queen", "king"];

/* What a piece is doing for the move. The server decides which; see `_role` in
 * trainer/xray.py. Shown in this order, and only the groups that have pieces. */
const JOBS = [
  ["target", () => "What the move goes after", "The pieces it takes or threatens to take."],
  ["threat", (me, other) => `${other} threats it has to respect`, "Because of these, other moves fail or lose something."],
  ["helper", (me) => `${me} pieces that make it work`, "Take one away and the move gets worse."],
  ["blocker", (me, other) => `${other} pieces in their own way`, "They block the answer their own side would like."],
  ["pinned", () => "Stuck in front of a king", "If one moves, its king is open to attack."],
  ["stake", (me) => `What ${me} would lose otherwise`, "Other moves leave these to be taken."],
  ["rival", () => "Why other moves fall short", "These stop another move from being just as good."],
  ["against", () => "What counts against it", "The move would be even better without these."],
];
const SHOWN = 3;         // pieces per group before the rest fold away
const LARGE = 25, MEDIUM = 12;    // win% that makes a piece decisive, or important

const signed = (value, digits = 1) => `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(digits)}`;
const percent = (value) => `${Math.round(value * 100)}%`;

export async function viewXray(query, ctx) {
  const page = PAGES.some(([name]) => name === query.get("page")) ? query.get("page") : "position";
  const { el, go } = ctx;
  // Over another page there is one position to look at and a bar above it.
  if (ctx.beside) return el("div", { class: "xr" }, await viewPosition(query, ctx));
  const body = await { position: viewPosition, atlas: viewAtlas, net: viewNet }[page](query, ctx);
  return el("div", { class: "xr" },
    el("div", { class: "chips xr-pages", role: "tablist" }, PAGES.map(([name, label]) => el("button", {
      class: `chip${name === page ? " on" : ""}`, role: "tab", "aria-selected": String(name === page),
      onClick: () => go("xray", name === "position" ? {} : { page: name }),
    }, label))),
    body);
}

/* ---------- one position ---------- */

async function viewPosition(query, { el, api, go, toast, onLeave, onPosition, beside }) {
  let fen = query.get("fen") || localStorage.getItem("atomic-xray-fen");
  if (!fen) fen = (await api("/api/new", {})).fen;
  let state;
  try {
    state = await api("/api/position", { fen });
  } catch (error) {
    // A bad saved position must not lock the page.
    localStorage.removeItem("atomic-xray-fen");
    throw error;
  }
  if (!beside) localStorage.setItem("atomic-xray-fen", fen);
  onPosition?.(fen);

  let alive = true;
  let ticket = 0;
  let layer = "search";
  let uci = query.get("uci");
  let answers = {};          // layer -> result, for the move being asked about
  onLeave(() => { alive = false; });

  const host = el("div", { class: "board-lg" });
  // Moving a piece asks about that move. It does not play it.
  const board = new Board(host, { onMove: (move) => ask(move) });
  board.setFlipped((query.get("side") || state.turn) === "black");

  const headline = el("p", { class: "xr-headline", "aria-live": "polite" });
  const title = el("h1", {}, "Why this move?");
  const layers = el("div", { class: "chips" });
  const jobs = el("div", { class: "xr-jobs" });
  const pieces = el("div", { class: "xr-pieces" });
  const numbers = el("details", { class: "disclosure quiet", hidden: true },
    el("summary", {}, "The numbers behind this"), layers, pieces);
  const fold = (name) => {
    const answer = el("span", { class: "sub" }, "looking…");
    const inside = el("div", { class: "xr-fold-body" });
    return { answer, inside, node: el("details", { class: "card xr-fold" }, el("summary", {}, el("strong", {}, name), answer), inside) };
  };
  const splitBox = fold("Pattern or calculation");
  const plansBox = fold("What each side wants");
  const failed = (box, message) => { box.answer.textContent = "not available"; box.inside.replaceChildren(el("p", { class: "sub" }, message)); };

  function reset(move = uci) {
    board.setState({ ...state, last: null });
    decorate(null, move);
  }

  /** Every piece with a job, by job. Pieces that could not be taken off count:
   * the reason they could not is itself the job. */
  const withJobs = (result) => [...(result?.untested || []), ...(result?.pieces || []).filter((row) => row.matters)]
    .filter((row) => row.group && row.group !== "material");

  function decorate(result, move = uci) {
    const marks = {};
    const count = {};
    for (const row of withJobs(result)) {
      count[row.group] = (count[row.group] || 0) + 1;
      if (count[row.group] <= SHOWN) marks[row.square] = `job-${row.group}`;
    }
    board.setDecorations({ marks, arrows: arrowOf(move) });
  }

  const arrowOf = (move, kind = "best") => (move ? [{ from: move.slice(0, 2), to: move.slice(2, 4), kind }] : []);

  /** One piece on its own, with the move that shows its job. */
  function point(row) {
    const mover = row.arrow && parseFen(state.fen)[row.arrow.from];
    // Red for the other side's move. Our own follow-ups start on a square that
    // may be empty until the move is played.
    const theirs = mover && (mover === mover.toUpperCase()) !== (state.turn === "white");
    const same = row.arrow && uci?.startsWith(row.arrow.from + row.arrow.to);
    board.setDecorations({ marks: { [row.square]: `job-${row.group}` },
      arrows: [...arrowOf(uci), ...(row.arrow && !same ? [{ ...row.arrow, kind: theirs ? "bad" : "hint" }] : [])] });
  }

  function jobRow(row, result) {
    const size = row.drop === undefined ? "" : Math.abs(row.drop) >= LARGE ? "decisive"
      : Math.abs(row.drop) >= MEDIUM ? "important" : "minor";
    const letter = row.piece === "knight" ? "n" : row.piece[0];
    const show = () => point(row);
    const rest = () => decorate(result);
    return el("div", { class: "xr-job", tabindex: "0", onPointerenter: show, onPointerleave: rest, onFocus: show, onBlur: rest },
      pieceNode(row.color === "white" ? letter.toUpperCase() : letter),
      el("div", {},
        el("div", { class: "xr-job-top" },
          el("strong", {}, `${row.piece[0].toUpperCase()}${row.piece.slice(1)} on ${row.square}`),
          size ? el("span", { class: `xr-size ${size}` }, size) : null),
        el("div", {}, row.text)));
  }

  function paintJobs(result) {
    jobs.textContent = "";
    const me = state.turn === "white" ? "White" : "Black";
    const other = me === "White" ? "Black" : "White";
    const all = withJobs(result);
    for (const [key, name, what] of JOBS) {
      const rows = all.filter((row) => row.group === key);
      if (!rows.length) continue;
      const more = rows.slice(SHOWN);
      jobs.append(el("section", { class: `xr-group ${key}` },
        el("h3", {}, name(me, other)), el("p", { class: "sub" }, what),
        rows.slice(0, SHOWN).map((row) => jobRow(row, result)),
        more.length ? el("details", { class: "disclosure quiet" }, el("summary", {}, `${more.length} more`),
          more.map((row) => jobRow(row, result))) : null));
    }
    const plain = result.pieces.filter((row) => row.matters && row.group === "material");
    if (plain.length) {
      jobs.append(el("details", { class: "disclosure quiet" },
        el("summary", {}, `${plain.length} ${plain.length === 1 ? "piece" : "pieces"} with no clear job`),
        el("p", { class: "sub" }, "Taking these off changes the comparison, but no line shows them doing anything in particular. "
          + `Usually that is only the material count: ${plain.map((row) => row.name).join(", ")}.`)));
    }
    if (!all.length && !plain.length) jobs.append(el("p", { class: "sub" }, "No single piece makes a real difference here."));
  }

  function paint() {
    layers.replaceChildren(...[["search", "With search"], ["net", "Net only"]].map(([name, label]) => el("button", {
      class: `chip${name === layer ? " on" : ""}`, "aria-pressed": String(name === layer),
      onClick: () => { layer = name; paint(); if (!answers[name]) load(name, ticket); },
    }, label)));
    const main = answers.search;
    numbers.hidden = !main || main instanceof Error || main.edge === null;
    if (main instanceof Error) {
      headline.textContent = main.message;
      jobs.textContent = "";
      return decorate(null);
    }
    if (!main) {
      headline.textContent = "Taking pieces off one at a time and searching again…";
      jobs.textContent = "";
      return decorate(null);
    }
    title.textContent = `Why ${main.san}?`;
    headline.textContent = main.headline;
    decorate(main);
    if (main.edge !== null) paintJobs(main);
    paintNumbers(answers[layer]);
  }

  /** The measurement itself, for whoever wants to check it. */
  function paintNumbers(result) {
    pieces.textContent = "";
    if (!result || result instanceof Error || result.edge === null) {
      pieces.append(el("p", { class: "sub" }, result ? result.message || result.headline : "Looking…"));
      return;
    }
    const rows = result.pieces.filter((row) => row.matters);
    const most = Math.max(...rows.map((row) => Math.abs(row.drop)), 1e-6);
    pieces.append(
      el("p", { class: "sub" }, layer === "search"
        ? `${result.san} is ${Math.abs(result.edge).toFixed(1)} win% ${result.edge < 0 ? "behind" : "ahead of"} the best alternative. How that changes when a piece is removed:`
        : `The net likes ${result.san} ${result.edge.toFixed(1)} pawns more than a typical move. How that changes when a piece is removed:`),
      ...rows.map((row) => el("div", { class: "xr-piece" },
        el("div", { class: "xr-piece-top" },
          el("strong", {}, row.name),
          el("span", { class: "xr-value" }, signed(-row.drop))),
        el("div", { class: `xr-bar${row.drop < 0 ? " against" : ""}` },
          el("i", { style: `width:${(100 * Math.abs(row.drop)) / most}%` })),
        el("div", { class: "sub" }, note(row)))));
    if (!rows.length) pieces.append(el("p", { class: "sub" }, "No single removal changes it by a meaningful amount."));
    if (result.untested.length) {
      pieces.append(el("p", { class: "sub" }, `Could not be tested (the position or the move becomes illegal): ${
        result.untested.map((row) => row.name).join(", ")}.`));
    }
  }

  function note(row) {
    const parts = [];
    if (row.drop < 0) parts.push("The move is better without it");
    else if (row.effect === "fails") parts.push("Without it, the move gets worse");
    else if (row.effect) parts.push("Without it, other moves catch up");
    if (row.placed === true) parts.push("it has to be on this square");
    if (row.placed === false) parts.push("its square matters little");
    return [...parts, ...row.relations].join(" · ") || "Its part in the move is indirect";
  }

  async function load(name, mine) {
    let result;
    try { result = await api("/api/xray", { fen, uci, layer: name }); } catch (error) { result = error; }
    if (!alive || mine !== ticket) return;
    answers[name] = result;
    paint();
  }

  async function ask(move) {
    const mine = ++ticket;
    uci = move;
    answers = {};
    layer = "search";
    reset(move);
    paint();
    await load("search", mine);
  }

  const sanButton = (move, text) => el("button", {
    class: "ghost xr-move", title: `Ask about ${move.san}`, onClick: () => ask(move.uci),
  }, text || move.san);

  function paintSplit(split) {
    const kind = { pattern: "Pattern", calculation: "Calculation", check: "In check" }[split.kind];
    splitBox.answer.textContent = kind;
    splitBox.inside.replaceChildren(el("p", {}, split.text));
    if (split.moves.length) {
      splitBox.inside.append(el("p", { class: "sub" }, "What the net likes on sight:"),
        el("div", { class: "row tight" }, split.moves.map((move) => sanButton(move, `${move.san} ${signed(move.score)}`))));
    }
    if (split.changes.length > 1) {
      splitBox.inside.append(el("p", { class: "sub" }, `Search changed its mind: ${split.changes.slice(-6).map((c) =>
        `${c.san} (${c.nodes.toLocaleString()})`).join(" → ")}.`));
    }
  }

  function paintPlans(plans) {
    const run = (free, who) => {
      const line = free.moves.map((move) => move.san).join(", then ");
      const end = { wins: " and wins", check: ", which is check", blocked: "", stuck: "" }[free.ends] || "";
      return el("p", {}, el("strong", {}, `${who}: `), free.ends === "blocked"
        ? "cannot be tested, a king is in check." : `${line || "nothing"}${end}.`);
    };
    const other = plans.turn === "white" ? "Black" : "White";
    const first = plans.mine.moves[0], theirs = plans.theirs.moves[0];
    plansBox.answer.textContent = [first && `${plans.turn === "white" ? "White" : "Black"}: ${first.san}`,
      theirs && `${other}: ${theirs.san}`].filter(Boolean).join(", ");
    plansBox.inside.replaceChildren(el("p", { class: "sub" }, "If the other side kept passing:"),
      run(plans.mine, plans.turn === "white" ? "White" : "Black"), run(plans.theirs, other));
    if (plans.forcing) {
      plansBox.inside.append(el("p", { class: "sub" }, "Only one or two moves are playable here, so there is no time for plans."));
    } else {
      const label = { plan: "keeps", sometimes: "sometimes keeps", "now or never": "now or never", untested: "not enough to test" };
      plansBox.inside.append(el("p", { class: "sub" }, "Play something else first. Is the move still good a turn later?"),
        el("table", {}, el("tbody", {}, plans.ideas.map((idea) => el("tr", {},
          el("td", {}, sanButton(idea)),
          el("td", {}, label[idea.kind]),
          el("td", { class: "num muted" }, idea.trials ? `${idea.kept} of ${idea.trials}` : "—"))))));
    }
  }

  const fill = async (path, box, painter) => {
    try {
      const result = await api(path, { fen });
      if (alive) painter(result);
    } catch (error) {
      if (alive) failed(box, error.message);
    }
  };

  board.setState(state);
  if (state.over) {
    headline.textContent = "The game is over here.";
    splitBox.node.hidden = plansBox.node.hidden = true;
  } else {
    headline.textContent = "Looking for the engine's move…";
    (async () => {
      let first = uci;
      try {
        const split = await api("/api/xray/split", { fen });
        if (!alive) return;
        paintSplit(split);
        first ||= split.best.uci;
      } catch (error) {
        if (!alive) return;
        failed(splitBox, error.message);
        if (!first) { headline.textContent = error.message; return; }
      }
      if (!ticket) await ask(first);
      if (alive) await fill("/api/xray/plans", plansBox, paintPlans);
    })();
  }

  const paste = el("input", { type: "text", placeholder: "Paste a FEN", "aria-label": "FEN", value: "" });
  const open = () => { if (paste.value.trim()) go("xray", { fen: paste.value.trim() }); };
  paste.addEventListener("keydown", (event) => { if (event.key === "Enter") open(); });

  return el("div", { class: "xr-position" },
    el("div", { class: "xr-board" }, host,
      el("p", { class: "sub" }, "Point at a piece in the list to see its part. Make any move on the board to ask about it."),
      el("div", { class: "row tight" }, ...(beside ? [] : [paste, el("button", { class: "ghost", onClick: open }, "Open")]),
        el("button", { class: "ghost", onClick: () => board.setFlipped(!board.flipped) }, "Flip"),
        el("button", { class: "ghost", onClick: () => (uci
          ? api("/api/move", { fen, uci }).then((next) => go("xray", { fen: next.fen }), (error) => toast(error.message))
          : null) }, "Play the move"),
        beside ? null : el("button", { class: "ghost", onClick: () => go("analysis", { fen }) }, "Analysis"))),
    el("div", { class: "xr-panel" },
      el("div", { class: "card" }, title, headline, jobs, numbers), splitBox.node, plansBox.node));
}

/* ---------- the atlas ---------- */

/* Diverging, centred on 1x, on a log scale so 2x and 0.5x are equally strong. */
function liftColour(lift) {
  const strength = Math.min(1, Math.abs(Math.log2(Math.max(lift, 0.05))) / 2);
  return `color-mix(in oklab, ${lift >= 1 ? "#3987e5" : "#e66767"} ${Math.round(strength * 100)}%, #383835)`;
}

async function viewAtlas(query, { el, api, go }) {
  const pick = {
    kind: query.get("kind") || "quiet", piece: query.get("piece") || "knight",
    phase: query.get("phase") || "", shelter: query.get("shelter") || "",
  };
  const data = await api(`/api/atlas?${new URLSearchParams(Object.entries(pick).filter(([, v]) => v))}`);
  if (!data.built) {
    return el("div", { class: "card" }, el("h2", {}, "Hotspots"),
      el("p", {}, "The atlas has not been built yet. It counts the engine verdicts you already have, so it takes well under a minute."),
      el("button", { onClick: async (event) => {
        event.target.disabled = true;
        event.target.textContent = "Building…";
        const job = await api("/api/jobs/start", { kind: "atlas", params: {} });
        const wait = async () => {
          const now = await api(`/api/job/${job.id}`);
          if (now.running) return setTimeout(wait, 1000);
          if (now.error) { event.target.textContent = now.error; return undefined; }
          return location.reload();
        };
        wait();
      } }, "Build it"));
  }

  const chips = (name, options) => el("div", { class: "chips", role: "group", "aria-label": name },
    options.map(([value, label]) => el("button", {
      class: `chip${pick[name] === value ? " on" : ""}`, "aria-pressed": String(pick[name] === value),
      onClick: () => go("xray", { page: "atlas", ...pick, [name]: value }),
    }, label)));

  const byCell = new Map(data.cells.map((cell) => [`${cell.files}/${cell.ranks}`, cell]));
  const drawn = data.cells.filter((cell) => cell.expected >= 3 || cell.best >= 3);
  const ranks = drawn.map((cell) => cell.ranks);
  const top = Math.max(1, ...ranks), bottom = Math.min(-1, ...ranks);
  const wide = Math.max(2, ...drawn.map((cell) => cell.files));
  const detail = el("div", { class: "card" });

  const where = (cell) => {
    const n = Math.abs(cell.ranks);
    const row = cell.ranks === 0 ? "level with the enemy king"
      : `${n} rank${n > 1 ? "s" : ""} ${cell.ranks < 0 ? "in front of" : "behind"} it`;
    const file = cell.files === 0 ? "same file" : `${cell.files} file${cell.files > 1 ? "s" : ""} to the side`;
    return `${file}, ${row}`;
  };

  function show(cell) {
    for (const node of grid.querySelectorAll(".on")) node.classList.remove("on");
    for (const node of grid.querySelectorAll(`[data-cell="${cell.files}/${cell.ranks}"]`)) node.classList.add("on");
    const enough = cell.wanted >= data.min_mine;
    detail.replaceChildren(
      el("h2", {}, `${pick.piece}: ${where(cell)}`),
      el("p", {}, el("strong", {}, `${cell.lift}× `), `as often as chance. Best ${cell.best.toLocaleString()} times; `
        + `${Math.round(cell.expected).toLocaleString()} expected.`),
      el("p", { class: "sub" }, cell.reliable
        ? `Holds in both halves of the games (${cell.halves.map((v) => `${v}×`).join(" and ")}).`
        : "Not reliable: too few games, or the two halves disagree."),
      el("p", {}, enough
        ? `When it was clearly the best move, you found it ${cell.found} of ${cell.wanted} times (${percent(cell.found / cell.wanted)}). `
          + (cell.their_wanted >= data.min_mine ? `Your opponents: ${percent(cell.their_found / cell.their_wanted)} of ${cell.their_wanted}.` : "")
        : `It was clearly the best move only ${cell.wanted} times in your games, too few to judge you on.`));
    if (cell.examples.length) {
      detail.append(el("p", { class: "sub" }, "Your costliest misses:"),
        el("div", { class: "xr-examples" }, cell.examples.map((item) => exampleCard(item))));
    }
  }

  const exampleCard = (item) => {
    const host = el("div", { class: "xr-mini" });
    const mini = new Board(host, { interactive: false, flipped: item.fen.split(" ")[1] === "b" });
    mini.setState(staticState(item.fen));
    mini.arrow(item.uci.slice(0, 2), item.uci.slice(2, 4));
    return el("div", { class: "xr-example" }, host,
      el("button", { class: "ghost", onClick: () => go("xray", { fen: item.fen, uci: item.uci }) }, `Why ${item.san}?`),
      el("div", { class: "sub" }, `You played ${item.played}, −${Math.round(item.loss)} win%`));
  };

  const grid = el("div", { class: "xr-grid", style: `--cols:${2 * wide + 1}` });
  for (let rank = top; rank >= bottom; rank--) {
    for (let file = -wide; file <= wide; file++) {
      const cell = byCell.get(`${Math.abs(file)}/${rank}`);
      const king = file === 0 && rank === 0;
      const known = cell && drawn.includes(cell);
      if (!known) {
        grid.append(el("div", { class: `xr-cell none${king ? " king" : ""}` }, king ? el("span", { class: "piece b p-bK" }) : null));
        continue;
      }
      grid.append(el("button", {
        class: `xr-cell${cell.reliable ? "" : " weak"}${king ? " king" : ""}`,
        style: `background:${liftColour(cell.lift)}`, dataset: { cell: `${cell.files}/${cell.ranks}` },
        title: `${where(cell)}: ${cell.lift}×, best ${cell.best} times${cell.reliable ? "" : " (not reliable)"}`,
        onClick: () => show(cell),
      }, cell.reliable ? `${cell.lift.toFixed(1)}` : ""));
    }
  }
  const first = [...drawn].filter((cell) => cell.reliable).sort((a, b) => b.lift - a.lift)[0];
  if (first) show(first);
  else detail.append(el("h2", {}, "No reliable cells"), el("p", { class: "sub" }, "Try fewer filters."));

  const r = data.replication.r;
  const spots = data.blind_spots;
  const standing = data.standing;
  return el("div", {},
    el("p", { class: "lede" }, "Where the engine's best moves land, compared with how often such a move was available. "
      + `Counted over ${data.positions.toLocaleString()} positions from ${data.games.toLocaleString()} of your games.`),
    el("div", { class: "xr-filters" },
      chips("piece", PIECES.map((name) => [name, name])),
      chips("kind", [["quiet", "Quiet moves"], ["check", "Checks"], ["capture", "Captures"]]),
      chips("phase", [["", "Any phase"], ["opening", "Opening"], ["middlegame", "Middlegame"], ["endgame", "Endgame"]]),
      chips("shelter", [["", "Any king"], ["sheltered", "King behind 2+ pawns"], ["bare", "Bare king"]])),
    el("div", { class: "xr-atlas" },
      el("div", { class: "card" }, grid,
        el("div", { class: "xr-scale" }, el("span", {}, "¼×"), el("i", {}), el("span", {}, "4×")),
        el("p", { class: "sub" }, "The king is the enemy's and you attack from below. Left and right are the same data, folded. "
          + "Faint cells without a number are not reliable."),
        r === null ? null : el("p", { class: "sub" }, `Two halves of the games agree at r = ${r.toFixed(2)} over ${data.replication.cells} cells (all pieces, ${pick.kind} moves).`),
        el("details", {}, el("summary", {}, "Show as a table"), el("div", { class: "scroll-x" }, el("table", {},
          el("thead", {}, el("tr", {}, ["Square", "Lift", "Best", "Expected", "Found when clear"].map((h) => el("th", {}, h)))),
          el("tbody", {}, [...drawn].sort((a, b) => b.lift - a.lift).map((cell) => el("tr", {},
            el("td", {}, where(cell)), el("td", { class: "num" }, `${cell.lift}×${cell.reliable ? "" : " ?"}`),
            el("td", { class: "num" }, cell.best), el("td", { class: "num" }, Math.round(cell.expected)),
            el("td", { class: "num" }, cell.wanted ? `${cell.found}/${cell.wanted}` : "—")))))))),
      detail),
    el("div", { class: "grid" },
      el("div", { class: "card" }, el("h2", {}, "When one move is clearly best"),
        el("p", { class: "sub" }, "How often you find it, beside your opponents in the same games. Costliest first."),
        el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, "Best move is a"), ["You", "Opponents", "Win% lost"].map((h) => el("th", { class: "num" }, h)))),
          el("tbody", {}, data.families.slice(0, 10).map((row) => el("tr", {
            class: "clickable", onClick: () => go("xray", { page: "atlas", kind: row.kind, piece: row.piece }),
          }, el("td", {}, row.kind === "quiet" ? `quiet ${row.piece} move` : `${row.piece} ${row.kind}`,
            row.weakness ? el("div", { class: "sub" }, "weaker than your opponents, beyond luck") : null),
          el("td", { class: "num" }, percent(row.rate)), el("td", { class: "num" }, percent(row.their_rate)),
          el("td", { class: "num" }, Math.round(row.lost).toLocaleString()))))),
        el("p", { class: "sub" }, spots.length
          ? `Single squares that stand out beyond luck: ${spots.map((cell) => `${cell.kind} ${cell.piece}, ${where(cell)}`).join("; ")}.`
          : "No single square stands out beyond luck.")),
      el("div", { class: "card" }, el("h2", {}, "Plans you never played"),
        el("p", { class: "sub" }, `The same quiet move stayed best for two or more of your turns ${standing.runs.toLocaleString()} times. `
          + `You never played it in ${standing.missed.toLocaleString()} of them, and in ${standing.costly.toLocaleString()} that cost 10 win% or more. The costliest:`),
        el("table", {}, el("tbody", {}, standing.worst.slice(0, 8).map((run) => el("tr", {
          class: "clickable", onClick: () => go("xray", { fen: run.fen, uci: run.uci }),
        }, el("td", {}, run.san), el("td", {}, `best for ${run.turns} turns`),
        el("td", { class: "num" }, `−${Math.round(run.lost)} win%`))))))));
}

/* ---------- inside the net ---------- */

async function viewNet(query, { el, api, go }) {
  const data = await api("/api/concepts");
  if (!data.built) {
    return el("div", { class: "card" }, el("h2", {}, "Inside the net"),
      el("p", {}, "Not built yet. From the atomic folder, run:"),
      el("p", { class: "mono" }, "python -m trainer.netconcepts"));
  }
  const only = query.get("show") || "unnamed";
  const list = data.features.filter((f) => only === "all" || (only === "named") === f.named);
  const boards = el("div", { class: "card xr-feature" });

  function show(feature, row) {
    for (const node of table.querySelectorAll("tr.on")) node.classList.remove("on");
    row?.classList.add("on");
    boards.replaceChildren(
      el("h2", {}, `Feature ${feature.id}`),
      el("p", {}, feature.named ? `Follows “${feature.closest}” (r = ${signed(feature.r, 2)}).`
        : `No name yet. The nearest thing we can name is “${feature.closest}”, and only loosely (r = ${signed(feature.r, 2)}).`),
      el("p", { class: "sub" }, `On in ${percent(feature.fires)} of positions. Deleting it changes the net's score by ${feature.size.toFixed(2)} pawns on average `
        + `(${feature.control.toFixed(2)} for a random edit), ${percent(feature.same_sign)} of the time in the same direction. `
        + `Shown from the side it belongs to; marked pieces switch it on most.`),
      el("div", { class: "xr-examples" }, feature.examples.map((item) => {
        const host = el("div", { class: "xr-mini" });
        const mini = new Board(host, { interactive: false, flipped: item.view === "black" });
        mini.setState(staticState(item.fen));
        mini.setDecorations({ marks: Object.fromEntries(item.squares.map((sq) => [sq, "heat2"])) });
        return el("div", { class: "xr-example" }, host,
          el("button", { class: "ghost", onClick: () => go("xray", { fen: item.fen }) }, "Open"));
      })));
  }

  const table = el("tbody", {}, list.map((feature) => {
    const row = el("tr", { class: "clickable", onClick: () => show(feature, row) },
      el("td", { class: "num" }, feature.id),
      el("td", {}, feature.named ? feature.closest : el("span", { class: "muted" }, "unnamed")),
      el("td", { class: "num" }, percent(feature.fires)), el("td", { class: "num" }, signed(feature.effect, 2)));
    return row;
  }));
  if (list.length) show(list[0], table.firstChild);
  else boards.append(el("p", { class: "sub" }, "Nothing in this group."));

  return el("div", {},
    el("p", { class: "lede" }, "What the net notices before any search. This is research: useful for finding ideas to test, not a list of rules."),
    el("div", { class: "card" }, el("h2", {}, "Ideas we can name"),
      el("p", { class: "sub" }, "How well each can be read from the net's first layer (50% is guessing), beside an untrained net with random weights. "
        + "Only the gap was learned."),
      el("div", { class: "scroll-x" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", {}, "Idea"), ["Atomic net", "Random net", "Learned"].map((h) => el("th", { class: "num" }, h)))),
        el("tbody", {}, [...data.probes].sort((a, b) => (b.auc - b.control) - (a.auc - a.control)).map((probe) => el("tr", {},
          el("td", {}, probe.text), el("td", { class: "num" }, percent(probe.auc)),
          el("td", { class: "num" }, percent(probe.control)),
          el("td", { class: "num" }, signed(100 * (probe.auc - probe.control), 0)))))))),
    el("div", { class: "xr-head" }, el("h2", {}, "Features it found by itself"),
      el("div", { class: "chips" }, [["unnamed", "Unnamed"], ["named", "Named"], ["all", "All"]].map(([value, label]) => el("button", {
        class: `chip${only === value ? " on" : ""}`, onClick: () => go("xray", { page: "net", show: value }),
      }, label)))),
    el("p", { class: "sub" }, `${data.causal} features passed every test: a second run found them too, and deleting them changes the score more than chance. `
      + `They came from ${data.latents.toLocaleString()} candidates, which together keep ${percent(data.fit.evaluation)} of the variation in the net's score.`),
    el("div", { class: "xr-net" },
      el("div", { class: "card scroll-y xr-list" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", { class: "num" }, "#"), el("th", {}, "Closest match"),
          el("th", { class: "num" }, "On in"), el("th", { class: "num" }, "Worth (pawns)"))), table)),
      boards));
}
