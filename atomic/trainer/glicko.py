"""Glicko-2 for one solver against one puzzle, as Lichess scores puzzles.

A result is one "game" between the player and the puzzle. Unlike fixed-K Elo,
the step size follows how well the rating is known: large while it is
uncertain, a few points once it has settled.

`phone/src/glicko.js` carries the same arithmetic for the phone page;
`tests/test_glicko.py` runs both on the same cases.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SCALE = 173.7178
TAU = 0.75
START_RATING = 1500.0
START_RD = 350.0
START_VOL = 0.09
MIN_RD = 45.0
MAX_RD = 350.0

#: How uncertain a puzzle's own rating is taken to be. The ladder's rungs carry
#: a measured error of about +/- 131 to 135 (95%), so roughly 70 as a deviation.
PUZZLE_RD = 70.0


@dataclass(frozen=True)
class Rating:
    rating: float = START_RATING
    rd: float = START_RD
    vol: float = START_VOL


def _volatility(delta: float, phi: float, v: float, vol: float) -> float:
    a = math.log(vol * vol)

    def f(x: float) -> float:
        ex = math.exp(x)
        d = phi * phi + v + ex
        return ex * (delta * delta - d) / (2 * d * d) - (x - a) / (TAU * TAU)

    low = a
    if delta * delta > phi * phi + v:
        high = math.log(delta * delta - phi * phi - v)
    else:
        k = 1
        while f(a - k * TAU) < 0:
            k += 1
        high = a - k * TAU
    f_low, f_high = f(low), f(high)
    while abs(high - low) > 1e-6:
        mid = low + (low - high) * f_low / (f_high - f_low)
        f_mid = f(mid)
        if f_mid * f_high <= 0:
            low, f_low = high, f_high
        else:
            f_low /= 2
        high, f_high = mid, f_mid
    return math.exp(low / 2)


def update(player: Rating, puzzle_rating: float, *, won: bool,
           puzzle_rd: float = PUZZLE_RD) -> Rating:
    """The player's rating after one result."""
    phi = player.rd / SCALE
    phi_j = puzzle_rd / SCALE
    g = 1 / math.sqrt(1 + 3 * phi_j * phi_j / math.pi ** 2)
    expected = 1 / (1 + math.exp(-g * (player.rating - puzzle_rating) / SCALE))
    v = 1 / (g * g * expected * (1 - expected))
    error = g * ((1.0 if won else 0.0) - expected)
    vol = _volatility(v * error, phi, v, player.vol)
    phi_star = math.sqrt(phi * phi + vol * vol)
    new_phi = 1 / math.sqrt(1 / (phi_star * phi_star) + 1 / v)
    return Rating(
        rating=player.rating + SCALE * new_phi * new_phi * error,
        rd=min(MAX_RD, max(MIN_RD, new_phi * SCALE)),
        vol=vol,
    )
