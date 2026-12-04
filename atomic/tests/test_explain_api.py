"""The `/api/explain` route over a synthetic game.

Run: python -m pytest atomic/tests/test_explain_api.py -q   (from the repo root)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from trainer import server, store  # noqa: E402
from test_explain import _fuse_game  # noqa: E402


def test_explain_returns_the_contract_and_board_highlights(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        payload = server.Api().explain(
            db, {"game": ["test-fuse"], "ply": ["0"]}
        )

    assert payload["mechanism"] == "immediate_king_blast"
    assert payload["claim"]
    assert "e2" in payload["highlights"]["fuses"]
    assert payload["highlights"]["ref"] == {
        "from": "e3", "to": "e2", "kind": "bad",
    }
    assert payload["highlights"]["best"] == {
        "from": "e2", "to": "f1", "kind": "best",
    }
    assert "e3" in payload["highlights"]["intruders"]
    assert "d1" in payload["highlights"]["ring"]
    assert payload["concepts"]["before"]["fuse_units"] == 1

    # The route must hand the browser plain JSON, dataclasses included.
    encoded = json.loads(json.dumps(payload))
    assert encoded["highlights"]["ref"]["from"] == "e3"
    assert encoded["concepts"]["best"]["fuse_units"] == 0


def test_missing_game_is_a_key_error(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        with pytest.raises(KeyError):
            server.Api().explain(db, {"game": ["absent"], "ply": ["0"]})


def test_bad_ply_is_a_value_error(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _fuse_game(db)
        with pytest.raises(ValueError):
            server.Api().explain(db, {"game": ["test-fuse"], "ply": ["not-a-number"]})
