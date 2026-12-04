"""Tests for the deterministic AtomicDB phase harness.

These exercise the parts that can go wrong without a network: manifest parsing,
dependency ordering, state round-trips, a passing phase, a failing phase, and a
phase timeout. The real phases are exercised by `--dry-run` and by the first run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.atomicdb import runner  # noqa: E402


def test_manifest_parses_and_is_topological() -> None:
    phases = runner.load_manifest()
    assert phases[0].id == "01-client"
    assert phases[-1].id == "08-summary"
    seen: set[str] = set()
    for phase in phases:
        assert set(phase.depends_on) <= seen, f"{phase.id} depends on a later phase"
        seen.add(phase.id)
        assert phase.run, phase.id
        assert phase.checks, phase.id


def test_selected_only() -> None:
    phases = runner.load_manifest()
    chosen = runner._selected(phases, "01-client,03-calibrate")
    assert [phase.id for phase in chosen] == ["01-client", "03-calibrate"]


def test_deps_done() -> None:
    phases = {phase.id: phase for phase in runner.load_manifest()}
    state = {"phases": {"01-client": {"status": "done"}, "02-seed": {"status": "done"}}}
    assert runner._deps_done(phases["01-client"], state)
    assert runner._deps_done(phases["03-calibrate"], state)
    assert not runner._deps_done(phases["08-summary"], state)


def test_dry_run_does_not_require_budget(capsys) -> None:
    phases = runner.load_manifest()
    assert runner._dry_run(phases, runner._default_state()) == 0
    output = capsys.readouterr().out
    assert "01-client" in output
    assert "nothing was executed" in output


def test_state_round_trip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(runner, "STATE", tmp_path / "state.json")
    state = runner.load_state()
    state["spent_seconds"] = 12.0
    state["phases"]["01-client"] = {"status": "done"}
    runner.save_state(state)
    loaded = runner.load_state()
    assert loaded["spent_seconds"] == 12.0
    assert loaded["phases"]["01-client"]["status"] == "done"


def _fake_tree(tmp_path: Path, run: list[str], *, check: bool = True) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    here = root / "tools" / "atomicdb"
    for path in (
        root / "atomic" / "data",
        root / "atomic" / "overnight" / "reports",
        here / "logs",
        here / "patches",
        here / "backup",
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest = {
        "track": "test",
        "phases": [
            {
                "id": "01-test",
                "title": "fake phase",
                "run": [run],
                "depends_on": [],
                "timeout_hours": 1.0,
                "touch_db": False,
                "check": (
                    [["{python}", "-c", "pass"]]
                    if check
                    else [["{python}", "-c", "raise SystemExit(1)"]]
                ),
            }
        ],
    }
    (here / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root, here


def _patch_paths(monkeypatch, root: Path, here: Path) -> None:
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "HERE", here)
    monkeypatch.setattr(runner, "MANIFEST", here / "manifest.json")
    monkeypatch.setattr(runner, "STATE", here / "state.json")
    monkeypatch.setattr(runner, "LOGS", here / "logs")
    monkeypatch.setattr(runner, "PATCHES", here / "patches")
    monkeypatch.setattr(runner, "BACKUP", here / "backup")
    monkeypatch.setattr(runner, "REPORT", here / "report.md")
    monkeypatch.setattr(runner, "DB", root / "atomic" / "data" / "trainer.sqlite")


def test_passing_phase_is_done(tmp_path, monkeypatch, capsys) -> None:
    root, here = _fake_tree(tmp_path, ["{python}", "-c", "print('work')"])
    _patch_paths(monkeypatch, root, here)
    rc = runner.main(["--hours", "1", "--quiet"])
    assert rc == 0
    state = json.loads((here / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "done"
    assert (here / "report.md").exists()
    # The command output is in the log even though --quiet hid it.
    logs = list((here / "logs").glob("01-test-*-run-1.txt"))
    assert logs and "work" in logs[0].read_text()


def test_failing_command_fails_the_phase(tmp_path, monkeypatch) -> None:
    root, here = _fake_tree(tmp_path, ["{python}", "-c", "raise SystemExit(3)"])
    _patch_paths(monkeypatch, root, here)
    rc = runner.main(["--hours", "1", "--quiet"])
    assert rc == 1
    state = json.loads((here / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "failed"


def test_failing_check_fails_the_phase(tmp_path, monkeypatch) -> None:
    root, here = _fake_tree(tmp_path, ["{python}", "-c", "pass"], check=False)
    _patch_paths(monkeypatch, root, here)
    rc = runner.main(["--hours", "1", "--quiet"])
    assert rc == 1
    state = json.loads((here / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "failed"
    assert state["phases"]["01-test"]["checks"][0]["passed"] is False


def test_phase_timeout_is_recorded(tmp_path, monkeypatch) -> None:
    root, here = _fake_tree(
        tmp_path, ["{python}", "-c", "import time; time.sleep(5)"]
    )
    _patch_paths(monkeypatch, root, here)
    rc = runner.main(
        ["--hours", "1", "--phase-hours", "0.0002", "--quiet"]
    )
    # A timeout is a budget stop, not a code failure.
    assert rc == 0
    state = json.loads((here / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "timeout"
