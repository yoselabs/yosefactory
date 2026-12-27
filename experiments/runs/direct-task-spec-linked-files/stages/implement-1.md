# Lint the docs/tasks and docs/adr files a task links

## Outcome and proof
Outcome: tasks linking uncommitted or foreign spec files, folders with unlinked or evidence files, and orphan folders are findings. Proof: packages/task-spec/tests/test_task_spec_files.py.

## What and why
New task_spec/files.py (lint_files, lint_orphans), task_spec/git.py (tracked_files), cli.py takes `tracked` and runs the rules in lint one/scan/queue (orphans in scan only); bd.py lists with --all so closed tasks count as existing.

## Proof
pytest packages/task-spec: 52 passed. ruff check/format: clean.

## Not verified
`bd list --all` accepted by the real bd; pyrefly not run (not installed). A link to docs/tasks/<x> without a slash counts as another task's folder only when committed files exist there.

## Noticed, not changed
nothing
