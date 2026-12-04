# Overnight phase 12 — final validation and write-up

You are implementing **one phase** of a measured, test-driven project. Work
autonomously. Do not ask questions. Do not git commit, push, reset, checkout,
or delete user data. Do not modify the overnight harness or this prompt to make
the check pass. Do not weaken tests. If blocked, write
`tools/overnight/done/12-final.blocked.md` and exit non-zero.

## Read first

- `atomic/docs/explainability-research.md`
- `atomic/docs/explainability-phases.md`
- `PROGRESS.md` (style; add a short status section at the end)
- `tools/overnight/state.json` and `tools/overnight/done/*.md` if present
- The modules added by earlier phases.

## Goal

Prove the track is coherent and leave the repo in a state a human can pick up:
full tests pass, imports are clean, the new CLIs run on real data, and the
implementation is written up honestly. This is not a feature phase; do not start
new features.

## Tasks

1. **Full test suite**

```powershell
python -m pytest atomic/tests -q
```

Fix only regressions caused by this track. Do not change unrelated tests to
make them pass. If a pre-existing failure is unrelated, record it and leave it
alone.

2. **Imports and CLIs**

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts, trainer.explain, trainer.diagnose, trainer.mining, trainer.minimal, trainer.practice; print('ok')"
python -m trainer.concepts --help
python -m trainer.explain --help
python -m trainer.diagnose --help
```

If optional modules (surrogate/probe/policy) exist, include them; if not, say so.

3. **UI syntax**

```powershell
node --check atomic/ui/trainer.js
node --check atomic/ui/board.js
```

4. **Data integrity**

```powershell
python -c "import sys; sys.path.insert(0,'atomic'); from trainer import store; db=store.connect(); print('schema', store.SCHEMA_VERSION); print('games', db.execute('select count(*) from games').fetchone()[0]); print('plies', db.execute('select count(*) from plies').fetchone()[0]); print('positions', db.execute('select count(*) from positions').fetchone()[0])"
```

Confirm `positions` was not dropped and the game/ply counts are unchanged
(compare with the latest `tools/overnight/backup/` or the completion notes). Do
not delete or rebuild data.

5. **Write `atomic/docs/explainability-implementation.md`**

A concise implementation report:

- what was built, module by module, with file paths;
- the concept definitions as implemented (and any deviations from the research
  brief);
- what was measured on the real corpus (leaks, mining, surrogate metrics,
  probes, policy weights), with numbers and caveats;
- what was not built or was skipped, and why;
- how to run every new CLI;
- the validation evidence (tests, data integrity, UI syntax);
- known limitations and next steps.

Do not claim a result that was not measured. If a phase was skipped or failed,
say so.

6. **Update `PROGRESS.md`**

Add one short section at the end:

```markdown
## Explainability track (overnight, <date>)

- Research: `atomic/docs/explainability-research.md`
- Phases: `atomic/docs/explainability-phases.md`
- Implementation: `atomic/docs/explainability-implementation.md`
- Harness: `python -m tools.overnight --hours H --dollars D`
- Status: <one line: what works, what does not>
```

7. **Hygiene**

- `git diff --check` must be clean.
- No secrets, tokens, or credentials added.
- No large generated files committed (logs/backups are ignored).
- Do not run `git commit`, `git push`, `git reset`, or `git checkout`.

## Acceptance check

The harness runs:

```powershell
python -m pytest atomic/tests -q
node --check atomic/ui/trainer.js
node --check atomic/ui/board.js
python -c "import sys; sys.path.insert(0,'atomic'); import trainer.concepts, trainer.explain, trainer.diagnose; print('ok')"
```

All must pass (or the phase reports the exact pre-existing failure).

## Completion note

Write `tools/overnight/done/12-final.md` with:

- the full test result,
- the data-integrity numbers,
- the list of modules and CLIs,
- links to the reports,
- known limitations and next steps.
