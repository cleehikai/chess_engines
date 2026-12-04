/* 3-Check trainer: games, review, book, traps, repertoire, patterns.
 * One page, no framework. The server owns the database and the engine; this
 * file renders and routes.
 */

import { Board, staticState } from "/board.js";

const $ = (id) => document.getElementById(id);
const ROUTES = [
  ["overview", "Overview"],
  ["improvement", "Improvement"],
  ["games", "Games"],
  ["openings", "Openings"],
  ["traps", "Traps"],
  ["repertoire", "Repertoire"],
  ["patterns", "Patterns"],
  ["analysis", "Analysis"],
];

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "onClick") node.addEventListener("click", value);
    else if (key === "onChange") node.addEventListener("change", value);
    else if (key === "style") node.setAttribute("style", value);
    else if (key === "html") node.innerHTML = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const num = (v) => (v === null || v === undefined ? "—" : Number(v).toLocaleString());
const pct = (v, d = 0) => `${Number(v || 0).toFixed(d)}%`;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "overview";
  const [name, queryString] = raw.split("?");
  return { name: name || "overview", query: new URLSearchParams(queryString || "") };
}

function go(name, query = {}) {
  const params = new URLSearchParams(
    Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "")
  );
  location.hash = `#/${name}${params.toString() ? "?" + params.toString() : ""}`;
}

function renderTabs(active) {
  const tabs = $("#tabs");
  tabs.textContent = "";
  for (const [name, label] of ROUTES) {
    tabs.append(el("a", { href: `#/${name}`, class: name === active ? "active" : "" }, label));
  }
}

function statCard(label, value, note) {
  return el("div", { class: "card stat" },
    el("div", { class: "label" }, label),
    el("div", { class: "big" }, value),
    note ? el("div", { class: "sub" }, note) : null);
}

function table(headers, rows, onRow) {
  return el("div", { class: "scroll-x" }, el("table", {},
    el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", {}, h)))),
    el("tbody", {}, ...rows.map((row, index) => el("tr", {
      class: onRow ? "clickable" : "",
      onClick: onRow ? () => onRow(row, index) : null,
    }, ...row.map((cell, column) => el("td", {
      class: column > 0 && typeof cell === "number" ? "num mono" : "",
    }, typeof cell === "number" ? num(cell) : cell)))))));
}

function empty(message, hint) {
  return el("div", { class: "empty" },
    el("div", {}, message),
    hint ? el("div", { class: "sub", style: "margin-top:8px" }, hint) : null);
}

async function pollJob(job, label, node) {
  const id = job.id;
  while (true) {
    const data = await api(`/api/job/${id}`);
    const total = data.total || 0;
    const ratio = total ? Math.min(100, (data.done / total) * 100) : 0;
    node.textContent = "";
    node.append(
      el("div", {}, `${label}: ${data.status} · ${data.message}`),
      el("div", { class: "bar" }, el("i", { style: `width:${ratio}%` })),
      el("div", { class: "sub", style: "margin-top:5px" },
        `${data.done}/${total || "?"} · ${data.elapsed.toFixed(0)}s`),
    );
    if (data.status !== "running") {
      if (data.error) node.append(el("div", { class: "sub bad-text" }, data.error));
      return data;
    }
    await sleep(800);
  }
}

/* -- overview ------------------------------------------------------------ */

async function viewOverview() {
  const s = await api("/api/summary");
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Overview"),
      el("div", { class: "sub" }, "your 3-check games, book and training corpus")),
    el("p", { class: "lede" },
      "Import a Lichess account, analyse the games with Fairy-Stockfish, then "
      + "build the book, scan traps, and derive a repertoire. Every number here "
      + "is from your own games; the win% curve is the standard logistic until "
      + "a 3-check fit exists, so read judgement differences rather than absolute cp."),
  );

  wrap.append(el("div", { class: "grid" },
    statCard("Games", num(s.games), `${s.analysed} analysed`),
    statCard("Analysed plies", num(s.plies), "one pass per move"),
    statCard("Book moves", num(s.book_moves), `${s.book_positions} positions`),
    statCard("Traps", num(s.traps), "book positions where one move holds"),
    statCard("Repertoire", num(s.repertoire_nodes), "derived nodes"),
    statCard("Mistakes", num(s.patterns.mistakes), `${s.patterns.blunders} blunders`),
  ));

  const jobNode = el("div", { class: "job" });
  const importInput = el("input", { type: "text", placeholder: "Lichess username" });
  const importCount = el("input", { type: "text", value: "40", style: "width:70px" });
  const nodes = el("input", { type: "text", value: "120000", style: "width:100px" });
  const analyseLimit = el("input", { type: "text", value: "10", style: "width:60px" });
  const trapNodes = el("input", { type: "text", value: "60000", style: "width:100px" });

  async function runJob(path, payload, label) {
    jobNode.textContent = "";
    jobNode.append(el("div", { class: "sub" }, `${label}…`));
    try {
      const job = await api(path, payload);
      const done = await pollJob(job, label, jobNode);
      if (done.status === "done") {
        await sleep(400);
        route();
      }
    } catch (error) {
      jobNode.textContent = `Job failed: ${error.message}`;
    }
  }

  wrap.append(el("div", { class: "card", style: "margin-top:14px" },
    el("h2", {}, "Build the trainer"),
    el("div", { class: "row" },
      importInput,
      importCount,
      el("button", { class: "primary", onClick: () => runJob(
        "/api/import", { account: importInput.value, max_games: Number(importCount.value) || 40 },
        "Importing games") }, "Import games")),
    el("div", { class: "row", style: "margin-top:10px" },
      el("span", { class: "sub" }, "Analysis nodes"),
      nodes,
      el("span", { class: "sub" }, "limit"),
      analyseLimit,
      el("button", { onClick: () => runJob("/api/analyse", {
        nodes: Number(nodes.value) || 120000,
        limit: Number(analyseLimit.value) || null,
      }, "Analysing") }, "Analyse pending"),
      el("button", { class: "ghost", onClick: () => runJob("/api/book/build", {}, "Building book") },
        "Build book"),
      el("span", { class: "sub" }, "Trap nodes"),
      trapNodes,
      el("button", { class: "ghost", onClick: () => runJob(
        "/api/traps/scan", { nodes: Number(trapNodes.value) || 60000 }, "Scanning traps") },
        "Scan traps")),
    jobNode,
    el("p", { class: "sub", style: "margin-top:9px" },
      s.last_import ? `Last import: ${new Date(Number(s.last_import) * 1000).toLocaleString()}. ` : "No import yet. ",
      s.last_analysis ? `Last analysis: ${new Date(Number(s.last_analysis) * 1000).toLocaleString()}.` : "Run analysis after importing.")));

  const patterns = s.patterns;
  wrap.append(el("div", { class: "split", style: "margin-top:14px" },
    el("div", { class: "wide" },
      el("div", { class: "card" }, el("h2", {}, "Mistakes by phase"),
        table(["Phase", "Count", "Avg loss"], patterns.by_phase.map((row) =>
          [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
      el("div", { class: "card" }, el("h2", {}, "Mistakes by move you should have played"),
        table(["Best move type", "Count", "Avg loss"], patterns.by_best_kind.map((row) =>
          [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
    ),
    el("div", { class: "side" },
      el("div", { class: "card" }, el("h2", {}, "Worst moments"),
        patterns.worst.length
          ? el("div", { class: "scroll-y", style: "max-height:420px" },
              table(["Move", "Best", "Loss"], patterns.worst.slice(0, 20).map((row) =>
                [row.san, row.best_san || "—", `${row.loss.toFixed(0)}%`]),
                (row) => go("game", { id: row.game_id, ply: row.ply })))
          : el("p", { class: "sub" }, "Analyse games to fill this in.")),
    )));
  return wrap;
}

/* -- improvement --------------------------------------------------------- */

async function viewImprovement() {
  const data = await api("/api/improvement");
  const p = data.puzzles;
  const pattern = data.patterns;
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Improvement"),
      el("div", { class: "sub" }, "what you can see, and what you cannot")),
    el("p", { class: "lede" },
      "Puzzle rates count your first attempt at each position; the queue brings "
      + "failures back, and a fourth go at a memorised puzzle is not evidence. "
      + "Game rates come from the analysed plies. A theme with a wide interval "
      + "is a small sample, not a verdict."),
  );

  if (p) {
    wrap.append(el("div", { class: "grid" },
      statCard("Puzzles solved unaided", pct(p.overall.rate, 0),
        `${p.overall.solved} of ${p.overall.seen}`),
      statCard("95% interval", `${p.overall.lower.toFixed(0)}–${p.overall.upper.toFixed(0)}%`,
        "on the rate above"),
      statCard("Attempts", num(p.overall.attempts), `${p.overall.seen} distinct puzzles`),
      statCard("Corpus", num(p.overall.corpus), `${p.overall.corpus - p.overall.seen} never tried`),
    ));
    const themes = p.themes || [];
    wrap.append(el("div", { class: "card", style: "margin-top:14px" },
      el("h2", {}, "Puzzle skills"),
      themes.length
        ? table(["Theme", "Solved", "Rate", "95% interval", "Verdict"],
            themes.map((row) => [
              row.key, `${row.solved}/${row.seen}`, pct(row.rate, 0),
              `${row.lower.toFixed(0)}–${row.upper.toFixed(0)}%`, row.verdict,
            ]))
        : el("p", { class: "sub" }, "Solve a few puzzles to fill this in.")));
  } else {
    wrap.append(empty("Puzzle progress is not reachable from the trainer.",
      "The puzzle tab still works in the hub; this panel only needs the shared progress DB."));
  }

  wrap.append(el("div", { class: "split", style: "margin-top:14px" },
    el("div", { class: "wide" },
      el("div", { class: "card" }, el("h2", {}, "Game mistakes by phase"),
        table(["Phase", "Count", "Avg loss"], pattern.by_phase.map((row) =>
          [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
      el("div", { class: "card" }, el("h2", {}, "By the move you missed"),
        table(["Best move type", "Count", "Avg loss"], pattern.by_best_kind.map((row) =>
          [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
    ),
    el("div", { class: "side" },
      el("div", { class: "card" }, el("h2", {}, "The honest caveat"),
        el("p", { class: "sub" },
          "The game side uses the standard cp→win% curve until a 3-check fit exists. "
          + "The puzzle side uses measured first-attempt intervals. Do not compare "
          + "a game loss% to a puzzle rate as if they were the same scale."),
        el("p", { class: "sub", style: "margin-top:8px" },
          "Strong/weak labels only appear once a theme has at least five first attempts.")),
    )));
  return wrap;
}

/* -- games and review ---------------------------------------------------- */

async function viewGames() {
  const data = await api("/api/games");
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Games"),
      el("div", { class: "sub" }, `${data.games.length} imported`)),
    data.games.length
      ? table(
          ["White", "Black", "Result", "Plies", "Mistakes", "Analysed"],
          data.games.map((game) => [
            game.white || "?", game.black || "?",
            game.result, game.plies, game.mistakes,
            game.analysed_nodes ? "yes" : "no",
          ]),
          (_row, index) => go("game", { id: data.games[index].id })
        )
      : empty("No games imported yet.", "Use Overview → Import games."));
  return wrap;
}

function evalGraph(plies, onSeek) {
  const width = 700, height = 90;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "evalgraph");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("preserveAspectRatio", "none");
  if (!plies.length) return svg;
  const points = plies.map((ply, index) => {
    const white = ply.mover === "white" ? ply.win_before : 100 - ply.win_before;
    return {
      x: (index / Math.max(plies.length - 1, 1)) * width,
      y: height - (white / 100) * height,
      ply,
    };
  });
  const path = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const area = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
  area.setAttribute("class", "fill");
  area.setAttribute("points", `0,${height} ${path} ${width},${height}`);
  svg.append(area);
  const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  line.setAttribute("class", "line");
  line.setAttribute("points", path);
  svg.append(line);
  const zero = document.createElementNS("http://www.w3.org/2000/svg", "line");
  zero.setAttribute("class", "zero");
  zero.setAttribute("x1", 0); zero.setAttribute("x2", width);
  zero.setAttribute("y1", height / 2); zero.setAttribute("y2", height / 2);
  svg.append(zero);
  points.forEach((point) => {
    const kind = point.ply.judgement;
    if (!["blunder", "mistake", "inaccuracy"].includes(kind)) return;
    const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    dot.setAttribute("class", `dot-${kind}`);
    dot.setAttribute("cx", point.x); dot.setAttribute("cy", point.y);
    dot.setAttribute("r", 3.6);
    svg.append(dot);
  });
  const cursor = document.createElementNS("http://www.w3.org/2000/svg", "line");
  cursor.setAttribute("class", "cursor");
  cursor.setAttribute("y1", 0); cursor.setAttribute("y2", height);
  cursor.setAttribute("x1", 0); cursor.setAttribute("x2", 0);
  svg.append(cursor);
  svg.moveCursor = (index) => {
    const x = points[Math.min(index, points.length - 1)]?.x ?? 0;
    cursor.setAttribute("x1", x); cursor.setAttribute("x2", x);
  };
  if (onSeek) {
    svg.onclick = (event) => {
      const box = svg.getBoundingClientRect();
      const ratio = (event.clientX - box.left) / box.width;
      onSeek(Math.round(ratio * (plies.length - 1)));
    };
  }
  return svg;
}

async function viewGame(query) {
  const id = query.get("id");
  if (!id) {
    go("games");
    return el("div", {});
  }
  const data = await api(`/api/game/${id}`);
  const game = data.game;
  const plies = data.plies;
  const wrap = el("div", {});
  const boardHost = el("div", { class: "board-lg" });
  const graphHost = el("div", { style: "margin:12px 0" });
  const movesHost = el("div", { class: "scroll-y", style: "max-height:440px" });
  const status = el("div", { class: "sub" });
  const board = new Board(boardHost, { interactive: false });
  let selected = Math.min(Number(query.get("ply") || 0), Math.max(plies.length - 1, 0));

  const graph = evalGraph(plies, (index) => show(index));
  graphHost.append(graph);

  function show(index) {
    selected = Math.max(0, Math.min(index, plies.length));
    const ply = plies[selected];
    const fen = ply ? ply.fen : data.final_fen;
    board.setState(staticState(fen));
    board.clearMarks();
    if (ply && ply.best_uci) {
      board.arrow(ply.best_uci.slice(0, 2), ply.best_uci.slice(2, 4), "best");
    }
    graph.moveCursor(selected);
    status.textContent = ply
      ? `Move ${Math.floor(ply.ply / 2) + 1}${ply.ply % 2 ? "..." : "."} ${ply.san} · `
        + `best ${ply.best_san || "—"} · loss ${ply.loss?.toFixed(0) ?? "—"}%`
      : "Final position.";
    movesHost.textContent = "";
    const table = el("table", { class: "move-table" },
      el("thead", {}, el("tr", {},
        el("th", {}, "#"), el("th", {}, "You"),
        el("th", {}, "Best"), el("th", {}, "Loss"))),
      el("tbody", {}, ...plies.map((row, index) => el("tr", {
        class: index === selected ? "current" : "clickable",
        onClick: () => show(index),
      },
        el("td", { class: "mono" }, `${Math.floor(row.ply / 2) + 1}${row.ply % 2 ? "..." : "."}`),
        el("td", {}, row.san),
        el("td", {}, row.best_san || "—"),
        el("td", { class: "num mono" }, row.loss != null ? `${row.loss.toFixed(0)}%` : "—"))))));
    movesHost.append(table);
    movesHost.scrollTop = Math.max(0, selected * 26 - 160);
  }

  const controls = el("div", { class: "row", style: "margin-top:8px" },
    el("button", { class: "ghost", onClick: () => show(0) }, "⏮"),
    el("button", { class: "ghost", onClick: () => show(selected - 1) }, "←"),
    el("button", { class: "ghost", onClick: () => show(selected + 1) }, "→"),
    el("button", { class: "ghost", onClick: () => show(plies.length) }, "⏭"),
    el("button", { class: "ghost", onClick: () => go("games") }, "Back to games"));

  wrap.append(
    el("div", { class: "view-title" },
      el("h1", {}, `${game.white || "?"} — ${game.black || "?"}`),
      el("div", { class: "sub" }, `${game.result} · ${game.plies} plies`
        + (game.analysed_nodes ? ` · analysed ${num(game.analysed_nodes)} nodes` : " · not analysed"))),
    el("div", { class: "split" },
      el("div", { class: "wide", style: "flex:0 0 auto" },
        boardHost, graphHost, status, controls),
      el("div", { class: "side" }, el("div", { class: "card" }, el("h2", {}, "Moves"), movesHost))),
  );
  show(selected);
  return wrap;
}

/* -- openings ------------------------------------------------------------ */

async function viewOpenings(query) {
  let line = (query.get("line") || "").split(" ").filter(Boolean);
  const data = await api(`/api/book?line=${encodeURIComponent(line.join(" "))}`);
  const wrap = el("div", {});
  const boardHost = el("div", { class: "board-lg" });
  const movesHost = el("div", {});
  const board = new Board(boardHost, { interactive: false });
  board.setState(staticState(data.fen));

  function moveRow(move) {
    return el("button", {
      class: "wide", style: "text-align:left;margin-bottom:5px",
      onClick: () => go("openings", { line: [...line, move.uci].join(" ") }),
    },
      el("span", { class: "openings-line" }, move.san),
      el("span", { class: "sub", style: "margin-left:10px" },
        `${num(move.games)} games · ${pct(move.share, 1)} · score ${pct(move.score, 1)}`));
  }

  movesHost.append(
    el("div", { class: "sub", style: "margin-bottom:8px" },
      line.length ? `Line: ${data.san.join(" ")}` : "Start position"),
    ...(data.moves.length
      ? data.moves.map(moveRow)
      : [el("p", { class: "sub" }, "No book data for this position. Import and analyse games, then build the book.")]),
    el("div", { class: "row", style: "margin-top:10px" },
      el("button", { class: "ghost", onClick: () => go("openings", { line: line.slice(0, -1).join(" ") }) }, "Back"),
      el("button", { class: "ghost", onClick: () => go("openings") }, "Reset")),
  );

  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Openings"),
      el("div", { class: "sub" }, "what the imported field plays, and how it scores")),
    el("p", { class: "lede" },
      "Click a move to walk the book. `score` is from White's side; `games` is "
      + "the imported sample at this position. The book is built from your own "
      + "imported games, not a global dump, so it answers the pool you actually meet."),
    el("div", { class: "split" },
      el("div", { class: "wide", style: "flex:0 0 auto" }, boardHost),
      el("div", { class: "side" }, el("div", { class: "card" }, el("h2", {}, "Book"), movesHost))),
  );
  return wrap;
}

/* -- traps --------------------------------------------------------------- */

async function viewTraps() {
  const data = await api("/api/traps");
  const wrap = el("div", {});
  const boardHost = el("div", { class: "board-lg" });
  const detail = el("div", {});
  const board = new Board(boardHost, { interactive: false });
  const rows = data.traps;
  let selected = rows[0] || null;

  function show(trap) {
    selected = trap;
    board.setState(staticState(trap.fen));
    board.clearMarks();
    board.arrow(trap.best_uci.slice(0, 2), trap.best_uci.slice(2, 4), "best");
    board.mark(trap.alt_uci.slice(0, 2), "wrong");
    board.mark(trap.alt_uci.slice(2, 4), "wrong");
    detail.textContent = "";
    detail.append(
      el("h2", {}, "Trap"),
      el("p", { class: "sub" }, `Best: ${trap.best_san} (${pct(trap.best_win, 0)}) · `
        + `The tempting move: ${trap.alt_san} (${pct(trap.alt_win, 0)})`),
      el("p", { class: "sub" }, `Field: ${num(trap.field_alt)} of ${num(trap.field_games)} games `
        + `(${pct(trap.field_share, 0)}) play the tempting move.`),
      el("div", { class: "row", style: "margin-top:8px" },
        el("button", { class: "ghost", onClick: () => go("openings", {}) }, "Explore the book")),
    );
  }

  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Traps"),
      el("div", { class: "sub" }, `${rows.length} book positions where one move holds`)),
    el("p", { class: "lede" },
      "A trap is a book position where the best move keeps a real advantage and "
      + "the second-best is at least 15 win% worse. The field column is the part "
      + "engine analysis cannot tell you: how much of your pool actually walks in."),
    rows.length
      ? el("div", { class: "split" },
          el("div", { class: "wide", style: "flex:0 0 auto" }, boardHost,
            el("div", { class: "card", style: "margin-top:10px" }, detail)),
          el("div", { class: "side" }, el("div", { class: "card" }, el("h2", {}, "List"),
            el("div", { class: "scroll-y", style: "max-height:520px" },
              ...rows.map((trap) => el("button", {
                class: "wide", style: "text-align:left;margin-bottom:5px",
                onClick: () => show(trap),
              },
                el("span", { class: "openings-line" }, `${trap.best_san} vs ${trap.alt_san}`),
                el("span", { class: "sub", style: "margin-left:8px" },
                  `${pct(trap.field_share, 0)} walk in`)))))))
      : empty("No traps scanned yet.", "Import and analyse games, build the book, then scan on Overview."),
  );
  if (selected) show(selected);
  return wrap;
}

/* -- repertoire ---------------------------------------------------------- */

async function viewRepertoire(query) {
  const color = query.get("color") || "white";
  const data = await api(`/api/repertoire?color=${color}`);
  const wrap = el("div", {});
  const boardHost = el("div", { class: "board-lg" });
  const board = new Board(boardHost, { interactive: false });
  const detail = el("div", { class: "card" });

  function show(node) {
    board.setState(staticState(node.fen));
    board.clearMarks();
    board.arrow(node.uci.slice(0, 2), node.uci.slice(2, 4), "best");
    detail.textContent = "";
    detail.append(
      el("h2", {}, "Repertoire node"),
      el("p", { class: "sub" }, `${node.note === "ours" ? "Your move" : "Their move"}: ${node.san}`
        + ` · ${num(node.games)} games · ${pct(node.win_pct, 0)} for ${color}`),
      el("p", { class: "sub" }, node.validated ? "Engine validation: accepted." : "Engine validation: not checked or rejected."),
    );
  }

  const rows = data.nodes || [];
  const jobNode = el("div", { class: "job" });
  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Repertoire"),
      el("div", { class: "sub" }, `derived from the book for ${color}`)),
    el("p", { class: "lede" },
      "There is no published 3-check repertoire. This derives one from the moves "
      + "your imported field actually plays, then asks Fairy-Stockfish to accept "
      + "or reject each choice. It is a draft to test, not an authority."),
    el("div", { class: "row", style: "margin-bottom:12px" },
      el("select", { onChange: (event) => go("repertoire", { color: event.target.value }) },
        el("option", { value: "white", selected: color === "white" ? "selected" : null }, "White"),
        el("option", { value: "black", selected: color === "black" ? "selected" : null }, "Black")),
      el("button", { class: "primary", onClick: async () => {
        const job = await api("/api/repertoire/build", { color });
        await pollJob(job, "Building repertoire", jobNode);
        route();
      } }, "Build"),
      el("button", { onClick: async () => {
        const job = await api("/api/repertoire/validate", { color });
        await pollJob(job, "Validating", jobNode);
        route();
      } }, "Validate")),
    jobNode,
    el("div", { class: "split" },
      el("div", { class: "wide", style: "flex:0 0 auto" }, boardHost, detail),
      el("div", { class: "side" }, el("div", { class: "card" }, el("h2", {}, "Line"),
        rows.length
          ? table(["Ply", "Move", "Side", "Games", "Win%", "Engine"],
              rows.map((node) => [
                `${Math.floor(node.ply / 2) + 1}${node.ply % 2 ? "..." : "."}`,
                node.san, node.note === "ours" ? "you" : "them",
                node.games, `${Math.round(node.win_pct)}%`,
                node.validated ? "ok" : "—",
              ]),
              (row, index) => show(rows[index]))
          : el("p", { class: "sub" }, "Build a repertoire after importing and counting games."))) ),
  );
  if (rows.length) show(rows[0]);
  return wrap;
}

/* -- patterns ------------------------------------------------------------ */

async function viewPatterns() {
  const data = await api("/api/patterns");
  const wrap = el("div", {});
  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Patterns"),
      el("div", { class: "sub" }, `${num(data.mistakes)} mistakes in ${num(data.plies)} analysed plies`)),
    el("p", { class: "lede" },
      "Grouping by phase and by the move you should have played is the practical "
      + "version of \"what do I keep getting wrong?\" A `check` row means the best "
      + "move was a check: that is the 3-check-specific habit to train."),
    el("div", { class: "split" },
      el("div", { class: "wide" },
        el("div", { class: "card" }, el("h2", {}, "By phase"),
          table(["Phase", "Count", "Avg loss"], data.by_phase.map((row) =>
            [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
        el("div", { class: "card" }, el("h2", {}, "By the move you missed"),
          table(["Best move type", "Count", "Avg loss"], data.by_best_kind.map((row) =>
            [row.key, row.count, `${row.avg_loss.toFixed(1)}%`]))),
        el("div", { class: "card" }, el("h2", {}, "By judgement"),
          table(["Judgement", "Count", "Avg loss"], data.by_judgement.map((row) =>
            [row.key, row.count, `${row.avg_loss.toFixed(1)}%`])))),
      el("div", { class: "side" }, el("div", { class: "card" }, el("h2", {}, "Worst positions"),
        data.worst.length
          ? el("div", { class: "scroll-y", style: "max-height:520px" },
              ...data.worst.map((row) => el("button", {
                class: "wide", style: "text-align:left;margin-bottom:5px",
                onClick: () => go("game", { id: row.game_id, ply: row.ply }),
              },
                el("span", { class: "openings-line" }, `${row.san} → ${row.best_san || "?"}`),
                el("span", { class: "sub", style: "margin-left:8px" },
                  `${row.loss.toFixed(0)}% · ${row.white}–${row.black}`)))))
          : el("p", { class: "sub" }, "Analyse games to fill this in.")))),
  );
  return wrap;
}

/* -- analysis board ------------------------------------------------------ */

async function viewAnalysis() {
  const wrap = el("div", {});
  const boardHost = el("div", { class: "board-lg" });
  const fenInput = el("input", { type: "text", style: "width:min(560px,100%)" });
  const status = el("div", { class: "sub" });
  const board = new Board(boardHost, { onMove: (uci) => play(uci) });
  let state = null;
  let busy = false;

  async function load(fen) {
    try {
      state = await api(`/api/state?fen=${encodeURIComponent(fen || "")}`);
      board.setState(state);
      status.textContent = `${state.turn === "white" ? "White" : "Black"} to move`
        + (state.check ? " — check" : "")
        + ` · checks: White ${state.checks.white}, Black ${state.checks.black}`;
      fenInput.value = state.fen;
    } catch (error) {
      status.textContent = `Could not load position: ${error.message}`;
    }
  }

  async function play(uci) {
    if (!state || busy) return;
    busy = true;
    try {
      state = await api("/api/move", { fen: state.fen, move: uci });
      board.setState(state);
      status.textContent = `Move ${state.san} · ${state.turn === "white" ? "White" : "Black"} to move`
        + (state.check ? " — check" : "");
      fenInput.value = state.fen;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
    }
  }

  wrap.append(
    el("div", { class: "view-title" }, el("h1", {}, "Analysis"),
      el("div", { class: "sub" }, "play any position, then ask the engine")),
    el("p", { class: "lede" },
      "Paste a FEN from a game, trap, repertoire or puzzle and play it out. The "
      + "engine button uses the same node-budget search as the hub's Play tab."),
    el("div", { class: "split" },
      el("div", { class: "wide", style: "flex:0 0 auto" },
        boardHost,
        el("div", { class: "row", style: "margin-top:8px" },
          el("button", { class: "ghost", onClick: () => board.setFlipped(!board.flipped) }, "Flip"),
          el("button", { class: "ghost", onClick: async () => {
            if (!state || busy) return;
            busy = true;
            try {
              state = await api("/api/engine", { fen: state.fen, nodes: 64000 });
              board.setState(state);
              status.textContent = `Engine: ${state.san}`;
              fenInput.value = state.fen;
            } catch (error) {
              status.textContent = error.message;
            } finally { busy = false; }
          } }, "Engine move"),
          el("button", { class: "ghost", onClick: () => load("") }, "Start position")),
        status),
      el("div", { class: "side" },
        el("div", { class: "card" },
          el("h2", {}, "Position"),
          el("label", { class: "field" }, "FEN"),
          fenInput,
          el("div", { class: "row", style: "margin-top:8px" },
            el("button", { class: "primary", onClick: () => load(fenInput.value) }, "Load"))))),
  );
  await load("");
  return wrap;
}

/* -- boot ---------------------------------------------------------------- */

async function route() {
  const { name, query } = parseHash();
  const tab = ROUTES.some(([key]) => key === name) ? name : (name === "game" ? "games" : "overview");
  renderTabs(tab);
  const main = $("#view");
  main.textContent = "";
  main.append(el("div", { class: "spinner" }, "loading…"));
  try {
    let node;
    if (name === "games") node = await viewGames();
    else if (name === "improvement") node = await viewImprovement();
    else if (name === "game") node = await viewGame(query);
    else if (name === "openings") node = await viewOpenings(query);
    else if (name === "traps") node = await viewTraps();
    else if (name === "repertoire") node = await viewRepertoire(query);
    else if (name === "patterns") node = await viewPatterns();
    else if (name === "analysis") node = await viewAnalysis();
    else node = await viewOverview();
    main.textContent = "";
    main.append(node);
  } catch (error) {
    main.textContent = "";
    main.append(empty(`Could not load this view: ${error.message}`));
  }
}

$("#health").textContent = "local · Fairy-Stockfish";
window.addEventListener("hashchange", route);
route();
