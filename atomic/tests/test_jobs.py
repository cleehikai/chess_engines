"""Browser-job tests that do not need Fairy-Stockfish.

The analyse job spent a while reporting "0 games analysed" with no clue why.
These pin down the two halves of the fix: the summary distinguishes an empty
corpus from a finished one, and the batch runner stops/skips rather than
abandoning a long queue.
"""

from __future__ import annotations

import pytest

from trainer import analysis, jobs, store


def _game(
    db,
    game_id: str,
    *,
    moves: str = "e4 e5",
    ply: int = 2,
    nodes: int | None = None,
    pool: str = "me",
    account: str = "cbub96326",
    created_at: int = 1,
) -> None:
    db.execute(
        "INSERT INTO games (id, site, account, my_color, rated, pool, created_at, "
        "moves, ply, raw, analysed_nodes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (game_id, "lichess", account, "white", 1, pool, created_at,
         moves, ply, "{}", nodes),
    )
    db.commit()


def _run(db, kind: str, params: dict, cancelled: bool = False) -> dict:
    job = jobs.Job(id="j1", kind=kind, params=params)
    job.cancelled = cancelled
    return jobs.RUNNERS[kind](db, job, lambda *_: None)


# -- the summary that answers "why was it zero?" ---------------------------


def test_finished_corpus_says_every_game_is_already_done(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        for index in range(3):
            _game(db, f"g{index}", nodes=1_000_000)

        result = _run(db, "analyse", {"limit": 1000, "nodes": 1_000_000})

    assert result["stored"] == 0
    assert result["pending"] == 0
    assert "already analysed at that budget" in result["summary"]
    assert "import newer games" in result["summary"]


def test_empty_corpus_names_the_missing_front_half(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        result = _run(db, "analyse", {"limit": 1000, "nodes": 1_000_000})

    assert result["stored"] == 0
    assert "no games are imported" in result["summary"]
    assert "import a Lichess account" in result["summary"]


def test_limit_is_honoured_and_the_remainder_is_reported(tmp_path, monkeypatch):
    with store.open_db(tmp_path / "t.sqlite") as db:
        for index in range(5):
            _game(db, f"g{index}", created_at=index)

        seen = {}

        def fake_analyse(_db, games, **_kwargs):
            seen["games"] = len(games)
            return len(games)

        monkeypatch.setattr(jobs.analysis, "analyse_games", fake_analyse)
        result = _run(db, "analyse", {"limit": 2, "nodes": 1_000_000})

    assert seen["games"] == 2
    assert result["stored"] == 2
    assert result["pending"] == 5
    assert result["selected"] == 2
    assert "2 games analysed" in result["summary"]
    assert "3 still pending" in result["summary"]


def test_cancelling_before_the_first_game_says_so(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db, "g1")
        result = _run(
            db, "analyse", {"limit": 1000, "nodes": 1_000_000}, cancelled=True
        )

    assert result["stored"] == 0
    assert result["summary"] == "Stopped before any game was analysed"


def test_a_typo_in_a_count_is_named_not_silently_replaced(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        with pytest.raises(ValueError, match="Nodes per ply"):
            _run(db, "analyse", {"limit": 10, "nodes": "1,000"})


# -- the runner is interruptible and survives one bad game -----------------


def test_analyse_games_returns_immediately_when_cancelled(tmp_path):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db, "g1")
        games = list(db.execute("SELECT * FROM games"))

        done = analysis.analyse_games(
            db, games, nodes=1_000_000, cancelled=lambda: True
        )

        assert done == 0
        assert db.execute(
            "SELECT analysed_nodes FROM games WHERE id = 'g1'"
        ).fetchone()["analysed_nodes"] is None


def test_one_unreadable_game_does_not_abandon_the_queue(tmp_path, monkeypatch):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db, "bad", moves="not-a-move", ply=1)
        _game(db, "good", created_at=2)
        games = list(db.execute("SELECT * FROM games ORDER BY id"))

        def fake_judge(_db, _pool, moves, _model, _nodes, _multipv, _executor):
            if moves == ["not-a-move"]:
                raise ValueError("illegal SAN 'not-a-move'")
            return []

        monkeypatch.setattr(analysis, "judge_game", fake_judge)
        problems = []
        done = analysis.analyse_games(
            db, games, nodes=1000,
            on_skip=lambda _index, game, exc: problems.append((game["id"], exc)),
        )

        assert done == 1
        assert [game_id for game_id, _ in problems] == ["bad"]
        assert db.execute(
            "SELECT analysed_nodes FROM games WHERE id = 'good'"
        ).fetchone()["analysed_nodes"] == 1000
        assert db.execute(
            "SELECT analysed_nodes FROM games WHERE id = 'bad'"
        ).fetchone()["analysed_nodes"] is None


# -- import is what makes "analyse more" possible --------------------------


def test_import_defaults_to_the_account_already_in_the_store(tmp_path, monkeypatch):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db, "g1", account="cbub96326")

        calls = {}

        def fake_import(_db, account, **_kwargs):
            calls["account"] = account
            return {"seen": 4, "added": 2, "skipped": 0}

        monkeypatch.setattr(jobs.lichess, "import_account", fake_import)
        result = _run(db, "import", {"limit": 500})

    assert calls["account"] == "cbub96326"
    assert result["stored"] == 2
    assert result["summary"].startswith("2 new games imported for cbub96326")
    assert "analyse them next" in result["summary"]


def test_import_without_a_username_or_history_is_an_error(tmp_path, monkeypatch):
    with store.open_db(tmp_path / "t.sqlite") as db:
        monkeypatch.setattr(
            jobs.lichess, "import_account",
            lambda *_a, **_k: pytest.fail("must not reach Lichess"),
        )
        with pytest.raises(ValueError, match="no Lichess username"):
            _run(db, "import", {"limit": 500})


def test_cancelled_import_keeps_what_it_fetched(tmp_path, monkeypatch):
    with store.open_db(tmp_path / "t.sqlite") as db:
        _game(db, "g1", account="cbub96326")
        monkeypatch.setattr(
            jobs.lichess, "import_account",
            lambda *_a, **_k: {"seen": 4, "added": 2, "skipped": 0},
        )
        result = _run(db, "import", {"limit": 500}, cancelled=True)

    assert result["stored"] == 2
    assert result["summary"].startswith("Stopped — 2 new games imported")
