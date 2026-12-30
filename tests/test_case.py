"""A case restores to the same commit and environment every time, and a slot that differs is refused, not quietly used."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.case import DriftError, capture, load, restore

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
OK = (0, "")


def _git(repo: Path, *args: str) -> str:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, text=True, env=env).stdout.strip()


def _commit(repo: Path, lock: str) -> str:
    (repo / "uv.lock").write_text(lock, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", lock)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "justfile").write_text("bootstrap:\n  true\n", encoding="utf-8")
    _commit(path, "v1")
    return path


def test_capture_pins_the_commit_and_the_same_inputs_give_the_same_id(repo: Path, tmp_path: Path) -> None:
    first = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    _commit(repo, "v2")  # main moves on; the case does not
    again = capture(repo, first.base, "fix the bug", root=tmp_path / "cases")
    assert again == first
    assert load(first.id, root=tmp_path / "cases") == first
    assert capture(repo, first.base, "another task", root=tmp_path / "cases").id != first.id


def test_restore_twice_starts_from_the_same_commit_and_bootstraps_once(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    _commit(repo, "v2")  # the repo moves on between trials
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], _cwd: Path) -> tuple[int, str]:
        calls.append(argv)
        return OK

    seen = []
    for _ in range(2):
        lease, trial = restore(repo, case, label="trial", root=tmp_path / "cases", run=run)
        seen.append((_git(lease.path, "rev-parse", "HEAD"), trial))
        (lease.path / "scratch.txt").write_text("x", encoding="utf-8")  # a run leaves output behind
        lease.release()
    assert [head for head, _ in seen] == [case.base, case.base]
    assert [t.number for _, t in seen] == [1, 2]
    assert [t.bootstrapped for _, t in seen] == [True, False]
    assert len(calls) == 1


def test_a_trial_cannot_reach_other_trials_or_later_commits(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    later = _commit(repo, "v2")  # the real solution lands after the case
    _git(repo, "branch", "solution", later)
    first, _ = restore(repo, case, label="a", root=tmp_path / "cases", run=lambda *_: OK)
    (first.path / "x.txt").write_text("x", encoding="utf-8")
    _git(first.path, "add", ".")
    _git(first.path, "commit", "-qm", "trial a work")
    _git(first.path, "branch", "trial-a")
    first.release()
    second, _ = restore(repo, case, label="b", root=tmp_path / "cases", run=lambda *_: OK)
    try:
        assert _git(second.path, "for-each-ref") == ""
        assert _git(second.path, "rev-list", "--all") == case.base
        assert not (second.path / "x.txt").exists()
        assert subprocess.run(("git", "cat-file", "-e", later), cwd=second.path, check=False).returncode != 0
    finally:
        second.release()


def test_restore_refuses_a_case_whose_environment_inputs_changed(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    drifted = type(case)(case.id, case.base, case.task, "0" * 64, case.inputs)
    with pytest.raises(DriftError):
        restore(repo, drifted, label="trial", root=tmp_path / "cases", run=lambda *_: OK)
    lease, _ = restore(repo, case, label="trial", root=tmp_path / "cases", run=lambda *_: OK)  # the lease was released
    lease.release()


def test_the_same_case_runs_twice_from_the_same_start_and_both_results_are_recorded(repo: Path, tmp_path: Path) -> None:
    from any_pipeline import MemoryJournal  # noqa: PLC0415
    from any_workflow import compile_plan, load  # noqa: PLC0415

    from yosefactory.case import CasePool, next_number, run_id, save_result  # noqa: PLC0415
    from yosefactory.runner import Context, Outcome, run_plan  # noqa: PLC0415

    plan = compile_plan(load("schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - id: work\n    kind: agent\n    prompt: p.md\n"))
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    _commit(repo, "v2")  # main moves on
    starts: list[tuple[str, str, str]] = []

    def fake_agent(_node: object, ctx: Context) -> Outcome:  # records what it was given, then leaves output behind
        starts.append((ctx.task, _git(ctx.slot, "rev-parse", "HEAD"), ctx.run))
        (ctx.slot / "out.txt").write_text(f"attempt by {ctx.run}", encoding="utf-8")
        return Outcome(ok=True, output="done")

    journal = MemoryJournal()
    results = []
    for _ in range(2):
        number = next_number(root, case)
        rid = run_id(case, number)
        pool = CasePool(repo, case, root=root, number=number, run=lambda *_: OK)
        result = asyncio.run(
            run_plan(
                plan,
                task=case.task,
                run_id=rid,
                pool=pool,
                base=case.base,
                journal=journal,
                guard=lambda: None,
                executors={"prompt": fake_agent},
            )
        )
        results.append(save_result(root, case, number, {"state": result.state, "run_id": rid}))
    assert [s[:2] for s in starts] == [("fix the bug", case.base)] * 2
    assert len({s[2] for s in starts}) == 2  # each trial has its own run id
    assert [json.loads(p.read_text(encoding="utf-8"))["state"] for p in results] == ["done", "done"]
    assert sorted(p.name for p in (root / case.id / "trials").glob("*")) == [
        "001.json",
        "001.reserve",
        "001.result.json",
        "002.json",
        "002.reserve",
        "002.result.json",
    ]


def test_restore_can_rerun_an_explicit_trial_without_allocating_another(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    for _ in range(2):
        lease, trial = restore(repo, case, label="rerun", root=root, number=7, run=lambda *_: OK)
        lease.release()
        assert trial.number == 7
    lease, trial = restore(repo, case, label="next", root=root, run=lambda *_: OK)
    lease.release()
    assert trial.number == 8
