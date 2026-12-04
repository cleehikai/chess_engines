"""Offline tests for the AtomicDB client and cache.

No test here may reach the network. The client's transport is injectable for
exactly that reason, and every test passes a fake. The point of these tests is
the boring part that would otherwise fail silently: FEN normalisation, 404
handling, cache round-trips, the offline path, and the request form.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trainer import atomicdb

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

PAYLOAD = {
    "fen": START,
    "key": "start-key",
    "status": "UNKNOWN",
    "closure": None,
    "score": 1211,
    "point": 545,
    "best_move": "g1f3",
    "backed_plies": 50,
    "nodes": 12_776_005_537,
    "visits": 6,
    "tier": "PRACTICAL",
    "trust": "UNPROVEN",
    "opening": None,
    "moves": [
        {
            "uci": "g1f3",
            "status": "UNKNOWN",
            "closure": None,
            "score": 1211,
            "point": 541,
            "mate": None,
            "backed_plies": 49,
            "node_backed_plies": 49,
            "visits": 2,
            "searched_nodes": 10_000_000_000,
            "floor": False,
            "borrowed": False,
        },
        {
            "uci": "e2e4",
            "status": "UNKNOWN",
            "closure": None,
            "score": 412,
            "point": 185,
            "mate": None,
            "backed_plies": 11,
            "node_backed_plies": 11,
            "visits": 2,
            "searched_nodes": 10_000_000_000,
            "floor": False,
            "borrowed": False,
        },
    ],
    "analysis": {
        "lines": [
            {
                "move": "g1f3",
                "cp": 545,
                "mate": None,
                "pv": ["g1f3", "f7f6"],
                "depth": 40,
                "seldepth": 98,
                "nodes": 10_000_020_043,
                "raw": "info depth 40",
            }
        ],
        "passes": [
            {
                "at": "2026-09-28T16:19:37Z",
                "move": "g1f3",
                "depth": 40,
                "seldepth": 98,
                "nodes": 10_000_020_043,
                "budget": 10_000_020_043,
                "eval_cp": 545,
                "mate": None,
                "lines": 2,
                "showcase": True,
            }
        ],
    },
}

ROOTS = {
    "positions": [{"key": "start-key", "label": "Start", "line": []}],
    "openings": [
        {
            "key": "trojan",
            "label": "Trojan Horse",
            "kind": "opening",
            "line": ["g1h3"],
            "line_san": "1. Nh3",
            "community": True,
            "value": 778,
            "status": "UNKNOWN",
            "best_value": 820,
            "worst_value": 612,
            "changes": 677,
        },
        {
            "key": "proven",
            "label": "Proven Win",
            "kind": "opening",
            "line": ["g1h3", "g7g5"],
            "line_san": "1. Nh3 g5",
            "community": False,
            "value": 10000,
            "status": "WHITE_WIN",
            "best_value": 10000,
            "worst_value": 10000,
            "changes": 0,
        },
    ],
}


class FakeTransport:
    """A programmable transport that records every call."""

    def __init__(self, responses: dict[str, tuple[int, str]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, str, bytes | None]] = []

    def __call__(self, method, url, body, timeout):
        self.calls.append((method, url, body))
        for needle, response in self.responses.items():
            if needle in url:
                status, text = response
                return status, {}, text
        return 404, {}, ""

    @property
    def count(self) -> int:
        return len(self.calls)


def make_client(tmp_path: Path, transport: FakeTransport) -> atomicdb.Client:
    return atomicdb.Client(
        cache_path=tmp_path / "cache.sqlite",
        rate=0,
        offline=False,
        transport=transport,
    )


def test_canonical_fen_normalises_and_rejects() -> None:
    four = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    assert atomicdb.canonical_fen(four) == START
    assert atomicdb.canonical_fen("not a fen") is None
    assert atomicdb.canonical_fen("") is None


def test_position_key_is_the_first_four_fields() -> None:
    assert (
        atomicdb.position_key(START)
        == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    )


def test_query_parses_and_caches(tmp_path: Path) -> None:
    transport = FakeTransport({"query": (200, json.dumps(PAYLOAD))})
    with make_client(tmp_path, transport) as client:
        first = client.query(START)
        assert first is not None
        assert first.status == "UNKNOWN"
        assert first.best_move == "g1f3"
        assert first.point == 545
        assert first.score == 1211
        assert first.backed_plies == 50
        assert first.moves[0].uci == "g1f3"
        assert first.moves[0].searched_nodes == 10_000_000_000
        assert first.analysis[0].depth == 40
        assert first.passes[0].budget == 10_000_020_043
        assert first.max_searched_nodes == 10_000_000_000
        assert not first.proven

        # Second read is a cache hit: no new network call.
        before = transport.count
        second = client.query(START)
        assert second is not None
        assert second.fen == first.fen
        assert transport.count == before


def test_query_404_returns_none(tmp_path: Path) -> None:
    transport = FakeTransport({"query": (404, "{}")})
    with make_client(tmp_path, transport) as client:
        assert client.query(START) is None
        assert client.status_counts() == {}


def test_offline_reads_cache_and_never_calls_network(tmp_path: Path) -> None:
    transport = FakeTransport({"query": (200, json.dumps(PAYLOAD))})
    with make_client(tmp_path, transport) as client:
        assert client.query(START) is not None
        hits = transport.count

    offline = atomicdb.Client(
        cache_path=tmp_path / "cache.sqlite",
        rate=0,
        offline=True,
        transport=transport,
    )
    with offline:
        cached = offline.query(START)
        assert cached is not None
        assert cached.best_move == "g1f3"
        # A position that is not cached stays None, and no call is made.
        other = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1"
        assert offline.query(other) is None
        assert transport.count == hits


def test_roots_are_cached_in_meta(tmp_path: Path) -> None:
    transport = FakeTransport({"roots": (200, json.dumps(ROOTS))})
    with make_client(tmp_path, transport) as client:
        roots = client.roots()
        assert roots["openings"][0]["label"] == "Trojan Horse"
        before = transport.count
        again = client.roots()
        assert again == roots
        assert transport.count == before


def test_request_posts_the_fen_and_only_if_missing(tmp_path: Path) -> None:
    transport = FakeTransport({"request": (200, json.dumps({"status": "queued"}))})
    with make_client(tmp_path, transport) as client:
        status, payload = client.request(START)
        assert status == 200
        assert payload["status"] == "queued"
    method, url, body = transport.calls[-1]
    assert method == "POST"
    assert "request" in url
    assert body is not None
    text = body.decode()
    assert "fen=" in text
    assert "only_if_missing=1" in text


def test_seed_candidates_include_the_start_position(tmp_path: Path) -> None:
    candidates = atomicdb._seed_candidates(
        tmp_path / "missing.sqlite", ROOTS, book_limit=0, analysis_limit=0
    )
    assert candidates[0] == START
    # The empty line replays to the start position and dedupes.
    assert candidates.count(START) == 1
    # Trojan Horse is in the tree, 1.Nh3 g5 also.
    assert len(candidates) >= 3


def test_verdict_sidecar_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "verdicts.json"
    path.write_text(
        json.dumps({"verdicts": {START: {"status": "WHITE_WIN", "best_move": "g1f3"}}}),
        encoding="utf-8",
    )
    assert atomicdb.load_verdicts(path)[START]["status"] == "WHITE_WIN"
    found = atomicdb.verdict_for(START, path)
    assert found is not None
    assert found["best_move"] == "g1f3"
    other = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1"
    assert atomicdb.verdict_for(other, path) is None
    assert atomicdb.load_verdicts(tmp_path / "absent.json") == {}


def test_calibration_stats_arithmetic() -> None:
    rows = [
        {"point_diff": 10, "atomicdb_point": 110, "atomicdb_backed": 115,
         "fsf_cp": 100, "fsf_mate": None, "proven": False,
         "win_point": 60.0, "win_fsf": 55.0, "win_backed": 70.0, "agree": True},
        {"point_diff": -20, "atomicdb_point": 80, "atomicdb_backed": 95,
         "fsf_cp": 100, "fsf_mate": None, "proven": False,
         "win_point": 50.0, "win_fsf": 55.0, "win_backed": 45.0, "agree": False},
    ]
    stats = atomicdb._calibration_stats(rows)
    assert stats["n"] == 2
    assert stats["agree"] == 1
    assert stats["point_mean"] == pytest.approx(-5.0)
    assert stats["point_mae"] == pytest.approx(15.0)
    assert stats["win_point_mae"] == pytest.approx(5.0)
    assert stats["win_backed_mae"] == pytest.approx(12.5)
