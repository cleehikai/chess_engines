/* The same Glicko-2 step as `atomic/trainer/glicko.py`, which explains it.
 * `atomic/tests/test_glicko.py` runs both on the same cases. */

const SCALE = 173.7178, TAU = 0.75, MIN_RD = 45, MAX_RD = 350, PUZZLE_RD = 70;

export const START = { rating: 1500, rd: 350, vol: 0.09 };

function volatility(delta, phi, v, vol) {
  const a = Math.log(vol * vol);
  const f = (x) => {
    const ex = Math.exp(x), d = phi * phi + v + ex;
    return ex * (delta * delta - d) / (2 * d * d) - (x - a) / (TAU * TAU);
  };
  let low = a, high;
  if (delta * delta > phi * phi + v) {
    high = Math.log(delta * delta - phi * phi - v);
  } else {
    let k = 1;
    while (f(a - k * TAU) < 0) k += 1;
    high = a - k * TAU;
  }
  let fLow = f(low), fHigh = f(high);
  while (Math.abs(high - low) > 1e-6) {
    const mid = low + (low - high) * fLow / (fHigh - fLow), fMid = f(mid);
    if (fMid * fHigh <= 0) { low = high; fLow = fHigh; } else { fLow /= 2; }
    high = mid; fHigh = fMid;
  }
  return Math.exp(low / 2);
}

export function update(player, puzzleRating, won) {
  const phi = player.rd / SCALE, phiJ = PUZZLE_RD / SCALE;
  const g = 1 / Math.sqrt(1 + 3 * phiJ * phiJ / (Math.PI * Math.PI));
  const expected = 1 / (1 + Math.exp(-g * (player.rating - puzzleRating) / SCALE));
  const v = 1 / (g * g * expected * (1 - expected));
  const error = g * ((won ? 1 : 0) - expected);
  const vol = volatility(v * error, phi, v, player.vol);
  const newPhi = 1 / Math.sqrt(1 / (phi * phi + vol * vol) + 1 / v);
  return {
    rating: player.rating + SCALE * newPhi * newPhi * error,
    rd: Math.min(MAX_RD, Math.max(MIN_RD, newPhi * SCALE)),
    vol,
  };
}
