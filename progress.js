/* Results and ratings, one document per variant.
 *
 * A result is first written to a queue on this phone, then added to the stored
 * document. Adding is idempotent (a puzzle is only ever rated once), so a
 * queue that is sent twice, or from two devices, cannot count twice.
 */
import { START, update } from "./glicko.js";

export const VARIANTS = ["atomic", "3check"];
const KEY = "variant-puzzles.queue";
const SAVED = "variant-puzzles.saved";    // the standalone app's own store

export const blank = () => ({ ...START, peak: START.rating, plays: 0, done: {} });

/** `done[id]` is {w: won, t: when, d: rating change or null, f: fixed later}. */
export function apply(state, r) {
  const old = state.done[r.id];
  if (old) {
    if (!r.won || old.w || old.f) return state;
    return { ...state, done: { ...state.done, [r.id]: { ...old, f: 1 } } };
  }
  const next = { ...state, done: { ...state.done } };
  let d = null;
  if (r.rated) {
    const after = update(state, r.elo, r.won);
    d = Math.round(after.rating) - Math.round(state.rating);
    Object.assign(next, after, {
      plays: state.plays + 1, peak: Math.max(state.peak, after.rating),
    });
  }
  next.done[r.id] = { w: r.won ? 1 : 0, t: r.t, d };
  return next;
}

function read(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}
function write(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ }
}
export const memory = { read, write };

export class Progress {
  constructor(onChange) {
    this.onChange = onChange;
    this.stored = {};           // variant -> confirmed document
    this.queue = read(KEY, []);
    this.status = "loading";    // loading / synced / saving / waiting / local
    this.sending = false;
  }

  state(variant) {
    return this.queue.filter((r) => r.v === variant)
      .reduce(apply, this.stored[variant] || blank());
  }

  /** Resolves when the stored results are in, or clearly will not be soon. */
  async start() {
    const claude = window.claude;
    if (!claude) {
      this.standalone = true;
      this.stored = read(SAVED, {});
      this.keep();
      navigator.storage?.persist?.().catch(() => {});
      this.set("local");
      return;
    }
    const db = claude?.use ? await Promise.race([
      claude.use("db"), new Promise((done) => setTimeout(done, 10000, undefined)),
    ]) : null;
    if (!db) { this.set("local"); return; }
    this.db = db;
    this.exists = {};
    await Promise.race([
      Promise.all(VARIANTS.map((variant) => new Promise((ready) => {
        db.doc(`progress/${variant}`).onSnapshot((snap) => {
          if (snap.metadata.fromCache || snap.metadata.hasPendingWrites) return;
          this.exists[variant] = true;
          this.stored[variant] = snap.exists ? { ...blank(), ...snap.data() } : blank();
          ready();
          this.set(this.queue.length ? "saving" : "synced");
          this.send();
        }, () => { this.set("waiting"); ready(); });
      }))),
      new Promise((done) => setTimeout(done, 10000)),
    ]);
    if (this.status === "loading") this.set("waiting");
  }

  set(status) { this.status = status; this.onChange(); }

  add(result) {
    this.queue.push(result);
    write(KEY, this.queue);
    if (this.standalone) this.keep();
    this.onChange();
    this.send();
  }

  /** Standalone: this phone is the store, so fold the queue straight in. */
  keep() {
    for (const variant of VARIANTS) this.stored[variant] = this.state(variant);
    write(SAVED, this.stored);
    this.queue = [];
    write(KEY, this.queue);
  }

  backup() { return JSON.stringify({ app: "variant-puzzles", saved: this.stored }); }

  /** Replace everything with a backup. Throws if the text is not one. */
  restore(text) {
    const { app, saved } = JSON.parse(text);
    const good = (s) => s && ["rating", "rd", "vol", "peak", "plays"].every((k) =>
      Number.isFinite(s[k])) && s.done && typeof s.done === "object";
    if (app !== "variant-puzzles" || !VARIANTS.every((v) => good(saved?.[v]))) {
      throw new Error("not a backup");
    }
    this.stored = saved;
    write(SAVED, saved);
    this.onChange();
  }

  async send() {
    if (!this.db || this.sending) return;
    const first = this.queue.find((r) => this.exists[r.v]);
    if (!first) return;
    this.sending = true;
    const variant = first.v;
    const batch = this.queue.filter((r) => r.v === variant);
    const next = batch.reduce(apply, this.stored[variant]);
    let ok = false;
    try {
      if (next !== this.stored[variant]) await this.db.doc(`progress/${variant}`).set(next);
      this.stored[variant] = next;
      this.queue = this.queue.filter((r) => !batch.includes(r));
      write(KEY, this.queue);
      ok = true;
      this.set(this.queue.length ? "saving" : "synced");
    } catch {
      this.set("waiting");
      setTimeout(() => this.send(), 8000);
    }
    this.sending = false;
    if (ok && this.queue.length) this.send();
  }
}
