/* Fairy-Stockfish 14 (the build Lichess uses for variants), run on this device.
 *
 * It needs shared memory, which browsers allow only on pages sent with two
 * extra headers. A plain static host does not send them; `sw.js` adds them.
 */
export const NAMES = { atomic: "atomic", "3check": "3check", chess: "chess" };
const LINES = 3, SECONDS = 10, MIN_PAGES = 2048;

/** Phones refuse a large maximum, so ask for less until one is granted. */
function sharedMemory() {
  let max = 32767;
  for (;;) {
    try {
      return new WebAssembly.Memory({ shared: true, initial: MIN_PAGES, maximum: max });
    } catch (error) {
      if (max <= MIN_PAGES || !(error instanceof RangeError)) throw error;
      max = Math.max(MIN_PAGES, Math.floor(max * 0.7));
    }
  }
}

/** One `info` line as {line, depth, cp, mate, pv}, or null. */
export function parseInfo(text) {
  if (!text.startsWith("info ") || / (upper|lower)bound /.test(text)) return null;
  const pv = / pv (.+)$/.exec(text), score = / score (cp|mate) (-?\d+)/.exec(text);
  if (!pv || !score) return null;
  const number = (key) => Number(new RegExp(` ${key} (\\d+)`).exec(text)?.[1] || 1);
  return {
    line: number("multipv"), depth: number("depth"), pv: pv[1].trim().split(" "),
    [score[1]]: Number(score[2]),
  };
}

export class Engine {
  constructor() { this.job = this.want = null; this.busy = false; this.variant = ""; }

  load() {
    this.loading ||= this.boot().catch((error) => { this.loading = null; throw error; });
    return this.loading;
  }

  async boot() {
    const { default: create } = await import("./engine/fsf_14.js");
    this.sf = await create({
      wasmMemory: sharedMemory(),
      locateFile: (file) => new URL(`engine/${file}`, import.meta.url).href,
    });
    this.sf.listen = (text) => text.split("\n").forEach((line) => this.hear(line));
    const threads = Math.max(1, Math.min(2, (navigator.hardwareConcurrency || 2) - 1));
    for (const [name, value] of [["Use NNUE", false], ["Hash", 16], ["Threads", threads],
      ["MultiPV", LINES]]) this.sf.uci(`setoption name ${name} value ${value}`);
  }

  /** Search `fen`, dropping any search still running. */
  async analyse(variant, fen, onInfo) {
    this.want = { variant, fen, onInfo };
    this.job = null;
    await this.load();
    if (this.busy) this.sf.uci("stop"); else this.next();
  }

  stop() {
    this.want = this.job = null;
    if (this.busy) this.sf.uci("stop");
  }

  next() {
    const job = this.job = this.want;
    this.want = null;
    if (!job) return;
    if (job.variant !== this.variant) {
      this.variant = job.variant;
      this.sf.uci(`setoption name UCI_Variant value ${NAMES[job.variant]}`);
      this.sf.uci("ucinewgame");
    }
    this.busy = true;
    this.sf.uci(`position fen ${job.fen}`);
    this.sf.uci(`go movetime ${SECONDS * 1000}`);
  }

  hear(text) {
    if (text.startsWith("bestmove")) { this.busy = false; this.next(); return; }
    const info = this.job && parseInfo(text);
    if (info) this.job.onInfo(info);
  }
}
