/* The analysis board: move either side, step through the line, engine on. */
import { Engine } from "./engine.js";
import { memory } from "./progress.js";
import { play, position, readGame, startFen, view } from "./rules.js";

const $ = (id) => document.getElementById(id);
const KEY = "variant-puzzles.analysis", RELOADED = "variant-puzzles.reloaded";
const LICHESS = { atomic: "atomic", "3check": "threeCheck", chess: "standard" };

export class Analysis {
  constructor(board) {
    this.board = board;
    this.engine = new Engine();
    this.open = false;
    const kept = memory.read(KEY, null);
    this.on = kept?.on ?? true;
    try { this.set(kept.variant, kept.fen, kept.moves, kept.at, kept.flipped); }
    catch { this.set("atomic"); }

    $("a-variant").onchange = (event) => this.reset(event.target.value);
    $("a-new").onclick = () => this.reset(this.variant);
    $("a-flip").onclick = () => { this.flipped = !this.flipped; this.show(this.at); };
    $("a-first").onclick = () => this.show(0);
    $("a-back").onclick = () => this.show(this.at - 1);
    $("a-forward").onclick = () => this.show(this.at + 1);
    $("a-last").onclick = () => this.show(this.frames.length - 1);
    $("a-engine").onchange = (event) => { this.on = event.target.checked; this.show(this.at); };
    $("a-load").onclick = () => this.paste($("a-text").value);
    document.addEventListener("visibilitychange", () => {
      if (!this.open) return;
      if (document.hidden) this.engine.stop(); else this.think();
    });
  }

  /** Throws, and changes nothing, if the position or a move is not legal. */
  set(variant, fen = startFen(variant), moves = [], at = moves.length, flipped = false) {
    const pos = position(variant, fen), frames = [{ pos, san: "", uci: null, view: view(pos) }];
    for (const uci of moves) frames.push(this.step(frames.at(-1).pos, uci));
    Object.assign(this, { variant, fen, frames, at: Math.min(at, frames.length - 1), flipped });
  }

  step(pos, uci) {
    const legal = Object.values(view(pos).legal).flat();
    if (!legal.includes(uci)) throw new Error(`illegal move ${uci}`);
    const made = play(pos, uci);
    return { pos: made.pos, san: made.san, uci, view: made.view };
  }

  reset(variant) { this.set(variant); this.show(0); }

  paste(text) {
    try {
      const game = readGame(text, this.variant);
      this.set(game.variant, game.fen, game.moves);
      $("a-said").textContent = "Loaded.";
      this.show(this.at);
    } catch {
      $("a-said").textContent = "That isn't a position or game I can read.";
    }
  }

  move(uci) {
    const next = this.frames[this.at + 1];
    if (next?.uci !== uci) {
      this.frames.length = this.at + 1;
      this.frames.push(this.step(this.frames[this.at].pos, uci));
    }
    this.show(this.at + 1);
  }

  save() {
    memory.write(KEY, {
      variant: this.variant, fen: this.fen, at: this.at, flipped: this.flipped, on: this.on,
      moves: this.frames.slice(1).map((f) => f.uci),
    });
  }

  enter() { this.open = true; this.show(this.at); }

  leave() { this.open = false; this.engine.stop(); }

  show(at) {
    this.at = Math.max(0, Math.min(at, this.frames.length - 1));
    const frame = this.frames[this.at];
    this.save();
    document.body.dataset.variant = this.variant;
    this.board.flipped = this.flipped;
    this.board.setFrozen(false);
    this.board.setState(frame.view);
    $("a-variant").value = this.variant;
    $("a-engine").checked = this.on;
    $("a-first").disabled = $("a-back").disabled = this.at === 0;
    $("a-forward").disabled = $("a-last").disabled = this.at === this.frames.length - 1;
    const left = frame.pos.remainingChecks;
    $("a-checks").hidden = !left;
    if (left) $("a-checks").textContent = `Checks still needed: White ${left.white}, Black ${left.black}.`;
    const lichess = frame.view.fen.replaceAll(" ", "_");
    $("a-lichess").href = `https://lichess.org/analysis/${LICHESS[this.variant]}/${lichess}`;
    this.drawMoves();
    this.think();
  }

  drawMoves() {
    const black = this.frames[0].view.turn === "black";
    const first = Number(this.fen.split(" ").at(-1)) || 1;
    $("a-moves").replaceChildren(...this.frames.slice(1).flatMap((frame, i) => {
      const ply = i + (black ? 1 : 0), out = [];
      if (ply % 2 === 0 || i === 0) {
        out.push(`${first + Math.floor(ply / 2)}${ply % 2 ? "…" : "."}`);
      }
      const button = document.createElement("button");
      button.textContent = frame.san;
      if (i + 1 === this.at) button.setAttribute("aria-current", "true");
      button.onclick = () => this.show(i + 1);
      return [...out, button];
    }));
    $("a-moves").querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
  }

  async think() {
    const frame = this.frames[this.at];
    this.lines = [];
    this.engine.stop();
    clearTimeout(this.timer);
    this.timer = null;
    $("a-lines").replaceChildren();
    if (frame.view.over) {
      const winner = frame.pos.outcome()?.winner;
      this.score(winner ? `${winner === "white" ? "White" : "Black"} won` : "Draw", "",
        winner === "white" ? 100 : winner ? 0 : 50);
      return;
    }
    if (!this.on) { this.score("Engine off", "", 50); return; }
    this.score("…", "Starting the engine", 50);
    try {
      if (!self.crossOriginIsolated && !(await this.isolate())) {
        this.score("No engine", "This browser can't run it here. Try Lichess below.", 50);
        return;
      }
      if (frame !== this.frames[this.at] || !this.open) return;
      await this.engine.analyse(this.variant, frame.view.fen, (info) => {
        this.lines[info.line - 1] = info;
        this.timer ||= setTimeout(() => { this.timer = null; this.drawLines(frame); }, 150);
      });
    } catch {
      this.score("No engine", "It could not start on this device. Try Lichess below.", 50);
    }
  }

  /** The offline worker adds the headers, but only from the next load on. */
  async isolate() {
    if (!navigator.serviceWorker || sessionStorage.getItem(RELOADED)) return false;
    const ready = await Promise.race([
      navigator.serviceWorker.ready, new Promise((done) => setTimeout(done, 8000)),
    ]);
    if (!ready) return false;
    sessionStorage.setItem(RELOADED, "1");
    location.reload();
    return new Promise(() => {});
  }

  score(text, note, white) {
    $("a-score").textContent = text;
    $("a-depth").textContent = note;
    $("a-bar").style.width = `${white}%`;
  }

  drawLines(frame) {
    if (frame !== this.frames[this.at] || !this.open) return;
    const sign = frame.view.turn === "white" ? 1 : -1, found = this.lines.filter(Boolean);
    if (!found.length) return;
    const label = ({ cp, mate }) => {
      const n = sign * (mate ?? cp), minus = n < 0 ? "−" : "";
      if (mate !== undefined) return `#${minus}${Math.abs(n)}`;
      return `${n > 0 ? "+" : minus}${(Math.abs(n) / 100).toFixed(1)}`;
    };
    const best = found[0];
    const white = best.mate !== undefined ? (sign * best.mate > 0 ? 100 : 0)
      : 100 / (1 + Math.exp(-0.00368 * sign * best.cp));
    this.score(label(best), `Depth ${best.depth}`, white);
    $("a-lines").replaceChildren(...found.map((info) => {
      const row = document.createElement("button"), value = document.createElement("b");
      const sans = [];
      let pos = frame.pos;
      for (const uci of info.pv.slice(0, 10)) {
        if (pos.isEnd()) break;
        const made = play(pos, uci);
        sans.push(made.san);
        pos = made.pos;
      }
      value.textContent = label(info);
      row.append(value, sans.join(" "));
      row.onclick = () => this.move(info.pv[0]);
      return row;
    }));
    const uci = best.pv[0];
    if (!this.board.selected && !this.board.drag) {
      this.board.setDecorations({
        arrows: [{ from: uci.slice(0, 2), to: uci.slice(2, 4), kind: "hint" }],
      });
    }
  }
}
