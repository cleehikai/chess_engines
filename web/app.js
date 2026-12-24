/* One page, two variants, five views.
 *
 * The server is the referee: every legal-move list, every puzzle answer and
 * every engine move comes from it. This file never decides whether a move is
 * legal — it renders what it was sent.
 */

import { Board, staticState } from "/board.js?v=__UI_BUILD__";

const $ = (id) => document.getElementById(id);
const TABS = [
  ["play", "Play"],
  ["puzzles", "Puzzles"],
  ["trainer", "Trainer"],
  ["learn", "Learn"],
  ["progress", "Progress"],
];

const VARIANTS = {
  atomic: { name: "Atomic", short: "Atomic" },
  "3check": { name: "3-Check", short: "3-Check" },
};

let VARIANT = new URLSearchParams(location.search).get("variant")
  || localStorage.getItem("variant")
  || window.__DEFAULT_VARIANT__
  || "3check";
if (!VARIANTS[VARIANT]) VARIANT = "3check";

const infoCache = {};
let viewTeardown = null;

/* ---------------------------------------------------------------- helpers */

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "onClick") node.addEventListener("click", value);
    else if (key === "onChange") node.addEventListener("change", value);
    else if (key === "style") node.setAttribute("style", value);
    else if (key === "html") node.innerHTML = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const num = (value) => value === null || value === undefined
  ? "—" : Number(value).toLocaleString();
const pct = (value, digits = 0) => `${Number(value || 0).toFixed(digits)}%`;
const titleCase = (s) => s ? s.charAt(0).toUpperCase() + s.slice(1) : s;

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Clipboard permission is not guaranteed on a local HTTP origin. The old
    // selection route still works and costs nothing to keep as a fallback.
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  area.remove();
  return ok;
}

function copyButton(label, textFor) {
  const button = el("button", { class: "ghost tiny" }, label);
  button.onclick = async () => {
    const ok = await copyText(textFor());
    button.textContent = ok ? "Copied" : "Copy failed";
    setTimeout(() => { button.textContent = label; }, 1200);
  };
  return button;
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (data.error) throw new Error(data.error);
  return data;
}

async function info(variant = VARIANT) {
  if (!infoCache[variant]) infoCache[variant] = await api(`/api/info?variant=${variant}`);
  return infoCache[variant];
}

function refreshHeader() {
  const toggle = $("variant-toggle");
  if (!toggle) return;
  toggle.textContent = "";
  for (const key of Object.keys(VARIANTS)) {
    toggle.append(el("button", {
      class: key === VARIANT ? "on" : "",
      onClick: () => setVariant(key),
    }, VARIANTS[key].name));
  }
  info().then((data) => {
    $("engine-name").textContent = data.engine;
    $("health").textContent = `${data.name} · ${data.puzzles} puzzles · `
      + (data.calibrated ? "rated" : "uncalibrated")
      + (data.version ? ` · ${data.version}` : "");
    $("health").title = data.build ? `build ${data.build}` : "";
    $("health").classList.toggle("warn", data.fallback || !data.calibrated);
  }).catch(() => {});
}

function setVariant(key) {
  if (!VARIANTS[key] || key === VARIANT) return;
  VARIANT = key;
  localStorage.setItem("variant", key);
  document.body.classList.toggle("v-3check", key === "3check");
  document.body.classList.toggle("v-atomic", key === "atomic");
  refreshHeader();
  // Keep the view, drop filters that belonged to the other variant's corpus.
  go(parseHash().name);
}

/* ---------------------------------------------------------------- routing */

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "play";
  const [name, queryString] = raw.split("?");
  return { name: name || "play", query: new URLSearchParams(queryString || "") };
}

function go(name, query = {}) {
  const params = new URLSearchParams(
    Object.entries(query).filter(([, value]) => value !== undefined && value !== null && value !== "")
  );
  const suffix = params.toString();
  const target = `#/${name}${suffix ? "?" + suffix : ""}`;
  if (location.hash === target) {
    // Changing variant on an unparameterised view produces the same hash, so
    // no `hashchange` fires. Render explicitly or the old variant's page stays
    // on screen with the new variant's toggle selected.
    route();
  } else {
    location.hash = target;
  }
}

function renderTabs(active) {
  const tabs = $("tabs");
  tabs.textContent = "";
  for (const [name, label] of TABS) {
    tabs.append(el("a", {
      href: `#/${name}`,
      class: name === active ? "active" : "",
    }, label));
  }
}

async function route() {
  if (viewTeardown) {
    try { viewTeardown(); } catch { /* the old view is already going away */ }
    viewTeardown = null;
  }
  const { name, query } = parseHash();
  const known = Object.fromEntries(TABS);
  const view = known[name] ? name : "play";
  document.body.classList.remove("trainer-full");
  renderTabs(view);
  refreshHeader();
  const main = $("view");
  main.textContent = "";
  main.append(el("div", { class: "spinner" }, "loading…"));
  try {
    let node;
    if (view === "play") node = await viewPlay();
    else if (view === "puzzles") node = await viewPuzzles(query);
    else if (view === "trainer") node = await viewTrainer();
    else if (view === "learn") node = await viewLearn();
    else node = await viewProgress();
    main.textContent = "";
    main.append(node);
  } catch (error) {
    main.textContent = "";
    main.append(el("div", { class: "empty" },
      el("div", {}, `Could not load this view: ${error.message}`),
      el("div", { class: "sub", style: "margin-top:8px" },
        "If the engine core is missing, run `python -m threecheck.lab.build_core` once.")));
  }
}

/* ---------------------------------------------------------------- shared UI */

function statCard(label, value, note) {
  return el("div", { class: "card stat" },
    el("div", { class: "label" }, label),
    el("div", { class: "big" }, value),
    note ? el("div", { class: "sub" }, note) : null);
}

function moveTag(variant, state) {
  if (variant === "atomic") {
    if (state.blast && state.blast.length) return "✹";
    return "";
  }
  const checks = state.checks;
  if (checks && checks.last_gave_check) {
    // SAN already carries "+" or "#"; only mark the game-ending third check
    // so the move list does not read "Qh5+ +".
    const giver = state.turn === "white" ? "black" : "white";
    return checks[giver] === 0 ? "●" : "";
  }
  return "";
}

function counterNode(state) {
  if (!state || state.variant !== "3check" || !state.checks) return null;
  const row = (label, colour, remaining) => {
    const given = 3 - remaining;
    return el("div", { class: "pips" },
      el("span", { class: "side-label" }, label),
      ...[0, 1, 2].map((i) => el("i", {
        class: `${colour}${i < given ? " done" : ""}`,
      })),
      el("span", { class: "need" },
        remaining === 0 ? "won" : `${remaining} check${remaining === 1 ? "" : "s"} to give`));
  };
  return el("div", {},
    row("White", "w", state.checks.white),
    row("Black", "b", state.checks.black));
}

function addMove(history, entry) {
  history.push(entry);
}

function moveList(history, currentPly = 0, onJump = null) {
  const list = el("div", { class: "movelist" });
  for (let i = 0; i < history.length; i += 2) {
    list.append(el("div", { class: "n" }, `${i / 2 + 1}.`));
    for (let offset = 0; offset < 2; offset += 1) {
      const index = i + offset;
      const entry = history[index];
      const ply = index + 1;
      list.append(el("div", {
        class: "mv" + (entry && ply === currentPly ? " current" : ""),
        onClick: entry && onJump ? () => onJump(ply) : null,
      }, entry ? `${entry.san}${entry.tag ? " " + entry.tag : ""}` : ""));
    }
  }
  return list;
}

function playerBar(name, meta, colour) {
  return el("div", { class: "player" },
    el("div", { class: "who" },
      el("span", { class: "dot" + (colour === "black" ? " black" : "") }),
      el("span", { class: "name" }, name)),
    el("div", { class: "meta" }, meta));
}

function fillSelect(select, options, value) {
  select.textContent = "";
  for (const opt of options) {
    select.append(el("option", { value: String(opt.value) }, opt.label));
  }
  if (value !== undefined) select.value = String(value);
}

/* ---------------------------------------------------------------- Play */

async function viewPlay() {
  const meta = await info();
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, "Play"),
      el("div", { class: "sub" }, `${meta.name}: ${meta.tagline}`)),
    el("p", { class: "lede" },
      "The board is the referee’s. Every move is validated on the server against "
      + "a perft-tested rules core, and the engine answers on the same node-budget "
      + "ladder the lab uses for measurement."
      + (meta.variant === "atomic"
        ? " WolfRandom adds three random moves for each side, kept only when the "
          + "atomic engine scores the position as balanced, then a normal game. "
          + "Copy the line to challenge someone or the PGN to analyse it later."
        : "")),
  );

  const boardHost = el("div", { id: "board-host", class: "board-lg" });
  const evalFill = el("div", { class: "fill" });
  const evalScoreEl = el("div", { class: "score" });
  const evalBar = el("div", { class: "evalbar" },
    evalFill, el("div", { class: "even" }), evalScoreEl);
  const boardRow = el("div", { class: "board-row play-board-row" },
    evalBar, boardHost);
  const playerTop = el("div", { class: "player" });
  const playerBottom = el("div", { class: "player" });
  const status = el("div", { class: "verdict" }, "—");
  const statusDetail = el("div", { class: "sub" });
  const counterHost = el("div", {});
  const movesHost = el("div", {});
  const levelSelect = el("select");
  const sideSelect = el("select");
  const eloNote = el("div", { class: "sub", style: "margin-top:8px" });
  const radarHost = el("div", { class: "radar-out" });
  const radarBtn = el("button", { class: "ghost wide" }, "Show board radar");
  const openingHost = el("div", { class: "opening-out" });
  const modeChips = el("div", { class: "chips" });
  const windowSelect = el("select");
  const wolfOptions = el("div", {});
  const importInput = el("input", {
    type: "text",
    placeholder: "1. a4 b6 2. Ra3 e5 3. d3 Ba6",
  });
  const newBtn = el("button", {
    class: "primary wide", onClick: () => newGame(),
  }, "New game");
  const navInfo = el("span", { class: "sub mono", style: "margin-left:auto" });
  const startBtn = el("button", {
    class: "ghost tiny", title: "Start position (Home)", onClick: () => goToPly(0),
  }, "⏮");
  const prevBtn = el("button", {
    class: "ghost tiny", title: "Previous move (←)", onClick: () => stepBack(),
  }, "←");
  const nextBtn = el("button", {
    class: "ghost tiny", title: "Next move (→)", onClick: () => goToPly(viewPly + 1),
  }, "→");
  const lastBtn = el("button", {
    class: "ghost tiny", title: "Return to the game (End)", onClick: () => goToPly(history.length),
  }, "⏭");
  const analysisBtn = el("button", {
    class: "ghost tiny", onClick: () => toggleAnalysis(),
  }, "Analyse game");
  const takebackBtn = el("button", {
    class: "ghost tiny",
    title: "Step back and play a different move (T)",
    onClick: () => toggleTakeback(),
  }, "Takebacks off");
  const fullscreenBtn = el("button", {
    class: "ghost tiny", title: "Toggle fullscreen", onClick: () => toggleFullscreen(),
  }, "⛶ Fullscreen");
  const analysisStatus = el("div", { class: "sub" });
  const analysisBody = el("div", { class: "analysis" });
  const analysisCard = el("div", { class: "card", hidden: true },
    el("h2", {}, "Analysis", el("span", { class: "right" }, analysisStatus)),
    analysisBody);

  const openingControls = meta.variant === "atomic"
    ? el("div", { style: "margin-top:12px" },
        el("label", { class: "field" }, "Opening"),
        modeChips,
        wolfOptions)
    : null;

  const side = el("div", { class: "side" },
    el("div", { class: "card" },
      el("h2", {}, "Status"),
      status, statusDetail, counterHost,
      el("div", { class: "row", style: "margin-top:10px" },
        analysisBtn, fullscreenBtn, takebackBtn)),
    analysisCard,
    el("div", { class: "card" },
      el("h2", {}, "Opponent"),
      eloNote,
      el("label", { class: "field", for: "level" }, "Strength"),
      levelSelect,
      el("label", { class: "field", for: "side", style: "margin-top:10px" }, "You play"),
      sideSelect,
      openingControls,
      el("div", { class: "row", style: "margin-top:12px" },
        newBtn,
        el("button", {
          class: "ghost wide", title: "Flip board (F)", onClick: () => flipBoard(),
        }, "Flip")),
      openingHost),
    el("div", { class: "card" },
      el("h2", {}, "Moves"),
      movesHost,
      el("div", { class: "row tight", style: "margin-top:8px;align-items:center" },
        startBtn, prevBtn, nextBtn, lastBtn, navInfo),
      el("div", { class: "row", style: "margin-top:8px" },
        copyButton("Copy PGN", () => gamePgn()))),
    el("div", { class: "card" },
      el("h2", {}, "Board radar"),
      el("p", { class: "sub", style: "margin-bottom:9px" },
        meta.variant === "atomic"
          ? "Show every fuse next to both kings and the captures that would explode a king."
          : "Show every check available to both sides, and the counters."),
      radarBtn, radarHost),
  );

  wrap.append(el("div", { class: "split" },
    el("div", { class: "wide", style: "flex:0 0 auto" },
      el("div", { class: "round" }, playerTop, boardRow, playerBottom)),
    side));

  const board = new Board(boardHost, { onMove: (uci) => humanMove(uci) });

  let state = null;          // the position currently on the board
  let liveState = null;      // the actual end of the game
  let history = [];
  let viewPly = 0;           // plies shown; equals history.length when live
  let stateCache = new Map();
  let navToken = 0;
  let busy = false;
  let generating = false;
  let human = "white";
  let generation = 0;
  let openingInfo = null;
  let analysisOn = false;
  let analysisToken = 0;
  let analysisTimer = null;
  let analysisCache = new Map();
  let evalWhiteShare = 50;
  let evalText = "";
  let takebackOn = localStorage.getItem("takebackMode") === "1";
  let openingMode = meta.variant === "atomic"
    ? (localStorage.getItem("openingMode") === "wolf" ? "wolf" : "standard")
    : "standard";

  const meta_info = meta;

  function level() {
    return meta_info.levels.find((item) => String(item.nodes) === levelSelect.value)
      || meta_info.levels[0];
  }

  function atLive() {
    return !!liveState && viewPly === history.length;
  }

  // Reviewing an earlier position is normally read-only. With takebacks on,
  // a human-turn position also becomes playable: the move made there replaces
  // every move after it, so ← can undo a mistake and the board lets you retry.
  function takebackReady() {
    return takebackOn && !!liveState && !busy && !generating
      && !!state && !state.over && viewPly < history.length
      && state.turn === human;
  }

  function syncBoardFreeze() {
    board.setFrozen(busy || generating || (!atLive() && !takebackReady()));
  }

  function toggleTakeback() {
    takebackOn = !takebackOn;
    localStorage.setItem("takebackMode", takebackOn ? "1" : "0");
    syncBoardFreeze();
    renderNav();
    updateStatus();
  }

  function myTurn() {
    return !!liveState && !busy && !generating
      && !!state && !state.over && state.turn === human
      && (atLive() ? !liveState.over : takebackReady());
  }

  function windowValue() {
    return Number(windowSelect.value) || 1;
  }

  function analysisScore(line, turn, digits = 2) {
    const sign = turn === "white" ? 1 : -1;
    if (line.mate !== null && line.mate !== undefined) {
      const mate = sign * line.mate;
      return (mate > 0 ? "#" : "#−") + Math.abs(mate);
    }
    if (line.cp === null || line.cp === undefined) return "—";
    const pawns = (sign * line.cp) / 100;
    return (pawns > 0 ? "+" : pawns < 0 ? "−" : "") + Math.abs(pawns).toFixed(digits);
  }

  // Older servers did not send `win`, and a missing value must not take the
  // panel down (or leave the bar stuck at 50%). Recompute the same logistic
  // from the score when it is absent.
  function lineWin(line) {
    const sent = line && line.win !== null && line.win !== undefined
      ? Number(line.win) : NaN;
    if (Number.isFinite(sent)) return Math.max(0, Math.min(100, sent));
    if (line && line.mate !== null && line.mate !== undefined) {
      return line.mate > 0 ? 100 : 0;
    }
    if (line && line.cp !== null && line.cp !== undefined) {
      const cp = Math.max(-2000, Math.min(2000, Number(line.cp)));
      return 100 / (1 + Math.exp(-0.00368208 * cp));
    }
    return 50;
  }

  function whiteWinPct(line, turn) {
    const pov = lineWin(line);
    return turn === "white" ? pov : 100 - pov;
  }

  function drawEvalBar() {
    const on = !!evalText;
    evalBar.classList.toggle("on", on);
    boardRow.classList.toggle("has-eval", on);
    if (!on) return;
    const share = Number(evalWhiteShare);
    const clamped = Number.isFinite(share) ? share : 50;
    const white = Math.max(2, Math.min(98, clamped));
    evalFill.style.height = `${white}%`;
    const whiteAhead = clamped >= 50;
    // The number follows the winning side to whichever end of the bar the
    // board's orientation put it, exactly like Lichess.
    const scoreAtTop = board.flipped ? whiteAhead : !whiteAhead;
    evalScoreEl.textContent = evalText;
    evalScoreEl.classList.toggle("low", !scoreAtTop);
    evalScoreEl.classList.toggle("on-fill", whiteAhead);
  }

  function setEvalBar(whiteShare, text) {
    evalWhiteShare = whiteShare;
    evalText = text;
    drawEvalBar();
  }

  function clearEvalBar() {
    evalWhiteShare = 50;
    evalText = "";
    drawEvalBar();
  }

  function setBoardOrientation(flipped) {
    board.setFlipped(flipped);
    evalBar.classList.toggle("flipped", flipped);
    drawEvalBar();
  }

  function flipBoard() {
    setBoardOrientation(!board.flipped);
  }

  function toggleFullscreen() {
    if (document.fullscreenElement) {
      const exiting = document.exitFullscreen?.();
      exiting?.catch?.(() => {});
    } else {
      const entering = document.documentElement.requestFullscreen?.();
      entering?.catch?.(() => {});
    }
  }

  function gamePgn() {
    const result = liveState && liveState.over ? liveState.result : "*";
    const now = new Date();
    const date = `${now.getFullYear()}.${String(now.getMonth() + 1).padStart(2, "0")}`
      + `.${String(now.getDate()).padStart(2, "0")}`;
    const white = human === "white" ? "You" : "Engine";
    const black = human === "black" ? "You" : "Engine";
    const header = [
      `[Event "${openingInfo ? "WolfRandom" : "Casual"}"]`,
      '[Site "Variant Lab"]',
      `[Date "${date}"]`,
      `[White "${white}"]`,
      `[Black "${black}"]`,
      `[Result "${result}"]`,
      `[Variant "${VARIANT === "3check" ? "ThreeCheck" : "Atomic"}"]`,
    ];
    const sans = history.map((entry) => entry.san);
    const body = [];
    for (let i = 0; i < sans.length; i += 2) {
      body.push(`${i / 2 + 1}.`, sans[i]);
      if (i + 1 < sans.length) body.push(sans[i + 1]);
    }
    body.push(result);
    return `${header.join("\n")}\n\n${body.join(" ")}`;
  }

  function renderOpening() {
    openingHost.textContent = "";
    if (!openingInfo) return;
    const attempts = openingInfo.attempts
      ? `${openingInfo.attempts} random line${openingInfo.attempts === 1 ? "" : "s"} tested`
      : "";
    const window = openingInfo.window ? Math.abs(Number(openingInfo.window[1])) : null;
    const balanced = openingInfo.eval !== null && openingInfo.eval !== undefined
      && window !== null && Math.abs(openingInfo.eval) <= window;
    openingHost.append(...[
      el("div", { class: "sub", style: "margin-top:10px" }, "WolfRandom opening"),
      el("div", { class: "mono", style: "font-size:12px;margin:4px 0;line-height:1.5" },
        openingInfo.pgn),
      el("div", { class: "row", style: "margin-top:4px;align-items:center" },
        el("span", { class: "tag " + (balanced ? "good" : "warn") },
          `start eval ${openingInfo.eval_text} · ${balanced ? "balanced" : "outside"}`),
        el("span", { class: "sub" },
          (window !== null ? `window ±${window.toFixed(2)}` : "")
          + (attempts ? ` · ${attempts}` : ""))),
      openingInfo.warning
        ? el("div", { class: "sub", style: "margin-top:4px;color:var(--warn)" },
          openingInfo.warning)
        : null,
      el("div", { class: "row", style: "margin-top:6px" },
        copyButton("Copy line", () => openingInfo.pgn)),
    ].filter(Boolean));
  }

  function renderMode() {
    if (meta.variant !== "atomic") return;
    for (const chip of modeChips.children) {
      chip.classList.toggle("on", chip.dataset.mode === openingMode);
    }
    newBtn.textContent = openingMode === "wolf" ? "New WolfRandom game" : "New game";
    wolfOptions.hidden = openingMode !== "wolf";
  }

  function updatePlayers() {
    const lvl = level();
    const engineColour = human === "white" ? "black" : "white";
    playerTop.textContent = "";
    playerTop.append(...playerBar(meta_info.engine,
      `${lvl.label} · ${lvl.elo}`, engineColour).childNodes);
    playerBottom.textContent = "";
    playerBottom.append(...playerBar("You", titleCase(human), human).childNodes);
  }

  function updateStatus() {
    if (!state) return;
    const live = liveState || state;
    if (generating) {
      status.textContent = "Generating a balanced WolfRandom opening…";
      status.className = "verdict";
    } else if (busy) {
      status.textContent = "Engine thinking…";
      status.className = "verdict";
    } else if (!atLive()) {
      if (takebackReady()) {
        status.textContent = "Your move — take back";
      } else {
        status.textContent = viewPly === 0
          ? "Start position."
          : `Reviewing move ${viewPly} of ${history.length}.`;
      }
      status.className = "verdict";
    } else if (live.over) {
      if (live.result === "1/2-1/2") status.textContent = "Draw.";
      else {
        const you = human === "white" ? "1-0" : "0-1";
        status.textContent = live.result === you ? "You win." : "Engine wins.";
      }
      status.className = "verdict done";
    } else {
      status.textContent = (myTurn() ? "Your move" : "Engine to move")
        + (state.check ? " — check" : "");
      status.className = "verdict";
    }
    const detail = [
      state.last ? `Last move: ${state.san || state.last}` : null,
      !atLive()
        ? (takebackReady()
          ? "Takeback mode — play a move here to rewrite the game"
          : (takebackOn && viewPly > 0 && liveState
            && state.turn !== human
            ? "← once more to reach your move"
            : "← → step; End returns to the game"))
        : (takebackOn ? "← reopens your last move" : null),
    ].filter(Boolean);
    statusDetail.textContent = detail.join(" · ") || "Start position.";
    counterHost.textContent = "";
    const counters = counterNode(state);
    if (counters) counterHost.append(counters);
    if (state.variant === "atomic" && state.blast && state.blast.length) {
      counterHost.append(el("div", { class: "sub", style: "margin-top:6px" },
        `Explosion on ${state.blast.map((sq) => sq).join(", ")}.`));
    }
  }

  function renderNav() {
    const total = history.length;
    navInfo.textContent = total === 0
      ? "Start"
      : viewPly === total ? `Live · ${total} ply` : `${viewPly} / ${total}`;
    startBtn.disabled = viewPly === 0;
    prevBtn.disabled = viewPly === 0;
    nextBtn.disabled = viewPly === total;
    lastBtn.disabled = viewPly === total;
    const canAnalyse = !!(liveState && liveState.over);
    analysisBtn.disabled = !canAnalyse;
    analysisBtn.textContent = analysisOn ? "Analysis on" : "Analyse game";
    analysisBtn.classList.toggle("on", analysisOn);
    analysisBtn.title = canAnalyse
      ? "Analyse this game with Fairy-Stockfish (A)"
      : "Finish the game to unlock analysis";
    takebackBtn.textContent = takebackOn ? "Takebacks on" : "Takebacks off";
    takebackBtn.classList.toggle("on", takebackOn);
    takebackBtn.title = takebackOn
      ? "Step back and play a move to rewrite the game (T)"
      : "Allow stepping back and replaying a move (T)";
  }

  function renderMoves() {
    movesHost.textContent = "";
    const list = moveList(history, viewPly, (ply) => goToPly(ply));
    movesHost.append(list);
    renderNav();
    // Keep the move being viewed visible without scrolling the whole page.
    requestAnimationFrame(() => {
      const current = list.querySelector(".mv.current");
      if (!current) { list.scrollTop = 0; return; }
      const top = current.offsetTop - list.offsetTop;
      if (top < list.scrollTop) {
        list.scrollTop = top;
      } else if (top + current.offsetHeight > list.scrollTop + list.clientHeight) {
        list.scrollTop = top + current.offsetHeight - list.clientHeight;
      }
    });
  }

  function record(next) {
    if (!next || !next.last) return;
    addMove(history, {
      san: next.san || next.last,
      tag: moveTag(VARIANT, next),
      uci: next.last,
    });
  }

  // In takeback mode, ← from the live position lands on the human's last
  // decision point, not on the engine-to-move position in between, so the
  // board is immediately playable again. Works for a finished game too.
  function stepBack() {
    if (!liveState || busy || generating) return;
    if (takebackOn && atLive() && history.length) {
      const plies = state && state.turn === human ? 2 : 1;
      const target = Math.max(0, history.length - plies);
      if (target !== viewPly) {
        goToPly(target);
        return;
      }
    }
    goToPly(viewPly - 1);
  }

  async function goToPly(target) {
    if (!liveState || busy || generating) return;
    const ply = Math.max(0, Math.min(history.length, target));
    if (ply === viewPly) return;
    analysisToken += 1;   // abandon any evaluation for the position we left
    if (ply === history.length) {
      navToken += 1;
      viewPly = ply;
      state = liveState;
      stateCache.set(ply, state);
      board.setFrozen(false);
      board.setState(state);
      renderMoves();
      updateStatus();
      if (analysisOn) scheduleAnalysis();
      return;
    }

    const token = ++navToken;
    board.setFrozen(true);
    let next = stateCache.get(ply);
    if (!next) {
      try {
        next = await api("/api/position", {
          variant: VARIANT,
          moves: history.slice(0, ply).map((entry) => entry.uci),
        });
      } catch (error) {
        if (token !== navToken) return;
        syncBoardFreeze();
        status.textContent = `Could not load that move: ${error.message}`;
        status.className = "verdict wrong";
        return;
      }
      if (token !== navToken) return;
      stateCache.set(ply, next);
    }
    viewPly = ply;
    state = next;
    board.setState(state);
    syncBoardFreeze();
    renderMoves();
    updateStatus();
    if (analysisOn) scheduleAnalysis();
  }

  function scheduleAnalysis() {
    clearTimeout(analysisTimer);
    analysisTimer = setTimeout(() => {
      analysisTimer = null;
      runAnalysis();
    }, 80);
  }

  function toggleAnalysis() {
    if (!liveState || !liveState.over) return;
    analysisOn = !analysisOn;
    wrap.classList.toggle("analysis-mode", analysisOn);
    analysisCard.hidden = !analysisOn;
    renderNav();
    if (analysisOn) {
      runAnalysis();
    } else {
      clearTimeout(analysisTimer);
      analysisTimer = null;
      analysisToken += 1;
      analysisBody.classList.remove("thinking");
      analysisBody.textContent = "";
      analysisStatus.textContent = "";
      clearEvalBar();
      board.clearMarks();
    }
  }

  function renderAnalysis(data) {
    analysisBody.classList.remove("thinking");
    analysisBody.textContent = "";
    if (data.over) {
      analysisStatus.textContent = "";
      const white = data.result === "1-0" ? 100 : data.result === "0-1" ? 0 : 50;
      const text = data.result === "1-0" ? "1−0"
        : data.result === "0-1" ? "0−1" : "½";
      setEvalBar(white, text);
      analysisBody.append(el("div", { class: "sub" },
        `The game ends here — ${data.result}. Use ← to step back through it.`));
      board.clearMarks();
      return;
    }
    analysisStatus.textContent = `${num(data.nodes)} nodes`
      + (data.depth ? ` · depth ${data.depth}` : "");
    if (!data.lines || !data.lines.length) {
      analysisBody.append(el("div", { class: "sub" }, "No engine lines."));
      clearEvalBar();
      board.clearMarks();
      return;
    }
    const best = data.lines[0];
    const whiteWin = whiteWinPct(best, data.turn);
    setEvalBar(whiteWin, analysisScore(best, data.turn, 1));
    analysisBody.append(el("div", { class: "sub", style: "margin-bottom:4px" },
      `${titleCase(data.turn)} to move · score shown for White`));
    for (const [rank, line] of data.lines.entries()) {
      const lineWhite = whiteWinPct(line, data.turn);
      analysisBody.append(el("div", { class: "analysis-line" },
        el("span", { class: "score" + (rank ? " alt" : "") },
          analysisScore(line, data.turn)),
        el("span", { class: "win" }, `${lineWhite.toFixed(0)}%`),
        el("span", { class: "pv" },
          (line.pv && line.pv.length ? line.pv : [line.san]).join(" "))));
    }
    board.setDecorations({
      marks: {},
      arrows: data.lines.slice(0, 3).map((line, rank) => ({
        from: line.uci.slice(0, 2),
        to: line.uci.slice(2, 4),
        kind: rank === 0 ? "best" : "alt",
      })),
    });
  }

  async function runAnalysis() {
    if (!analysisOn || !state) return;
    const fen = state.fen;
    const token = ++analysisToken;
    if (analysisCache.has(fen)) {
      renderAnalysis(analysisCache.get(fen));
      return;
    }
    analysisBody.textContent = "Analysing…";
    analysisBody.classList.add("thinking");
    analysisStatus.textContent = "Fairy-Stockfish";
    try {
      const data = await api("/api/analysis", {
        variant: VARIANT, fen, nodes: 120_000, multipv: 3,
      });
      if (token !== analysisToken) return;
      analysisCache.set(fen, data);
      renderAnalysis(data);
    } catch (error) {
      if (token !== analysisToken) return;
      analysisBody.classList.remove("thinking");
      analysisBody.textContent = "";
      analysisBody.append(el("div", { class: "sub" },
        `Analysis failed: ${error.message}`));
      analysisStatus.textContent = "";
      clearEvalBar();
    }
  }

  function onKey(event) {
    const tag = (event.target && event.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select"
      || (event.target && event.target.isContentEditable)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      stepBack();
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      goToPly(viewPly + 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      goToPly(0);
    } else if (event.key === "End") {
      event.preventDefault();
      goToPly(history.length);
    } else if (event.key.toLowerCase() === "a" && liveState && liveState.over) {
      event.preventDefault();
      toggleAnalysis();
    } else if (event.key.toLowerCase() === "f") {
      event.preventDefault();
      flipBoard();
    } else if (event.key.toLowerCase() === "t") {
      event.preventDefault();
      toggleTakeback();
    }
  }

  async function humanMove(uci) {
    if (!myTurn()) return;
    const gen = generation;
    const takeback = !atLive();
    const branchPly = viewPly;
    const fromFen = (takeback ? state : liveState).fen;
    let failed = false;
    busy = true;
    board.setFrozen(true);
    updateStatus();
    try {
      const next = await api("/api/move", {
        variant: VARIANT, fen: fromFen, move: uci,
      });
      if (gen !== generation) return;
      if (takeback) {
        // A move played while reviewing replaces the old continuation. Drop
        // the abandoned moves and every cached position after the branch.
        navToken += 1;
        history = history.slice(0, branchPly);
        stateCache = new Map(
          [...stateCache].filter(([ply]) => ply <= branchPly));
        analysisCache = new Map();
        analysisToken += 1;
        if (analysisOn) {
          // Taking back a move from the review panel makes the game ongoing
          // again, so the post-game panel no longer applies.
          analysisOn = false;
          clearTimeout(analysisTimer);
          analysisTimer = null;
          wrap.classList.remove("analysis-mode");
          analysisCard.hidden = true;
          analysisBody.classList.remove("thinking");
          analysisBody.textContent = "";
          analysisStatus.textContent = "";
          clearEvalBar();
          board.clearMarks();
        }
      }
      record(next);
      liveState = next;
      viewPly = history.length;
      state = liveState;
      stateCache.set(viewPly, state);
      board.setState(state);
      renderMoves();
      updatePlayers();
      if (!liveState.over && liveState.turn !== human) {
        if (!(await engineMove())) failed = true;
      }
    } catch (error) {
      if (gen !== generation) return;
      failed = true;
      status.textContent = `Error: ${error.message}`;
      status.className = "verdict wrong";
      return;
    } finally {
      if (gen === generation) {
        busy = false;
        syncBoardFreeze();
        if (!failed) updateStatus();
      }
    }
  }

  async function engineMove() {
    if (!liveState || liveState.over || liveState.turn === human) return;
    const gen = generation;
    const wasLive = atLive();
    let failed = false;
    busy = true;
    board.setFrozen(true);
    updateStatus();
    try {
      const next = await api("/api/engine", {
        variant: VARIANT, fen: liveState.fen, nodes: level().nodes,
      });
      if (gen !== generation) return;
      record(next);
      liveState = next;
      if (wasLive) {
        viewPly = history.length;
        state = liveState;
        stateCache.set(viewPly, state);
        board.setState(state);
      }
      renderMoves();
    } catch (error) {
      if (gen !== generation) return;
      failed = true;
      status.textContent = `Engine error: ${error.message}`;
      status.className = "verdict wrong";
    } finally {
      if (gen === generation) {
        busy = false;
        board.setFrozen(false);
        if (!failed) updateStatus();
      }
    }
    return !failed;
  }

  async function startOpening(path, body) {
    generation += 1;
    const gen = generation;
    liveState = null;
    history = [];
    viewPly = 0;
    stateCache = new Map();
    navToken += 1;
    analysisOn = false;
    analysisToken += 1;
    clearTimeout(analysisTimer);
    analysisTimer = null;
    analysisCache = new Map();
    clearEvalBar();
    wrap.classList.remove("analysis-mode");
    analysisCard.hidden = true;
    analysisBody.classList.remove("thinking");
    analysisBody.textContent = "";
    analysisStatus.textContent = "";
    openingInfo = null;
    renderOpening();
    renderMoves();
    human = sideSelect.value;
    let failed = false;
    busy = true;
    generating = true;
    board.setFrozen(true);
    updateStatus();
    try {
      const data = await api(path, { variant: VARIANT, ...body });
      if (gen !== generation) return;
      openingInfo = data;
      history = (data.history || []).map((entry) => ({
        san: entry.san,
        tag: entry.tag || "",
        uci: entry.uci,
      }));
      liveState = data.state;
      state = liveState;
      viewPly = history.length;
      stateCache.set(viewPly, state);
      renderMoves();
      renderOpening();
      setBoardOrientation(human === "black");
      board.setState(state);
      if (!liveState.over && liveState.turn !== human) {
        generating = false;
        if (!(await engineMove())) failed = true;
      }
    } catch (error) {
      if (gen !== generation) return;
      failed = true;
      status.textContent = `WolfRandom: ${error.message}`;
      status.className = "verdict wrong";
      return;
    } finally {
      if (gen === generation) {
        busy = false;
        generating = false;
        board.setFrozen(false);
        if (!failed) updateStatus();
        updatePlayers();
      }
    }
  }

  async function newGame() {
    if (openingMode === "wolf") {
      await startOpening("/api/wolfrandom", { window: windowValue() });
      return;
    }
    generation += 1;
    const gen = generation;
    liveState = null;
    history = [];
    viewPly = 0;
    stateCache = new Map();
    navToken += 1;
    analysisOn = false;
    analysisToken += 1;
    clearTimeout(analysisTimer);
    analysisTimer = null;
    analysisCache = new Map();
    clearEvalBar();
    wrap.classList.remove("analysis-mode");
    analysisCard.hidden = true;
    analysisBody.classList.remove("thinking");
    analysisBody.textContent = "";
    analysisStatus.textContent = "";
    openingInfo = null;
    renderOpening();
    renderMoves();
    human = sideSelect.value;
    let failed = false;
    busy = true;
    generating = false;
    board.setFrozen(true);
    updateStatus();
    try {
      liveState = await api("/api/new", { variant: VARIANT });
      if (gen !== generation) return;
      state = liveState;
      stateCache.set(0, state);
      setBoardOrientation(human === "black");
      board.setState(state);
      renderMoves();
      if (!liveState.over && liveState.turn !== human) {
        if (!(await engineMove())) failed = true;
      }
    } catch (error) {
      if (gen !== generation) return;
      failed = true;
      status.textContent = `Error: ${error.message}`;
      status.className = "verdict wrong";
      return;
    } finally {
      if (gen === generation) {
        busy = false;
        board.setFrozen(false);
        if (!failed) updateStatus();
        updatePlayers();
      }
    }
  }

  async function importLine() {
    if (!importInput.value.trim()) {
      status.textContent = "Paste a WolfRandom line first.";
      status.className = "verdict wrong";
      return;
    }
    await startOpening("/api/wolfrandom/import", { pgn: importInput.value });
  }

  radarBtn.onclick = async () => {
    radarHost.textContent = "";
    radarHost.append(el("div", { class: "sub" }, "reading…"));
    try {
      const data = await api("/api/radar", { variant: VARIANT, fen: state.fen });
      radarHost.textContent = "";
      radarHost.append(radarPanel(data));
      board.clearMarks();
      if (VARIANT === "3check") {
        for (const check of data.checks || []) {
          board.arrow(check.uci.slice(0, 2), check.uci.slice(2, 4), "hint");
        }
      } else {
        for (const move of data.winning || []) {
          board.arrow(move.uci.slice(0, 2), move.uci.slice(2, 4), "best");
        }
      }
    } catch (error) {
      radarHost.textContent = "";
      radarHost.append(el("div", { class: "sub" }, `Radar failed: ${error.message}`));
    }
  };

  fillSelect(levelSelect, meta_info.levels.map((lvl) => ({
    value: lvl.nodes, label: `${lvl.label} — ${lvl.nodes.toLocaleString()} nodes`,
  })), (meta_info.levels.find((lvl) => lvl.nodes === 64_000) || meta_info.levels[0]).nodes);
  fillSelect(sideSelect, [{ value: "white", label: "White" }, { value: "black", label: "Black" }], "white");
  levelSelect.onchange = () => { updatePlayers(); showLevel(); };
  sideSelect.onchange = () => newGame();

  if (meta.variant === "atomic") {
    fillSelect(windowSelect, [
      { value: "0.5", label: "Tight — ±0.50" },
      { value: "1", label: "Balanced — ±1.00" },
      { value: "2", label: "Loose — ±2.00" },
      { value: "8", label: "Any — ±8.00 (site default)" },
    ], "1");
    for (const [key, label] of [["standard", "Standard"], ["wolf", "WolfRandom"]]) {
      modeChips.append(el("span", {
        class: "chip",
        dataset: { mode: key },
        onClick: () => {
          if (openingMode === key) return;
          openingMode = key;
          localStorage.setItem("openingMode", key);
          renderMode();
          newGame();
        },
      }, label));
    }
    wolfOptions.append(
      el("label", { class: "field", style: "margin-top:10px" }, "Balance window"),
      windowSelect,
      el("div", { class: "sub", style: "margin:4px 0 0" },
        "Random moves are kept only when the atomic engine scores the position "
        + "inside this window. Narrower is more equal, and slower to find."),
      el("label", { class: "field", style: "margin-top:12px" },
        "Or paste a line from the generator"),
      el("div", { class: "row" },
        Object.assign(importInput, { style: "flex:1 1 150px;min-width:0" }),
        el("button", { class: "ghost", onClick: () => importLine() }, "Play line")),
      el("p", { class: "sub", style: "margin-top:6px" },
        "Generate lines at ",
        el("a", {
          href: "https://honey-motel.bnr.la/wolfrandom/",
          target: "_blank",
          rel: "noopener",
        }, "the WolfRandom generator"),
        "."),
    );
  }

  function showLevel() {
    const lvl = level();
    eloNote.textContent = `${lvl.elo} · ${lvl.nodes.toLocaleString()} nodes per move`;
    eloNote.className = "sub" + (lvl.measured ? "" : " faint");
  }

  window.addEventListener("keydown", onKey);
  viewTeardown = () => {
    window.removeEventListener("keydown", onKey);
    clearTimeout(analysisTimer);
  };

  showLevel();
  renderMode();
  updatePlayers();
  await newGame();
  return wrap;
}

/* ---------------------------------------------------------------- radar */

function radarPanel(data) {
  const out = el("div", {});
  const group = (title, children) => el("div", { class: "group" },
    el("b", {}, title), ...children);

  if (data.variant === "atomic") {
    const fuseRow = (label, fuses, colour) => {
      if (!fuses.length) {
        return group(label, [el("div", { class: "sub" }, "No non-pawn pieces next to this king.")]);
      }
      return group(label, fuses.map((fuse) => el("div", {
        class: "move" + (colour === "own" && fuse.lit ? " lit" : ""),
      },
        `${fuse.piece} ${fuse.square}${fuse.pawn ? " (pawn)" : ""}`
        + `${fuse.lit ? " — LIT FUSE" : " — safe for now"}`,
        fuse.lit ? el("span", { class: "sub" },
          ` (capturable by ${fuse.attackers.join(", ")})`
          + (fuse.pawn ? " — capturing a pawn still explodes the king" : ""))
          : (fuse.pawn ? el("span", { class: "sub" },
            " — a cheaper fuse, not a safe square") : null))));
    };
    out.append(
      fuseRow("Your fuses", data.your_fuses, "own"),
      fuseRow("Their fuses", data.their_fuses, "their"),
    );
    if (data.winning.length) {
      out.append(group("Winning captures now", data.winning.map((move) =>
        el("div", { class: "move" }, `${move.san}  (blast: ${move.blast.join(", ")})`))));
    }
    out.append(group("Captures and blast radius", data.captures.slice(0, 12).map((move) =>
      el("div", { class: "move" }, `${move.san}: ${move.blast.join(", ") || "no blast"}`))));
    return out;
  }

  const checks = data.checks || [];
  const their = data.their_checks || [];
  out.append(
    group("Your checks", checks.length
      ? checks.map((check) => el("div", { class: "move" }, check.san))
      : [el("div", { class: "sub" }, "No checks in this position.")]),
    group("Their potential checks", their.length
      ? their.map((check) => el("div", { class: "move" }, check.san))
      : [el("div", { class: "sub" }, "No checks available to the other side.")]),
    group("Counters", [
      el("div", { class: "sub" },
        `White needs ${data.checks_remaining.white}; Black needs ${data.checks_remaining.black}.`),
    ]),
  );
  return out;
}

/* ---------------------------------------------------------------- Puzzles */

async function viewPuzzles(query) {
  const meta = await info();
  const params = {
    theme: query.get("theme") || "",
    phase: query.get("phase") || "",
    motive: query.get("motive") || "",
    order: query.get("order") || "default",
    unsolved: query.get("unsolved") || "",
    failed: query.get("failed") || "",
  };
  const qs = new URLSearchParams({ variant: VARIANT, limit: "200" });
  for (const [key, value] of Object.entries(params)) if (value) qs.set(key, value);
  let listing = await api(`/api/puzzles?${qs.toString()}`);
  let fallbackNote = "";
  if (!listing.puzzles.length && params.theme) {
    // A skill can name a theme the current corpus has not produced yet. Falling
    // back to the unfiltered corpus is more useful than an empty page.
    fallbackNote = `No puzzles tagged “${params.theme}” yet — showing the whole corpus.`;
    params.theme = "";
    const retry = new URLSearchParams({ variant: VARIANT, limit: "200" });
    for (const [key, value] of Object.entries(params)) if (value) retry.set(key, value);
    listing = await api(`/api/puzzles?${retry.toString()}`);
  }
  const curriculum = await api(`/api/curriculum?variant=${VARIANT}`);
  const skillByTheme = {};
  for (const skill of curriculum.skills) {
    for (const theme of skill.themes) (skillByTheme[theme] ||= []).push(skill);
  }

  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, "Puzzles"),
      el("div", { class: "sub" },
        `${listing.total} ${meta.name} positions; answers are checked on the server`)),
    el("p", { class: "lede" },
      fallbackNote
        ? fallbackNote
        : "Every puzzle is a position where the best move matters and the obvious "
          + "move does not. Theme filters map to the skills in the Learn tab, so a "
          + "weakness you find here has an explanation attached."),
  );

  const boardHost = el("div", { class: "board-lg" });
  const status = el("div", { class: "verdict" }, "Choose a puzzle.");
  const detail = el("div", { class: "sub" });
  const counterHost = el("div", {});
  const whyHost = el("div", {});
  const listHost = el("div", { class: "puzzle-list" });
  const hintBtn = el("button", { class: "ghost" }, "Hint");
  const nextBtn = el("button", { class: "primary" }, "Next puzzle");
  const revealBtn = el("button", { class: "ghost" }, "Show answer");

  const filterChips = el("div", { class: "chips" });
  const themeChips = [["", "All themes"], ...listing.themes.map((t) => [t.key, `${t.key} (${t.count})`])];
  for (const [key, label] of themeChips) {
    filterChips.append(el("span", {
      class: "chip" + (params.theme === key ? " on" : ""),
      onClick: () => go("puzzles", { ...params, theme: key }),
    }, label));
  }
  const phaseChips = el("div", { class: "chips", style: "margin-top:7px" });
  for (const [key, label] of [["", "All phases"], ["opening", "Opening"], ["middlegame", "Middlegame"], ["endgame", "Endgame"]]) {
    phaseChips.append(el("span", {
      class: "chip" + (params.phase === key ? " on" : ""),
      onClick: () => go("puzzles", { ...params, phase: key }),
    }, label));
  }

  const side = el("div", { class: "side" },
    el("div", { class: "card" },
      el("h2", {}, "Status"), status, detail, counterHost),
    el("div", { class: "card" },
      el("h2", {}, "Puzzle"), whyHost,
      el("div", { class: "row", style: "margin-top:10px" }, hintBtn, revealBtn, nextBtn)),
    el("div", { class: "card" },
      el("h2", {}, "Filters"), filterChips, phaseChips,
      el("div", { class: "chips", style: "margin-top:7px" },
        el("span", {
          class: "chip" + (params.unsolved ? " on" : ""),
          onClick: () => go("puzzles", { ...params, unsolved: params.unsolved ? "" : "1" }),
        }, "Unsolved only"),
        el("span", {
          class: "chip" + (params.failed ? " on" : ""),
          onClick: () => go("puzzles", { ...params, failed: params.failed ? "" : "1" }),
        }, "Failed before"))),
    el("div", { class: "card" }, el("h2", {}, "Corpus"), listHost),
  );

  wrap.append(el("div", { class: "split" },
    el("div", { class: "wide", style: "flex:0 0 auto" }, boardHost),
    side));

  const board = new Board(boardHost, { onMove: (uci) => submit(uci) });

  let current = null;
  let puzzleState = null;
  let step = 0;
  let line = 0;
  let wrong = 0;
  let hints = 0;
  let started = 0;
  let recorded = false;
  let solved = false;
  let loading = false;

  function listItem(puzzle) {
    return el("button", {
      class: current && current.id === puzzle.id ? "on" : "",
      onClick: () => load(puzzle.id),
    },
      el("span", {}, `${puzzle.themes.slice(0, 3).join(" · ") || puzzle.phase}`),
      el("span", { class: "meta" },
        `${puzzle.phase} · ${puzzle.motive} · ${puzzle.source}`
        + (puzzle.elo ? ` · ${puzzle.elo}` : "")));
  }

  function renderList() {
    listHost.textContent = "";
    if (!listing.puzzles.length) {
      listHost.append(el("div", { class: "sub" }, "No puzzles match these filters."));
      return;
    }
    for (const puzzle of listing.puzzles) listHost.append(listItem(puzzle));
  }

  function updateStatus() {
    counterHost.textContent = "";
    if (!puzzleState) {
      status.textContent = "Choose a puzzle.";
      status.className = "verdict";
      detail.textContent = "";
      return;
    }
    const counters = counterNode(puzzleState);
    if (counters) counterHost.append(counters);
    if (solved) {
      status.textContent = "Solved.";
      status.className = "verdict done";
    } else if (puzzleState.over) {
      status.textContent = "Solution complete.";
      status.className = "verdict done";
    } else {
      status.textContent = `Your move (${step + 1}/${puzzleState.total})`;
      status.className = "verdict";
    }
    detail.textContent = `${puzzleState.solver === "white" ? "White" : "Black"} to move`
      + (puzzleState.check ? " — check" : "")
      + (puzzleState.lines_count > 1 ? ` · ${puzzleState.lines_count} accepted lines` : "")
      + (wrong ? ` · ${wrong} wrong` : "")
      + (hints ? ` · ${hints} hint${hints === 1 ? "" : "s"}` : "");
  }

  async function load(puzzleId) {
    if (loading) return;
    if (current && !solved && !recorded && step > 0) {
      record(false);
    }
    loading = true;
    try {
      puzzleState = await api(`/api/puzzle/${VARIANT}/${puzzleId}`);
      current = { id: puzzleId, ...puzzleState };
      step = 0;
      line = puzzleState.line || 0;
      wrong = 0;
      hints = 0;
      solved = false;
      recorded = false;
      started = performance.now();
      whyHost.textContent = "";
      whyHost.append(el("div", { class: "sub" }, "Find the best move for the side to move."));
      board.clearMarks();
      board.setFlipped(puzzleState.solver === "black");
      board.setState(puzzleState);
      renderList();
      updateStatus();
    } catch (error) {
      status.textContent = `Could not load puzzle: ${error.message}`;
      status.className = "verdict wrong";
    } finally {
      loading = false;
    }
  }

  async function submit(uci) {
    if (!puzzleState || solved || puzzleState.over) return;
    if (puzzleState.turn !== puzzleState.solver) return;
    try {
      const next = await api("/api/puzzle/move", {
        variant: VARIANT, id: current.id, step, move: uci, line,
      });
      if (next.correct === false) {
        wrong += 1;
        board.mark(uci.slice(0, 2), "wrong");
        status.textContent = "Not the move — try again.";
        status.className = "verdict wrong";
        updateStatus();
        setTimeout(() => {
          board.clearMarks();
          if (!solved) updateStatus();
        }, 700);
        return;
      }
      puzzleState = { ...next, variant: VARIANT };
      step = next.step;
      line = next.line ?? line;
      board.setState(puzzleState);
      if (next.solved) {
        solved = true;
        // A puzzle solved after a wrong move or a hint is still a solve for
        // the session, but it is not "unaided" for the progress curve.
        record(wrong === 0 && hints === 0);
        showWhy(next);
      }
      updateStatus();
    } catch (error) {
      status.textContent = `Error: ${error.message}`;
      status.className = "verdict wrong";
    }
  }

  function record(ok) {
    if (recorded || !current) return;
    recorded = true;
    api("/api/puzzle/attempt", {
      variant: VARIANT,
      id: current.id,
      solved: ok,
      hints,
      wrong,
      ms: Math.round(performance.now() - started),
    }).catch(() => {});
  }

  function showWhy(state) {
    whyHost.textContent = "";
    const themes = state.themes || (puzzleState && puzzleState.themes) || [];
    const finish = (lineMoves, allSan = null) => {
      whyHost.textContent = "";
      whyHost.append(
        el("div", { class: "solution-line" },
          lineMoves.length ? lineMoves.join(" ") : "Solved."),
        el("div", { class: "sub" }, `Themes: ${themes.join(", ")}`),
      );
      if (allSan && allSan.length > 1) {
        const others = allSan
          .filter((_, index) => index !== line)
          .map((moves) => moves.join(" "))
          .filter(Boolean);
        if (others.length) {
          whyHost.append(
            el("div", { class: "sub", style: "margin-top:8px" }, "Other accepted lines:"),
            ...others.map((moves) => el("div", { class: "solution-line" }, moves)),
          );
        }
      }
      const skills = new Set();
      for (const theme of themes) for (const skill of (skillByTheme[theme] || [])) skills.add(skill);
      if (skills.size) {
        whyHost.append(el("div", { style: "margin-top:8px" },
          el("div", { class: "sub", style: "margin-bottom:4px" }, "Why this works:"),
          ...[...skills].map((skill) => el("div", { class: "sub" },
            el("b", {}, skill.name + ": "), skill.summary))));
      }
    };
    // The answer lines are deliberately not in the start payload; ask for them
    // only when the puzzle is over. `all_san` lets the panel show the other
    // accepted answers instead of implying the first line was the only move.
    api("/api/puzzle/solution", { variant: VARIANT, id: current.id, line })
      .then((data) => finish(data.solution_san || [], data.all_san || null))
      .catch(() => finish(state.solution_san || [], null));
  }

  hintBtn.onclick = async () => {
    if (!current || solved) return;
    try {
      const hint = await api("/api/puzzle/hint", {
        variant: VARIANT, id: current.id, step, line,
      });
      if (hint.done) return;
      hints += 1;
      board.mark(hint.from, "hint");
      board.arrow(hint.from, hint.to, "hint");
      detail.textContent = `Hint: ${hint.san} (${hint.from} → ${hint.to})`;
    } catch (error) {
      detail.textContent = error.message;
    }
  };

  revealBtn.onclick = async () => {
    if (!current || solved) return;
    record(false);
    solved = true;
    try {
      const finalState = await api("/api/puzzle/replay", {
        variant: VARIANT, id: current.id, line,
      });
      puzzleState = { ...finalState, variant: VARIANT };
      step = finalState.total;
      line = finalState.line ?? line;
      board.setState(puzzleState);
      counterHost.textContent = "";
      const counters = counterNode(puzzleState);
      if (counters) counterHost.append(counters);
    } catch { /* the explanation is still useful without the final board */ }
    showWhy({});
    status.textContent = "Answer revealed.";
    status.className = "verdict";
  };

  nextBtn.onclick = () => {
    const index = listing.puzzles.findIndex((p) => current && p.id === current.id);
    const next = listing.puzzles[(index + 1 + listing.puzzles.length) % listing.puzzles.length];
    if (next) load(next.id);
  };

  renderList();
  if (listing.puzzles.length) {
    const requested = query.get("id");
    const first = listing.puzzles.find((p) => p.id === requested) || listing.puzzles[0];
    await load(first.id);
  } else {
    renderList();
  }
  return wrap;
}

/* ---------------------------------------------------------------- Trainer */

async function viewTrainer() {
  const data = await api(`/api/trainer?variant=${VARIANT}`);
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, "Trainer"),
      el("div", { class: "sub" }, VARIANTS[VARIANT].name + " · games, review, book, traps, repertoire"),
      data.url ? el("a", {
        href: data.url, target: "_blank", rel: "noopener",
        style: "margin-left:auto;font-size:12px",
      }, "Open in a new tab") : null),
    el("p", { class: "lede" }, data.note),
  );
  if (!data.url) {
    wrap.append(el("div", { class: "empty" },
      el("div", {}, "The trainer server could not start."),
      el("div", { class: "sub", style: "margin-top:8px" },
        VARIANTS[VARIANT].name === "Atomic"
          ? "It needs atomic/data/trainer.sqlite and the atomic lab's Fairy-Stockfish files."
          : "Run `python -m threecheck.lab.build_core` once, then reload this tab.")));
    return wrap;
  }
  // Success: the trainer takes the whole page under the hub's header. It has
  // its own tab bar, so the hub adds nothing above it — one nav, one scroll.
  document.body.classList.add("trainer-full");
  const header = document.querySelector("header");
  if (header) {
    document.documentElement.style.setProperty("--hub-hdr", `${header.offsetHeight}px`);
  }
  const frame = el("iframe", {
    src: data.url,
    class: "trainer-frame",
    title: `${VARIANTS[VARIANT].name} trainer`,
  });
  return el("div", { class: "trainer-wrap" },
    frame,
    el("div", { class: "trainer-corner" },
      el("button", {
        class: "ghost tiny", title: "reload the trainer",
        onClick: () => { frame.src = `${data.url}?t=${Date.now()}`; },
      }, "↻"),
      el("a", {
        href: data.url, target: "_blank", rel: "noopener",
        class: "tiny", title: "open the trainer in its own tab",
      }, "↗")));
  return wrap;
}

/* ---------------------------------------------------------------- Learn */

async function viewLearn() {
  const [data, progressData, meta] = await Promise.all([
    api(`/api/curriculum?variant=${VARIANT}`),
    api(`/api/progress?variant=${VARIANT}`),
    info(),
  ]);
  const themeRates = Object.fromEntries(progressData.themes.map((row) => [row.key, row]));
  const themeCounts = Object.fromEntries(meta.themes.map((row) => [row.key, row.count]));
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, "Learn"),
      el("div", { class: "sub" }, "Skills, cues, and the positions that teach them")),
    el("p", { class: "lede" },
      "Each skill below is a small, testable idea. Read the explanation, check "
      + "the cues before a move, then drill the matching puzzles. The themes are "
      + "the same tags the puzzle corpus uses, so the loop closes."),
  );

  wrap.append(el("div", { class: "hero" },
    el("div", { class: "card" },
      el("h1", {}, data.name),
      el("p", { class: "tagline" }, data.tagline),
      el("ul", { class: "rule-list" }, ...data.rules.map((rule) => el("li", {}, rule)))),
    el("div", { class: "card" },
      el("h2", {}, "How to use this tab"),
      el("p", { class: "sub" },
        "Read one skill. Say its cues out loud before your next game. Drill it "
        + "for ten minutes. Then look at Progress: a wide interval means the "
        + "sample is small, not that you are bad at it."),
      el("p", { class: "sub", style: "margin-top:8px" },
        "The tags on each skill show how many puzzles carry that theme and your "
        + "first-try record on it. A theme with no attempts is an invitation, "
        + "not a gap in your ability."),
      el("div", { class: "row", style: "margin-top:10px" },
        el("button", { class: "primary", onClick: () => go("puzzles") }, "Go to puzzles"),
        el("button", { class: "ghost", onClick: () => go("progress") }, "See progress")))));

  wrap.append(el("div", { class: "grid", style: "margin-bottom:16px" },
    ...data.principles.map((principle) => el("div", { class: "card" },
      el("h2", {}, principle.title),
      el("p", { class: "sub" }, principle.text)))));

  wrap.append(el("h2", { style: "font-size:15px;margin:20px 0 10px" }, "Skill tracks"));
  const skills = el("div", { class: "skills" });
  for (const skill of data.skills) {
    const details = el("details", { class: "lesson" });
    details.append(el("summary", {},
      el("span", { class: "summary-name" }, skill.name),
      el("span", { class: "tag accent" }, skill.level),
      el("span", { class: "sub" }, skill.summary)));
    const body = el("div", { class: "body" });
    body.append(
      el("p", { class: "why" }, skill.why),
      el("div", { class: "chips", style: "margin-bottom:10px" },
        ...skill.themes.map((theme) => {
          const stat = themeRates[theme];
          const count = themeCounts[theme] || 0;
          const yours = stat ? `${stat.solved}/${stat.seen} first-try` : "untried";
          return el("span", { class: "chip static" },
            `${theme} · ${count} puzzle${count === 1 ? "" : "s"} · ${yours}`);
        })),
      el("h3", {}, "Cues to use at the board"),
      el("ul", {}, ...skill.cues.map((cue) => el("li", {}, cue))),
      el("h3", {}, "Common mistakes"),
      el("ul", { class: "mistakes" }, ...skill.mistakes.map((mistake) => el("li", {}, mistake))),
    );
    for (const diagram of skill.diagrams || []) {
      const host = el("div", { class: "diagram-host board-sm" });
      body.append(el("div", { class: "diagram" },
        host,
        el("div", { class: "caption" }, diagram.caption),
        el("div", { class: "note" }, diagram.note)));
      // The board is created after the view is inserted; see hydrate().
      host._diagram = diagram;
    }
    if (skill.drill) {
      body.append(el("div", { class: "row", style: "margin-top:12px" },
        el("button", { class: "primary", onClick: () => go("puzzles", {
          theme: skill.drill.theme, order: "random",
        }) }, skill.drill.label),
        el("button", { class: "ghost", onClick: () => go("progress") }, "Check my rate")));
    }
    details.append(body);
    skills.append(details);
  }
  wrap.append(skills);

  // Quiz section.
  if (data.quizzes && data.quizzes.length) {
    wrap.append(el("h2", { style: "font-size:15px;margin:24px 0 10px" }, "Warm-up questions"));
    const grid = el("div", { class: "grid boards" });
    for (const quiz of data.quizzes) {
      const host = el("div", { class: "diagram-host board-sm" });
      const feedback = el("div", { class: "explain" });
      const answers = el("div", { class: "answers" });
      quiz.options.forEach((option, index) => {
        answers.append(el("button", {
          class: "answer",
          onClick: (event) => {
            const right = index === quiz.answer;
            event.currentTarget.classList.add(right ? "right" : "wrong");
            feedback.textContent = (right ? "Correct. " : "Not quite. ") + quiz.explain;
          },
        }, option));
      });
      const card = el("div", { class: "card" },
        host,
        el("div", { class: "quiz" },
          el("div", { class: "q" }, quiz.question), answers, feedback));
      host._diagram = { fen: quiz.fen };
      grid.append(card);
    }
    wrap.append(grid);
  }

  // Radar tool.
  const radarCard = el("div", { class: "card", style: "margin-top:20px" });
  const radarBoardHost = el("div", { class: "board-sm" });
  const radarSelect = el("select");
  const radarOut = el("div", { class: "radar-out" });
  const positions = [];
  for (const quiz of data.quizzes || []) positions.push({ fen: quiz.fen, label: quiz.question });
  for (const skill of data.skills) for (const diagram of skill.diagrams || []) {
    positions.push({ fen: diagram.fen, label: diagram.caption });
  }
  const unique = [];
  const seenFens = new Set();
  for (const position of positions) {
    if (seenFens.has(position.fen)) continue;
    seenFens.add(position.fen);
    unique.push(position);
  }
  fillSelect(radarSelect, unique.map((p, i) => ({ value: String(i), label: p.label })));
  let radarBoard = null;
  function showRadarBoard() {
    const position = unique[Number(radarSelect.value)] || unique[0];
    if (!position) return;
    if (radarBoard) {
      radarBoard.setState(staticState(position.fen));
    } else {
      radarBoard = new Board(radarBoardHost, { interactive: false });
      radarBoard.setState(staticState(position.fen));
    }
  }
  radarSelect.onchange = showRadarBoard;
  radarCard.append(
    el("h2", {}, VARIANTS[VARIANT].name + " board radar"),
    el("p", { class: "sub", style: "margin-bottom:9px" },
      VARIANTS[VARIANT].name === "Atomic"
        ? "Pick a position and ask the server which pieces next to each king are fuses, and which captures explode a king."
        : "Pick a position and ask the server for every check available to both sides."),
    radarSelect,
    el("div", { style: "margin-top:10px" }, radarBoardHost),
    el("div", { class: "row", style: "margin-top:10px" },
      el("button", { class: "primary", onClick: async () => {
        const position = unique[Number(radarSelect.value)] || unique[0];
        if (!position) return;
        radarOut.textContent = "";
        radarOut.append(el("div", { class: "sub" }, "reading…"));
        try {
          const result = await api("/api/radar", { variant: VARIANT, fen: position.fen });
          radarOut.textContent = "";
          radarOut.append(radarPanel(result));
        } catch (error) {
          radarOut.textContent = "Radar failed: " + error.message;
        }
      } }, "Show radar")),
    radarOut,
  );
  wrap.append(radarCard);

  wrap.append(el("h2", { style: "font-size:15px;margin:24px 0 10px" }, "Glossary"));
  wrap.append(el("div", { class: "card" },
    el("table", { class: "glossary" }, el("tbody", {},
      ...data.glossary.map(([term, definition]) =>
        el("tr", {}, el("td", {}, term), el("td", {}, definition)))))));

  wrap.append(el("h2", { style: "font-size:15px;margin:24px 0 10px" }, "Sources"));
  wrap.append(el("div", { class: "card" },
    el("ul", { class: "rule-list" }, ...data.references.map(([label, href]) =>
      el("li", {}, href.startsWith("http")
        ? el("a", { href, target: "_blank", rel: "noopener" }, label)
        : el("span", {}, `${label} (` + el("code", {}, href).textContent + `)`))))));

  // Hydrate diagrams once the view is in the document.
  setTimeout(() => {
    for (const host of wrap.querySelectorAll(".diagram-host")) {
      if (host._hydrated) continue;
      host._hydrated = true;
      const diagram = host._diagram;
      if (!diagram) continue;
      const board = new Board(host, { interactive: false });
      board.setState(staticState(diagram.fen));
      if (diagram.marks) {
        board.setDecorations({
          marks: diagram.marks,
          arrows: [],
        });
      }
    }
    showRadarBoard();
  }, 0);

  return wrap;
}

/* ---------------------------------------------------------------- Progress */

function intervalBar(row, overall) {
  const rate = row.rate || 0;
  return el("div", { class: "range", title: `${row.lower.toFixed(0)}–${row.upper.toFixed(0)}%` },
    el("span", { class: "span", style: `left:${row.lower}%;width:${Math.max(1, row.upper - row.lower)}%` }),
    el("i", { class: "point", style: `left:${rate}%` }),
    el("i", { class: "overall", style: `left:${overall}%` }));
}

function skillTable(title, rows, overall, note, onRow) {
  if (!rows.length) return null;
  return el("div", { class: "card" },
    el("h2", {}, title),
    el("div", { class: "scroll-x" }, el("table", {},
      el("thead", {}, el("tr", {},
        el("th", {}, "Slice"), el("th", { class: "num" }, "Solved"),
        el("th", { class: "num" }, "Rate"), el("th", {}, "95% interval"),
        el("th", {}, ""))),
      el("tbody", {}, ...rows.map((row) => el("tr", {
        class: onRow ? "clickable" : "",
        onClick: onRow ? () => onRow(row) : null,
      },
        el("td", {}, row.key),
        el("td", { class: "num mono" }, `${row.solved}/${row.seen}`),
        el("td", { class: "num mono" }, pct(row.rate, 0)),
        el("td", {}, intervalBar(row, overall)),
        el("td", {}, el("span", {
          class: "tag " + ({ strong: "good", weak: "bad" }[row.verdict] || ""),
        }, row.verdict))))))),
    note ? el("p", { class: "sub", style: "margin-top:10px" }, note) : null);
}

async function viewProgress() {
  const data = await api(`/api/progress?variant=${VARIANT}`);
  const meta = await info();
  const overall = data.overall;
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, "Progress"),
      el("div", { class: "sub" }, `${meta.name} · first attempt at each puzzle counts`)),
    el("p", { class: "lede" },
      "Every rate counts your first attempt at each puzzle. The queue brings "
      + "failures back, and a fourth go at a memorised position is not evidence. "
      + "Nothing is called a strength or a weakness until its interval clears "
      + "your overall rate; with fewer than five attempts a slice gets an interval "
      + "and no verdict."),
  );

  if (!overall.seen) {
    wrap.append(el("div", { class: "empty" },
      el("div", {}, "No puzzles attempted yet."),
      el("div", { class: "sub", style: "margin-top:8px" },
        "Pick a skill in Learn, or solve a few puzzles, and this fills in."),
      el("div", { class: "row", style: "margin-top:14px" },
        el("button", { class: "primary", onClick: () => go("puzzles") }, "Start solving"),
        el("button", { class: "ghost", onClick: () => go("learn") }, "Open Learn"))));
    return wrap;
  }

  wrap.append(el("div", { class: "grid" },
    statCard("Solved unaided", pct(overall.rate, 0), `${overall.solved} of ${overall.seen} puzzles`),
    statCard("95% interval", `${overall.lower.toFixed(0)}–${overall.upper.toFixed(0)}%`, "on the rate above"),
    statCard("Attempts", num(overall.attempts), `${overall.seen} distinct puzzles`),
    statCard("Corpus", num(overall.corpus), `${overall.corpus - overall.seen} never tried`),
  ));

  const weak = data.themes.filter((row) => row.verdict === "weak");
  const strong = data.themes.filter((row) => row.verdict === "strong");
  wrap.append(el("div", { class: "card", style: "margin-top:14px" },
    el("h2", {}, "Strong and weak"),
    weak.length || strong.length
      ? el("div", {},
          weak.length ? el("p", { class: "sub" }, "Weakest — worth drilling: ",
            ...weak.map((row) => el("span", {
              class: "chip",
              onClick: () => go("puzzles", { theme: row.key, order: "random" }),
            }, `${row.key} ${pct(row.rate, 0)}`))) : null,
          strong.length ? el("p", { class: "sub", style: "margin-top:8px" }, "Strongest: ",
            ...strong.map((row) => el("span", { class: "chip static" },
              `${row.key} ${pct(row.rate, 0)}`))) : null)
      : el("p", { class: "sub" },
          "No theme separates from your overall rate yet. That is a statement "
          + "about sample size, not about how even your play is.")));

  const goTheme = (row) => go("puzzles", { theme: row.key, order: "random" });
  wrap.append(el("div", { style: "margin-top:14px" },
    skillTable("By theme", data.themes, overall.rate,
      "Themes overlap; one puzzle can carry several tags.", goTheme),
    skillTable("By phase", data.phases, overall.rate,
      VARIANTS[VARIANT].name === "Atomic"
        ? "Atomic phases arrive early: the median game is around 30 ply."
        : "Three-check games are short; the opening is where most checks are missed.", goTheme),
    skillTable("By goal", data.motives, overall.rate,
      VARIANTS[VARIANT].name === "3check"
        ? "The mined corpus is checks-first, so `win` dominates. Defensive `save` positions are a next-corpus target, not a missing skill."
        : "`win` is punishing an error; `save` is finding the only move that holds.", goTheme),
    skillTable("By source", data.sources, overall.rate,
      "`mined` and `game` puzzles come from real games; `tablebase` answers are exact.", goTheme),
  ));

  const recent = data.timeline.slice(-80);
  wrap.append(el("div", { class: "card", style: "margin-top:14px" },
    el("h2", {}, "Recent form"),
    el("div", { class: "streak" }, ...recent.map((entry) =>
      el("i", { class: entry.solved ? "hit" : "miss" }))),
    el("p", { class: "sub", style: "margin-top:8px" },
      `${recent.filter((entry) => entry.solved).length} of ${recent.length} recent attempts solved.`)));

  return wrap;
}

/* ---------------------------------------------------------------- boot */

/** Say so when the page in the browser is older than the server. */
async function checkBuild() {
  try {
    const server = await api("/api/version");
    // `searchParams` decodes `+` as a space, and the build token contains one.
    // Normalise it back so an up-to-date page does not accuse itself.
    const mine = new URL(import.meta.url).searchParams.get("v")?.replaceAll(" ", "+");
    if (!mine || !server.build || mine === server.build) return;
    document.body.prepend(el("div", { class: "stale-banner" },
      el("span", {}, `This page is ${mine}; the server is ${server.build}.`),
      el("button", { class: "primary", onClick: () => location.reload() }, "Reload")));
  } catch {
    // An older server has no /api/version. The page still works.
  }
}

window.addEventListener("hashchange", route);
document.body.classList.toggle("v-3check", VARIANT === "3check");
document.body.classList.toggle("v-atomic", VARIANT === "atomic");
route();
checkBuild();



