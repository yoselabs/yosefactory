"""A case restores to the same commit and environment every time, and a slot that differs is refused, not quietly used."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.case import CasePool, DriftError, capture, load, restore, save_result
from yosefactory.slots import SlotReusedError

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
        assert _git(lease.path, "status", "--porcelain") == ""
        assert (lease.path / "uv.lock").read_text(encoding="utf-8") == "v1"
        assert not (lease.path / "scratch.txt").exists()
        _commit(lease.path, "trial work")
        (lease.path / "scratch.txt").write_text("x", encoding="utf-8")  # a run leaves output behind
        save_result(tmp_path / "cases", case, trial.number, {"state": "done"})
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


def test_dead_trials_keep_all_work_without_using_up_slots(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    commits = []
    for number in range(1, 8):
        lease, _ = restore(repo, case, label="dead", root=root, run=lambda *_: OK)
        with lease:
            assert _git(lease.path, "rev-parse", "HEAD") == case.base
            assert _git(lease.path, "status", "--porcelain") == ""
            assert _git(lease.path, "for-each-ref") == ""
            for commit in commits:
                found = subprocess.run(("git", "cat-file", "-e", commit), cwd=lease.path, check=False, capture_output=True)
                assert found.returncode != 0
            (lease.path / "committed.txt").write_text(str(number), encoding="utf-8")
            _git(lease.path, "add", ".")
            _git(lease.path, "commit", "-qm", "work")
            commits.append(_git(lease.path, "rev-parse", "HEAD"))
            (lease.path / "uv.lock").write_text("changed", encoding="utf-8")
            (lease.path / "new.txt").write_text("untracked", encoding="utf-8")
    kept = sorted((root / case.id / "kept").glob("*/slot-1"))
    assert len(kept) == 6
    for path in kept:
        assert (path / "uv.lock").read_text(encoding="utf-8") == "changed"
        assert (path / "new.txt").read_text(encoding="utf-8") == "untracked"
        number = int((path / "committed.txt").read_text(encoding="utf-8"))
        assert _git(path, "rev-parse", "HEAD") == commits[number - 1]


def test_death_during_prepare_keeps_work_before_the_trial_record_exists(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)

    def dies(_argv: tuple[str, ...], path: Path) -> tuple[int, str]:
        (path / "precious.txt").write_text("prepare work", encoding="utf-8")
        message = "died during prepare"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="died during prepare"):
        restore(repo, case, label="dead", root=root, run=dies)
    assert not (root / case.id / "trials" / "001.json").exists()
    with restore(repo, case, label="next", root=root, run=lambda *_: OK)[0] as lease:
        assert not (lease.path / "precious.txt").exists()
    kept = next((root / case.id / "kept").glob("*/slot-1"))
    assert (kept / "precious.txt").read_text(encoding="utf-8") == "prepare work"


def test_resume_keeps_own_work_but_refuses_a_reused_checkout(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    pool = CasePool(repo, case, root=root, number=1, run=lambda *_: OK)
    with pool.acquire(case.base, label="first") as lease:
        (lease.path / "own.txt").write_text("mine", encoding="utf-8")
        name = lease.name
    with pool.reacquire(name, label="resume") as resumed:
        assert (resumed.path / "own.txt").read_text(encoding="utf-8") == "mine"
    with restore(repo, case, label="next", root=root, run=lambda *_: OK)[0]:
        pass
    with pytest.raises(SlotReusedError, match="cannot resume"):
        pool.reacquire(name, label="resume")
    with restore(repo, case, label="after refusal", root=root, run=lambda *_: OK)[0] as lease:
        assert lease.name == name


def test_rerun_invalidates_the_previous_result_before_prepare(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    with restore(repo, case, label="first", root=root, number=7, run=lambda *_: OK)[0]:
        pass
    result = save_result(root, case, 7, {"state": "done"})
    (root / case.id / "slots" / "slot-1.ready").unlink()

    def dies(_argv: tuple[str, ...], path: Path) -> tuple[int, str]:
        assert not result.exists()
        (path / "rerun.txt").write_text("unsaved rerun", encoding="utf-8")
        message = "rerun died during prepare"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="rerun died during prepare"):
        restore(repo, case, label="rerun", root=root, number=7, run=dies)
    assert not result.exists()
    assert result.with_suffix(".previous").read_text(encoding="utf-8")
    with restore(repo, case, label="next", root=root, run=lambda *_: OK)[0]:
        pass
    kept = next((root / case.id / "kept").glob("*/slot-1"))
    assert (kept / "rerun.txt").read_text(encoding="utf-8") == "unsaved rerun"


def test_unsaved_rerun_of_the_same_number_retains_each_attempt(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    for attempt in range(3):
        with restore(repo, case, label="rerun", root=root, number=7, run=lambda *_: OK)[0] as lease:
            assert not (lease.path / "attempt.txt").exists()
            (lease.path / "attempt.txt").write_text(str(attempt), encoding="utf-8")
    kept = (root / case.id / "kept").glob("*/slot-1")
    assert sorted((path / "attempt.txt").read_text(encoding="utf-8") for path in kept) == ["0", "1"]


def test_unrecorded_legacy_checkout_is_preserved_and_cannot_be_resumed(repo: Path, tmp_path: Path) -> None:
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    with restore(repo, case, label="legacy", root=root, run=lambda *_: OK)[0] as lease:
        name = lease.name
        (lease.path / "legacy.txt").write_text("keep", encoding="utf-8")
        (lease.path.parent / f"{name}.trial").unlink()
    pool = CasePool(repo, case, root=root, number=1)
    with pytest.raises(SlotReusedError, match="unknown"):
        pool.reacquire(name, label="resume")
    with restore(repo, case, label="next", root=root, run=lambda *_: OK)[0] as lease:
        assert not (lease.path / "legacy.txt").exists()
    kept = next((root / case.id / "kept").glob("*/slot-1"))
    assert (kept / "legacy.txt").read_text(encoding="utf-8") == "keep"
