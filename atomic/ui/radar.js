/* The improvement circle: one spoke per theme, further out is better.
 *
 * Two shapes share it. The inner one is how often you solved a theme's puzzles
 * at first sight. The outer one adds the ones you have since solved unaided,
 * so it grows as you clear misses while the inner one stays honest.
 * The "By theme" table on the same page holds the same numbers as text.
 */

const NS = "http://www.w3.org/2000/svg";
const SIZE = { width: 520, height: 350, radius: 135 };

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

/** A long name on two lines, broken at the hyphen nearest its middle. */
function lines(name) {
  if (name.length <= 12) return [name];
  const breaks = [...name.matchAll(/-/g)].map((match) => match.index + 1);
  if (!breaks.length) return [name];
  const cut = breaks.reduce((a, b) => (Math.abs(b - name.length / 2) < Math.abs(a - name.length / 2) ? b : a));
  return [name.slice(0, cut), name.slice(cut)];
}

/** `skills` in the order to draw them; at least three. */
export function radar(skills, { el, onPick }) {
  const cx = SIZE.width / 2, cy = SIZE.height / 2;
  const at = (i, percent) => {
    const angle = (2 * Math.PI * i) / skills.length - Math.PI / 2;
    const r = (SIZE.radius * percent) / 100;
    return [cx + r * Math.cos(angle), cy + r * Math.sin(angle)];
  };
  const shape = (value) => skills.map((skill, i) => at(i, value(skill)).map((v) => v.toFixed(1)).join(",")).join(" ");

  const chart = svg("svg", {
    viewBox: `0 0 ${SIZE.width} ${SIZE.height}`, class: "radar", role: "group",
    "aria-label": "Solve rate by theme",
  });
  for (const ring of [25, 50, 75, 100]) {
    chart.append(svg("circle", { cx, cy, r: (SIZE.radius * ring) / 100, class: "radar-ring" }));
  }
  skills.forEach((_, i) => {
    const [x, y] = at(i, 100);
    chart.append(svg("line", { x1: cx, y1: cy, x2: x, y2: y, class: "radar-ring" }));
  });
  chart.append(
    svg("polygon", { points: shape((s) => s.cleared_rate), class: "radar-now" }),
    svg("polygon", { points: shape((s) => s.rate), class: "radar-first" }));
  for (const ring of [50, 100]) {
    // Between the first two spokes, clear of the names and the shapes' corners.
    const [x, y] = at(0.5, ring);
    chart.append(svg("text", { x: x + 3, y: y - 3, class: "radar-scale" }, `${ring}%`));
  }

  const resting = "Point at a theme for its numbers, or click it to train it.";
  const readout = el("p", { class: "sub radar-readout", "aria-live": "polite" }, resting);
  skills.forEach((skill, i) => {
    const [x, y] = at(i, skill.rate);
    const [lx, ly] = at(i, 112);
    const side = Math.abs(lx - cx) < 12 ? "middle" : lx > cx ? "start" : "end";
    const told = `${skill.key}: ${skill.solved} of ${skill.seen} at first sight (${Math.round(skill.rate)}%), `
      + `${skill.cleared} of ${skill.seen} solved by now.`;
    const [hx, hy] = at(i, 100);
    const spoke = svg("g", { class: "radar-spoke", tabindex: 0, role: "button", "aria-label": `${told} Train it.` },
      svg("line", { x1: cx, y1: cy, x2: hx, y2: hy, class: "radar-hit" }),
      svg("circle", { cx: x, cy: y, r: 4.5, class: "radar-dot" }),
      svg("text", { x: lx, y: ly, "text-anchor": side, "dominant-baseline": "middle" },
        ...lines(skill.key).map((text, n, all) => svg("tspan", {
          x: lx, dy: n ? "1.1em" : `${-0.55 * (all.length - 1)}em`,
        }, text))));
    const tell = () => { readout.textContent = told; };
    const rest = () => { readout.textContent = resting; };
    spoke.addEventListener("pointerenter", tell);
    spoke.addEventListener("focus", tell);
    spoke.addEventListener("pointerleave", rest);
    spoke.addEventListener("blur", rest);
    spoke.addEventListener("click", () => onPick(skill));
    spoke.addEventListener("keydown", (event) => { if (event.key === "Enter") onPick(skill); });
    chart.append(spoke);
  });

  return el("div", {}, chart,
    el("div", { class: "radar-legend" },
      el("span", {}, el("i", { class: "first" }), "At first sight"),
      el("span", {}, el("i", { class: "now" }), "Including misses you have since solved")),
    readout);
}
