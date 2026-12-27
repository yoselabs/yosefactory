"""Linked-file checks: a task's files must be on the default branch, its folder linked by id, orphans reported."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from task_spec import Remedy
from task_spec.cli import main
from task_spec.files import lint_files, lint_orphans
from task_spec.git import tracked_files
from task_spec.parse import parse_task

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

SPEC = "docs/tasks/t-1/spec.md"
HISTORY = "docs/tasks/t-1/history.md"


def task(extra: str = "", task_id: str = "t-1"):
    body = f"## Why\nw\n\n## Touches\n- `a.py`\n\n## Acceptance Criteria\n- `pytest` exits 0\n\n{extra}"
    return parse_task({"id": task_id, "title": "T", "description": body, "labels": [], "status": "open"})


def rules(extra: str, tracked: set[str]) -> set[str]:
    return {f.rule for f in lint_files(task(extra), "r", frozenset(tracked))}


def test_a_linked_file_only_in_the_working_tree_is_a_finding() -> None:
    found = lint_files(task(f"Spec: `{SPEC}`"), "r", frozenset())
    assert [f.rule for f in found] == ["linked-file-untracked"]
    assert SPEC in found[0].why
    assert found[0].remedy is Remedy.AGENT


def test_a_linked_file_on_the_default_branch_is_clean() -> None:
    assert rules(f"Spec: `{SPEC}`", {SPEC}) == set()


def test_a_linked_adr_must_be_tracked_too() -> None:
    assert rules("See docs/adr/0001-x.md.", set()) == {"linked-file-untracked"}
    assert rules("See docs/adr/0001-x.md.", {"docs/adr/0001-x.md"}) == set()


def test_a_task_links_its_own_folder_not_another_ones() -> None:
    other = "docs/tasks/t-2/spec.md"
    assert rules(f"Spec: `{other}`", {other}) == {"linked-folder-id"}


def test_a_committed_folder_the_task_does_not_link_is_mechanical() -> None:
    found = lint_files(task(), "r", frozenset({SPEC}))
    assert [(f.rule, f.remedy) for f in found] == [("folder-unlinked", Remedy.MECHANICAL)]


def test_ids_with_dots_link_cleanly() -> None:
    path = "docs/tasks/s-1.12/spec.md"
    assert {f.rule for f in lint_files(task(f"`{path}`", "s-1.12"), "r", frozenset({path}))} == set()


@pytest.mark.parametrize("name", ["run.log", "evidence.md", "evidence/out.txt"])
def test_evidence_logs_are_not_committed(name: str) -> None:
    tracked = {SPEC, f"docs/tasks/t-1/{name}"}
    assert rules(f"`{SPEC}`", tracked) == {"evidence-committed"}


def test_an_orphan_folder_with_no_task_is_reported() -> None:
    found = lint_orphans("r", frozenset({SPEC, HISTORY, "docs/tasks/t-2/spec.md"}), {"t-1"})
    assert [(f.task, f.rule) for f in found] == [("t-2", "orphan-task-folder")]
    assert found[0].repo == "r"
    assert found[0].fix


def test_no_orphan_when_every_folder_has_a_task() -> None:
    assert lint_orphans("r", frozenset({SPEC}), {"t-1", "t-9"}) == []


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=n", *args], cwd=root, check=True, capture_output=True)


def test_tracked_files_reads_the_default_branch_not_the_working_tree(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "docs/tasks/t-1").mkdir(parents=True)
    (tmp_path / SPEC).write_text("spec")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "x")
    (tmp_path / "docs/tasks/t-1/draft.md").write_text("uncommitted")
    assert tracked_files(tmp_path) == frozenset({SPEC})


def test_tracked_files_is_empty_outside_a_repository(tmp_path: Path) -> None:
    assert tracked_files(tmp_path) == frozenset()


class FakeBd:
    def __init__(self, issues: list[dict[str, object]]) -> None:
        self.issues = issues

    def __call__(self, args: Sequence[str], cwd: Path) -> str:
        if args[0] == "show":
            return json.dumps([i for i in self.issues if i["id"] == args[1]])
        return json.dumps(self.issues)


def issue(description: str, task_id: str = "t-1", status: str = "open") -> dict[str, object]:
    return {"id": task_id, "title": "T", "description": description, "labels": [], "status": status}


def test_scan_reports_untracked_links_and_orphans(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".beads").mkdir()
    body = f"## Why\nw\n\n`{SPEC}`\n"
    runner = FakeBd([issue(body), issue("## Why\nw\n", "t-3", "closed")])
    tracked = frozenset({"docs/tasks/t-2/spec.md", "docs/tasks/t-3/spec.md"})
    code = main(["lint", "scan", "--json"], runner=runner, cwd=tmp_path, workspaces=tmp_path, tracked=lambda _: tracked)
    rows = json.loads(capsys.readouterr().out)
    assert code == 1
    assert ("t-1", "linked-file-untracked") in {(r["task"], r["rule"]) for r in rows}
    assert ("t-2", "orphan-task-folder") in {(r["task"], r["rule"]) for r in rows}
    assert "t-3" not in {r["task"] for r in rows if r["rule"] == "orphan-task-folder"}


def test_lint_one_checks_the_linked_files_but_not_orphans(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".beads").mkdir()
    runner = FakeBd([issue(f"## Why\nw\n\n`{SPEC}`\n")])
    main(
        ["lint", "one", "t-1", "--json"],
        runner=runner,
        cwd=tmp_path,
        workspaces=tmp_path,
        tracked=lambda _: frozenset({"docs/tasks/t-2/x.md"}),
    )
    rules_found = {r["rule"] for r in json.loads(capsys.readouterr().out)}
    assert "linked-file-untracked" in rules_found
    assert "orphan-task-folder" not in rules_found
