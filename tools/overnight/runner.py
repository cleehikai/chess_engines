"""Overnight phase runner for the atomic explainability track.

One fresh `opencode run` session per phase. The harness is deliberately boring:
it does not decide whether the work is good, it only enforces the budget,
captures the evidence, runs the phase's checks, and records what happened.

Budget:
  --hours H       active wall-clock hours across runs (resumable)
  --dollars D     API dollars, parsed from opencode's --format json events
  --phase-hours P cap for one session (default 1.5 h)

Safety:
  * a phase that touches atomic/data/trainer.sqlite is preceded by a SQLite
    backup; if the phase fails or times out, the backup is restored;
  * --fresh archives the old state/ledger instead of deleting them;
  * the harness never commits, pushes, resets, or deletes user files.

Run:
  python -m tools.overnight --hours 8 --dollars 20
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MANIFEST = HERE / "manifest.json"
STATE = HERE / "state.json"
LEDGER = HERE / "cost_ledger.jsonl"
LOGS = HERE / "logs"
PATCHES = HERE / "patches"
BACKUP = HERE / "backup"
DONE = HERE / "done"
REPORT = HERE / "report.md"
DB = ROOT / "atomic" / "data" / "trainer.sqlite"

DEFAULT_MODEL = os.environ.get("OPENCODE_MODEL", "deepseek/deepseek-flash")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


@dataclass(frozen=True)
class Phase:
    id: str
    title: str
    prompt: str
    depends_on: tuple[str, ...]
    timeout_hours: float
    touch_db: bool
    checks: tuple[tuple[str, ...], ...]

    @property
    def prompt_path(self) -> Path:
        return HERE / self.prompt


def load_manifest(path: Path | None = None) -> list[Phase]:
    path = path or MANIFEST
    raw = json.loads(path.read_text(encoding="utf-8"))
    phases: list[Phase] = []
    seen: set[str] = set()
    for item in raw["phases"]:
        checks = tuple(tuple(str(part) for part in check) for check in item["check"])
        phase = Phase(
            id=str(item["id"]),
            title=str(item["title"]),
            prompt=str(item["prompt"]),
            depends_on=tuple(str(dep) for dep in item.get("depends_on", [])),
            timeout_hours=float(item.get("timeout_hours", 1.5)),
            touch_db=bool(item.get("touch_db", False)),
            checks=checks,
        )
        if phase.id in seen:
            raise ValueError(f"duplicate phase id {phase.id!r}")
        seen.add(phase.id)
        if not phase.prompt_path.exists():
            raise FileNotFoundError(f"{phase.id}: missing prompt {phase.prompt_path}")
        if not phase.checks:
            raise ValueError(f"{phase.id}: no check commands")
        phases.append(phase)
    for phase in phases:
        missing = [dep for dep in phase.depends_on if dep not in seen]
        if missing:
            raise ValueError(f"{phase.id}: unknown dependencies {missing}")
    return phases


# -- state and cost --------------------------------------------------------


def _default_state(track: str = "atomic-explainability") -> dict[str, Any]:
    return {
        "track": track,
        "started_at": now_iso(),
        "updated_at": now_iso(),
        "spent_seconds": 0.0,
        "phases": {},
    }


def load_state(track: str = "atomic-explainability") -> dict[str, Any]:
    if not STATE.exists():
        return _default_state(track)
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return _default_state(track)
    state.setdefault("track", track)
    state.setdefault("started_at", now_iso())
    state.setdefault("spent_seconds", 0.0)
    state.setdefault("phases", {})
    return state


def save_state(state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE)


class CostLedger:
    """Append-only cost log, so a killed phase still counts towards the budget."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or LEDGER
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, phase_id: str, cost: float, session_id: str | None) -> None:
        if not cost:
            return
        entry = {
            "at": now_iso(),
            "phase": phase_id,
            "session": session_id,
            "cost": round(float(cost), 8),
        }
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
                fh.flush()

    def total(self) -> float:
        if not self.path.exists():
            return 0.0
        total = 0.0
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                total += float(json.loads(line).get("cost", 0.0))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
        return total

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out


# -- process helpers -------------------------------------------------------


def find_opencode() -> str:
    override = os.environ.get("OPENCODE_BIN")
    if override and Path(override).exists():
        return str(Path(override))
    candidates: list[Path] = []
    # Prefer the npm wrapper that this project has actually been tested with.
    # There is more than one `opencode` executable in the wild; some newer
    # builds reject flags the runner uses and emit a different JSON event
    # shape. OPENCODE_BIN is the escape hatch for a deliberate different CLI.
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(
            Path(appdata) / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
        )
        candidates.append(Path(appdata) / "npm" / "opencode.cmd")
    for name in ("opencode.exe", "opencode.cmd", "opencode"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.exists() and candidate.suffix.lower() in {".exe", ".cmd", ""}:
            return str(candidate)
    raise FileNotFoundError(
        "could not find opencode; set OPENCODE_BIN to the executable path"
    )


def _preflight(opencode_bin: str) -> None:
    """Fail before spending anything if the CLI does not expose the flags we use.

    There is more than one `opencode` executable in the wild with different
    flag sets. `--dir` is deliberately not used: the harness already sets
    `cwd`, and older CLIs reject `--dir` outright (the first real run failed
    that way). The remaining flags are the ones the phase runner actually
    needs.
    """
    try:
        result = subprocess.run(
            [opencode_bin, "run", "--help"],
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"could not run `{opencode_bin} run --help`: {exc}") from None
    text = (result.stdout or "") + (result.stderr or "")
    required = ["--format", "--model", "--agent", "--auto", "--title", "--session"]
    missing = [flag for flag in required if flag not in text]
    if result.returncode != 0 or missing:
        raise SystemExit(
            f"opencode at {opencode_bin} is not a compatible `opencode run` CLI: "
            f"exit={result.returncode}, missing flags={missing}. "
            "Set OPENCODE_BIN to the executable normally used by your shell."
        )


def _kill_tree(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(pid), 9)
            except ProcessLookupError:
                pass
    except Exception:  # noqa: BLE001 - best effort
        pass


def _backup_sqlite(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(src), timeout=60.0)
    target = sqlite3.connect(str(dst), timeout=60.0)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _restore_sqlite(src: Path, dst: Path) -> None:
    source = sqlite3.connect(str(src), timeout=60.0)
    target = sqlite3.connect(str(dst), timeout=60.0)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    for suffix in ("-wal", "-shm"):
        extra = Path(str(dst) + suffix)
        if extra.exists():
            try:
                extra.unlink()
            except OSError:
                pass


def _git_capture(label: str) -> None:
    if not (ROOT / ".git").exists():
        return
    PATCHES.mkdir(parents=True, exist_ok=True)
    patch = PATCHES / f"{label}.patch"
    status = PATCHES / f"{label}.status.txt"
    try:
        with patch.open("wb") as fh:
            subprocess.run(
                ["git", "diff", "--binary"],
                cwd=ROOT,
                stdout=fh,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        status.write_text(result.stdout, encoding="utf-8")
    except Exception:  # noqa: BLE001 - git is a convenience, not a requirement
        pass


# -- run state -------------------------------------------------------------


@dataclass
class RunStats:
    cost: float = 0.0
    session_id: str | None = None
    kill_reason: str | None = None
    last_text: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_cost(self, cost: float) -> None:
        with self.lock:
            self.cost += float(cost or 0.0)

    def set_session(self, session_id: str | None) -> None:
        if session_id:
            with self.lock:
                self.session_id = session_id

    def set_kill(self, reason: str) -> None:
        with self.lock:
            if self.kill_reason is None:
                self.kill_reason = reason


def _parse_event(line: str) -> dict[str, Any] | None:
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    return event if isinstance(event, dict) else None


def _event_cost(event: dict[str, Any]) -> float:
    """Best-effort cost extraction across opencode CLI variants.

    The npm CLI puts it at `part.cost` on `step_finish`. Other builds have used
    top-level `cost`, `usage.cost`, or `message.cost`. Only one value per event
    is used, so a single event cannot be double-counted.
    """
    part = event.get("part") or {}
    containers = [part, event, event.get("usage") or {}, event.get("message") or {}]
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in ("cost", "cost_usd", "total_cost"):
            value = container.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    usage = part.get("usage") if isinstance(part, dict) else None
    if isinstance(usage, dict):
        for key in ("cost", "total_cost"):
            value = usage.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    return 0.0


def _reader(
    proc: subprocess.Popen[str],
    raw_path: Path,
    md_path: Path,
    phase_id: str,
    command: list[str],
    stats: RunStats,
    ledger: CostLedger,
    stream: bool,
    verbose: bool,
) -> None:
    with raw_path.open("w", encoding="utf-8") as raw, md_path.open(
        "w", encoding="utf-8"
    ) as md:
        shown = " ".join(command[:-1])
        md.write(
            f"# {phase_id}\n\n"
            f"cwd: `{ROOT}`\n\n"
            f"command: `{shown} <prompt {len(command[-1])} chars>`\n\n"
        )
        md.flush()
        if proc.stdout is None:
            return
        for line in proc.stdout:
            raw.write(line)
            raw.flush()
            event = _parse_event(line.strip())
            if event is None:
                md.write(line)
                md.flush()
                if verbose:
                    print(line.rstrip())
                continue
            session_id = event.get("sessionID")
            part = event.get("part") or {}
            session_id = session_id or part.get("sessionID")
            stats.set_session(session_id)
            kind = event.get("type")
            if kind == "text":
                text = str(part.get("text") or "")
                if text:
                    stats.last_text = text
                    md.write(text + "\n")
                    md.flush()
                    if stream:
                        print(f"[{phase_id}] {text}", flush=True)
            elif kind == "step_finish":
                cost = _event_cost(event)
                if cost:
                    stats.add_cost(cost)
                    ledger.append(phase_id, cost, stats.session_id)
                md.write(f"\n[cost +${cost:.6f}]\n")
                md.flush()
            elif kind == "error":
                md.write(f"\n[error] {json.dumps(event)[:2000]}\n")
                md.flush()
            elif verbose:
                print(f"[{phase_id}] {json.dumps(event)[:300]}")


def _watchdog(
    proc: subprocess.Popen[str],
    phase: Phase,
    stats: RunStats,
    phase_start: float,
    base_seconds: float,
    base_cost: float,
    args: argparse.Namespace,
    state: dict[str, Any],
    state_lock: threading.Lock,
) -> None:
    cap_hours = phase.timeout_hours
    if args.phase_hours is not None:
        if args.phase_hours <= 0:
            cap_hours = 0.0
        elif cap_hours:
            cap_hours = min(cap_hours, args.phase_hours)
        else:
            cap_hours = args.phase_hours
    phase_limit = cap_hours * 3600.0 if cap_hours else None
    while proc.poll() is None:
        time.sleep(2.0)
        if proc.poll() is not None:
            return
        elapsed = time.monotonic() - phase_start
        total_time = base_seconds + elapsed
        total_cost = base_cost + stats.cost
        reason = None
        if args.hours is not None and total_time >= args.hours * 3600.0:
            reason = "global-time"
        elif args.dollars is not None and total_cost >= args.dollars:
            reason = "global-cost"
        elif phase_limit is not None and elapsed >= phase_limit:
            reason = "phase-time"
        elif args.max_phase_cost is not None and stats.cost >= args.max_phase_cost:
            reason = "phase-cost"
        if reason is not None:
            stats.set_kill(reason)
            _kill_tree(proc.pid)
            return
        with state_lock:
            state["spent_seconds"] = round(base_seconds + elapsed, 2)
            record = state["phases"].setdefault(phase.id, {})
            record["status"] = "running"
            record["seconds"] = round(elapsed, 2)
            record["cost_usd"] = round(stats.cost, 8)
            save_state(state)


# -- checks ----------------------------------------------------------------


def _check_env() -> dict[str, str]:
    env = os.environ.copy()
    atomic = str(ROOT / "atomic")
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = atomic + (os.pathsep + old if old else "")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def run_checks(
    phase: Phase, args: argparse.Namespace, stamp_id: str
) -> tuple[bool, list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    ok = True
    for index, template in enumerate(phase.checks):
        cmd = [sys.executable if part == "{python}" else part for part in template]
        log_path = LOGS / f"{phase.id}-{stamp_id}-check-{index + 1}.txt"
        try:
            result = subprocess.run(
                cmd,
                cwd=ROOT,
                env=_check_env(),
                capture_output=True,
                text=True,
                timeout=args.check_timeout_min * 60.0,
                check=False,
            )
            output = (result.stdout or "") + (result.stderr or "")
            log_path.write_text(output, encoding="utf-8")
            passed = result.returncode == 0
        except FileNotFoundError as exc:
            output = str(exc)
            log_path.write_text(output, encoding="utf-8")
            passed = False
        except subprocess.TimeoutExpired as exc:
            output = f"check timed out after {args.check_timeout_min} min\n{exc}"
            log_path.write_text(output, encoding="utf-8")
            passed = False
        ok = ok and passed
        results.append(
            {
                "cmd": " ".join(template),
                "passed": passed,
                "log": str(log_path.relative_to(ROOT)),
                "tail": output.strip().splitlines()[-12:],
            }
        )
        if not passed:
            break
    return ok, results


# -- phase execution -------------------------------------------------------


def _phase_message(
    phase: Phase,
    args: argparse.Namespace,
    remaining_hours: float,
    remaining_cost: float,
) -> str:
    prompt = phase.prompt_path.read_text(encoding="utf-8")
    checks = "\n".join("  - " + " ".join(check) for check in phase.checks)
    return f"""{prompt}

---
Harness context (do not edit this section):
- phase: {phase.id} — {phase.title}
- repo: {ROOT}
- remaining global time: {remaining_hours:.2f} h
- remaining global cost: ${remaining_cost:.2f}
- model: {args.model}
- one fresh session for this phase; do not continue another session.
- do not git commit, push, reset, or delete user data.
- do not modify the harness, manifest, or this prompt to make checks pass.
- use cached analysis; do not re-analyse the corpus.
- the harness sets PYTHONPATH to {ROOT / "atomic"}; if a command reports
  ModuleNotFoundError for `trainer` or `lab`, run it from `atomic/` or set
  `$env:PYTHONPATH='atomic'` first.
- the harness will run these checks afterwards:
{checks}
"""


def run_phase(
    phase: Phase,
    args: argparse.Namespace,
    state: dict[str, Any],
    state_lock: threading.Lock,
    ledger: CostLedger,
    opencode_bin: str,
) -> dict[str, Any]:
    remaining_hours = (
        args.hours - state.get("spent_seconds", 0.0) / 3600.0
        if args.hours is not None
        else float("inf")
    )
    remaining_cost = (
        args.dollars - ledger.total() if args.dollars is not None else float("inf")
    )
    phase_stamp = stamp()
    LOGS.mkdir(parents=True, exist_ok=True)
    raw_path = LOGS / f"{phase.id}-{phase_stamp}.jsonl"
    md_path = LOGS / f"{phase.id}-{phase_stamp}.md"

    backup_path: Path | None = None
    if phase.touch_db and DB.exists():
        backup_path = BACKUP / f"{phase.id}-{phase_stamp}.sqlite"
        try:
            _backup_sqlite(DB, backup_path)
        except Exception as exc:  # noqa: BLE001
            record = {
                "status": "failed",
                "seconds": 0.0,
                "cost_usd": 0.0,
                "finished_at": now_iso(),
                "error": f"could not back up {DB}: {exc}",
                "log": str(md_path.relative_to(ROOT)),
            }
            return record

    _git_capture(f"{phase.id}-{phase_stamp}-pre")

    message = _phase_message(phase, args, remaining_hours, remaining_cost)
    cmd = [
        opencode_bin,
        "run",
        "--format",
        "json",
        "--model",
        args.model,
        "--agent",
        args.agent,
        "--title",
        f"overnight {phase.id}: {phase.title}",
        "--auto",
    ]
    if args.variant:
        cmd.extend(["--variant", args.variant])
    cmd.append(message)

    env = _check_env()
    stats = RunStats()
    phase_start = time.monotonic()
    base_seconds = float(state.get("spent_seconds", 0.0))
    base_cost = ledger.total()

    print(f"\n=== {phase.id}: {phase.title} ===", flush=True)
    print(
        f"remaining: {remaining_hours:.2f} h / ${remaining_cost:.2f}  "
        f"(phase cap {phase.timeout_hours:.2f} h)",
        flush=True,
    )

    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    reader = threading.Thread(
        target=_reader,
        args=(
            proc,
            raw_path,
            md_path,
            phase.id,
            cmd,
            stats,
            ledger,
            not args.no_stream,
            args.verbose,
        ),
        daemon=True,
    )
    watchdog = threading.Thread(
        target=_watchdog,
        args=(
            proc,
            phase,
            stats,
            phase_start,
            base_seconds,
            base_cost,
            args,
            state,
            state_lock,
        ),
        daemon=True,
    )
    reader.start()
    watchdog.start()

    try:
        proc.wait()
    except KeyboardInterrupt:
        stats.set_kill("interrupted")
        _kill_tree(proc.pid)
        proc.wait()
    reader.join(timeout=15.0)
    watchdog.join(timeout=10.0)
    elapsed = time.monotonic() - phase_start

    kill_reason = stats.kill_reason
    if kill_reason in {"global-time", "phase-time"}:
        status = "timeout"
    elif kill_reason in {"global-cost", "phase-cost"}:
        status = "cost"
    elif kill_reason == "interrupted":
        status = "interrupted"
    elif proc.returncode == 0:
        status = "running-checks"
    else:
        status = "failed"

    check_results: list[dict[str, Any]] = []
    if status == "running-checks":
        check_ok, check_results = run_checks(phase, args, phase_stamp)
        status = "done" if check_ok else "failed"
    elif not check_results:
        check_results = [
            {
                "cmd": " ".join(check),
                "passed": False,
                "log": "",
                "tail": [f"not run: process status {status}"],
            }
            for check in phase.checks
        ]

    if status in {"failed", "timeout", "cost", "interrupted"} and backup_path:
        try:
            _restore_sqlite(backup_path, DB)
            restored = f"restored {DB.name} from {backup_path.name}"
        except Exception as exc:  # noqa: BLE001
            restored = f"RESTORE FAILED: {exc}"
    else:
        restored = ""

    _git_capture(f"{phase.id}-{phase_stamp}-post")

    with state_lock:
        state["spent_seconds"] = round(base_seconds + elapsed, 2)
        record = state["phases"].setdefault(phase.id, {})
        record.update(
            {
                "status": status,
                "seconds": round(elapsed, 2),
                "cost_usd": round(stats.cost, 8),
                "session_id": stats.session_id,
                "log": str(md_path.relative_to(ROOT)),
                "raw_log": str(raw_path.relative_to(ROOT)),
                "checks": check_results,
                "backup": str(backup_path.relative_to(ROOT)) if backup_path else None,
                "restored": restored,
                "finished_at": now_iso(),
            }
        )
        save_state(state)

    if status == "done":
        print(f"done: {phase.id}  (${stats.cost:.4f}, {elapsed / 60:.1f} min)", flush=True)
    else:
        print(
            f"{status}: {phase.id}  (${stats.cost:.4f}, {elapsed / 60:.1f} min)"
            + (f"  [{restored}]" if restored else ""),
            flush=True,
        )
        for result in check_results:
            if result["passed"]:
                continue
            print(f"  check failed: {result['cmd']}", flush=True)
            for line in result["tail"][-6:]:
                print(f"    {line}", flush=True)

    record = dict(state["phases"][phase.id])
    record["_stop"] = kill_reason in {"global-time", "global-cost", "interrupted"}
    return record


# -- reporting -------------------------------------------------------------


def _fmt_seconds(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = seconds / 60.0
    if minutes < 60:
        return f"{minutes:.1f}m"
    return f"{minutes / 60.0:.2f}h"


def write_report(
    phases: list[Phase],
    state: dict[str, Any],
    ledger: CostLedger,
    args: argparse.Namespace | None,
    note: str = "",
) -> None:
    lines: list[str] = []
    lines.append("# Overnight explainability report\n")
    lines.append(f"Updated: {now_iso()}\n")
    if args is not None:
        lines.append(f"Command: `python -m tools.overnight {' '.join(sys.argv[1:])}`\n")
        lines.append(f"Model: `{args.model}`  |  agent: `{args.agent}`\n")
        lines.append(
            f"Limits: hours={args.hours} dollars={args.dollars} "
            f"phase-hours={args.phase_hours}\n"
        )
    total_cost = ledger.total()
    lines.append(
        f"Spent: **${total_cost:.4f}**  |  active time: "
        f"**{_fmt_seconds(state.get('spent_seconds', 0.0))}**\n"
    )
    if total_cost == 0.0 and any(
        record.get("status") == "done" for record in state.get("phases", {}).values()
    ):
        lines.append(
            "> **Cost warning:** the harness did not see any cost events from "
            "this opencode CLI. The `--dollars` limit may not have been "
            "enforced; rely on `--hours` and check your provider's usage.\n"
        )
    if note:
        lines.append(f"{note}\n")

    lines.append("| phase | status | cost | time | check | log |")
    lines.append("|---|---:|---:|---:|---|---|")
    for phase in phases:
        record = state.get("phases", {}).get(phase.id, {})
        status = record.get("status", "pending")
        cost = record.get("cost_usd", 0.0)
        seconds = record.get("seconds", 0.0)
        checks = record.get("checks") or []
        check = "pass" if checks and all(c.get("passed") for c in checks) else (
            "fail" if checks else "-"
        )
        log = record.get("log", "")
        lines.append(
            f"| `{phase.id}` | {status} | ${cost:.4f} | {_fmt_seconds(seconds)} | {check} | {log} |"
        )
    lines.append("")

    failed = [
        phase.id
        for phase in phases
        if state.get("phases", {}).get(phase.id, {}).get("status")
        in {"failed", "timeout", "cost", "interrupted", "skipped-dependency"}
    ]
    pending = [
        phase.id
        for phase in phases
        if state.get("phases", {}).get(phase.id, {}).get("status", "pending")
        in {"pending", "running"}
    ]
    if failed:
        lines.append("## Not done\n")
        for phase_id in failed:
            record = state["phases"].get(phase_id, {})
            lines.append(
                f"- `{phase_id}`: {record.get('status')} "
                f"({record.get('error') or record.get('restored') or 'see log'})"
            )
        lines.append("")
    if pending:
        lines.append("## Pending\n")
        lines.append(", ".join(f"`{phase_id}`" for phase_id in pending) + "\n")
    if failed or pending:
        remaining_hours = (
            (args.hours or 0.0) - state.get("spent_seconds", 0.0) / 3600.0
            if args is not None and args.hours is not None
            else None
        )
        remaining_cost = (
            (args.dollars or 0.0) - total_cost
            if args is not None and args.dollars is not None
            else None
        )
        cmd = "python -m tools.overnight --hours {h} --dollars {d}".format(
            h=max(0.0, remaining_hours or 0.0),
            d=max(0.0, remaining_cost or 0.0),
        )
        lines.append(f"Resume with: `{cmd}`\n")

    lines.append("## Notes\n")
    notes = sorted(DONE.glob("*.md"))
    if notes:
        for path in notes:
            lines.append(f"- [{path.name}]({path.relative_to(HERE)})")
    else:
        lines.append("- no completion notes yet")
    lines.append("")
    lines.append("## Caveats\n")
    lines.append(
        "- Phase checks prove the code runs; they do not prove the explanations "
        "are correct. The research brief's fidelity/stability/causality tests "
        "still apply.\n"
    )
    lines.append(
        "- A failed phase that touched the DB is restored from the pre-phase "
        "SQLite backup; the restore is recorded above.\n"
    )
    lines.append(
        "- Analysis is engine opinion at the stored node budget, not truth.\n"
    )
    REPORT.write_text("\n".join(lines), encoding="utf-8")


# -- CLI -------------------------------------------------------------------


def _selected(phases: list[Phase], only: str | None) -> list[Phase]:
    if not only:
        return phases
    wanted = {part.strip() for part in only.split(",") if part.strip()}
    unknown = wanted - {phase.id for phase in phases}
    if unknown:
        raise SystemExit(f"unknown phase ids: {sorted(unknown)}")
    return [phase for phase in phases if phase.id in wanted]


def _deps_done(phase: Phase, state: dict[str, Any]) -> bool:
    return all(
        state.get("phases", {}).get(dep, {}).get("status") == "done"
        for dep in phase.depends_on
    )


def _dry_run(phases: list[Phase], ledger: CostLedger, state: dict[str, Any]) -> int:
    print(f"track: {MANIFEST}")
    print(f"total cost so far: ${ledger.total():.4f}")
    print(f"active time so far: {_fmt_seconds(state.get('spent_seconds', 0.0))}")
    for phase in phases:
        deps = ", ".join(phase.depends_on) or "-"
        print(
            f"{phase.id:14} {phase.title:42} deps={deps:20} "
            f"cap={phase.timeout_hours:.1f}h db={phase.touch_db}"
        )
        for check in phase.checks:
            print("    check:", " ".join(check))
    print("\ndry run: no sessions started")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the atomic explainability phases, one opencode session per phase."
    )
    parser.add_argument("--hours", type=float, default=None, help="global active hours")
    parser.add_argument("--dollars", type=float, default=None, help="global API dollars")
    parser.add_argument(
        "--phase-hours",
        type=float,
        default=1.5,
        help="per-phase wall-clock cap in hours (0 = no cap)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--agent", default="build")
    parser.add_argument("--variant", default=None)
    parser.add_argument(
        "--opencode-bin",
        default=None,
        help="override the opencode executable (used by tests)",
    )
    parser.add_argument("--only", default=None, help="comma-separated phase ids")
    parser.add_argument("--fresh", action="store_true", help="archive state and ledger")
    parser.add_argument("--force", action="store_true", help="rerun completed phases")
    parser.add_argument(
        "--no-retry-failed", action="store_true", help="skip phases already failed"
    )
    parser.add_argument(
        "--stop-on-failure",
        action="store_true",
        help="stop the run when a phase fails its check (default: keep going)",
    )
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--max-phase-cost", type=float, default=None)
    parser.add_argument("--check-timeout-min", type=float, default=15.0)
    args = parser.parse_args(argv)

    if args.self_test:
        test = HERE / "test_harness.py"
        if not test.exists():
            print("no self-test file", file=sys.stderr)
            return 2
        return subprocess.call(
            [sys.executable, "-m", "pytest", str(test), "-q"], cwd=ROOT
        )

    phases = load_manifest()
    phases = _selected(phases, args.only)

    if args.fresh:
        archive = LOGS / f"archive-{stamp()}"
        archive.mkdir(parents=True, exist_ok=True)
        for path in (STATE, LEDGER):
            if path.exists():
                shutil.move(str(path), archive / path.name)
        print(f"archived state to {archive}")

    state = load_state()
    ledger = CostLedger()

    if args.dry_run:
        return _dry_run(phases, ledger, state)

    if args.hours is None and args.dollars is None:
        parser.error("at least one of --hours or --dollars is required")

    # A crash can leave a phase marked running; treat it as interrupted and
    # let the normal retry policy handle it.
    for record in state.get("phases", {}).values():
        if record.get("status") == "running":
            record["status"] = "interrupted"

    opencode_bin = args.opencode_bin or find_opencode()
    _preflight(opencode_bin)
    print(f"opencode: {opencode_bin}")
    state_lock = threading.Lock()
    stop = False

    try:
        for phase in phases:
            record = state.get("phases", {}).get(phase.id, {})
            status = record.get("status", "pending")
            if status == "done" and not args.force:
                print(f"skip {phase.id}: already done")
                continue
            if status == "failed" and args.no_retry_failed:
                print(f"skip {phase.id}: failed (--no-retry-failed)")
                continue
            if not _deps_done(phase, state):
                missing = [
                    dep
                    for dep in phase.depends_on
                    if state.get("phases", {}).get(dep, {}).get("status") != "done"
                ]
                with state_lock:
                    state["phases"][phase.id] = {
                        "status": "skipped-dependency",
                        "seconds": 0.0,
                        "cost_usd": 0.0,
                        "finished_at": now_iso(),
                        "error": f"missing: {', '.join(missing)}",
                    }
                    save_state(state)
                print(f"skip {phase.id}: missing dependency {missing}")
                continue

            spent_hours = state.get("spent_seconds", 0.0) / 3600.0
            spent_cost = ledger.total()
            if args.hours is not None and spent_hours >= args.hours:
                print(f"stop: global time limit ({args.hours} h)")
                stop = True
                break
            if args.dollars is not None and spent_cost >= args.dollars:
                print(f"stop: global cost limit (${args.dollars:.2f})")
                stop = True
                break

            result = run_phase(
                phase, args, state, state_lock, ledger, opencode_bin
            )
            if result.get("_stop"):
                stop = True
                break
            if result.get("status") == "failed" and args.stop_on_failure:
                stop = True
                break
    except KeyboardInterrupt:
        print("\ninterrupted by user; saving state", file=sys.stderr)
        stop = True
    finally:
        write_report(
            phases,
            state,
            ledger,
            args,
            note="Stopped by budget or interruption." if stop else "",
        )

    print(f"\nreport: {REPORT}")
    print(f"spent: ${ledger.total():.4f} / {_fmt_seconds(state.get('spent_seconds', 0.0))}")
    failed = [
        phase.id
        for phase in phases
        if state.get("phases", {}).get(phase.id, {}).get("status") == "failed"
    ]
    if failed:
        print("failed:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
