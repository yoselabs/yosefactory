from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from any_slot import Config, Pool
from any_slot.fakes import Script

from yosefactory.feature.building import given_slot
from yosefactory.feature.building.runner_builder import MAX_LAUNCHES, RunnerBuilder, Wiring, run_argv, task_text
from yosefactory.feature.gitrun import git
from yosefactory.feature.ports import Item
from yosefactory.loop.procs import Result, Seen

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

FEATURE = "F-20261231-0001"
ITEM = Item(f"{FEATURE}/T1", "badge", "A1: a badge", "write the badge", (), ())


TOOLS = str(Path(shutil.which("git") or "/usr/bin/git").parent)


@dataclass
class FakeProcs:
    repo: Path
    script: list[Result | None] = field(default_factory=list)
    launches: list[tuple[str, int, tuple[str, ...]]] = field(default_factory=list)
    pending: dict[str, int] = field(default_factory=dict)
    back_to: str = ""
    held_by: str = ""

    def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None:
        self.launches.append((run_id, launch, tuple(argv)))

    def spawn(self, run_id: str) -> None:
        slot = Path((self.repo / given_slot.FOLDER / run_id).read_text(encoding="utf-8"))
        (slot / "badge.txt").write_text("b\n", encoding="utf-8")
        git(slot, "add", "-A")
        if git(slot, "status", "--porcelain").stdout.strip():
            git(slot, "commit", "-q", "-m", "work")
        if self.back_to:
            git(self.repo, "branch", "-f", f"yose/{run_id}", git(slot, "rev-parse", "HEAD").stdout.strip())
            git(slot, "reset", "-q", "--hard", self.back_to)
        self.pending[run_id] = self.launches[-1][1]

    def seen(self, run_id: str, launch: int) -> Seen:
        result = self.script.pop(0) if self.script else Result("done")
        return Seen(alive=bool(self.held_by), result=result, held_by=self.held_by)


def _scene(
    tmp_path: Path, answered: Callable[[str], bool] = lambda _run: False
) -> tuple[Path, Pool, FakeProcs, RunnerBuilder, list[float]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text(".venv/\n.yose/\n", encoding="utf-8")
    (repo / "README").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    pool = Pool(
        repo,
        Script(),
        {"PATH": TOOLS, "HOME": str(tmp_path)},
        Config(root=tmp_path / "slots", state=tmp_path / "state", min_free_gb=0.0),
    )
    procs = FakeProcs(repo)
    now = [1000.0]
    wiring = Wiring(tmp_path / "runs.json", repo, repo / "workflows" / "subtask.yaml", FEATURE, lambda: now[0], answered=answered)
    return repo, pool, procs, RunnerBuilder(wiring, pool, procs), now


def test_a_finished_run_becomes_a_submission_on_a_ref_and_frees_its_slot(tmp_path: Path) -> None:
    repo, pool, procs, builder, _ = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert builder.start(ITEM, base, []).state == "running"
    assert "--run-id" in procs.launches[0][2]
    assert "subtask.yaml" in " ".join(procs.launches[0][2])
    [run] = builder.runs(ITEM.key)
    assert run.state == "built"
    assert git(repo, "rev-parse", f"refs/yose/submit/{FEATURE}/T1/1").stdout.strip() == run.head
    assert pool.acquire("next", base).path.exists()


def test_a_built_run_is_submitted_at_the_tip_of_its_branch_whatever_slot_it_is_read_from(tmp_path: Path) -> None:
    repo, _pool, procs, builder, _ = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.back_to = base
    builder.start(ITEM, base, [])
    [run] = builder.runs(ITEM.key)
    assert run.head != base
    assert run.head == git(repo, "rev-parse", f"yose/{FEATURE}-T1-1").stdout.strip()
    assert git(repo, "rev-parse", f"refs/yose/submit/{FEATURE}/T1/1").stdout.strip() == run.head


def test_a_failed_run_is_saved_to_a_branch_and_the_slot_is_free_for_the_next(tmp_path: Path) -> None:
    repo, pool, procs, builder, _ = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.script = [Result("failed", failed_node="checks", detail="red gate")]
    builder.start(ITEM, base, [])
    [run] = builder.runs(ITEM.key)
    assert run.state == "failed"
    assert "red gate" in run.report_ref
    assert pool.acquire("again", base).path.exists()


def test_a_waiting_run_pauses_its_slot_and_resumes_at_the_wake_time(tmp_path: Path) -> None:
    repo, _pool, procs, builder, now = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.script = [Result("waiting", wake_at=2000.0, waiting_on="quota")]
    builder.start(ITEM, base, [])
    assert builder.running() == 0
    assert [r.state for r in builder.runs(ITEM.key)] == ["running"]
    assert len(procs.launches) == 1
    now[0] = 2500.0
    builder.runs(ITEM.key)
    assert [launch for _, launch, _ in procs.launches] == [1, 2]
    [run] = builder.runs(ITEM.key)
    assert run.state == "built"


def test_a_run_waiting_for_the_owner_resumes_when_the_owner_has_answered(tmp_path: Path) -> None:
    answered = [False]
    repo, _pool, procs, builder, _ = _scene(tmp_path, lambda _run: answered[0])
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.script = [Result("waiting", wake_at=999999.0, waiting_on="owner")]
    builder.start(ITEM, base, [])
    builder.runs(ITEM.key)
    assert len(procs.launches) == 1
    answered[0] = True
    builder.runs(ITEM.key)
    assert [launch for _, launch, _ in procs.launches] == [1, 2]


def test_a_woken_run_waits_while_its_branch_is_checked_out_in_another_slot(tmp_path: Path) -> None:
    repo, _pool, procs, builder, now = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.script = [Result("waiting", wake_at=1500.0, waiting_on="quota")]
    builder.start(ITEM, base, [])
    branch = f"yose/{FEATURE}-T1-1"
    git(repo, "branch", branch, base)
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", str(other), branch)
    now[0] = 2000.0
    [run] = builder.runs(ITEM.key)
    assert run.state == "running"
    assert len(procs.launches) == 1
    now[0] = 2100.0
    builder.runs(ITEM.key)
    assert len(procs.launches) == 1
    now[0] = 2200.0
    builder.runs(ITEM.key)
    assert [launch for _, launch, _ in procs.launches] == [1, 2]
    assert git(other, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "HEAD"


def test_a_run_that_dies_without_a_result_is_resumed_then_given_up(tmp_path: Path) -> None:
    repo, _pool, procs, builder, _ = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.script = [None] * 10
    builder.start(ITEM, base, [])
    for _ in range(MAX_LAUNCHES + 1):
        builder.runs(ITEM.key)
    [run] = builder.runs(ITEM.key)
    assert run.state == "failed"
    assert len(procs.launches) == MAX_LAUNCHES


def test_the_task_text_carries_the_brief_acceptance_and_earlier_reports(tmp_path: Path) -> None:
    text = task_text(ITEM, ["red gate on checks"])
    assert "write the badge" in text
    assert "A1: a badge" in text
    assert "red gate on checks" in text
    argv = run_argv(Wiring(tmp_path / "r.json", tmp_path, tmp_path / "w.yaml", FEATURE), "run-1", "abc", "do it")
    assert argv[argv.index("--base") + 1] == "abc"
    assert argv[argv.index("--budget-usd") + 1] == "8"
