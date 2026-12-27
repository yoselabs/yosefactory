"""The runner against fake executors: order, retry, stop on the same failure, resume, final nodes, a fenced writer."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import any_fence
import pytest
from any_pipeline import Journal, MemoryJournal
from any_workflow import Plan, compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory.runner import Context, Outcome, UnsupportedError, run_plan
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

    from yosefactory.runner import Executor, RunResult

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
WORKFLOW = """\
schema: factory.workflow/2
name: default
version: 1
nodes:
  - id: plan
    kind: agent
    prompt: p.md
  - id: implement
    kind: agent
    prompt: i.md
    depends_on: [plan]
  - id: checks
    kind: gate
    exec: shell
    argv: [just, check]
    depends_on: [implement]
    retry: {max: 2, goto: implement}
  - id: reflect
    kind: agent
    prompt: r.md
    final: true
"""


def _pool(tmp_path: Path) -> Pool:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    return pool


class Fakes:
    """Executors that count their calls; ``reds`` is how many times the gate fails before it passes."""

    def __init__(self, reds: int = 0, *, same_red: bool = False, die_at: str = "") -> None:
        self.calls: list[tuple[str, int, str]] = []
        self.reds = reds
        self.same_red = same_red
        self.die_at = die_at

    def prompt(self, node: Node, ctx: Context) -> Outcome:
        self.calls.append((node.id, ctx.attempt, ctx.feedback))
        if node.id == self.die_at:
            message = "killed"
            raise RuntimeError(message)
        return Outcome(ok=True, output=f"{node.id}#{ctx.attempt} {ctx.feedback}".strip())

    def shell(self, node: Node, ctx: Context) -> Outcome:
        self.calls.append((node.id, ctx.attempt, ctx.feedback))
        if self.reds > 0:
            self.reds -= 1
            return Outcome(ok=False, output="red" if self.same_red else f"red {ctx.attempt}")
        return Outcome(ok=True, output="green")

    def executors(self) -> dict[str, Executor]:
        return {"prompt": self.prompt, "shell": self.shell}


def _plan() -> Plan:
    return compile_plan(load(WORKFLOW))


async def _run(tmp_path: Path, fakes: Fakes, journal: Journal | None = None, run_id: str = "run-1", pool: Pool | None = None) -> RunResult:
    return await run_plan(
        _plan(),
        task="t1",
        run_id=run_id,
        pool=pool or _pool(tmp_path),
        base="HEAD",
        journal=journal or MemoryJournal(),
        guard=lambda: None,
        executors=fakes.executors(),
    )


async def test_a_green_run_goes_in_order_and_releases_its_slot(tmp_path: Path) -> None:
    pool = _pool(tmp_path)
    fakes = Fakes()
    result = await _run(tmp_path, fakes, pool=pool)
    assert result.state == "done"
    assert [c[0] for c in fakes.calls] == ["plan", "implement", "checks", "reflect"]
    assert pool.status()[0].state == "free"


async def test_a_red_gate_sends_the_run_back_with_the_failure_and_then_passes(tmp_path: Path) -> None:
    fakes = Fakes(reds=1)
    result = await _run(tmp_path, fakes)
    assert result.state == "done"
    assert [c[0] for c in fakes.calls] == ["plan", "implement", "checks", "implement", "checks", "reflect"]
    assert fakes.calls[3] == ("implement", 2, "red 1")  # the retry got the failure report


async def test_no_retries_left_fails_but_the_final_node_still_runs(tmp_path: Path) -> None:
    fakes = Fakes(reds=9)
    result = await _run(tmp_path, fakes)
    assert (result.state, result.failed_node) == ("failed", "checks")
    assert fakes.calls[-1][0] == "reflect"


async def test_the_same_failure_twice_in_a_row_stops_the_run_as_stuck(tmp_path: Path) -> None:
    fakes = Fakes(reds=9, same_red=True)
    result = await _run(tmp_path, fakes)
    assert result.state == "stuck"


async def test_a_killed_run_resumes_without_redoing_finished_nodes(tmp_path: Path) -> None:
    journal = SqliteJournal(tmp_path / "j.sqlite")
    pool = _pool(tmp_path)
    first = Fakes(die_at="implement")
    with pytest.raises(RuntimeError, match="killed"):
        await _run(tmp_path, first, journal, pool=pool)
    assert [c[0] for c in first.calls] == ["plan", "implement"]
    second = Fakes()
    result = await _run(tmp_path, second, SqliteJournal(tmp_path / "j.sqlite"), pool=pool)
    assert result.state == "done"
    assert [c[0] for c in second.calls] == ["implement", "checks", "reflect"]  # plan was read back, not run


async def test_a_fenced_writer_stops_without_journaling(tmp_path: Path) -> None:
    path = tmp_path / "j.sqlite"
    fence = any_fence.connect(str(path))
    old = fence.take("run-1", "a")
    fence.take("run-1", "b")
    with pytest.raises(any_fence.FencedError):
        await run_plan(
            _plan(),
            task="t1",
            run_id="run-1",
            pool=_pool(tmp_path),
            base="HEAD",
            journal=SqliteJournal(path),
            guard=lambda: fence.check(old),
            executors=Fakes().executors(),
        )
    assert await SqliteJournal(path).read("run-1") == ()


async def test_a_plan_the_runner_cannot_run_is_refused_before_anything_starts(tmp_path: Path) -> None:
    text = WORKFLOW.replace("    prompt: i.md\n    depends_on: [plan]", "    prompt: i.md\n    depends_on: [plan]\n    when: plan.ok")
    fakes = Fakes()
    with pytest.raises(UnsupportedError):
        await run_plan(
            compile_plan(load(text)),
            task="t",
            run_id="r",
            pool=_pool(tmp_path),
            base="HEAD",
            journal=MemoryJournal(),
            guard=lambda: None,
            executors=fakes.executors(),
        )
    assert fakes.calls == []
