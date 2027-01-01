/* Training: find the quiet move, then find out whether practice is helping.
 * See docs/training-spec.md.
 *
 * The page is never told an answer it should not show. The server sends a
 * position and a place in the round; what the position was for, and what was
 * right, arrive only with the reply to a move, and not at all for a checkup.
 */

import { Board, staticState } from "/board.js";

const percent = ([found, of]) => (of ? `${Math.round((100 * found) / of)}%` : "—");
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const signed = (value) => `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(0)}`;

export async function viewGym(query, ctx) {
  const mode = query.get("mode");
  if (mode === "practice" || mode === "checkup") return viewSession(mode, ctx);
  if (mode === "misses") return viewMisses(ctx);
  return viewOverview(ctx);
}

/* ---------- the front page ---------- */

async function viewOverview({ el, api, go, toast }) {
  const data = await api("/api/gym");
  const page = el("div", { class: "gym" },
    el("div", { class: "view-title" }, el("h1", {}, "Training"),
      el("div", { class: "sub" }, "finding the quiet move")));

  if (!data.built) {
    page.append(el("div", { class: "card" },
      el("p", {}, "There are no training positions yet. From the atomic folder, run:"),
      el("p", { class: "mono" }, "python -m trainer.gym_bank"),
      el("p", { class: "sub" }, "It takes about an hour and can be stopped and resumed.")));
    return page;
  }

  if (!data.started) {
    page.append(el("div", { class: "card gym-intro" },
      el("p", {}, "Each position has one clearly best move. Most are quiet moves, the kind you and your opponents miss most. "
        + "A few are captures or checks, so you cannot assume."),
      el("ol", {},
        el("li", {}, `First, a checkup: ${data.checkup_size} positions, no feedback. This is your “before”.`),
        el("li", {}, `Then practice in rounds of ${data.round}. You say who is better and list your top three moves, then see the answer and why. Misses come back later.`),
        el("li", {}, "Every 100 practice positions, another checkup on new positions.")),
      el("p", {}, "To tell whether practice is what helped, a coin toss picks three of the six pieces to practise. The other three are only tested."),
      el("button", { class: "primary", onClick: async (event) => {
        event.target.disabled = true;
        try { await api("/api/gym/begin", {}); go("train", { mode: "checkup" }); }
        catch (error) { event.target.disabled = false; toast(error.message); }
      } }, "Start with the checkup")));
    return page;
  }

  const first = !data.checkups.length;
  const start = (mode, label, primary) => el("button", {
    class: primary ? "primary" : "ghost", onClick: () => go("train", { mode }),
  }, label);
  const checkupLabel = data.checkup_part ? "Continue the checkup" : first ? "Take the first checkup" : "Take the checkup";
  page.append(el("div", { class: "card gym-next" },
    el("p", { class: "gym-lead" }, first ? "Next: your first checkup."
      : data.checkup_due ? "Next: a checkup. Practice can wait until after it."
        : `Next: practice. ${data.reviews_due ? `${data.reviews_due} old ${data.reviews_due === 1 ? "miss is" : "misses are"} due.` : ""}`),
    el("div", { class: "row" },
      data.checkup_due ? start("checkup", checkupLabel, true) : null,
      first ? null : start("practice", "Practise", !data.checkup_due),
      data.reviews || data.practice_answers ? start("misses", "Look over my misses") : null),
    el("p", { class: "sub" }, [
      `${plural(data.practice_answers, "practice answer")} so far.`,
      data.next_checkup ? `Next checkup in ${data.next_checkup}.` : "",
    ].join(" "))));

  page.append(el("h2", { class: "gym-h" }, "Is it working?"),
    el("div", { class: "grid" }, data.evidence.map((measure, i) => evidenceCard(measure, i === 0, el))));

  page.append(el("div", { class: "card" }, el("h2", {}, "The six kinds of move"),
    el("p", { class: "sub" }, "How often you find the move when it is clearly best. The coin toss chose which ones you practise."),
    el("div", { class: "scroll-x" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Quiet move by a"), el("th", {}, "Role"),
        ["Your games before", "Your games since", "In training"].map((h) => el("th", { class: "num" }, h)))),
      el("tbody", {}, data.families.map((row) => el("tr", {},
        el("td", {}, row.family),
        el("td", {}, row.role === "practice" ? "practised" : "only tested"),
        ...[row.before, row.since, row.practice].map((pair) => el("td", { class: "num" }, percent(pair),
          el("div", { class: "sub" }, pair[1] ? `of ${pair[1].toLocaleString()}` : "none yet"))))))))));

  const calls = data.judging;
  if (calls.calls || calls.lists) {
    page.append(el("div", { class: "card" }, el("h2", {}, "Judging the position"),
      calls.calls ? el("p", {}, `Right about who is better: ${calls.right} of ${calls.calls}. `
        + `Too hopeful ${calls.too_hopeful}, too gloomy ${calls.too_gloomy}.`) : null,
      calls.lists ? el("p", {}, `Best move among your three: ${calls.best_listed} of ${calls.lists}, `
        + `and first on the list in ${calls.best_first}.`) : null,
      el("p", { class: "sub" }, "New practice positions only, not repeats.")));
  }

  if (data.checkups.length) {
    page.append(el("div", { class: "card" }, el("h2", {}, "Checkup scores"),
      el("p", {}, data.checkups.map((c) => `No. ${c.form}: ${c.score[0]} of ${c.score[1]}`).join(" · "))));
  }
  return page;
}

function evidenceCard(measure, decides, el) {
  const colour = { helped: "good", hurt: "bad" }[measure.verdict] || "";
  const row = (label, [before, after]) => el("tr", {}, el("td", {}, label),
    [before, after].map((c) => el("td", { class: "num" }, percent([c.found, c.of]),
      el("div", { class: "sub" }, `of ${c.of.toLocaleString()}`))));
  return el("div", { class: "card" },
    el("h2", {}, measure.name),
    el("p", {}, el("span", { class: `tag ${colour}` }, measure.verdict),
      decides ? el("span", { class: "sub" }, " This is the one that decides.") : null),
    el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", { class: "num" }, "Before"), el("th", { class: "num" }, "After"))),
      el("tbody", {}, row("Practised", measure.practice), row("Only tested", measure.comparison))),
    el("p", { class: "sub" }, measure.enough
      ? `Practised moves changed by ${signed(measure.points)} points compared with the others (95% range ${signed(measure.low)} to ${signed(measure.high)}).`
      : measure.need));
}

/* ---------- a session ---------- */

const VERDICTS = [["losing", "Losing"], ["equal", "Equal"], ["winning", "Winning"]];
const LISTED = 3;

/* They open over this page, which keeps its place underneath. */
function openButtons({ el, beside }, fen, side, uci) {
  return [["analysis", "Analysis"], ["xray", "X-ray"]].map(([name, label]) => el("button", {
    onClick: () => beside(name, { fen, side, uci }, "Back to training"),
  }, label));
}

async function viewSession(mode, { el, api, go, toast, beside, onLeave }) {
  let alive = true;
  let item = null;
  let shownAt = 0;
  let busy = false;
  let waiting = false;        // an answer is on screen; the next step is "Next"
  let verdict = null;
  let listed = [];            // your moves in order; the first is the answer
  const tally = { right: 0, asked: 0 };

  const host = el("div", { class: "board-lg" });
  const board = new Board(host, { onMove: (uci) => (mode === "checkup" ? answer(uci) : list(uci)) });
  const place = el("p", { class: "sub" });
  const prompt = el("h1", {});
  const panel = el("div", { class: "gym-panel", "aria-live": "polite" });
  const controls = el("div", { class: "row" });

  const onKey = (event) => {
    if (event.target.closest?.("input, button, a, summary") || host.closest("[hidden]")) return;
    if (waiting && (event.key === " " || event.key === "Enter")) { event.preventDefault(); next(); }
  };
  document.addEventListener("keydown", onKey);
  onLeave(() => { alive = false; document.removeEventListener("keydown", onKey); });

  async function next() {
    waiting = false;
    panel.textContent = "";
    controls.textContent = "";
    let data;
    try { data = await api("/api/gym/next", { mode }); }
    catch (error) { if (alive) finish(error.message); return; }
    if (!alive) return;
    if (data.done) { finish(mode === "checkup" ? "That checkup is finished." : "You have used every position that is ready."); return; }
    item = data;
    board.setFlipped(item.turn === "black");
    board.setFrozen(false);
    board.setState({ ...item.state, last: null });
    place.textContent = `${mode === "checkup" ? `Checkup ${item.form}` : "Practice"}: ${item.place} of ${item.of}`;
    prompt.textContent = `${item.turn === "white" ? "White" : "Black"} to move`;
    verdict = null;
    listed = [];
    if (mode === "checkup") {
      panel.append(el("p", {}, "One move is clearly best. Find it."),
        el("p", { class: "sub" }, "No feedback here, so the score stays honest. You can stop and come back."));
      controls.append(el("button", { class: "ghost", onClick: () => answer(null) }, "I don’t see it"));
    } else ask();
    shownAt = performance.now();
  }

  /* Playing a move on the board adds it to the list; nothing is sent until
   * you check, so the order and the call can still be changed. */
  function list(uci) {
    if (busy || waiting || !item) return;
    if (listed.includes(uci)) toast(`${item.sans[uci]} is already on your list.`);
    else if (listed.length === LISTED) toast("Three moves listed. Take one off to add another.");
    else listed.push(uci);
    ask();
  }

  function ask() {
    board.setState({ ...item.state, last: null });
    board.setDecorations({ arrows: listed.map((uci, i) => (
      { from: uci.slice(0, 2), to: uci.slice(2, 4), kind: i ? "alt" : "best" })) });
    const side = item.turn === "white" ? "White" : "Black";
    panel.replaceChildren(
      el("p", { class: "gym-ask" }, `How is it for ${side}, with best play?`),
      el("div", { class: "chips gym-calls", role: "group", "aria-label": "Who is better" },
        VERDICTS.map(([key, label]) => el("button", {
          class: `chip${key === verdict ? " on" : ""}`, "aria-pressed": String(key === verdict),
          onClick: () => { verdict = key; ask(); },
        }, label))),
      el("p", { class: "gym-ask" }, "Your top three moves, best first. Play them on the board."),
      el("ol", { class: "gym-list" }, Array.from({ length: LISTED }, (_, i) => {
        const uci = listed[i];
        if (!uci) return el("li", { class: "faint" }, i ? "—" : "your answer");
        return el("li", {}, el("strong", {}, item.sans[uci]),
          i ? el("button", { class: "ghost tiny", onClick: () => { listed.splice(i, 1); listed.unshift(uci); ask(); } }, "Make first") : null,
          el("button", { class: "ghost tiny", "aria-label": `Remove ${item.sans[uci]}`,
            onClick: () => { listed.splice(i, 1); ask(); } }, "✕"));
      })));
    const missing = [verdict ? null : "say who is better",
      listed.length < LISTED ? `add ${LISTED - listed.length} more` : null].filter(Boolean);
    controls.replaceChildren(
      el("button", { class: "primary", disabled: !listed.length, onClick: () => answer(listed[0]) }, "Check"),
      el("button", { class: "ghost", onClick: () => { listed = []; answer(null); } }, "I don’t see it"),
      el("p", { class: "sub gym-missing" }, listed.length && missing.length ? `You can still ${missing.join(" and ")}.` : ""));
  }

  async function answer(uci) {
    if (busy || waiting || !item) return;
    busy = true;
    board.setFrozen(true);
    let result;
    try {
      result = await api("/api/gym/answer", { mode, id: item.id, uci, ms: Math.round(performance.now() - shownAt),
        ...(mode === "checkup" ? {} : { verdict, listed }) });
    } catch (error) {
      if (alive) { toast(error.message); busy = false; next(); }
      return;
    }
    busy = false;
    if (!alive) return;
    if (!result.feedback) {
      if (mode === "checkup") {
        if (result.last) finish("Checkup finished.");
        else next();
        return;
      }
      waiting = true;
      panel.replaceChildren(el("p", {}, "Recorded. This one only measures, so there is no answer to show."));
      controls.replaceChildren(nextButton(result.last));
      return;
    }
    waiting = true;
    showFeedback(result.feedback, uci);
    controls.replaceChildren(nextButton(result.last),
      ...openButtons({ el, beside }, item.fen, item.turn, result.feedback.best));
  }

  const nextButton = (last) => {
    const button = el("button", { class: "primary", onClick: () => (last ? finish("Round finished.") : next()) }, last ? "Finish the round" : "Next");
    setTimeout(() => button.focus({ preventScroll: true }));
    return button;
  };

  function showFeedback(told, uci) {
    tally.asked += 1;
    tally.right += told.correct ? 1 : 0;
    const at = item.id;
    const arrows = [{ from: told.best.slice(0, 2), to: told.best.slice(2, 4), kind: "best" }];
    const place = told.listed.findIndex((move) => move.uci === told.best);
    if (uci && !told.correct) arrows.push({ from: uci.slice(0, 2), to: uci.slice(2, 4), kind: "bad" });
    board.setState({ ...item.state, last: null });
    board.setDecorations({ arrows });
    const why = el("p", { class: "sub" }, "Working out which pieces make it good…");
    // `replaceChildren` would print a missing line as the word "null".
    panel.replaceChildren(...[
      el("p", { class: "gym-result" }, el("strong", { class: told.correct ? "good-text" : "bad-text" },
        told.correct ? "Yes. " : uci ? "No. " : ""),
      told.correct ? `${told.best_san} is best.`
        : `The move is ${told.best_san}.${uci ? ` ${told.played_san} gives up ${Math.round(told.lost)} win%.` : ""}${
          place > 0 ? ` You had the best move as number ${place + 1}.` : ""}`),
      el("p", {}, told.kind_text, " ", told.on_sight
        ? "The net sees it without searching, so it is a shape to remember."
        : "The net needs to search for it, so expect to calculate."),
      ...judged(told),
      told.hotspot ? el("p", {}, told.hotspot) : null,
      told.line.length > 1 ? el("p", { class: "sub" }, `Then: ${told.line.slice(1, 7).join(" ")}`) : null,
      why,
    ].filter(Boolean));
    api("/api/xray", { fen: item.fen, uci: told.best, layer: "search" }).then((result) => {
      if (!alive || item?.id !== at || !waiting) return;
      why.classList.remove("sub");
      why.textContent = result.headline;
      board.setDecorations({ arrows, marks: Object.fromEntries(result.pieces
        .filter((p) => p.matters && p.group !== "material").slice(0, 4)
        .map((p) => [p.square, `job-${p.group}`])) });
    }, () => { if (alive && item?.id === at) why.textContent = ""; });
  }

  function judged(told) {
    const near = told.borderline ? ", close to the line, so either call counts" : "";
    const call = `With best play you are ${told.verdict} (${Math.round(told.win)} win%${near}).`;
    const right = told.verdict_right;
    const cell = (move) => el("td", {}, move ? [el("strong", {}, move.san), ` ${Math.round(move.win)}%`] : "—");
    return [
      el("p", {}, right === null ? null : el("strong", { class: right ? "good-text" : "bad-text" },
        right ? "Right call. " : `You said ${told.said}. `), call),
      el("table", { class: "gym-top" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "Engine’s top three"), el("th", {}, "Yours"), el("th", {}, "Rank of yours"))),
        el("tbody", {}, told.top.map((move, i) => el("tr", {}, el("td", { class: "muted" }, i + 1), cell(move), cell(told.listed[i]),
          el("td", { class: told.listed[i]?.in_top ? "good-text" : "muted" },
            told.listed[i] ? `${told.listed[i].place}${told.listed[i].in_top ? " ✓" : ""}` : ""))))),
    ];
  }

  function finish(message) {
    waiting = false;
    item = null;
    board.setFrozen(true);
    place.textContent = "";
    prompt.textContent = message;
    panel.replaceChildren(tally.asked ? el("p", {}, `You found ${tally.right} of ${tally.asked} with answers shown.`) : "");
    controls.replaceChildren(
      el("button", { class: "primary", onClick: () => go("train") }, "Back to training"),
      mode === "practice" ? el("button", { class: "ghost", onClick: () => next() }, "Another round") : "");
  }

  board.setState(staticState("8/8/8/8/8/8/8/8 w - - 0 1"));
  await next();
  return el("div", { class: "xr-position gym" },
    el("div", { class: "xr-board" }, host),
    el("div", { class: "card gym-side" }, place, prompt, panel, controls));
}

/* ---------- misses ---------- */

async function viewMisses({ el, api, go, beside }) {
  const { items } = await api("/api/gym/misses");
  return el("div", { class: "gym" },
    el("div", { class: "view-title" }, el("h1", {}, "Misses"),
      el("div", { class: "sub" }, "newest first; these also come back in practice")),
    el("p", {}, el("button", { class: "ghost", onClick: () => go("train") }, "Back to training")),
    items.length ? el("div", { class: "xr-examples" }, items.map((item) => {
      const host = el("div", { class: "xr-mini" });
      const mini = new Board(host, { interactive: false, flipped: item.fen.split(" ")[1] === "b" });
      mini.setState(staticState(item.fen));
      mini.arrow(item.best.slice(0, 2), item.best.slice(2, 4));
      return el("div", { class: "xr-example" }, host,
        el("div", { class: "sub" }, `Best: ${item.best_san}`),
        el("div", { class: "row tight" }, openButtons({ el, beside }, item.fen, item.fen.split(" ")[1] === "b" ? "black" : "white", item.best)),
        el("div", { class: "sub" }, item.played_san ? `You played ${item.played_san}, −${Math.round(item.lost)} win%` : "You passed"));
    })) : el("p", { class: "sub" }, "Nothing here yet."));
}
