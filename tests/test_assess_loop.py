"""Assessment of the run loop: each test states what should hold and fails on the code as merged (see the finding in its docstring)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import time
from typing import TYPE_CHECKING

import pytest
from any_pipeline import MemoryJournal
from any_workflow import compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory import runner
from yosefactory.executors import shell
from yosefactory.runner import Context, Outcome, run_plan
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from any_pipeline import Journal
    from any_workflow import Node

    from yosefactory.runner import Executor, RunResult

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
GIT_ENV = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
HEAD = "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
PLAN = "  - {id: plan, kind: agent, prompt: p.md}\n"
IMPLEMENT = "  - {id: implement, kind: agent, prompt: i.md, depends_on: [plan]}\n"
CHECKS = "  - {id: checks, kind: gate, exec: shell, argv: [just, check], depends_on: [implement], retry: {max: 2, goto: implement}}\n"
REFLECT = "  - {id: reflect, kind: agent, prompt: r.md, final: true}\n"
DEFAULT = HEAD + PLAN + IMPLEMENT + CHECKS + REFLECT
# edit -> review -> check, both gates send the run back to edit, each with two retries of its own
TWO_GATES = (
    HEAD
    + "  - {id: edit, kind: agent, prompt: e.md}\n"
    + "  - {id: review, kind: gate, exec: shell, argv: [r], depends_on: [edit], retry: {max: 2, goto: edit}}\n"
    + "  - {id: check, kind: gate, exec: shell, argv: [c], depends_on: [review], retry: {max: 2, goto: edit}}\n"
)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, env=GIT_ENV, capture_output=True, text=True).stdout.strip()


def _pool(tmp_path: Path, slots: int = 1) -> Pool:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    pool = Pool(repo, ENV)
    pool.ensure(slots, "HEAD")
    return pool


class Script:
    """One executor for every node: a node answers from its list in order (``""`` is ok, any other text a failure), then ok."""

    def __init__(self, **answers: list[str]) -> None:
        self.answers = answers
        self.seen: list[tuple[str, Context]] = []
        self.hook: Callable[[Node, Context], None] = lambda _node, _ctx: None

    def __call__(self, node: Node, ctx: Context) -> Outcome:
        self.seen.append((node.id, ctx))
        self.hook(node, ctx)
        left = self.answers.get(node.id, [])
        said = left.pop(0) if left else ""
        if said == "die":
            raise RuntimeError(said)
        if said == "silent":
            return Outcome(ok=False, output="")
        return Outcome(ok=not said, output=said or f"{node.id} ok")

    def ids(self) -> list[str]:
        return [name for name, _ in self.seen]

    def ctx(self, name: str, nth: int = -1) -> Context:
        return [ctx for seen, ctx in self.seen if seen == name][nth]


async def _run(
    text: str,
    pool: Pool,
    script: Executor,
    *,
    journal: Journal | None = None,
    task: str = "t1",
    run_id: str = "run-1",
    base: str = "HEAD",
    guard: Callable[[], None] = lambda: None,
) -> RunResult:
    return await run_plan(
        compile_plan(load(text)),
        task=task,
        run_id=run_id,
        pool=pool,
        base=base,
        journal=journal or MemoryJournal(),
        guard=guard,
        executors={"prompt": script, "shell": script},
    )


async def test_a_gate_that_passed_before_keeps_its_own_retries(tmp_path: Path) -> None:
    """L1: attempts count visits, so a gate re-visited (green) because a later gate went back has no retry left when it first fails."""
    script = Script(review=["", "", "review red"], check=["check red 1", "check red 2"])
    result = await _run(TWO_GATES, _pool(tmp_path), script)
    assert (result.state, result.failed_node) == ("done", "")  # review failed once and has max: 2


async def test_the_same_failure_with_a_pass_in_between_is_not_two_in_a_row(tmp_path: Path) -> None:
    """L7: last_failure is never cleared on a pass, so the same report after a green visit stops the run as stuck."""
    text = TWO_GATES.replace("retry: {max: 2, goto: edit}}\n  - {id: check", "retry: {max: 5, goto: edit}}\n  - {id: check")
    script = Script(review=["lint E1", "", "lint E1"], check=["check red"])
    result = await _run(text, _pool(tmp_path), script)
    assert result.state == "done"


@pytest.mark.parametrize("argv", ["[sleep, '5']", "[no-such-command-xyz]"])
async def test_a_command_that_times_out_or_is_missing_fails_its_node_and_final_nodes_still_run(tmp_path: Path, argv: str) -> None:
    """L2: an executor exception (timeout, missing binary) kills the whole run: no result, no journal entry, no final node."""
    text = (
        HEAD
        + f"  - {{id: work, kind: tool, exec: shell, argv: {argv}, timeout_s: 1}}\n"
        + "  - {id: tidy, kind: tool, exec: shell, argv: ['true'], final: true}\n"
    )
    result = await run_plan(
        compile_plan(load(text)),
        task="t",
        run_id="run-1",
        pool=_pool(tmp_path),
        base="HEAD",
        journal=MemoryJournal(),
        guard=lambda: None,
        executors={"shell": shell},
    )
    assert (result.state, result.failed_node) == ("failed", "work")
    assert ("tidy", 1, True) in result.ran


@pytest.mark.parametrize("change", ["task", "workflow"])
async def test_a_resume_with_another_task_or_workflow_does_not_start_over_in_the_used_slot(tmp_path: Path, change: str) -> None:
    """L3: nothing records what a run_id was started with; any difference misses every journal entry and silently re-runs it all."""
    journal, pool = SqliteJournal(tmp_path / "j.sqlite"), _pool(tmp_path)
    with pytest.raises(RuntimeError, match="die"):
        await _run(DEFAULT, pool, Script(implement=["die"]), journal=journal)
    second = Script()
    text, task = (DEFAULT, "another task") if change == "task" else (DEFAULT + "# a comment\n", "t1")
    with contextlib.suppress(Exception):  # refusing the mismatch is the expected behaviour
        await _run(text, pool, second, journal=journal, task=task)
    assert "plan" not in second.ids()  # plan already ran in this slot for this run_id; it must be read back or the run refused


async def test_running_a_failed_run_again_tries_the_node_that_failed(tmp_path: Path) -> None:
    """L4: the terminal failure is journaled and replayed: the same run_id answers failed forever and runs nothing."""
    journal, pool = MemoryJournal(), _pool(tmp_path)
    text = DEFAULT.replace(", retry: {max: 2, goto: implement}", "")
    first = await _run(text, pool, Script(checks=["network down"]), journal=journal)
    assert first.state == "failed"
    second = Script()
    result = await _run(text, pool, second, journal=journal)
    assert "checks" in second.ids()
    assert result.state == "done"
    assert second.ids() == ["checks", "reflect"]  # reflection now sees the recovered check output
    third = Script()
    assert (await _run(text, pool, third, journal=journal)).state == "done"
    assert third.ids() == []


async def test_a_resumed_run_does_not_work_on_a_slot_another_run_has_reset(tmp_path: Path) -> None:
    """L3/L5: a died run that left its slot clean frees it; another run resets it, and the resume trusts the journal on that tree."""
    journal, pool = MemoryJournal(), _pool(tmp_path)
    heads: dict[str, str] = {}

    def commit_then_die(node: Node, ctx: Context) -> None:
        if node.id == "plan":
            _git(ctx.slot, "commit", "-q", "--allow-empty", "-m", "the plan node's work")
            heads["left"] = _git(ctx.slot, "rev-parse", "HEAD")

    first = Script(implement=["die"])
    first.hook = commit_then_die
    with pytest.raises(RuntimeError, match="die"):
        await _run(DEFAULT, pool, first, journal=journal, base="main")
    await _run(DEFAULT, pool, Script(), journal=journal, run_id="run-2", base="main")  # takes the free clean slot and resets it

    def look(node: Node, ctx: Context) -> None:
        heads.setdefault("resumed", _git(ctx.slot, "rev-parse", "HEAD"))

    second = Script()
    second.hook = look
    with contextlib.suppress(Exception):  # refusing is fine; going on without the plan node's work is not
        await _run(DEFAULT, pool, second, journal=journal, base="main")
    assert heads.get("resumed", heads["left"]) == heads["left"]
    assert "plan" in second.ids() or "resumed" not in heads  # plan was read back as done although its work is gone


@pytest.mark.parametrize("retry_final", [False, True])
async def test_a_final_node_is_told_what_failed(tmp_path: Path, retry_final: bool) -> None:
    """L6: a final node gets neither the failed node's report nor that the run failed: outputs hold ok nodes only, feedback is empty."""
    text = (
        DEFAULT.replace(REFLECT, REFLECT.replace("final: true", "final: true, depends_on: [implement], retry: {max: 1, goto: implement}"))
        if retry_final
        else DEFAULT
    )
    script = Script(checks=["boom 1", "boom 2", "boom 3"], reflect=["reflect broke"] if retry_final else [])
    result = await _run(text, _pool(tmp_path), script)
    assert result.state == "failed"
    ctx = script.ctx("reflect")
    assert "checks" in ctx.feedback
    assert "boom 3" in ctx.feedback
    if retry_final:
        assert script.ids().count("reflect") == 2
        assert "reflect broke" in ctx.feedback


async def test_a_failed_result_carries_the_failure_report(tmp_path: Path) -> None:
    """L10: RunResult (and so ``yose run``'s answer) names the failed node but drops its report: the caller cannot see why."""
    result = await _run(DEFAULT, _pool(tmp_path), Script(checks=["boom 1", "boom 2", "boom 3"]))
    assert result.failed_node == "checks"
    assert "boom 3" in repr(result)


async def test_a_final_node_retry_keeps_the_outputs_of_nodes_that_will_not_run_again(tmp_path: Path) -> None:
    """L6/L8: a final node that goes back after a failure prunes the outputs of nodes the failed run then skips, so they are lost."""
    text = HEAD + PLAN + IMPLEMENT + CHECKS.replace(", retry: {max: 2, goto: implement}", "")
    text += "  - {id: reflect, kind: agent, prompt: r.md, final: true, depends_on: [implement], retry: {max: 1, goto: implement}}\n"
    script = Script(checks=["red"], reflect=["reflect broke"])
    result = await runner._loop(
        compile_plan(load(text)),
        Context("t1", tmp_path, {}, "", 0, "run-1"),
        journal=MemoryJournal(),
        guard=lambda: None,
        executors={"prompt": script, "shell": script},
    )
    assert script.ids().count("reflect") == 2
    assert "implement" in script.ctx("reflect").outputs  # the node it depends on
    assert "implement" in result.outputs


async def test_a_retry_does_not_run_again_a_node_that_does_not_depend_on_the_node_gone_back_to(tmp_path: Path) -> None:
    """L8: going back re-runs every step after the target in plan order, also ones whose inputs did not change (wasted model runs)."""
    text = HEAD + PLAN + IMPLEMENT + "  - {id: docs, kind: agent, prompt: d.md, depends_on: [plan]}\n"
    text += CHECKS.replace("depends_on: [implement]", "depends_on: [implement, docs]")
    script = Script(checks=["red"])
    result = await runner._loop(
        compile_plan(load(text)),
        Context("t1", tmp_path, {}, "", 0, "run-1"),
        journal=MemoryJournal(),
        guard=lambda: None,
        executors={"prompt": script, "shell": script},
    )
    assert result.state == "done"
    assert script.ids().count("docs") == 1


async def test_a_retry_after_a_failure_with_no_output_still_says_it_is_a_retry(tmp_path: Path) -> None:
    """L7: a failure with empty output gives empty feedback; the agent prompt then has no sign that the last attempt failed."""
    script = Script(checks=["silent"])
    await _run(DEFAULT, _pool(tmp_path), script)
    assert script.ctx("implement").attempt == 2
    assert "checks" in script.ctx("implement").feedback
    assert "failed" in script.ctx("implement").feedback
    assert "no output" in script.ctx("implement").feedback


async def test_the_event_loop_keeps_turning_while_a_node_runs(tmp_path: Path) -> None:
    """L9: executors are called synchronously inside the coroutine, so nothing else on the loop (the MCP server) runs during a node."""
    ticks: list[float] = []

    async def ticker() -> None:
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)

    def slow(node: Node, ctx: Context) -> Outcome:
        before = len(ticks)
        time.sleep(0.3)  # a blocking executor, like subprocess.run
        return Outcome(ok=True, output=str(len(ticks) - before))

    async with asyncio.TaskGroup() as group:
        task = group.create_task(ticker())
        result = await _run(HEAD + PLAN, _pool(tmp_path), slow)
        task.cancel()
    assert int(result.outputs["plan"]) >= 5  # about 30 ticks fit in the node's 0.3 s


async def test_a_run_id_that_is_not_a_plain_name_is_refused_before_anything_runs(tmp_path: Path) -> None:
    """{run} is put into `bash -c` text and names a branch (workflows/first-ogy-run.yaml): only a plain name is accepted."""
    script = Script()
    with pytest.raises(ValueError, match="run id"):
        await _run(DEFAULT, _pool(tmp_path), script, run_id="x; touch pwned")
    assert script.ids() == []


@pytest.mark.parametrize("same", [False, True])
async def test_rerunning_a_failed_run_keeps_the_spent_workflow_retries(tmp_path: Path, same: bool) -> None:
    journal, pool = MemoryJournal(), _pool(tmp_path)
    text = DEFAULT.replace(REFLECT, "").replace("max: 2, goto: implement", f"max: 2, goto: implement, stop_if_same: {str(same).lower()}")
    failures = ["red", "red", "red"] if same else ["red 1", "red 2", "red 3"]
    first = await _run(text, pool, Script(checks=failures), journal=journal)
    assert first.state == ("stuck" if same else "failed")
    attempt = 2 if same else 3
    second = Script(checks=["red" if same else "still red"])
    result = await _run(text, pool, second, journal=journal)
    assert result.state == ("stuck" if same else "failed")
    assert second.ids() == ["checks"]
    assert second.ctx("checks").attempt == attempt
    third = Script()
    assert (await _run(text, pool, third, journal=journal)).state == "done"
    assert third.ids() == ["checks"]
    assert third.ctx("checks").attempt == attempt
