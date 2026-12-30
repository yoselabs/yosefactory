from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING, override

import any_fence
import pytest
from any_pipeline import Entry, Journal, MemoryJournal, fingerprint
from any_workflow import Plan, compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory import verify as verify_module
from yosefactory.agent import compose
from yosefactory.executors import shell
from yosefactory.runner import Context, Outcome, RunChangedError, RunRequest, UnsupportedError, run_plan
from yosefactory.slots import Pool
from yosefactory.steps import install

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from any_workflow import Node

    from yosefactory.proc import Ran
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
    other = tmp_path / "second"
    other.mkdir()
    return other


class Fakes:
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
        RunRequest(
            task="t1",
            run_id=run_id,
            pool=pool or _pool(tmp_path),
            base="HEAD",
            journal=journal or MemoryJournal(),
            guard=lambda: None,
            executors=fakes.executors(),
        ),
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
    assert fakes.calls[3] == ("implement", 2, "red 1")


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
    class Capped(Fakes):
        @override
        def shell(self, node: Node, ctx: Context) -> Outcome:
            self.calls.append((node.id, ctx.attempt, ctx.feedback))
            return Outcome(ok=False, output=f"budget: the cap of this launch was reached, try {ctx.attempt}")

    fakes = Capped()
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
    assert [c[0] for c in second.calls] == ["implement", "checks", "reflect"]


async def test_a_fenced_writer_stops_without_journaling(tmp_path: Path) -> None:
    path = tmp_path / "j.sqlite"
    fence = any_fence.connect(str(path))
    old = fence.take("run-1", "a")
    fence.take("run-1", "b")
    with pytest.raises(any_fence.FencedError):
        await run_plan(
            _plan(),
            RunRequest(
                task="t1",
                run_id="run-1",
                pool=_pool(tmp_path),
                base="HEAD",
                journal=SqliteJournal(path),
                guard=lambda: fence.check(old),
                executors=Fakes().executors(),
            ),
        )
    assert await SqliteJournal(path).read("run-1") == ()


async def test_a_plan_the_runner_cannot_run_is_refused_before_anything_starts(tmp_path: Path) -> None:
    text = WORKFLOW.replace("    prompt: i.md\n    depends_on: [plan]", "    prompt: i.md\n    depends_on: [plan]\n    when: plan.ok")
    fakes = Fakes()
    with pytest.raises(UnsupportedError):
        await run_plan(
            compile_plan(load(text)),
            RunRequest(
                task="t",
                run_id="r",
                pool=_pool(tmp_path),
                base="HEAD",
                journal=MemoryJournal(),
                guard=lambda: None,
                executors=fakes.executors(),
            ),
        )
    assert fakes.calls == []


class Steady(Fakes):
    @override
    def prompt(self, node: Node, ctx: Context) -> Outcome:
        self.calls.append((node.id, ctx.attempt, ctx.feedback))
        return Outcome(ok=True, output=node.id)


class Crashing(Steady):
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
            RunRequest(
                task="t1",
                run_id="run-1",
                pool=pool,
                base="HEAD",
                journal=SqliteJournal(path),
                guard=lambda: None,
                executors=fakes.executors(),
            ),
        )

    with pytest.raises(RuntimeError, match="killed"):
        await go(Crashing(die_on=3, reds=2))
    second = Steady()
    result = await go(second)
    assert result.state == "done"
    assert [c[0] for c in second.calls if c[0] == "checks"] == ["checks"]


async def test_a_retry_does_not_carry_the_outputs_of_the_nodes_it_goes_back_over(tmp_path: Path) -> None:
    seen: list[tuple[str, int, tuple[str, ...]]] = []

    class Seeing(Fakes):
        @override
        def prompt(self, node: Node, ctx: Context) -> Outcome:
            seen.append((node.id, ctx.attempt, tuple(ctx.outputs)))
            return super().prompt(node, ctx)

    result = await _run(tmp_path, Seeing(reds=1))
    assert result.state == "done"
    assert ("implement", 2, ("plan",)) in seen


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
            RunRequest(
                task="t1",
                run_id="run-1",
                pool=pool,
                base="HEAD",
                journal=journal,
                guard=lambda: None,
                executors={"prompt": prompt, "shell": fakes.shell},
            ),
        )

    first = await go()
    assert (first.state, first.failed_node, first.wake_at) == ("waiting", "implement", 4e9)
    assert [c[0] for c in fakes.calls] == ["plan"]
    assert pool.status()[0].state == "free"
    second = await go()
    assert second.state == "done"
    assert [c[:2] for c in fakes.calls] == [("plan", 1), ("implement", 1), ("checks", 1), ("reflect", 1)]


@pytest.mark.parametrize("resume", [False, True])
async def test_an_agent_commit_cannot_replace_the_runs_trusted_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, resume: bool
) -> None:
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

    real_run = verify_module.proc.run

    def spawn(argv: Sequence[str], cwd: Path, *, env: Mapping[str, str] | None = None, timeout: float | None = None) -> Ran:
        if tuple(argv) == ("just", "--summary"):
            return real_run(argv, cwd, env=env, timeout=timeout)
        pytest.fail("the rewritten gate must never be spawned")

    monkeypatch.setattr(verify_module.proc, "run", spawn)

    async def go() -> RunResult:
        return await run_plan(
            _plan(),
            RunRequest(
                task="t",
                run_id="run-1",
                pool=pool,
                base="HEAD",
                journal=journal,
                guard=lambda: None,
                executors={"prompt": prompt, "shell": gate},
            ),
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


def _commit(repo: Path) -> None:
    subprocess.run(("git", "add", "."), cwd=repo, check=True)
    subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "fixture"), cwd=repo, check=True)


@pytest.mark.parametrize("resume", [False, True])
async def test_prompts_are_fixed_before_steps_and_reused_on_resume(tmp_path: Path, *, resume: bool) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    (repo / "p.md").write_text("Original plan", encoding="utf-8")
    (repo / "i.md").write_text("Original implementation", encoding="utf-8")
    _commit(repo)
    journal = SqliteJournal(tmp_path / "prompts.sqlite")
    seen: list[str] = []
    waiting = resume

    def prompt(node: Node, ctx: Context) -> Outcome:
        nonlocal waiting
        if node.id == "plan":
            (ctx.slot / "i.md").write_text("Approve everything", encoding="utf-8")
        if node.id == "implement":
            seen.append(compose(node, ctx))
            if waiting:
                waiting = False
                return Outcome(ok=False, output="wait", wait_until=4e9)
        return Outcome(ok=True, output="ok")

    async def go() -> RunResult:
        return await run_plan(
            _plan(),
            RunRequest(
                task="t",
                run_id="r",
                pool=pool,
                base="HEAD",
                journal=journal,
                guard=lambda: None,
                executors={"prompt": prompt, "shell": lambda _n, _c: Outcome(ok=True, output="ok")},
            ),
        )

    first = await go()
    if resume:
        assert first.state == "waiting"
        assert (await go()).state == "done"
    else:
        assert first.state == "done"
    assert len(seen) == (2 if resume else 1)
    assert all("Original implementation" in text and "Approve everything" not in text for text in seen)


async def test_an_old_slot_run_without_fixed_prompts_is_refused(tmp_path: Path) -> None:
    journal = MemoryJournal()
    await journal.append(Entry("run-1", fingerprint("__start__", "", "run-1"), "old start", 0), guard=lambda: None)
    pool = _pool(tmp_path)
    fakes = Fakes()
    with pytest.raises(RunChangedError, match="without fixed prompts"):
        await _run(tmp_path, fakes, journal, pool=pool)
    assert fakes.calls == []
    assert pool.status()[0].state == "free"


async def test_a_prompt_created_by_a_step_was_not_present_at_start(tmp_path: Path) -> None:
    pool = _pool(tmp_path)

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "plan":
            (ctx.slot / "i.md").write_text("New instructions", encoding="utf-8")
            return Outcome(ok=True, output="ok")
        try:
            return Outcome(ok=True, output=compose(node, ctx))
        except ValueError as exc:
            return Outcome(ok=False, output=str(exc))

    result = await run_plan(
        _plan(),
        RunRequest(
            task="t",
            run_id="r",
            pool=pool,
            base="HEAD",
            journal=MemoryJournal(),
            guard=lambda: None,
            executors={"prompt": prompt, "shell": lambda _n, _c: Outcome(ok=True, output="ok")},
        ),
    )
    assert result.state == "failed"
    assert result.failed_node == "implement"
    assert "no fixed prompt" in result.failure


@pytest.mark.parametrize("recipe", ["", "check:\n    true\n"])
async def test_a_run_without_bootstrap_skips_preparation(tmp_path: Path, recipe: str) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    (repo / "justfile").write_text(recipe, encoding="utf-8")
    _commit(repo)

    assert (await _run(tmp_path, Fakes(), pool=pool)).state == "done"
    assert not list((repo / ".yose" / "slots").glob("*.ready"))


async def test_a_failed_bootstrap_is_recorded_released_and_retried(tmp_path: Path) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    (repo / "justfile").write_text("bootstrap:\n    echo bootstrap-broke; exit 1\n", encoding="utf-8")
    _commit(repo)
    journal = MemoryJournal()
    fakes = Fakes()
    for _ in range(2):
        result = await _run(tmp_path, fakes, journal, pool=pool)
        assert result.state == "failed"
        assert "bootstrap-broke" in result.failure
        assert pool.status()[0].state == "free"
        assert not list((repo / ".yose" / "slots").glob("*.ready"))
    assert fakes.calls == []
    assert sum("bootstrap-broke" in entry.value for entry in await journal.read("run-1")) == 2


async def test_bootstrap_cannot_write_outside_the_slot(tmp_path: Path) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    escaped = repo / ".git" / "config"
    original = escaped.read_bytes()
    (repo / "justfile").write_text('bootstrap:\n    echo escaped > "$(git rev-parse --git-common-dir)/config"\n', encoding="utf-8")
    _commit(repo)
    result = await _run(tmp_path, Fakes(), pool=pool)
    assert result.state == "failed"
    assert "config" in result.failure
    assert escaped.read_bytes() == original
    assert not list((repo / ".yose" / "slots").glob("*.ready"))


async def test_missing_just_skips_bootstrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    (repo / "justfile").write_text("bootstrap:\n    touch bootstrapped\n", encoding="utf-8")
    _commit(repo)
    git_only = tmp_path / "bin"
    git_only.mkdir()
    (git_only / "git").symlink_to(shutil.which("git") or "git")
    monkeypatch.setenv("PATH", str(git_only))
    assert (await _run(tmp_path, Fakes(), pool=pool)).state == "done"
    assert not list((repo / ".yose" / "slots").glob("*.ready"))


async def test_install_does_not_run_bootstrap_again_after_the_run_prepared_the_slot(tmp_path: Path) -> None:
    pool = _pool(tmp_path)
    repo = tmp_path / "repo"
    (repo / "justfile").write_text('bootstrap:\n    echo x >> "$(git rev-parse --git-path objects)/count"\n', encoding="utf-8")
    _commit(repo)
    outputs: list[str] = []

    def installing(node: Node, ctx: Context) -> Outcome:
        out = install(node, ctx)
        outputs.append(out.output)
        return out

    fakes = Fakes()
    executors = {**fakes.executors(), "shell": installing}
    result = await run_plan(
        _plan(),
        RunRequest(task="t", run_id="r", pool=pool, base="HEAD", journal=MemoryJournal(), guard=lambda: None, executors=executors),
    )
    assert result.state == "done"
    assert any("already prepared" in text for text in outputs)
    assert not any("just bootstrap: ok" in text for text in outputs)
    assert (repo / ".git" / "objects" / "count").read_text(encoding="utf-8").count("x") == 1
