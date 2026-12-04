"""Tests for the overnight harness.

These test the parts that can go wrong without spending API money: manifest
parsing, budget arithmetic, event parsing, dependency ordering, and report
rendering. The real session execution is exercised by `--dry-run` and by the
first phase.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.overnight import runner  # noqa: E402


def test_manifest_parses_and_is_topological() -> None:
    phases = runner.load_manifest()
    ids = [phase.id for phase in phases]
    assert ids[0] == "01-concepts"
    assert ids[-1] == "12-final"
    seen: set[str] = set()
    for phase in phases:
        assert set(phase.depends_on) <= seen, f"{phase.id} depends on a later phase"
        seen.add(phase.id)
        assert phase.checks, phase.id
        assert phase.prompt_path.exists(), phase.id


def test_phase_prompts_exist_and_are_nonempty() -> None:
    phases = runner.load_manifest()
    for phase in phases:
        text = phase.prompt_path.read_text(encoding="utf-8")
        assert "Overnight phase" in text
        assert len(text) > 1000, phase.id


def test_event_parser_ignores_non_json() -> None:
    assert runner._parse_event("not json") is None
    assert runner._parse_event('{"type":"text","part":{"text":"hi"}}') == {
        "type": "text",
        "part": {"text": "hi"},
    }


def test_ledger_total_round_trip(tmp_path: Path) -> None:
    ledger = runner.CostLedger(tmp_path / "ledger.jsonl")
    ledger.append("01", 0.001, "s1")
    ledger.append("01", 0.002, "s1")
    assert ledger.total() == 0.003
    entries = ledger.entries()
    assert len(entries) == 2
    assert entries[0]["phase"] == "01"


def test_state_round_trip(tmp_path: Path, monkeypatch) -> None:
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(runner, "STATE", state_path)
    state = runner.load_state()
    state["spent_seconds"] = 12.0
    state["phases"]["01"] = {"status": "done"}
    runner.save_state(state)
    loaded = runner.load_state()
    assert loaded["spent_seconds"] == 12.0
    assert loaded["phases"]["01"]["status"] == "done"


def test_selected_only() -> None:
    phases = runner.load_manifest()
    chosen = runner._selected(phases, "01-concepts,03-explain")
    assert [phase.id for phase in chosen] == ["01-concepts", "03-explain"]


def test_deps_done() -> None:
    phases = {phase.id: phase for phase in runner.load_manifest()}
    state = {"phases": {"01-concepts": {"status": "done"}}}
    assert runner._deps_done(phases["01-concepts"], state)
    assert runner._deps_done(phases["03-explain"], state)
    assert not runner._deps_done(phases["04-diagnose"], state)
    state["phases"]["02-integrate"] = {"status": "done"}
    assert runner._deps_done(phases["04-diagnose"], state)


def test_dry_run_does_not_require_budget(monkeypatch) -> None:
    # The parser only enforces --hours/--dollars after the dry-run branch.
    # This is a cheap guard against a future refactor.
    import argparse

    args = argparse.Namespace(
        model="deepseek/deepseek-flash",
        agent="build",
        variant=None,
        hours=None,
        dollars=None,
        phase_hours=1.5,
        max_phase_cost=None,
        check_timeout_min=15.0,
        no_stream=True,
        verbose=False,
        only=None,
        fresh=False,
        force=False,
        no_retry_failed=False,
        stop_on_failure=False,
        dry_run=True,
        self_test=False,
    )
    # The actual main() would require one of hours/dollars; here we only assert
    # the dry-run helper is callable and reports the manifest.
    phases = runner.load_manifest()
    ledger = runner.CostLedger(Path("does-not-exist.jsonl"))
    assert runner._dry_run(phases, ledger, runner._default_state()) == 0


def _fake_phase_tree(tmp_path: Path) -> tuple[Path, Path]:
    """A temporary repo + manifest + fake opencode that emits JSON events."""
    root = tmp_path / "repo"
    (root / "atomic" / "data").mkdir(parents=True)
    (root / "tools" / "overnight" / "phases").mkdir(parents=True)
    (root / "tools" / "overnight" / "logs").mkdir(parents=True)
    (root / "tools" / "overnight" / "backup").mkdir(parents=True)
    (root / "tools" / "overnight" / "patches").mkdir(parents=True)
    (root / "tools" / "overnight" / "done").mkdir(parents=True)
    (root / "tools" / "overnight" / "phases" / "test.md").write_text(
        "# Overnight phase test\n\nDo the fake thing.\n", encoding="utf-8"
    )
    manifest = {
        "track": "test",
        "phases": [
            {
                "id": "01-test",
                "title": "fake phase",
                "prompt": "phases/test.md",
                "depends_on": [],
                "timeout_hours": 1.0,
                "touch_db": False,
                "check": [["{python}", "-c", "pass"]],
            }
        ],
    }
    (root / "tools" / "overnight" / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    fake_py = root / "fake_opencode.py"
    fake_py.write_text(
        "\n".join(
            [
                "import json, os, sys, time",
                "if '--help' in sys.argv:",
                "    print('opencode run --format --model --agent --auto --title --session')",
                "    raise SystemExit(0)",
                "cost=float(os.environ.get('FAKE_COST','0.001'))",
                "sleep=float(os.environ.get('FAKE_SLEEP','0'))",
                "print(json.dumps({'type':'step_start','sessionID':'ses_test'}), flush=True)",
                "print(json.dumps({'type':'text','part':{'text':'hello from fake'}}), flush=True)",
                "print(json.dumps({'type':'step_finish','part':{'cost':cost},'sessionID':'ses_test'}), flush=True)",
                "if sleep: time.sleep(sleep)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    fake_cmd = root / "fake_opencode.cmd"
    fake_cmd.write_text(
        f'@echo off\r\n"{sys.executable}" "{fake_py}" %*\r\n', encoding="utf-8"
    )
    return root, fake_cmd


def _patch_runner_paths(monkeypatch, root: Path) -> None:
    here = root / "tools" / "overnight"
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "HERE", here)
    monkeypatch.setattr(runner, "MANIFEST", here / "manifest.json")
    monkeypatch.setattr(runner, "STATE", here / "state.json")
    monkeypatch.setattr(runner, "LEDGER", here / "cost_ledger.jsonl")
    monkeypatch.setattr(runner, "LOGS", here / "logs")
    monkeypatch.setattr(runner, "PATCHES", here / "patches")
    monkeypatch.setattr(runner, "BACKUP", here / "backup")
    monkeypatch.setattr(runner, "DONE", here / "done")
    monkeypatch.setattr(runner, "REPORT", here / "report.md")
    monkeypatch.setattr(runner, "DB", root / "atomic" / "data" / "trainer.sqlite")


def test_fake_opencode_session_completes(tmp_path, monkeypatch) -> None:
    root, fake_cmd = _fake_phase_tree(tmp_path)
    _patch_runner_paths(monkeypatch, root)
    monkeypatch.setenv("FAKE_COST", "0.001")
    monkeypatch.setenv("FAKE_SLEEP", "0")
    rc = runner.main(
        [
            "--hours",
            "1",
            "--dollars",
            "1",
            "--opencode-bin",
            str(fake_cmd),
            "--no-stream",
        ]
    )
    assert rc == 0
    state = json.loads((root / "tools" / "overnight" / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "done"
    assert abs(runner.CostLedger(root / "tools" / "overnight" / "cost_ledger.jsonl").total() - 0.001) < 1e-9
    assert (root / "tools" / "overnight" / "report.md").exists()


def test_cost_limit_kills_session(tmp_path, monkeypatch) -> None:
    root, fake_cmd = _fake_phase_tree(tmp_path)
    _patch_runner_paths(monkeypatch, root)
    monkeypatch.setenv("FAKE_COST", "2.0")
    monkeypatch.setenv("FAKE_SLEEP", "10")
    rc = runner.main(
        [
            "--hours",
            "1",
            "--dollars",
            "0.5",
            "--opencode-bin",
            str(fake_cmd),
            "--no-stream",
        ]
    )
    assert rc == 0  # budget stop, not a code failure
    state = json.loads((root / "tools" / "overnight" / "state.json").read_text())
    assert state["phases"]["01-test"]["status"] == "cost"
    assert runner.CostLedger(root / "tools" / "overnight" / "cost_ledger.jsonl").total() >= 2.0
    report = (root / "tools" / "overnight" / "report.md").read_text()
    assert "cost" in report.lower()
