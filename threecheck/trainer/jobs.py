"""Background jobs for the 3-check trainer.

Importing, analysing, building the book, scanning traps and validating a
repertoire are all long enough to need a progress line rather than a request
that hangs. Jobs are in-process and single-user, which is the right scope for a
local trainer.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections.abc import Callable
from typing import Any

_LOCK = threading.Lock()
_JOBS: dict[str, "Job"] = {}


class Job:
    def __init__(self, kind: str, fn: Callable[[Callable[[int, int, str], None]], Any]) -> None:
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.status = "running"
        self.done = 0
        self.total = 0
        self.message = "starting"
        self.result: Any = None
        self.error: str | None = None
        self.started = time.time()
        self.finished: float | None = None
        self._thread = threading.Thread(target=self._run, args=(fn,), daemon=True)

    def _progress(self, done: int, total: int, message: str) -> None:
        self.done = done
        self.total = total
        self.message = message

    def _run(self, fn) -> None:
        try:
            self.result = fn(self._progress)
            self.status = "done"
            self.message = "done"
        except Exception as exc:  # surfaced to the page, not swallowed
            self.status = "error"
            self.error = f"{type(exc).__name__}: {exc}"
            self.message = traceback.format_exc(limit=2)
        finally:
            self.finished = time.time()

    def start(self) -> "Job":
        self._thread.start()
        return self

    def public(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "status": self.status,
            "done": self.done, "total": self.total, "message": self.message,
            "result": self.result, "error": self.error,
            "elapsed": (self.finished or time.time()) - self.started,
        }


def start(kind: str, fn) -> Job:
    job = Job(kind, fn)
    with _LOCK:
        _JOBS[job.id] = job
    return job.start()


def get(job_id: str) -> Job | None:
    return _JOBS.get(job_id)


def listing() -> list[dict]:
    return [job.public() for job in sorted(_JOBS.values(), key=lambda j: -j.started)][:20]
