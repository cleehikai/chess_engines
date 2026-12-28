"""Fairy-Stockfish's atomic net, read straight out of the `.nnue` file.

The engine will only tell us a score. Asking *why* needs what is inside: the
accumulator, the two small hidden layers, and the freedom to edit one of them
and score the result. This is a plain NumPy reimplementation of the
Fairy-Stockfish 14 network (HalfKAv2: 45056 -> 512x2 -> 16 -> 32 -> 1, with
eight layer stacks chosen by piece count and a separate piece-square output).

It reproduces the engine's integer arithmetic, so `tests/test_fsfnet.py` can
hold it to the engine's own `eval` table instead of to a plausible-looking
number. Scores are pawns, from the side to move's view, before the hybrid
scaling the engine applies on top; compare moves with them, not with `cp`.

Static scores mean nothing while the side to move is in check. The engine never
evaluates such positions either.
"""

from __future__ import annotations

import functools
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import chess
import chess.variant
import numpy as np

from lab import config

HALF = 512
KING_STRIDE = 704                 # 11 piece planes of 64 squares
FEATURES = 64 * KING_STRIDE
BUCKETS = 8
MAX_PIECES = 32
#: Internal units per pawn, and the net's output scale.
PAWN = 208.0
OUTPUT_SCALE = 16.0


@dataclass(frozen=True)
class Stack:
    """The dense layers for one piece-count bucket."""

    b1: np.ndarray
    w1: np.ndarray
    b2: np.ndarray
    w2: np.ndarray
    b3: int
    w3: np.ndarray


class Net:
    """One loaded network. Read-only, so safe to share between threads."""

    def __init__(self, path: Path | None = None) -> None:
        path = Path(path or config.FSF_NNUE)
        if not path.exists():
            raise FileNotFoundError(
                f"atomic net not found at {path}; run `python -m lab.cli setup`"
            )
        raw = path.read_bytes()
        self._at = 12 + struct.unpack_from("<I", raw, 8)[0]

        def take(kind: str, count: int) -> np.ndarray:
            size = np.dtype(kind).itemsize * count
            if self._at + size > len(raw):
                raise ValueError(f"{path.name} is not an atomic HalfKAv2 net (too short)")
            out = np.frombuffer(raw, kind, count, self._at)
            self._at += size
            return out

        take("<u4", 1)
        self.bias = take("<i2", HALF).astype(np.int32)
        self.weights = take("<i2", FEATURES * HALF).reshape(FEATURES, HALF)
        self.psqt = take("<i4", FEATURES * BUCKETS).reshape(FEATURES, BUCKETS)
        self.stacks: list[Stack] = []
        for _ in range(BUCKETS):
            take("<u4", 1)
            b1 = take("<i4", 16).astype(np.int32)
            w1 = take("i1", 16 * 2 * HALF).reshape(16, 2 * HALF).astype(np.int32)
            b2 = take("<i4", 32).astype(np.int32)
            w2 = take("i1", 32 * 32).reshape(32, 32)[:, :16].astype(np.int32)
            b3 = int(take("<i4", 1)[0])
            w3 = take("i1", 32).astype(np.int32)
            self.stacks.append(Stack(b1, w1, b2, w2, b3, w3))
        if self._at != len(raw):
            raise ValueError(
                f"{path.name} is not an atomic HalfKAv2 net "
                f"({len(raw) - self._at} bytes left over)"
            )

    # -- inputs ------------------------------------------------------------

    @staticmethod
    def features(board: chess.Board, view: chess.Color) -> list[int]:
        """Active inputs as `view` sees them: its king, and every piece."""
        king = board.king(view)
        if king is None:
            raise ValueError("position has no king")
        flip = 0 if view else 56
        base = (king ^ flip) * KING_STRIDE
        out = []
        for kind in chess.PIECE_TYPES:
            for color in chess.COLORS:
                plane = 640 if kind == chess.KING else 128 * (kind - 1) + 64 * (color != view)
                out += [
                    base + plane + (square ^ flip)
                    for square in chess.scan_forward(board.pieces_mask(kind, color))
                ]
        return out

    def accumulate(
        self, boards: Sequence[chess.Board]
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """`(clipped accumulators (n, 1024), psqt term, bucket)`, mover's half first."""
        x = np.empty((len(boards), 2 * HALF), dtype=np.int32)
        material = np.empty(len(boards))
        bucket = np.empty(len(boards), dtype=np.int64)
        for i, board in enumerate(boards):
            mine = self.features(board, board.turn)
            theirs = self.features(board, not board.turn)
            k = min((len(mine) - 1) * BUCKETS // MAX_PIECES, BUCKETS - 1)
            x[i, :HALF] = self.bias + self.weights[mine].sum(0, dtype=np.int32)
            x[i, HALF:] = self.bias + self.weights[theirs].sum(0, dtype=np.int32)
            material[i] = (
                int(self.psqt[mine, k].sum()) - int(self.psqt[theirs, k].sum())
            ) / 2
            bucket[i] = k
        return np.clip(x, 0, 127), material, bucket

    # -- the dense head ----------------------------------------------------

    def head(self, x: np.ndarray, bucket: np.ndarray) -> np.ndarray:
        """Positional output in pawns for (possibly edited) accumulators."""
        out = np.empty(len(x))
        x = np.clip(np.rint(x), 0, 127).astype(np.float32)
        for k in np.unique(bucket):
            rows = bucket == k
            s = self.stacks[int(k)]
            # float32 holds these sums exactly (|sum| < 2**24) and is what BLAS
            # is fast at; the shift must stay an integer floor.
            h = (x[rows] @ s.w1.T.astype(np.float32)).astype(np.int64) + s.b1
            h = np.clip(h >> 6, 0, 127)
            h = np.clip((h @ s.w2.T + s.b2) >> 6, 0, 127)
            out[rows] = h @ s.w3 + s.b3
        return out / OUTPUT_SCALE / PAWN

    def evaluate(self, boards: Sequence[chess.Board]) -> np.ndarray:
        """Static score of each board in pawns, side to move's view."""
        if not boards:
            return np.empty(0)
        x, material, bucket = self.accumulate(boards)
        return self.head(x, bucket) + material / OUTPUT_SCALE / PAWN


@functools.lru_cache(maxsize=1)
def load() -> Net:
    """The configured net, read once per process."""
    return Net()


#: A decided game, in pawns: beyond anything the net says about a live one.
WON = 40.0


def score_moves(
    board: chess.variant.AtomicBoard, moves: Sequence[chess.Move], net: Net | None = None
) -> np.ndarray:
    """Static score of each move for the mover, in pawns. Finished games are ±`WON`."""
    net = net or load()
    out = np.empty(len(moves))
    live, where = [], []
    for i, move in enumerate(moves):
        after = board.copy(stack=False)
        after.push(move)
        if after.king(after.turn) is None:
            out[i] = WON
        elif not any(after.generate_legal_moves()):
            out[i] = WON if after.is_check() else 0.0
        else:
            live.append(after)
            where.append(i)
    if live:
        out[where] = np.clip(-net.evaluate(live), -WON + 1, WON - 1)
    return out
