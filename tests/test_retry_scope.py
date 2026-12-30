"""Retry traversal against a real journal, without leasing or mutating a Git repository."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

import pytest
from any_pipeline import MemoryJournal
from any_workflow import compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory import flow, runner
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from pathlib import Path

    from any_pipeline import Journal
    from any_workflow import Node

HEAD = "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
GRAPH = (
    HEAD
    + """\
  - {id: root, kind: agent, prompt: p.md}
  - {id: edit, kind: agent, prompt: p.md, depends_on: [root]}
  - {id: sibling, kind: agent, prompt: p.md, depends_on: [root]}
  - {id: child, kind: agent, prompt: p.md, depends_on: [edit]}
  - {id: grandchild, kind: agent, prompt: p.md, depends_on: [child]}
  - {id: judge, kind: gate, exec: shell, argv: [check], depends_on: [grandchild, sibling], retry: {max: 1, goto: edit}}
"""
)
A, B = "a" * 40, "b" * 40


class Recording:
    def __init__(self, *, die_at: tuple[str, int] | None = None) -> None:
        self.seen: list[tuple[str, Context]] = []
        self.die_at = die_at

    def __call__(self, node: Node, ctx: Context) -> Outcome:
        self.seen.append((node.id, ctx))
        if (node.id, ctx.attempt) == self.die_at:
            message = "interrupted"
            raise RuntimeError(message)
        if node.id == "judge" and ctx.attempt == 1:
            return Outcome(ok=False, output="red")
        output = f"{node.id} {ctx.attempt}"
        if node.id == "route":
            output = "left" if ctx.attempt == 1 else "right"
        if node.id == "seal":
            output = f"{flow.RECEIPTS}\nreceipt\tbase\t{A}"
        if node.id == "check":
            output = f"{flow.RECEIPTS}\nreceipt\tverified\t{A if ctx.attempt == 1 else B}"
        return Outcome(ok=True, output=output)

    def ids(self) -> list[str]:
        return [name for name, _ in self.seen]

    def ctx(self, node: str, attempt: int) -> Context:
        return next(ctx for name, ctx in self.seen if name == node and ctx.attempt == attempt)


async def run(text: str, slot: Path, executor: Recording, journal: Journal | None = None) -> runner.RunResult:
    plan = compile_plan(load(text))
    flow.check(plan)
    return await runner._loop(
        plan,
        Context("task", slot, {}, "", 0, "retry"),
        journal=journal if journal is not None else MemoryJournal(),
        guard=lambda: None,
        executors={"prompt": executor, "shell": executor, "python": executor},
    )


async def test_retry_reruns_transitive_dependents_and_retains_unrelated_work(tmp_path: Path) -> None:
    executor = Recording()
    result = await run(GRAPH, tmp_path, executor)
    assert result.state == "done"
    assert executor.ids() == ["root", "edit", "sibling", "child", "grandchild", "judge", "edit", "child", "grandchild", "judge"]
    assert executor.ctx("edit", 2).outputs == {"root": "root 1", "sibling": "sibling 1"}
    assert executor.ctx("child", 2).outputs["edit"] == "edit 2"
    assert executor.ctx("grandchild", 2).outputs["child"] == "child 2"
    assert executor.ctx("judge", 2).outputs["grandchild"] == "grandchild 2"
    assert result.outputs["sibling"] == "sibling 1"


async def test_retry_reconsiders_when_and_clears_only_affected_skips(tmp_path: Path) -> None:
    text = (
        HEAD
        + """\
  - {id: root, kind: agent, prompt: p.md}
  - {id: route, kind: agent, prompt: p.md, depends_on: [root]}
  - {id: left, kind: agent, prompt: p.md, depends_on: [route], when: route == left}
  - {id: leaf, kind: agent, prompt: p.md, depends_on: [left]}
  - {id: right, kind: agent, prompt: p.md, depends_on: [route], when: route == right}
  - {id: off, kind: agent, prompt: p.md, depends_on: [root], when: root == absent}
  - {id: judge, kind: gate, exec: shell, argv: [check], depends_on: [leaf, right], retry: {max: 1, goto: route}}
"""
    )
    executor = Recording()
    result = await run(text, tmp_path, executor)
    assert result.state == "done"
    assert executor.ids() == ["root", "route", "left", "leaf", "judge", "route", "right", "judge"]
    assert result.skipped == ("off", "left", "leaf")
    assert result.outputs == {"root": "root 1", "route": "right", "right": "right 1", "judge": "judge 2"}
    assert executor.ctx("route", 2).outputs == {"root": "root 1"}


@pytest.mark.parametrize(
    "sibling",
    [
        "kind: gate, exec: shell, argv: [check]",
        "kind: tool, exec: shell, argv: [check]",
        "kind: tool, exec: python, call: yosefactory.steps:review, role: advisory",
        "kind: agent, prompt: p.md, role: advisory",
    ],
)
async def test_sibling_checks_judging_shared_slot_files_rerun_without_a_dependency(tmp_path: Path, sibling: str) -> None:
    text = (
        HEAD
        + f"""\
  - {{id: edit, kind: agent, prompt: p.md}}
  - {{id: check, {sibling}}}
  - {{id: judge, kind: gate, exec: shell, argv: [check], depends_on: [edit], retry: {{max: 1, goto: edit}}}}
"""
    )
    executor = Recording()
    result = await run(text, tmp_path, executor)
    assert result.state == "done"
    assert executor.ids() == ["edit", "check", "judge", "edit", "check", "judge"]
    assert executor.ctx("check", 2).outputs == {"edit": "edit 2"}


async def test_retry_removes_stale_receipts_and_keeps_unaffected_receipts(tmp_path: Path) -> None:
    text = GRAPH.replace(
        "  - {id: root, kind: agent, prompt: p.md}",
        "  - {id: seal, kind: tool, exec: shell, argv: [seal]}\n  - {id: root, kind: agent, prompt: p.md, depends_on: [seal]}",
    ).replace(
        "  - {id: child,",
        "  - {id: check, kind: gate, exec: shell, argv: [check], depends_on: [edit]}\n  - {id: child,",
    )
    executor = Recording()
    result = await run(text, tmp_path, executor)
    assert result.state == "done"
    assert executor.ctx("edit", 2).receipts == {"base": A}
    assert executor.ctx("check", 2).receipts == {"base": A}
    assert executor.ctx("judge", 2).receipts == {"base": A, "verified": B}
    assert executor.ids().count("seal") == 1
    assert executor.ids().count("sibling") == 1


@pytest.mark.parametrize("die_at", [("edit", 2), ("child", 2), ("judge", 2)])
async def test_resume_replays_retry_scope_and_only_executes_missing_work(tmp_path: Path, die_at: tuple[str, int]) -> None:
    journal = SqliteJournal(tmp_path / "journal.sqlite")
    first = Recording(die_at=die_at)
    with pytest.raises(RuntimeError, match="interrupted"):
        await run(GRAPH, tmp_path, first, journal)
    resumed = Recording()
    result = await run(GRAPH, tmp_path, resumed, SqliteJournal(tmp_path / "journal.sqlite"))
    remaining = ["edit", "child", "grandchild", "judge"]
    assert resumed.ids() == remaining[remaining.index(die_at[0]) :]
    assert result.state == "done"
    assert result.outputs == {
        "root": "root 1",
        "edit": "edit 2",
        "sibling": "sibling 1",
        "child": "child 2",
        "grandchild": "grandchild 2",
        "judge": "judge 2",
    }
    assert all(attempt == 2 and ok for _, attempt, ok in result.ran)


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("target", ["edit", "reflect"])
async def test_final_retry_preserves_terminal_work_and_receipts_and_reruns_final_dependents(
    tmp_path: Path, resume: bool, target: str
) -> None:
    text = (
        HEAD
        + """\
  - {id: seal, kind: tool, exec: shell, argv: [seal]}
  - {id: edit, kind: agent, prompt: p.md, depends_on: [seal]}
  - {id: check, kind: gate, exec: shell, argv: [check], depends_on: [edit]}
  - {id: judge, kind: gate, exec: shell, argv: [judge], depends_on: [check]}
  - {id: reflect, kind: agent, prompt: p.md, final: true, depends_on: [edit]}
  - {id: finish, kind: agent, prompt: p.md, final: true, depends_on: [reflect], retry: {max: 1, goto: reflect}}
"""
    )
    text = text.replace("goto: reflect", f"goto: {target}")
    journal = SqliteJournal(tmp_path / "final.sqlite")
    executor = Recording()

    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = executor(node, ctx)
        if node.id == "finish" and ctx.attempt == 1:
            return Outcome(ok=False, output="final red")
        return outcome

    async def go() -> runner.RunResult:
        return await runner._loop(
            compile_plan(load(text)),
            Context("task", tmp_path, {}, "", 0, "final"),
            journal=journal,
            guard=lambda: None,
            executors={"prompt": execute, "shell": execute},
        )

    if resume:
        executor.die_at = ("finish", 2)
        with pytest.raises(RuntimeError, match="interrupted"):
            await go()
        executor.die_at = None
        executor.seen.clear()
    result = await go()
    assert (result.state, result.failed_node, result.failure) == ("failed", "judge", "red")
    assert result.outputs == {
        "seal": f"{flow.RECEIPTS}\nreceipt\tbase\t{A}",
        "edit": "edit 1",
        "check": f"{flow.RECEIPTS}\nreceipt\tverified\t{A}",
        "reflect": "reflect 2",
        "finish": "finish 2",
    }
    assert executor.ids() == (["finish"] if resume else ["seal", "edit", "check", "judge", "reflect", "finish", "reflect", "finish"])
    ctx = executor.ctx("finish", 2)
    assert ctx.receipts == {"base": A, "verified": A}
    assert ctx.outputs["edit"] == "edit 1"
    assert ctx.outputs["reflect"] == "reflect 2"
    assert "judge" in ctx.feedback and "red" in ctx.feedback


async def test_a_second_retry_target_invalidates_work_retained_by_the_first_retry(tmp_path: Path) -> None:
    text = GRAPH.replace(
        "  - {id: judge,",
        "  - {id: sibling_check, kind: gate, exec: shell, argv: [check], depends_on: [sibling], retry: {max: 1, goto: sibling}}\n"
        "  - {id: judge,",
    )
    executor = Recording()

    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = executor(node, ctx)
        if node.id == "sibling_check" and ctx.attempt == 2:
            return Outcome(ok=False, output="sibling needs repair")
        return outcome

    result = await runner._loop(
        compile_plan(load(text)),
        Context("task", tmp_path, {}, "", 0, "second-target"),
        journal=MemoryJournal(),
        guard=lambda: None,
        executors={"prompt": execute, "shell": execute},
    )
    assert result.state == "done"
    assert executor.ids() == [
        "root",
        "edit",
        "sibling",
        "child",
        "grandchild",
        "sibling_check",
        "judge",
        "edit",
        "child",
        "grandchild",
        "sibling_check",
        "sibling",
        "sibling_check",
        "judge",
    ]
    assert result.outputs["sibling"] == "sibling 2"
    assert executor.ctx("sibling_check", 3).outputs["sibling"] == "sibling 2"
    assert result.outputs["grandchild"] == "grandchild 2"


@pytest.mark.parametrize("persistent", [False, True])
async def test_interrupted_rerun_replays_its_new_failure_even_when_the_output_is_identical(tmp_path: Path, persistent: bool) -> None:
    class FailingTail(Recording):
        @override
        def __call__(self, node: Node, ctx: Context) -> Outcome:
            outcome = super().__call__(node, ctx)
            return Outcome(ok=False, output="tail failed") if node.id == "tail" else outcome

    text = HEAD + (
        "  - {id: root, kind: agent, prompt: p.md}\n"
        "  - {id: judge, kind: gate, exec: shell, argv: [check], depends_on: [root]}\n"
        "  - {id: reflect, kind: agent, prompt: p.md, final: true}\n"
        "  - {id: tail, kind: agent, prompt: p.md, final: true}\n"
    )
    journal = SqliteJournal(tmp_path / "rerun.sqlite") if persistent else MemoryJournal()
    first = FailingTail()
    assert (await run(text, tmp_path, first, journal)).state == "failed"
    rerun = FailingTail(die_at=("tail", 1))
    with pytest.raises(RuntimeError, match="interrupted"):
        await run(text, tmp_path, rerun, journal)
    assert rerun.ids() == ["judge", "tail"]
    resumed = Recording()
    result = await run(text, tmp_path, resumed, journal)
    assert result.state == "failed"
    assert resumed.ids() == ["tail"]
    assert result.failure == "red"


async def test_a_legacy_journal_without_an_end_marker_replays_its_terminal_failure(tmp_path: Path) -> None:
    text = HEAD + "  - {id: judge, kind: gate, exec: shell, argv: [check]}\n"
    journal = MemoryJournal()
    assert (await run(text, tmp_path, Recording(), journal)).state == "failed"
    legacy = MemoryJournal()
    for entry in await journal.read("retry"):
        if entry.fingerprint.stage == "judge":
            await legacy.append(entry, guard=lambda: None)
    resumed = Recording()
    result = await run(text, tmp_path, resumed, legacy)
    assert (result.state, result.failure) == ("failed", "red")
    assert resumed.ids() == []
