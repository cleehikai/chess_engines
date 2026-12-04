"""Deterministic phase runner for the AtomicDB integration track.

Same shape as ``tools/overnight``: a manifest of phases, resumable state, a
per-phase wall-clock cap, logs, post-phase checks, and a morning report. The
difference is deliberate: **it does not spawn LLM sessions.** Every phase is a
command that does real work (query AtomicDB, write a report, run the offline
tests), so a run produces the actual artifacts without spending API money. The
only external budget is the AtomicDB request rate, which the client caps at
4 req/s by default.

Safety, inherited from the overnight harness:

* a phase marked ``touch_db`` is preceded by a SQLite backup of
  ``atomic/data/trainer.sqlite`` and restored if the phase fails;
* ``--fresh`` archives state instead of deleting it;
* the harness never commits, pushes, resets, or deletes user files;
* it captures ``git diff`` / ``git status`` before and after every phase.

Run::

    python -m tools.atomicdb --hours 2

Useful variants::

    python -m tools.atomicdb --dry-run
    python -m tools.atomicdb --self-test
    python -m tools.atomicdb --hours 1 --only 02-seed,03-calibrate
    python -m tools.atomicdb --hours 1 --offline
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MANIFEST = HERE / "manifest.json"
STATE = HERE / "state.json"
LOGS = HERE / "logs"
PATCHES = HERE / "patches"
BACKUP = HERE / "backup"
REPORT = HERE / "report.md"
DB = ROOT / "atomic" / "data" / "trainer.sqlite"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


@dataclass(frozen=True)
class Phase:
    id: str
    title: str
    run: tuple[tuple[str, ...], ...]
    depends_on: tuple[str, ...]
    timeout_hours: float
    touch_db: bool
    checks: tuple[tuple[str, ...], ...]


def load_manifest(path: Path | None = None) -> list[Phase]:
    raw = json.loads((path or MANIFEST).read_text(encoding="utf-8"))
    phases: list[Phase] = []
    seen: set[str] = set()
    for item in raw["phases"]:
        phase = Phase(
            id=str(item["id"]),
            title=str(item["title"]),
            run=tuple(
                tuple(str(part) for part in command) for command in item["run"]
            ),
            depends_on=tuple(str(dep) for dep in item.get("depends_on", [])),
            timeout_hours=float(item.get("timeout_hours", 0.5)),
            touch_db=bool(item.get("touch_db", False)),
            checks=tuple(
                tuple(str(part) for part in check) for check in item["check"]
            ),
        )
        if phase.id in seen:
            raise ValueError(f"duplicate phase id {phase.id!r}")
        seen.add(phase.id)
        if not phase.run:
            raise ValueError(f"{phase.id}: no run commands")
        if not phase.checks:
            raise ValueError(f"{phase.id}: no check commands")
        phases.append(phase)
    for phase in phases:
        missing = [dep for dep in phase.depends_on if dep not in seen]
        if missing:
            raise ValueError(f"{phase.id}: unknown dependencies {missing}")
    return phases


# -- state -----------------------------------------------------------------


def _default_state(track: str = "atomicdb-integration") -> dict[str, Any]:
    return {
        "track": track,
        "started_at": now_iso(),
        "updated_at": now_iso(),
        "spent_seconds": 0.0,
        "phases": {},
    }


def load_state(track: str = "atomicdb-integration") -> dict[str, Any]:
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
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE)


# -- process helpers -------------------------------------------------------


def _env(offline: bool) -> dict[str, str]:
    env = os.environ.copy()
    atomic = str(ROOT / "atomic")
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = atomic + (os.pathsep + old if old else "")
    env["PYTHONUNBUFFERED"] = "1"
    if offline:
        env["ATOMICDB_OFFLINE"] = "1"
    else:
        env.pop("ATOMICDB_OFFLINE", None)
    return env


def _expand(template: tuple[str, ...]) -> list[str]:
    return [sys.executable if part == "{python}" else part for part in template]


def _run_command(
    template: tuple[str, ...],
    *,
    timeout: float | None,
    offline: bool,
    log_path: Path,
    quiet: bool,
) -> tuple[int, str]:
    cmd = _expand(template)
    print(f"$ {' '.join(template)}", flush=True)
    try:
        result = subprocess.run(
            cmd,
            cwd=ROOT,
            env=_env(offline),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        output = (result.stdout or "") + (result.stderr or "")
        code = result.returncode
    except FileNotFoundError as exc:
        output = str(exc)
        code = 127
    except subprocess.TimeoutExpired as exc:
        output = f"timed out after {timeout} s\n{exc}"
        code = 124
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(output, encoding="utf-8")
    if not quiet and output.strip():
        print(output.rstrip(), flush=True)
    return code, output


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


# -- checks and phases -----------------------------------------------------


def run_checks(
    phase: Phase, args: argparse.Namespace, stamp_id: str
) -> tuple[bool, list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    ok = True
    for index, template in enumerate(phase.checks):
        log_path = LOGS / f"{phase.id}-{stamp_id}-check-{index + 1}.txt"
        code, output = _run_command(
            template,
            timeout=args.check_timeout_min * 60.0,
            offline=args.offline,
            log_path=log_path,
            quiet=args.quiet,
        )
        passed = code == 0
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


def run_phase(
    phase: Phase,
    args: argparse.Namespace,
    state: dict[str, Any],
    stamp_id: str,
) -> dict[str, Any]:
    remaining_global = (
        args.hours - state.get("spent_seconds", 0.0) / 3600.0
        if args.hours is not None
        else float("inf")
    )
    cap_hours = phase.timeout_hours
    if args.phase_hours is not None:
        cap_hours = (
            min(cap_hours, args.phase_hours)
            if cap_hours
            else args.phase_hours
        )
    budget = min(
        cap_hours * 3600.0 if cap_hours else float("inf"),
        remaining_global * 3600.0,
    )
    started = time.monotonic()

    LOGS.mkdir(parents=True, exist_ok=True)
    backup_path: Path | None = None
    if phase.touch_db and DB.exists():
        backup_path = BACKUP / f"{phase.id}-{stamp_id}.sqlite"
        try:
            _backup_sqlite(DB, backup_path)
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "failed",
                "seconds": 0.0,
                "finished_at": now_iso(),
                "error": f"could not back up {DB}: {exc}",
            }
    _git_capture(f"{phase.id}-{stamp_id}-pre")

    print(f"\n=== {phase.id}: {phase.title} ===", flush=True)
    status = "running"
    error = ""
    for index, template in enumerate(phase.run):
        elapsed = time.monotonic() - started
        left = budget - elapsed
        if left <= 0:
            status = "timeout"
            error = "phase budget exhausted"
            break
        log_path = LOGS / f"{phase.id}-{stamp_id}-run-{index + 1}.txt"
        code, _output = _run_command(
            template,
            timeout=left,
            offline=args.offline,
            log_path=log_path,
            quiet=args.quiet,
        )
        if code == 124:
            status = "timeout"
            error = f"command {index + 1} timed out"
            break
        if code != 0:
            status = "failed"
            error = f"command {index + 1} exited {code}"
            break
    if status == "running":
        status = "running-checks"

    check_results: list[dict[str, Any]] = []
    if status == "running-checks":
        check_ok, check_results = run_checks(phase, args, stamp_id)
        status = "done" if check_ok else "failed"
    else:
        check_results = [
            {
                "cmd": " ".join(template),
                "passed": False,
                "log": "",
                "tail": [f"not run: process status {status}"],
            }
            for template in phase.checks
        ]

    restored = ""
    if status in {"failed", "timeout"} and backup_path is not None:
        try:
            _restore_sqlite(backup_path, DB)
            restored = f"restored {DB.name} from {backup_path.name}"
        except Exception as exc:  # noqa: BLE001
            restored = f"RESTORE FAILED: {exc}"

    _git_capture(f"{phase.id}-{stamp_id}-post")
    elapsed = time.monotonic() - started
    summary = LOGS / f"{phase.id}-{stamp_id}.md"
    summary.write_text(
        "\n".join(
            [
                f"# {phase.id} — {phase.title}",
                "",
                f"- status: `{status}`",
                f"- seconds: {elapsed:.1f}",
                f"- error: {error or '-'}",
                f"- restored: {restored or '-'}",
                "",
                "## Checks",
                "",
                *[
                    f"- {'PASS' if item.get('passed') else 'FAIL'}: "
                    f"`{item.get('cmd')}`"
                    for item in check_results
                ],
                "",
            ]
        ),
        encoding="utf-8",
    )
    record = {
        "status": status,
        "seconds": round(elapsed, 2),
        "log": str(summary.relative_to(ROOT)),
        "checks": check_results,
        "backup": str(backup_path.relative_to(ROOT)) if backup_path else None,
        "restored": restored,
        "finished_at": now_iso(),
    }
    if error:
        record["error"] = error
    state["spent_seconds"] = round(state.get("spent_seconds", 0.0) + elapsed, 2)
    state["phases"][phase.id] = record
    save_state(state)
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
    args: argparse.Namespace | None,
    note: str = "",
) -> None:
    lines = ["# AtomicDB integration report\n", f"Updated: {now_iso()}\n"]
    if args is not None:
        lines.append(
            f"Command: `python -m tools.atomicdb {' '.join(sys.argv[1:])}`\n"
        )
        lines.append(
            f"Limits: hours={args.hours} phase-hours={args.phase_hours} "
            f"offline={args.offline}\n"
        )
    lines.append(
        f"Active time: **{_fmt_seconds(state.get('spent_seconds', 0.0))}**\n"
    )
    if note:
        lines.append(f"{note}\n")

    lines.append("| phase | status | time | check | log |")
    lines.append("|---|---:|---:|---|---|")
    for phase in phases:
        record = state.get("phases", {}).get(phase.id, {})
        status = record.get("status", "pending")
        checks = record.get("checks") or []
        check = (
            "pass"
            if checks and all(item.get("passed") for item in checks)
            else ("fail" if checks else "-")
        )
        lines.append(
            f"| `{phase.id}` | {status} | "
            f"{_fmt_seconds(record.get('seconds', 0.0))} | {check} | "
            f"{record.get('log', '')} |"
        )
    lines.append("")

    failed = [
        phase.id
        for phase in phases
        if state.get("phases", {}).get(phase.id, {}).get("status")
        in {"failed", "timeout", "interrupted", "skipped-dependency"}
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

    lines.append("## Reports produced\n")
    for name, path in (
        ("Calibration", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-calibration.md"),
        ("Join", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-join.md"),
        ("Openings", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-openings.md"),
        ("Sites", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-sites.md"),
        ("Verdicts", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-verdicts.md"),
        ("Summary", ROOT / "atomic" / "overnight" / "reports" / "atomicdb-summary.md"),
    ):
        lines.append(f"- {name}: `{path}` — {'present' if path.exists() else 'missing'}")
    lines.append("")
    lines.append("## Caveats\n")
    lines.append(
        "- AtomicDB is a community *practical* solving effort, not a tablebase. "
        "It ignores repetition history in position identity, and engine "
        "centipawns never close a position.\n"
    )
    lines.append(
        "- Read `atomicdb-calibration.md` before using its numbers as win%. "
        "Status and provenance are safe to use immediately; numeric blending is "
        "not.\n"
    )
    lines.append(
        "- The checks prove the commands ran and the reports exist. They do not "
        "prove the reports are correct; that is what the calibration stats are "
        "for.\n"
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


def _dry_run(phases: list[Phase], state: dict[str, Any]) -> int:
    print(f"manifest: {MANIFEST}")
    print(f"active time so far: {_fmt_seconds(state.get('spent_seconds', 0.0))}")
    for phase in phases:
        deps = ", ".join(phase.depends_on) or "-"
        print(
            f"{phase.id:14} {phase.title:44} deps={deps:24} "
            f"cap={phase.timeout_hours:.2f}h db={phase.touch_db}"
        )
        for command in phase.run:
            print("    run:  ", " ".join(command))
        for check in phase.checks:
            print("    check:", " ".join(check))
    print("\ndry run: nothing was executed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the AtomicDB integration phases. Unlike tools.overnight this "
            "is deterministic: each phase is a command, not an LLM session."
        )
    )
    parser.add_argument("--hours", type=float, default=None, help="global active hours")
    parser.add_argument(
        "--phase-hours",
        type=float,
        default=None,
        help="optional per-phase cap; default is the manifest's",
    )
    parser.add_argument("--only", default=None, help="comma-separated phase ids")
    parser.add_argument("--fresh", action="store_true", help="archive state")
    parser.add_argument("--force", action="store_true", help="rerun completed phases")
    parser.add_argument(
        "--no-retry-failed", action="store_true", help="skip phases already failed"
    )
    parser.add_argument(
        "--stop-on-failure",
        action="store_true",
        help="stop the run when a phase fails (default: keep going)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="pass ATOMICDB_OFFLINE=1; phases read only the cache",
    )
    parser.add_argument("--quiet", action="store_true", help="do not echo command output")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--check-timeout-min", type=float, default=20.0)
    args = parser.parse_args(argv)

    if args.self_test:
        test = HERE / "test_harness.py"
        if not test.exists():
            print("no self-test file", file=sys.stderr)
            return 2
        return subprocess.call(
            [sys.executable, "-m", "pytest", str(test), "-q"], cwd=ROOT
        )

    phases = _selected(load_manifest(), args.only)

    if args.fresh:
        archive = LOGS / f"archive-{stamp()}"
        archive.mkdir(parents=True, exist_ok=True)
        if STATE.exists():
            shutil.move(str(STATE), archive / STATE.name)
        print(f"archived state to {archive}")

    state = load_state()

    if args.dry_run:
        return _dry_run(phases, state)

    if args.hours is None:
        parser.error("--hours is required for a real run (or use --dry-run)")

    for record in state.get("phases", {}).values():
        if record.get("status") == "running":
            record["status"] = "interrupted"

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
                state["phases"][phase.id] = {
                    "status": "skipped-dependency",
                    "seconds": 0.0,
                    "finished_at": now_iso(),
                    "error": f"missing: {', '.join(missing)}",
                }
                save_state(state)
                print(f"skip {phase.id}: missing dependency {missing}")
                continue
            if state.get("spent_seconds", 0.0) >= args.hours * 3600.0:
                print(f"stop: global time limit ({args.hours} h)")
                stop = True
                break
            result = run_phase(phase, args, state, stamp())
            print(
                f"{result['status']}: {phase.id} "
                f"({_fmt_seconds(result.get('seconds', 0.0))})"
                + (f"  [{result.get('restored')}]" if result.get("restored") else ""),
                flush=True,
            )
            if result.get("status") == "failed":
                for item in result.get("checks") or []:
                    if item.get("passed"):
                        continue
                    print(f"  check failed: {item['cmd']}", flush=True)
                    for line in item.get("tail", [])[-6:]:
                        print(f"    {line}", flush=True)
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
            args,
            note="Stopped by budget or interruption." if stop else "",
        )

    print(f"\nreport: {REPORT}")
    print(f"active time: {_fmt_seconds(state.get('spent_seconds', 0.0))}")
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
