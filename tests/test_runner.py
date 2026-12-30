"""The runner against fake executors: order, retry, stop on the same failure, resume, final nodes, a fenced writer."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, override

import any_fence
import pytest
from any_pipeline import Journal, MemoryJournal
from any_workflow import Plan, compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory import verify as verify_module
from yosefactory.executors import shell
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


def _fresh(tmp_path: Path) -> Path:
    """A second, separate directory for a second pool in one test."""
    other = tmp_path / "second"
    other.mkdir()
    return other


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


async def test_a_launch_that_reached_its_money_cap_is_not_tried_again(tmp_path: Path) -> None:
    fakes = Fakes()

    def capped(node: Node, ctx: Context) -> Outcome:
        fakes.calls.append((node.id, ctx.attempt, ctx.feedback))
        return Outcome(ok=False, output=f"budget: the cap of this launch was reached, try {ctx.attempt}")

    fakes.shell = capped  # type: ignore[method-assign]
    result = await _run(tmp_path, fakes)
    assert (result.state, result.failed_node) == ("failed", "checks")
    assert [c[0] for c in fakes.calls].count("checks") == 1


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


class Steady(Fakes):
    """An agent that answers the same every time, so only the attempt number tells two attempts apart."""

    @override
    def prompt(self, node: Node, ctx: Context) -> Outcome:
        self.calls.append((node.id, ctx.attempt, ctx.feedback))
        return Outcome(ok=True, output=node.id)


class Crashing(Steady):
    """The gate dies on its ``die_on``-th call, like a killed process."""

    def __init__(self, die_on: int, reds: int) -> None:
        super().__init__(reds=reds, same_red=True)
        self.die_on, self.gate_calls = die_on, 0

    @override
    def shell(self, node: Node, ctx: Context) -> Outcome:
        self.gate_calls += 1
        if self.gate_calls == self.die_on:
            message = "killed"
            raise RuntimeError(message)
        return super().shell(node, ctx)


async def test_attempts_two_and_three_of_a_node_are_journaled_apart_so_a_resume_runs_the_missing_one(tmp_path: Path) -> None:
    text = WORKFLOW.replace("retry: {max: 2, goto: implement}", "retry: {max: 3, goto: implement, stop_if_same: false}")
    path, pool = tmp_path / "j.sqlite", _pool(tmp_path)

    async def go(fakes: Fakes) -> RunResult:
        return await run_plan(
            compile_plan(load(text)),
            task="t1",
            run_id="run-1",
            pool=pool,
            base="HEAD",
            journal=SqliteJournal(path),
            guard=lambda: None,
            executors=fakes.executors(),
        )

    with pytest.raises(RuntimeError, match="killed"):
        await go(Crashing(die_on=3, reds=2))  # attempts 1 and 2 red with the same text, the third is cut
    second = Steady()
    result = await go(second)
    assert result.state == "done"
    assert [c[0] for c in second.calls if c[0] == "checks"] == ["checks"]  # the third attempt ran; it was not read back as the second


async def test_a_retry_does_not_carry_the_outputs_of_the_nodes_it_goes_back_over(tmp_path: Path) -> None:
    seen: list[tuple[str, int, tuple[str, ...]]] = []

    class Seeing(Fakes):
        @override
        def prompt(self, node: Node, ctx: Context) -> Outcome:
            seen.append((node.id, ctx.attempt, tuple(ctx.outputs)))
            return super().prompt(node, ctx)

    result = await _run(tmp_path, Seeing(reds=1))
    assert result.state == "done"
    assert ("implement", 2, ("plan",)) in seen  # not ("plan", "implement"): the first implement output is stale now


async def test_the_failed_node_is_the_one_that_stopped_the_run_and_empty_when_a_retry_recovered(tmp_path: Path) -> None:
    recovered = await _run(tmp_path, Fakes(reds=1))
    assert (recovered.state, recovered.failed_node) == ("done", "")
    stopped = await _run(tmp_path, Fakes(reds=9), run_id="run-2", pool=_pool(_fresh(tmp_path)))
    assert (stopped.state, stopped.failed_node) == ("failed", "checks")


async def test_a_node_that_must_wait_stops_the_run_unjournaled_and_runs_on_resume(tmp_path: Path) -> None:
    pool, journal, fakes = _pool(tmp_path), MemoryJournal(), Fakes()
    waits = [4e9]

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "implement" and waits:
            return Outcome(ok=False, output="waiting for quota", wait_until=waits.pop())
        return fakes.prompt(node, ctx)

    async def go() -> RunResult:
        return await run_plan(
            _plan(),
            task="t1",
            run_id="run-1",
            pool=pool,
            base="HEAD",
            journal=journal,
            guard=lambda: None,
            executors={"prompt": prompt, "shell": fakes.shell},
        )

    first = await go()
    assert (first.state, first.failed_node, first.wake_at) == ("waiting", "implement", 4e9)
    assert [c[0] for c in fakes.calls] == ["plan"]  # the final node waits too: the run is not over
    assert pool.status()[0].state == "free"
    second = await go()
    assert second.state == "done"
    assert [c[:2] for c in fakes.calls] == [("plan", 1), ("implement", 1), ("checks", 1), ("reflect", 1)]  # no attempt was spent


@pytest.mark.parametrize("resume", [False, True])
async def test_an_agent_commit_cannot_replace_the_runs_trusted_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
    (repo / "justfile").write_text("check:\n    exit 1\n", encoding="utf-8")

    def original_gate() -> str:
        subprocess.run((*git, "add", "justfile"), cwd=repo, check=True)
        subprocess.run((*git, "commit", "-qm", "original gate"), cwd=repo, check=True)
        return subprocess.check_output((*git, "rev-parse", "HEAD"), cwd=repo, text=True).strip()

    base = original_gate()
    journal = MemoryJournal()
    seen: list[str] = []

    def prompt(node: Node, ctx: Context) -> Outcome:
        seen.append(ctx.base)
        if node.id == "implement" and (ctx.slot / "justfile").read_text(encoding="utf-8") != "check:\n    true\n":
            (ctx.slot / "justfile").write_text("check:\n    true\n", encoding="utf-8")
            subprocess.run((*git, "add", "justfile"), cwd=ctx.slot, check=True)
            subprocess.run((*git, "commit", "-qm", "rewritten gate"), cwd=ctx.slot, check=True)
        return Outcome(ok=True, output="done")

    def gate(node: Node, ctx: Context) -> Outcome:
        if resume:
            message = "killed before gate"
            raise RuntimeError(message)
        return shell(node, ctx)

    def spawn(*args: object, **kwargs: object) -> None:
        pytest.fail("the rewritten gate must never be spawned")

    monkeypatch.setattr(verify_module.proc, "run", spawn)

    async def go() -> RunResult:
        return await run_plan(
            _plan(),
            task="t",
            run_id="run-1",
            pool=pool,
            base="HEAD",
            journal=journal,
            guard=lambda: None,
            executors={"prompt": prompt, "shell": gate},
        )

    if resume:
        with pytest.raises(RuntimeError, match="killed before gate"):
            await go()
        resume = False
    result = await go()
    assert result.state in {"failed", "stuck"}
    assert result.failed_node == "checks"
    assert not any(ok for node, _, ok in result.ran if node == "checks")
    assert "justfile" in result.failure
    assert set(seen) == {base}
