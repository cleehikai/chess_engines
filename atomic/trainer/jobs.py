"""Long-running work, started from the browser and watched while it runs.

Generating puzzles takes minutes to hours. That is fine on a command line and
useless in a page, so the three generators — mine your games, scrape the
Lichess dumps, probe the tablebase — run here instead: one background thread,
progress readable over HTTP, cancellable.

**Only one at a time.** Every job saturates Fairy-Stockfish across every core
the machine has; two of them would not go twice as fast, they would go half as
fast each and fight over the same SQLite writer. So the registry refuses to
start a second job while one is running, and says so rather than queueing —
a queue would let a mis-click commit the machine to an hour of work invisibly.

**Its own connection.** A job opens its own `store` connection on its own
thread, because SQLite connections are not shared across threads and because
the job holds the write lock for long stretches. The UI's per-request
connections are unaffected: WAL means a reader never blocks behind the writer,
which is the property that makes watching a running job possible at all.

**Progress is advisory.** The counters below are for a human watching a bar
move. Nothing reads them back, and a job whose progress callback never fires
is still doing its work — so a generator that cannot report cheaply is not
obliged to invent a number.
"""

from __future__ import annotations

import itertools
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import (
    analysis,
    atlas,
    difficulty,
    endgames,
    generate,
    mine,
    puzzles,
    store,
    top,
    traps,
    winrate,
)
from .ingest import lichess

#: What the UI may start, and what each one is called there.
KINDS = {
    "import": "Import my Lichess games",
    "analyse": "Analyse my games",
    "generate": "Mine my own games",
    "mine": "Scrape rated Lichess games",
    "top": "Mine the top Lichess players",
    "endgames": "Tablebase endgames",
    "rate": "Measure puzzle difficulty",
    "traps": "Scan the book for traps",
    "atlas": "Rebuild the hotspot atlas",
}


@dataclass
class Job:
    """One background run, and everything the page needs to draw it."""

    id: str
    kind: str
    params: dict[str, Any]
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    stage: str = "starting"
    done: int = 0
    total: int = 0
    message: str = ""
    error: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    cancelled: bool = False

    @property
    def running(self) -> bool:
        return self.finished_at is None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": KINDS.get(self.kind, self.kind),
            "params": self.params,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "running": self.running,
            "stage": self.stage,
            "done": self.done,
            "total": self.total,
            "message": self.message,
            "error": self.error,
            "result": self.result,
            "cancelled": self.cancelled,
            "elapsed": (self.finished_at or time.time()) - self.started_at,
        }


class Registry:
    """The one job that may be running, plus what the recent ones did."""

    #: How many finished jobs to remember. They exist so the page can show
    #: "that run found 14 puzzles" after the fact; a session's worth is plenty.
    HISTORY = 12

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._current: str | None = None
        self._counter = itertools.count(1)

    # -- reading -----------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def listing(self) -> dict[str, Any]:
        with self._lock:
            jobs = [self._jobs[key].public() for key in reversed(self._order)]
        return {"jobs": jobs, "running": any(job["running"] for job in jobs),
                "kinds": KINDS}

    # -- writing -----------------------------------------------------------

    def start(self, kind: str, params: dict[str, Any]) -> Job:
        if kind not in KINDS:
            raise ValueError(f"no such job: {kind}")
        with self._lock:
            current = self._jobs.get(self._current or "")
            if current is not None and current.running:
                raise ValueError(
                    f"{KINDS[current.kind]} is already running — "
                    "wait for it or cancel it first"
                )
            job = Job(id=f"j{next(self._counter)}", kind=kind, params=params)
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._current = job.id
            for stale in self._order[: -self.HISTORY]:
                self._jobs.pop(stale, None)
            self._order = self._order[-self.HISTORY:]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def cancel(self, job_id: str) -> bool:
        """Ask a job to stop. It stops at its next checkpoint, not instantly."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not job.running:
                return False
            job.cancelled = True
            job.message = "stopping after the current batch…"
            return True

    # -- the thread --------------------------------------------------------

    def _run(self, job: Job) -> None:
        def progress(stage: str, done: int, total: int) -> None:
            job.stage, job.done, job.total = stage, done, total

        try:
            with store.open_db() as db:
                job.result = RUNNERS[job.kind](db, job, progress)
            job.stage = "cancelled" if job.cancelled else "done"
        except Exception as exc:  # noqa: BLE001 - a job must not kill the server
            job.error = f"{type(exc).__name__}: {exc}"
            job.stage = "failed"
            traceback.print_exc()
        finally:
            job.finished_at = time.time()


Progress = Callable[[str, int, int], None]


def _positive_int(value: Any, field: str, default: int | None) -> int | None:
    """A user-entered count, with a message a person can act on.

    Job parameters arrive from text inputs in a browser, so "1,000" or "lots"
    is a normal thing to receive. Silently falling back to a default after a
    typo is how somebody ends up analysing 50 games thinking they asked for
    1,000; saying which field is wrong is cheaper for everyone.
    """
    if value in (None, ""):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number") from None
    if parsed <= 0:
        raise ValueError(f"{field} must be at least 1")
    return parsed


def _default_account(db) -> str | None:
    """The account most recently imported, for a blank "Lichess username"."""
    row = db.execute(
        "SELECT account FROM games WHERE pool = 'me' AND account <> '' "
        "ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    return row["account"] if row else None


def _analyse_summary(
    *,
    done: int,
    selected: int,
    pending: int,
    counts: dict[str, int],
    nodes: int,
    cancelled: bool,
    skipped: int,
) -> str:
    """Say what happened, including *why* nothing happened.

    The first version reported only "N games analysed"; when N was zero it was
    indistinguishable from a bug, even though the usual cause was simply that
    every imported game had already been analysed at that budget.
    """
    noun = "game" if done == 1 else "games"
    if done:
        if cancelled:
            summary = (
                f"Stopped — {done:,} of {selected:,} selected {noun} analysed "
                f"at {nodes:,} nodes"
            )
        else:
            summary = f"{done:,} {noun} analysed at {nodes:,} nodes"
            left = max(0, pending - done)
            if left:
                summary += f" · {left:,} still pending"
        if skipped:
            summary += f" · {skipped:,} unreadable skipped"
        return summary

    if cancelled:
        return "Stopped before any game was analysed"
    if skipped:
        return (
            f"0 games analysed — all {skipped:,} selected games were unreadable "
            "and were skipped; nothing was written"
        )
    if selected:
        return f"0 games analysed at {nodes:,} nodes"

    if counts["games"] == 0:
        return (
            f"0 games analysed at {nodes:,} nodes — no games are imported for "
            "this pool; import a Lichess account first"
        )
    if counts["playable"] == 0:
        return (
            f"0 games analysed at {nodes:,} nodes — none of the "
            f"{counts['games']:,} imported games has any moves recorded"
        )
    if counts["done"] == counts["playable"]:
        already = "game is" if counts["done"] == 1 else "games are"
        return (
            f"0 games analysed at {nodes:,} nodes — all {counts['done']:,} "
            f"imported {already} already analysed at that budget; import newer "
            "games, or raise the node budget to re-analyse them deeper"
        )
    return (
        f"0 games analysed at {nodes:,} nodes — nothing was selected "
        f"({counts['pending']:,} pending)"
    )


def _run_analyse(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Deep-analyse imported games, so review and patterns have something to read."""
    pool = job.params.get("pool") or "me"
    account = (job.params.get("account") or "").strip() or None
    nodes = _positive_int(
        job.params.get("nodes"), "Nodes per ply", analysis.DEFAULT_NODES
    )
    assert nodes is not None  # the default above is always an int
    raw_limit = job.params.get("limit")
    # 0 is the command line's idiom for "no limit", and a blank field means the
    # same thing; neither should be passed to a list slice as a negative index.
    limit = (
        None
        if raw_limit in (None, "", 0, "0")
        else _positive_int(raw_limit, "Games at most", None)
    )

    counts = analysis.pool_counts(db, nodes, account=account, pool=pool)
    pending = analysis.pending_games(db, nodes, account=account, pool=pool)
    selected = pending[:limit] if limit else pending

    skipped = 0
    problems: list[str] = []

    def watched(index: int, _game, _judged) -> None:
        progress("analysing", index + 1, len(selected))

    def skipped_game(_index: int, game, exc: Exception) -> None:
        nonlocal skipped
        skipped += 1
        if len(problems) < 5:
            problems.append(f"{game['id']}: {exc}")

    done = analysis.analyse_games(
        db,
        selected,
        nodes=nodes,
        multipv=analysis.DEFAULT_MULTIPV,
        on_game=watched,
        on_skip=skipped_game,
        cancelled=lambda: job.cancelled,
    )
    return {
        "stored": done,
        "unit": "games",
        "summary": _analyse_summary(
            done=done,
            selected=len(selected),
            pending=len(pending),
            counts=counts,
            nodes=nodes,
            cancelled=job.cancelled,
            skipped=skipped,
        ),
        "games": done,
        "nodes": nodes,
        "pending": len(pending),
        "selected": len(selected),
        "skipped": skipped,
        "problems": problems,
    }


def _run_import(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Fetch new games from Lichess, so there is something to analyse.

    The analysis job can only work on what is already in the store; on a
    finished corpus it correctly does nothing. This is the missing front half
    of that workflow, and it is incremental — the Lichess export already
    remembers the newest `createdAt` it has seen.
    """
    account = (job.params.get("account") or "").strip() or _default_account(db)
    if not account:
        raise ValueError(
            "no Lichess username given, and no account has been imported yet"
        )
    raw_limit = job.params.get("limit")
    limit = (
        None
        if raw_limit in (None, "", 0, "0")
        else _positive_int(raw_limit, "Games to fetch", None)
    )

    def fetched(seen: int) -> None:
        progress("importing", seen, limit or 0)

    result = lichess.import_account(
        db, account, max_games=limit, pool="me", on_progress=fetched,
        cancelled=lambda: job.cancelled,
    )
    total = db.execute(
        "SELECT COUNT(*) AS n FROM games WHERE account = ? AND pool = 'me'",
        (account.lower(),),
    ).fetchone()["n"]
    added = int(result["added"])
    seen = int(result["seen"])
    if added:
        summary = (
            f"{added:,} new game{'s' if added != 1 else ''} imported for "
            f"{account} ({seen:,} fetched, {total:,} stored); analyse them next"
        )
    elif seen:
        summary = (
            f"No new games for {account} — {seen:,} fetched, all already "
            f"stored ({total:,} in total); nothing to import"
        )
    else:
        summary = (
            f"No new games for {account} — Lichess returned nothing newer than "
            f"the last import ({total:,} stored)"
        )
    if job.cancelled:
        summary = (
            f"Stopped — {added:,} new game{'s' if added != 1 else ''} imported "
            f"for {account} before the import finished"
            if added
            else f"Stopped before any new game was imported for {account}"
        )
    return {
        "stored": added,
        "unit": "games",
        "summary": summary,
        "account": account,
        "added": added,
        "fetched": seen,
        "total": int(total),
    }


def _run_generate(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Mine puzzles from your own already-analysed games. Free until stage 2."""
    written, report = generate.run(
        db,
        model=winrate.load(),
        account=job.params.get("account") or None,
        game_id=job.params.get("game") or None,
        pool=job.params.get("pool") or "me",
        nodes=int(job.params.get("nodes") or generate.CONFIRM_NODES),
        limit=int(job.params["limit"]) if job.params.get("limit") else None,
        saves=job.params.get("saves", True),
        on_progress=progress,
    )
    return {"stored": written, "summary": report.line(), **vars(report)}


def _run_mine(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Scrape strangers' rated games out of the Lichess monthly dumps."""
    months = job.params.get("months") or None
    written, report = mine.run(
        db,
        months=months,
        games=int(job.params.get("games") or 200),
        min_elo=int(job.params.get("min_elo") or mine.MIN_ELO),
        scan_nodes=int(job.params.get("scan_nodes") or mine.SCAN_NODES),
        confirm_nodes=int(job.params.get("nodes") or generate.CONFIRM_NODES),
        saves=job.params.get("saves", True),
        cancelled=lambda: job.cancelled,
        on_progress=progress,
    )
    return {
        "stored": written,
        "summary": report.line(),
        "games_scanned": report.games_scanned,
        "games_read": report.games_read,
    }


def _run_endgames(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Exact puzzles from the tablebase. Rate limited, so it reports positions."""
    def relay(seen: int, report: endgames.Report) -> None:
        progress("probing", seen, int(job.params.get("samples") or 200))

    written, report = endgames.run(
        db,
        source=job.params.get("source") or "walk",
        samples=int(job.params.get("samples") or 200),
        limit=int(job.params["limit"]) if job.params.get("limit") else None,
        on_progress=relay,
    )
    return {"stored": written, "summary": report.line()}


def _run_rate(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Run the corpus up the calibrated engine ladder (see `difficulty.py`).

    The only job here that touches no external service and no Fairy-Stockfish:
    it is the Rust core, in this process, and it is interruptible between
    puzzles — so cancelling costs at most one puzzle's worth of work.
    """
    rated, report = difficulty.run(
        db,
        spec=puzzles.Filter(
            theme=job.params.get("theme") or None,
            phase=job.params.get("phase") or None,
            source=job.params.get("source") or None,
            limit=int(job.params["limit"]) if job.params.get("limit") else 1_000_000,
            order="recent",
        ),
        force=bool(job.params.get("force")),
        cancelled=lambda: job.cancelled,
        on_progress=progress,
    )
    return {
        "stored": rated,
        "summary": report.line(),
        "floor": report.floor,
        "unsolved": report.unsolved,
        "non_monotone": report.non_monotone,
        "bands": report.bands,
    }


def _run_top(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Mine the Lichess atomic leaderboard into the opt-in reference pool."""
    result = top.run(
        db,
        nb_players=int(job.params.get("players") or top.PLAYERS),
        games_per_player=int(job.params.get("games_per_player") or top.GAMES_PER_PLAYER),
        nodes=int(job.params.get("nodes") or top.NODES),
        mine_puzzles=job.params.get("mine_puzzles", True),
        on_progress=progress,
        cancelled=lambda: job.cancelled,
    )
    return {"stored": result["puzzles"], **result}


def _run_traps(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Walk the opening book looking for positions where one move holds.

    Unlike every other job here this one spends its engine time on positions
    nobody has played *yet* — the book says the line is popular, not that
    anyone went wrong in it — so its cost is set by the size of the tree rather
    than by how much history there is to scrape.
    """
    written, report = traps.run(
        db,
        model=winrate.load(),
        depth=int(job.params.get("depth") or traps.DEFAULT_DEPTH),
        min_games=int(job.params.get("min_games") or traps.DEFAULT_MIN_GAMES),
        limit=int(job.params["limit"]) if job.params.get("limit") else None,
        scan_nodes=int(job.params.get("scan_nodes") or traps.SCAN_NODES),
        confirm_nodes=int(job.params.get("nodes") or traps.CONFIRM_NODES),
        on_progress=progress,
    )
    return {"stored": written, "summary": report.line(), **vars(report)}


def _run_atlas(db, job: Job, progress: Progress) -> dict[str, Any]:
    """Recount where best moves land. No engine: it reads verdicts already paid for."""
    result = atlas.build(db)
    atlas.save(result)
    return {
        "positions": result["positions"], "games": result["games"],
        "summary": f"{result['positions']:,} positions from {result['games']:,} games",
    }


RUNNERS: dict[str, Callable[[Any, Job, Progress], dict[str, Any]]] = {
    "import": _run_import,
    "analyse": _run_analyse,
    "generate": _run_generate,
    "mine": _run_mine,
    "top": _run_top,
    "endgames": _run_endgames,
    "rate": _run_rate,
    "traps": _run_traps,
    "atlas": _run_atlas,
}


__all__ = ["KINDS", "Job", "Registry"]
