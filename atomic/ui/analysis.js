/* The analysis page: one board, one panel.
 *
 * The panel answers three questions in order: who is better, what matters in
 * this position, and what each good move is for. Any line can be played out on
 * the board with a sentence per move. Everything else (reports, practice, FEN)
 * is behind the ⋯ menu.
 *
 * Two layers of position, kept apart on purpose:
 *
 *   trail    the moves you are standing on: the game, or your own moves off it.
 *            The ideas and lines always describe `trail[cursor]`.
 *   preview  a line being played out from there. Stepping through it moves the
 *            board but not the panel, so what you are reading stays put.
 *
 * As everywhere in this UI the page decides nothing: legality, sentences and
 * the positions inside a line all come from the server.
 */

import { Board, staticState } from "/board.js";

const QUICK = { nodes: 100_000, multipv: 3 };
const DEEP = { nodes: 1_000_000, multipv: 3, extend: true };
const QUICK_DELAY = 110;    // a held arrow key should not queue a search a move
const DEEP_DELAY = 550;     // only once you have stopped on a position
const STEP_MS = 1150;       // autoplay: long enough to read one short sentence
const COSTLY = 10;          // win% lost before a move is worth stopping at

//: Which character of move to list. The letter is the shortcut.
const STYLES = [
  ["best", "Best", "b", ""],
  ["attack", "Attack", "a", "attacking"],
  ["defend", "Defend", "d", "defensive"],
  ["tricky", "Tricky", "t", "tricky"],
  ["simplify", "Simplify", "s", "simplifying"],
];
const STYLE_HINT = {
  best: "The engine's strongest moves",
  attack: "Moves that go at the king",
  defend: "Moves that take away the opponent's chances",
  tricky: "Moves with only one or two good answers",
  simplify: "Exchanges that clear the board",
};

const KEYS = [
  ["← →", "step through the moves or the line"],
  ["1 2 3", "play out that line"],
  ["Space", "play or pause"],
  ["Enter", "analyse from the move on the board"],
  ["Esc", "leave the line, then back to the game"],
  ["B A D T S", "best, attack, defend, tricky, simplify"],
  ["↓ ↑", "next or previous mistake"],
  ["[ ]", "newer or older game"],
  ["G", "choose a game"],
  ["F", "flip the board"],
];

const shortDate = (ms) => (ms
  ? new Date(ms).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })
  : "");

function outcomeOf(game) {
  if (!game.my_color) return "";
  if (!game.winner) return "Drew";
  return game.winner === game.my_color ? "Won" : "Lost";
}

const opponentOf = (game) => (game.my_color === "black" ? game.white : game.black) || "unknown";

function scoreText(line, turn) {
  const sign = turn === "white" ? 1 : -1;
  if (line.mate !== null && line.mate !== undefined) {
    return (sign * line.mate > 0 ? "M" : "−M") + Math.abs(line.mate);
  }
  if (line.cp === null || line.cp === undefined) return "";
  const pawns = (sign * line.cp) / 100;
  return (pawns > 0 ? "+" : pawns < 0 ? "−" : "") + Math.abs(pawns).toFixed(1);
}

export async function viewAnalysis(query, { el, api, go, toast, evalGraph, improveButton, onLeave, onPosition }) {
  document.body.classList.add("analysis-view");

  /* ---------- which game ---------- */

  const { games } = await api("/api/games?limit=1000");
  const fen = query.get("fen");
  let id = query.get("id");
  if (!id && !fen && !query.has("new")) {
    const last = localStorage.getItem("atomic-last-game");
    id = games.some((g) => g.id === last) ? last : games.find((g) => g.analysed)?.id;
  }
  const data = id ? await api(`/api/game/${encodeURIComponent(id)}`) : null;
  const game = data?.game || null;
  const plies = data?.plies || [];
  if (game) localStorage.setItem("atomic-last-game", game.id);

  const main = [];
  if (plies.length) {
    main.push({ fen: plies[0].fen });
    plies.forEach((move, i) => main.push({
      fen: plies[i + 1]?.fen || data.final_fen, san: move.san, uci: move.uci, move,
    }));
  } else {
    main.push({ fen: fen || (await api("/api/new", {})).fen });
  }

  /* ---------- state ---------- */

  let trail = main;
  let forkAt = null;       // index where `trail` leaves the game, or null
  let cursor = 0;
  let preview = null;      // { line, k, timer }
  let shown = null;        // the insight currently in the panel
  let wanted = null;       // a move whose line should play once it is known
  let ticket = 0;
  let quickTimer = null, deepTimer = null;
  const known = new Map(); // fen -> { deep, data }
  const nextMove = new Map(); // fen -> the best move, from the game or a line
  for (const move of plies) if (move.best_uci) nextMove.set(move.fen, move.best_uci);
  let style = localStorage.getItem("atomic-style") || "best";
  if (!STYLES.some(([name]) => name === style)) style = "best";
  let styleTimer = null;
  const styled = new Map(); // `${style} ${fen}` -> lines, or an Error
  const styledHere = () => styled.get(`${style} ${here().fen}`);
  /** The lines on offer right now: the engine's, or the chosen style's. */
  const linesNow = () => {
    if (!shown || shown.over) return [];
    const own = style === "best" ? shown.lines : styledHere();
    return Array.isArray(own) ? own : [];
  };

  const here = () => trail[cursor];
  const stepNow = () => (preview && preview.k > 0 ? preview.line.steps[preview.k - 1] : null);
  const fenNow = () => stepNow()?.fen || here().fen;
  const isMine = (move) => !game?.my_color || move.mover === game.my_color;
  const costly = (node) => node?.move && node.move.loss >= COSTLY;

  /* ---------- furniture ---------- */

  const boardHost = el("div", {});
  const board = new Board(boardHost, { onMove: (uci) => play(uci) });
  board.setFlipped((query.get("side") || game?.my_color) === "black");
  // A click on the board must not leave it holding the keyboard, or Space and
  // Enter would go to its square cursor instead of the line.
  boardHost.addEventListener("pointerup", () => setTimeout(() => board.grid.blur()));

  const barFill = el("div", { class: "fill" });
  const barScore = el("div", { class: "score" });
  const bar = el("div", { class: "evalbar", "aria-hidden": "true" }, barFill, barScore);
  const caption = el("div", { class: "an-caption", "aria-live": "polite" });
  const headline = el("h1", { class: "an-verdict" });
  const chance = el("span", { class: "an-chance" });
  const ideasBox = el("div", { class: "an-ideas" });
  const linesBox = el("div", { class: "an-lines" });
  const styleBar = el("div", { class: "an-styles", role: "group", "aria-label": "Kind of move" },
    STYLES.map(([name, label, key]) => el("button", {
      title: `${STYLE_HINT[name]} (${key.toUpperCase()})`, onClick: () => setStyle(name),
    }, label)));
  const movesBox = el("div", { class: "an-moves" });
  const reading = el("div", { class: "an-reading" },
    el("div", { class: "an-head" }, headline, chance), ideasBox,
    el("div", {}, styleBar, linesBox));
  const graph = plies.length ? evalGraph(plies, (index) => goTo(index + 1, true)) : null;

  /* ---------- the board ---------- */

  const zoneMarks = (zone, focus) => {
    const marks = {};
    for (const square of zone || []) marks[square] = "zone";
    for (const square of focus || []) marks[square] = "fuse";
    return marks;
  };

  /** The move to point at on the board as it stands, or null if none is known.
   * There is an arrow whenever there is a move to make: a style with nothing
   * to offer, or a search still running, falls back to the best move so far. */
  function bestNow() {
    const step = stepNow();
    if (step) return preview.line.steps[preview.k]?.uci || nextMove.get(step.fen);
    const { fen: at } = here();
    return (shown?.fen === at && linesNow()[0]?.uci)
      || known.get(at)?.data.lines[0]?.uci || nextMove.get(at);
  }

  function decorate(override = null) {
    const step = stepNow();
    const danger = shown?.fen === here().fen
      && shown.ideas?.find((idea) => idea.kind === "danger");
    const extra = override ? override.arrows
      // A threat made by the step is grey, so blue always means "best move".
      : step ? step.arrows.map((arrow) => ({ ...arrow, kind: arrow.kind === "best" ? "alt" : arrow.kind }))
        : danger?.arrows || [];
    const best = bestNow();
    const arrows = extra.filter((arrow) => arrow.from + arrow.to !== best?.slice(0, 4));
    if (best) arrows.push({ from: best.slice(0, 2), to: best.slice(2, 4), kind: "best" });
    board.setDecorations({ marks: override?.marks || (step ? zoneMarks(step.zone) : {}), arrows });
    if (!best) findBest();
  }

  /** At the end of a line nothing says what comes next, so ask. */
  const asked = new Set();
  async function findBest() {
    const now = fenNow();
    if (!stepNow() || asked.has(now)) return;
    asked.add(now);
    try {
      const { lines } = await api("/api/evaluate", { fen: now, ...QUICK });
      if (!lines.length) return;
      nextMove.set(now, lines[0].uci);
      if (fenNow() === now) decorate();
    } catch { asked.delete(now); }
  }

  /** Remember the moves inside each line: they answer the positions in it. */
  function learn(insight) {
    for (const line of insight.lines || []) {
      line.steps.forEach((step, i) => {
        const next = line.steps[i + 1];
        if (next && !nextMove.has(step.fen)) nextMove.set(step.fen, next.uci);
      });
    }
  }

  function paintBoard() {
    const step = stepNow();
    const node = here();
    const now = fenNow();
    const base = { ...staticState(now), ...(node.states?.[now] || {}) };
    board.setState(step
      ? { ...base, last: step.uci, blast: step.blast, check: step.check }
      : { ...base, last: node.uci || null, blast: node.blast || [] });
    decorate();
    onPosition?.(now);
  }

  /** Ask the referee what may be moved in the position on the board. */
  let legalTimer = null;
  function wantLegal() {
    clearTimeout(legalTimer);
    const node = here();
    const now = fenNow();
    node.states ||= {};
    if (node.states[now] || preview?.timer) return;
    legalTimer = setTimeout(async () => {
      try {
        const { legal, check, over } = await api("/api/position", { fen: now });
        node.states[now] = { legal, check, over };
        if (here() !== node || fenNow() !== now) return;
        // In place: a full repaint would restart the move's animation.
        Object.assign(board.state, node.states[now]);
        board.render();
      } catch (error) { toast(error.message); }
    }, 60);
  }

  /** The line that decides the verdict: the engine's first, unless any search
   * of this position, a style's included, has found a forced win or a faster one. */
  function topLine() {
    const found = STYLES.flatMap(([name]) => {
      const lines = styled.get(`${name} ${shown.fen}`);
      return Array.isArray(lines) ? lines : [];
    });
    const wins = [...shown.lines, ...found].filter((line) => line.mate > 0);
    return wins.sort((a, b) => a.mate - b.mate)[0] || shown.lines[0];
  }

  function paintHead() {
    const top = topLine();
    const forced = top?.mate ?? null;
    const white = shown.verdict.white;
    const side = shown.turn === "white" ? "White" : "Black";
    headline.textContent = forced > 0 ? `${side} wins by force in ${forced}` : shown.verdict.text;
    // With a forced win the headline already says how far away it is.
    chance.textContent = (forced === null
      ? `${Math.min(99, Math.round(Math.max(white, 100 - white)))}%, ` : "") + `${side} to move`;
  }

  /** The bar's reading for what is on the board: White's share, and the label.
   * A forced win counts down in moves; 100 would hide how far away it is. */
  function barReading() {
    const result = (text) => ({ white: { "1-0": 100, "0-1": 0 }[text] ?? 50, text: text === "1/2-1/2" ? "½" : text });
    if (shown.over) return result(shown.result);
    const step = stepNow();
    const line = step ? preview.line : topLine();
    if (!line) return { white: 50, text: "" };
    if (step) {
      const [men] = step.fen.split(" ");
      if (!men.includes("k")) return result("1-0");
      if (!men.includes("K")) return result("0-1");
    }
    const white = shown.turn === "white" ? line.win : 100 - line.win;
    if (line.mate === null || line.mate === undefined) {
      return { white, text: Math.min(99, Math.round(Math.max(white, 100 - white))) };
    }
    const plies = line.mate > 0 ? 2 * line.mate - 1 : -2 * line.mate;
    const left = Math.ceil((plies - (step ? preview.k : 0)) / 2);
    return left > 0 ? { white, text: `M${left}` } : result(white > 50 ? "1-0" : "0-1");
  }

  function paintBar() {
    if (!shown) return;
    const { white, text } = barReading();
    bar.classList.add("on");
    bar.classList.toggle("flipped", board.flipped);
    barFill.style.height = `${white}%`;
    barScore.textContent = text;
    barScore.classList.toggle("low", (white >= 50) !== board.flipped);
    barScore.classList.toggle("on-fill", white >= 50);
  }

  /* ---------- the panel ---------- */

  function paintCaption() {
    caption.textContent = "";
    const step = stepNow();
    if (step) {
      const last = preview.k === preview.line.steps.length;
      caption.append(
        el("b", {}, `${step.number}${step.side === "white" ? "." : "…"} ${step.san}`),
        el("span", {}, step.note || (last ? preview.line.outcome : "")),
        el("button", { class: "an-link", title: "Make this the position being analysed (Enter)",
          onClick: () => commit() }, "Analyse from here"));
      return;
    }
    const move = here().move;
    if (!move) {
      if (forkAt !== null && cursor > forkAt) {
        caption.append(el("span", {}, `Your line: ${here().san}`),
          el("button", { class: "an-link", title: "Esc", onClick: () => backToGame() }, "Back to the game"));
      } else {
        caption.append(el("span", { class: "muted" },
          game ? "Start of the game. Press → to step, ↓ for the first mistake."
            : "Play a move on the board to begin."));
      }
      return;
    }
    const number = `${Math.floor(move.ply / 2) + 1}${move.mover === "white" ? "." : "…"}`;
    caption.append(el("b", { class: costly(here()) ? move.judgement : "" }, `${number} ${move.san}`));
    if (costly(here())) {
      const better = move.best_san && move.best_uci !== move.uci;
      caption.append(
        el("span", {}, `Cost ${move.loss.toFixed(0)}%.${better ? ` ${move.best_san} was better.` : ""}`),
        better ? el("button", { class: "an-link", onClick: () => showBetter(move) },
          `Show ${move.best_san}`) : "");
    } else if (move.best_uci === move.uci) {
      caption.append(el("span", { class: "muted" }, "The engine's choice."));
    }
  }

  function paintInsight(insight) {
    shown = insight;
    reading.classList.remove("waiting");
    ideasBox.textContent = "";
    linesBox.textContent = "";
    styleBar.hidden = Boolean(insight.over);
    paintBar();
    if (insight.over) {
      headline.textContent = insight.result === "1-0" ? "White won"
        : insight.result === "0-1" ? "Black won" : "Draw";
      chance.textContent = "Game over";
      return;
    }
    paintHead();

    for (const idea of insight.ideas) {
      const show = () => { if (!preview) decorate({ marks: zoneMarks(idea.zone, idea.focus), arrows: idea.arrows }); };
      ideasBox.append(el("div", {
        class: `an-idea ${idea.kind}`, tabindex: "0",
        onMouseenter: show, onMouseleave: () => { if (!preview) decorate(); },
        onFocus: show, onBlur: () => { if (!preview) decorate(); },
        onClick: () => { exitPreview(); show(); },
      }, el("b", {}, idea.title), el("span", {}, idea.text)));
    }
    fillLines();
  }

  function fillLines() {
    linesBox.textContent = "";
    [...styleBar.children].forEach((button, i) => {
      button.classList.toggle("on", STYLES[i][0] === style);
      button.setAttribute("aria-pressed", String(STYLES[i][0] === style));
    });
    if (!shown || shown.over) return;
    const word = STYLES.find(([name]) => name === style)[3];
    const found = style === "best" ? shown.lines : styledHere();
    if (!found) linesBox.append(el("p", { class: "an-none" }, `Looking for ${word} moves…`));
    else if (found instanceof Error) linesBox.append(el("p", { class: "an-none" }, found.message));
    else if (!found.length) {
      linesBox.append(el("p", { class: "an-none" },
        `No ${word} move here that stays within 15% of the best.`));
    } else found.forEach((line, index) => linesBox.append(lineRow(shown, line, index)));
    paintLines();
  }

  function setStyle(name) {
    exitPreview();
    style = name;
    localStorage.setItem("atomic-style", name);
    fillLines();
    decorate();
    askStyle(0);
  }

  function askStyle(delay) {
    clearTimeout(styleTimer);
    const node = here(), name = style, key = `${name} ${node.fen}`;
    if (name === "best" || Array.isArray(styled.get(key))) return;
    styleTimer = setTimeout(async () => {
      let answer;
      try { answer = (await api("/api/style", { fen: node.fen, style: name })).lines; }
      catch (error) { answer = error; }
      styled.set(key, answer);
      // While a line is playing the list stays put; closing it repaints.
      if (here() !== node || style !== name || preview || !shown) return;
      fillLines();
      paintHead();
      paintBar();
      decorate();
    }, delay);
  }

  function lineRow(insight, line, index) {
    const played = trail === main && main[cursor + 1]?.uci === line.uci;
    const moves = el("div", { class: "an-pv" });
    line.steps.forEach((step, i) => {
      if (step.side === "white" || i === 0) {
        moves.append(el("i", {}, `${step.number}${step.side === "white" ? "." : "…"}`));
      }
      moves.append(el("button", {
        class: step.note ? "said" : "", title: step.note || null,
        onClick: (event) => { event.stopPropagation(); openLine(line, i + 1, false); },
      }, step.san), " ");
    });
    const row = el("div", { class: "an-line", onClick: () => openLine(line, 1, true) },
      el("span", { class: "an-score" }, scoreText(line, insight.turn)),
      el("div", { class: "an-body" },
        el("div", { class: "an-what" }, el("b", {}, line.san),
          played ? el("em", {}, "played") : "", " ", line.idea,
          line.cost >= 1 ? el("span", { class: "an-cost", title: "Win chance given up against the best move" },
            `−${line.cost.toFixed(0)}%`) : ""),
        line.why ? el("div", { class: "an-why" }, line.why) : null,
        moves,
        line.outcome ? el("div", { class: "an-outcome" }, line.outcome) : null),
      el("button", {
        class: "an-play", "aria-label": `Play out ${line.san}`, title: `Play out (${index + 1})`,
        onClick: (event) => { event.stopPropagation(); togglePlay(line); },
      }));
    row.line = line;
    row.number = index + 1;
    return row;
  }

  /** Mark where the preview is without rebuilding rows under the pointer. */
  function paintLines() {
    for (const row of linesBox.children) {
      if (!row.line) continue;    // a "looking for…" note, not a line
      const active = preview?.line === row.line;
      row.classList.toggle("active", active);
      row.querySelector(".an-play").textContent = active && preview.timer ? "❚❚" : `▶ ${row.number}`;
      row.querySelectorAll(".an-pv button").forEach((move, i) =>
        move.classList.toggle("current", active && i + 1 === preview.k));
    }
  }

  function paintMoves() {
    movesBox.textContent = "";
    const chip = (node, index, onClick, current) => {
      const ply = node.move?.ply;
      return el("button", {
        class: [current ? "current" : "", costly(node) ? node.move.judgement : "",
          node.move && !isMine(node.move) ? "theirs" : ""].join(" "),
        title: costly(node) ? `Cost ${node.move.loss.toFixed(0)}%` : null,
        onClick,
      }, ply !== undefined && ply % 2 === 0 ? el("i", {}, `${ply / 2 + 1}.`) : "", node.san);
    };
    main.forEach((node, index) => {
      if (index) {
        movesBox.append(chip(node, index, () => goTo(index, true),
          index === cursor && (forkAt === null || cursor <= forkAt)), " ");
      }
      if (forkAt === index && trail !== main) {
        movesBox.append(el("div", { class: "an-fork" },
          trail.slice(forkAt + 1).map((move, i) =>
            chip(move, i, () => goTo(forkAt + 1 + i), forkAt + 1 + i === cursor))));
      }
    });
    const current = movesBox.querySelector(".current");
    if (current) {
      const box = movesBox.getBoundingClientRect(), item = current.getBoundingClientRect();
      if (item.top < box.top) movesBox.scrollTop -= box.top - item.top + 8;
      else if (item.bottom > box.bottom) movesBox.scrollTop += item.bottom - box.bottom + 8;
    } else movesBox.scrollTop = 0;
  }

  /* ---------- asking the engine ---------- */

  function think() {
    clearTimeout(quickTimer); clearTimeout(deepTimer);
    askStyle(DEEP_DELAY / 2);
    const mine = ++ticket;
    const node = here();
    const have = known.get(node.fen);
    if (have) paintInsight(have.data);
    else { shown = null; reading.classList.add("waiting"); }

    const ask = async (budget, deep) => {
      try {
        const insight = await api("/api/insight", { fen: node.fen, ...budget });
        // Two searches can land out of order; never let the quick one win.
        if (deep || !known.get(node.fen)?.deep) known.set(node.fen, { deep, data: insight });
        learn(insight);
        if (mine !== ticket) return;
        // Swapping the lines under a preview would pull the page out from
        // under the reader. It is applied when the preview closes.
        if (preview) return;
        paintInsight(known.get(node.fen).data);
        decorate();
        playWanted();
      } catch (error) {
        if (mine !== ticket) return;
        reading.classList.remove("waiting");
        headline.textContent = "No analysis";
        chance.textContent = error.message;
      }
    };
    // The review already searched every position of an analysed game this
    // deeply, so asking for the same budget is answered from the cache.
    const quick = main.includes(node) && game?.nodes
      ? { nodes: game.nodes, multipv: 2 } : QUICK;
    if (!have) quickTimer = setTimeout(() => ask(quick, false), QUICK_DELAY);
    if (!have?.deep) deepTimer = setTimeout(() => ask(DEEP, true), DEEP_DELAY);
    else playWanted();
    if (have && !have.deep) playWanted();
  }

  function playWanted() {
    if (!wanted || !shown || shown.fen !== here().fen) return;
    const line = shown.lines.find((item) => item.uci === wanted);
    // Not among the quick lines: wait for the deep search before giving up.
    if (!line && !known.get(here().fen)?.deep) return;
    const missing = wanted;
    wanted = null;
    if (line) openLine(line, 1, true);
    else toast(`The deeper search no longer lists ${missing.slice(0, 2)}–${missing.slice(2, 4)}.`);
  }

  /* ---------- moving around ---------- */

  function refresh() {
    paintBoard();
    paintCaption();
    paintLines();
    paintBar();
    wantLegal();
  }

  function goTo(index, onMain = false) {
    if (onMain && forkAt !== null && index > forkAt) { trail = main; forkAt = null; }
    stopTimer();
    preview = null;
    wanted = null;
    cursor = Math.max(0, Math.min(index, trail.length - 1));
    paintMoves();
    think();
    refresh();
    const onGame = forkAt === null || cursor <= forkAt;
    if (graph && onGame) graph.moveCursor(Math.min(cursor, plies.length - 1));
    if (game && onGame) {
      history.replaceState(null, "",
        `#/analysis?id=${game.id}${cursor ? `&ply=${cursor - 1}` : ""}`);
    }
  }

  function backToGame() {
    if (forkAt === null) return;
    const at = forkAt;
    trail = main;
    forkAt = null;
    goTo(at);
  }

  /** Continue from here with new nodes, following the game while they match. */
  function extend(nodes) {
    const next = [...trail.slice(0, cursor + 1), ...nodes];
    let same = 0;
    while (same < next.length && same < main.length && next[same].fen === main[same].fen) same += 1;
    if (same === next.length) { trail = main; forkAt = null; }
    else { trail = next; forkAt = same - 1; }
    goTo(next.length - 1);
  }

  const asNode = (step) => ({ fen: step.fen, san: step.san, uci: step.uci, blast: step.blast });

  /** Make the previewed position the one being analysed. */
  function commit() {
    if (!stepNow()) return;
    extend(preview.line.steps.slice(0, preview.k).map(asNode));
  }

  async function play(uci) {
    const before = fenNow();
    const lead = stepNow() ? preview.line.steps.slice(0, preview.k).map(asNode) : [];
    stopTimer();
    try {
      const next = await api("/api/move", { fen: before, move: uci });
      if (fenNow() !== before) return;    // moved on while the server answered
      extend([...lead, { fen: next.fen, san: next.san, uci, blast: next.blast }]);
    } catch (error) { toast(error.message); }
  }

  /* ---------- playing a line out ---------- */

  function stopTimer() { if (preview?.timer) { clearInterval(preview.timer); preview.timer = null; } }

  function openLine(line, k, run) {
    if (!line.steps.length) return;
    stopTimer();
    preview = { line, k, timer: null };
    if (run && k < line.steps.length) {
      preview.timer = setInterval(() => {
        preview.k += 1;
        if (preview.k >= preview.line.steps.length) stopTimer();
        refresh();
      }, STEP_MS);
    }
    refresh();
  }

  function togglePlay(line) {
    if (preview?.line !== line) openLine(line, 1, true);
    else if (preview.timer) { stopTimer(); refresh(); }
    else openLine(line, preview.k >= line.steps.length ? 1 : preview.k + 1, true);
  }

  function exitPreview() {
    if (!preview) return;
    stopTimer();
    preview = null;
    const latest = known.get(here().fen);
    if (latest) paintInsight(latest.data);
    refresh();
  }

  function step(delta) {
    if (!preview) { goTo(cursor + delta); return; }
    stopTimer();
    const k = preview.k + delta;
    if (k < 1) { exitPreview(); return; }
    preview.k = Math.min(k, preview.line.steps.length);
    refresh();
  }

  function showBetter(move) {
    if (style !== "best") setStyle("best");
    goTo(cursor - 1);
    wanted = move.best_uci;
    playWanted();
  }

  function mistake(direction) {
    const from = forkAt !== null ? Math.min(cursor, forkAt) : cursor;
    for (let i = from + direction; i > 0 && i < main.length; i += direction) {
      if (costly(main[i]) && isMine(main[i].move)) { goTo(i, true); return; }
    }
    toast(direction > 0 ? "No more mistakes in this game." : "No earlier mistakes in this game.");
  }

  /* ---------- choosing a game ---------- */

  const place = game ? games.findIndex((g) => g.id === game.id) : -1;
  const openGame = (index) => {
    const next = games[index];
    if (next) go("analysis", { id: next.id });
    else toast("That is the end of your games.");
  };

  const search = el("input", {
    type: "text", placeholder: "Find an opponent, or paste a FEN", "aria-label": "Find a game",
    onInput: () => drawGames(),
    onKeydown: (event) => {
      if (event.key === "Escape") picker.hidden = true;
      if (event.key === "Enter") list.querySelector("button")?.click();
    },
  });
  const list = el("div", { class: "an-games" });
  const picker = el("div", { class: "an-picker", hidden: true }, search, list);

  function drawGames() {
    const text = search.value.trim();
    list.textContent = "";
    if (text.split("/").length === 8) {
      list.append(el("button", { onClick: () => go("analysis", { fen: text }) }, "Analyse this position"));
      return;
    }
    if (!text) list.append(el("button", { onClick: () => go("analysis", { new: 1 }) }, "Empty board"));
    const needle = text.toLowerCase();
    games.filter((g) => `${g.white} ${g.black} ${g.id}`.toLowerCase().includes(needle)).slice(0, 80)
      .forEach((g) => list.append(el("button", {
        class: g.id === game?.id ? "on" : "", onClick: () => go("analysis", { id: g.id }),
      },
      el("span", { class: `result ${outcomeOf(g).toLowerCase()}` }, outcomeOf(g)),
      el("b", {}, opponentOf(g)),
      el("span", { class: "muted" }, !g.analysed ? "not analysed"
        : g.blunders ? `${g.blunders} blunder${g.blunders > 1 ? "s" : ""}` : ""),
      el("span", { class: "muted" }, shortDate(g.created_at)))));
    if (!list.children.length) list.append(el("p", { class: "muted" }, "No game matches."));
  }

  function togglePicker() {
    picker.hidden = !picker.hidden;
    if (!picker.hidden) { menu.open = false; drawGames(); search.focus(); }
  }

  const menuBody = el("div", { class: "menu-body" });
  const menu = el("details", { class: "menu an-more" },
    el("summary", { "aria-label": "More", title: "More" }, "⋯"), menuBody);
  menu.addEventListener("toggle", () => {
    if (!menu.open) return;
    picker.hidden = true;
    const now = fenNow();
    const side = now.split(" ")[1] === "b" ? "black" : "white";
    const item = (label, onClick) => el("button", {
      onClick: () => { menu.open = false; onClick(); } }, label);
    menuBody.textContent = "";
    menuBody.append(
      item("X-ray this position", () => go("xray", { fen: now, side: board.flipped ? "black" : "white" })),
      item("Play this against the engine", () => go("play", { fen: now, side })),
      improveButton({ fen: now, side, label: game ? `vs ${opponentOf(game)}` : "Analysis board",
        source: game ? `review:${game.id}:${Math.max(0, cursor - 1)}` : null,
        ply: here().move?.ply ?? null }),
      item("Copy FEN", () => navigator.clipboard.writeText(now)
        .then(() => toast("FEN copied."), () => toast(now))));
    if (game) {
      if (data.puzzles?.length) {
        menuBody.append(item("Puzzles from this game", () => go("puzzles", { game: game.id })));
      }
      menuBody.append(
        item("Full report", () => go("review", { id: game.id, ply: cursor ? cursor - 1 : null })),
        el("a", { href: `https://lichess.org/${game.id}`, target: "_blank", rel: "noopener" }, "Open on Lichess"));
    }
    menuBody.append(el("dl", {}, KEYS.flatMap(([key, what]) => [el("dt", {}, key), el("dd", {}, what)])));
  });

  /* ---------- keyboard ---------- */

  const onKey = (event) => {
    if (event.target?.matches?.("input, select, textarea")) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    // Someone tabbing through the page expects Space and Enter to press things.
    if ((event.key === " " || event.key === "Enter")
      && event.target?.matches?.("button, a, summary")) return;
    const key = event.key;
    if (key === "ArrowRight") step(1);
    else if (key === "ArrowLeft") step(-1);
    else if (key === "ArrowDown") mistake(1);
    else if (key === "ArrowUp") mistake(-1);
    else if (key === "Home") goTo(0);
    else if (key === "End") goTo(trail.length - 1);
    else if ("123".includes(key)) { const line = linesNow()[+key - 1]; if (line) openLine(line, 1, true); }
    else if (key === " ") { const line = preview?.line || linesNow()[0]; if (line) togglePlay(line); }
    else if (key === "Enter") commit();
    else if (key === "Escape") {
      if (menu.open || !picker.hidden) { menu.open = false; picker.hidden = true; }
      else if (preview) exitPreview();
      else backToGame();
    }
    else if (key === "[") openGame(place - 1);
    else if (key === "]") openGame(place + 1);
    else if (key.toLowerCase() === "g") togglePicker();
    else if (key.toLowerCase() === "f") flip();
    else if (STYLES.some(([, , letter]) => letter === key.toLowerCase())) {
      setStyle(STYLES.find(([, , letter]) => letter === key.toLowerCase())[0]);
    }
    else return;
    event.preventDefault();
  };
  function flip() {
    board.setFlipped(!board.flipped);
    paintBar();
  }
  // A mouse click should not leave focus on a button, or Space would press it
  // again instead of playing the line.
  const onClick = (event) => {
    if (event.detail > 0) event.target.closest?.("button, .an-idea")?.blur();
    if (!event.target.closest?.(".an-bar")) { menu.open = false; picker.hidden = true; }
  };
  document.addEventListener("keydown", onKey);
  document.addEventListener("click", onClick);
  onLeave(() => {
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("click", onClick);
    [quickTimer, deepTimer, legalTimer, styleTimer].forEach(clearTimeout);
    stopTimer();
    ticket += 1;
  });

  /* ---------- layout ---------- */

  const nav = (label, title, onPress) => el("button", { title, "aria-label": title, onClick: onPress }, label);
  const page = el("div", { class: "an" + (graph ? "" : " no-game") },
    el("section", { class: "an-stage" },
      el("div", { class: "board-row" }, bar, boardHost),
      caption,
      graph,
      el("div", { class: "an-nav" },
        nav("⏮", "Start (Home)", () => goTo(0)),
        nav("◀", "Back (←)", () => step(-1)),
        nav("▶", "Forward (→)", () => step(1)),
        nav("⏭", "End (End)", () => goTo(trail.length - 1)),
        el("span", { class: "spacer" }),
        game ? nav("Previous mistake", "Previous mistake (↑)", () => mistake(-1)) : null,
        game ? nav("Next mistake", "Next mistake (↓)", () => mistake(1)) : null)),
    el("section", { class: "an-panel" },
      el("div", { class: "an-bar" },
        el("button", { class: "an-title", title: "Choose a game (G)", onClick: togglePicker },
          el("b", {}, game ? `vs ${opponentOf(game)}` : "Analysis board"),
          el("span", { class: "muted" }, game
            ? [outcomeOf(game) && `${outcomeOf(game)} as ${game.my_color}`, shortDate(game.created_at)]
              .filter(Boolean).join(", ")
            : "Choose a game")),
        place >= 0 ? nav("‹", "Newer game ([)", () => openGame(place - 1)) : null,
        place >= 0 ? nav("›", "Older game (])", () => openGame(place + 1)) : null,
        menu, picker),
      game && !plies.length
        ? el("p", { class: "muted" }, "This game hasn't been analysed yet, so its moves aren't here. "
            + "Run an analysis from Puzzles, or `trainer.cli analyse`.") : null,
      reading,
      movesBox));

  const ply = query.get("ply");
  goTo(ply === null ? 0 : Number(ply) + 1);
  return page;
}
