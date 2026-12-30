from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import time
from typing import TYPE_CHECKING, override

import pytest
from any_pipeline import Entry, MemoryJournal
from any_workflow import compile_plan, load

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.events import EventLog
from yosefactory.routing import DEFAULT, Choice, License, Routes
from yosefactory.runner import Context, Outcome, RunRequest, run_plan
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from any_workflow import Node

HEAD = "schema: factory.workflow/2\nname: w\nversion: 1\n"
ONE = HEAD + "nodes:\n  - id: implement\n    kind: agent\n    exec: prompt\n    prompt: prompts/implement.md\n    timeout_s: 60\n"
REVIEW = (
    "  - id: review\n    kind: agent\n    exec: prompt\n    prompt: prompts/implement.md\n    depends_on: [implement]\n    timeout_s: 60\n"
)
TWO = ONE + REVIEW
OK = json.dumps(
    {
        "type": "result",
        "result": "did it",
        "session_id": "s1",
        "is_error": False,
        "num_turns": 1,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
)
REFUSED = json.dumps({"type": "result", "result": "session limit reached", "session_id": "s1", "is_error": True, "num_turns": 0})
CLAUDE = Routes(licenses=(License("claude", "claude", {"mid": (Choice("sonnet"),)}),))
ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
NOW = 1_800_000_000.0


def _nothing() -> None:
    return None


def _int(value: object) -> int:
    assert isinstance(value, int), value
    return value


def _limit(resets_at: float) -> str:
    info = {"status": "rejected", "rateLimitType": "five_hour", "resetsAt": resets_at}
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": info})


def _node(text: str = ONE, index: int = 0) -> Node:
    return compile_plan(load(text)).steps[index].node


def _slot(tmp_path: Path) -> Path:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    return slot


def _fake(tmp_path: Path, body: str, monkeypatch: pytest.MonkeyPatch, name: str = "claude") -> Path:

    bin_dir, count = tmp_path / "bin", tmp_path / f"{name}.launches"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\necho x >> {count}\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return count


def _launches(count: Path) -> int:
    return len(count.read_text(encoding="utf-8").splitlines()) if count.is_file() else 0


def _pool(tmp_path: Path) -> Pool:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    repo = tmp_path / "repo"
    (repo / "prompts").mkdir(parents=True)
    (repo / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    return pool


def test_a_refusal_whose_reset_is_already_past_is_not_launched_again_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    count = tmp_path / "claude.launches"
    body = f"if [ $(wc -l < {count}) -ge 8 ]; then echo '{OK}'; exit 0; fi\necho '{_limit(time.time() - 5)}'; echo '{REFUSED}'; exit 1"
    _fake(tmp_path, body, monkeypatch)
    routed(CLAUDE, tmp_path / ".yose" / usage.LEDGER)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert _launches(count) <= 2


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_node_with_a_pinned_model_waits_for_quota_instead_of_failing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    _fake(tmp_path, f"echo '{_limit(4e9)}'; echo '{REFUSED}'; exit 1", monkeypatch)
    pinned = _node(ONE.replace("    timeout_s: 60\n", "    model: sonnet\n    timeout_s: 60\n"))
    outcome = routed(DEFAULT, tmp_path / ".yose" / usage.LEDGER)(
        pinned, Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot")
    )
    assert outcome.wait_until == 4e9


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_pinned_node_is_not_launched_on_a_license_the_ledger_says_is_exhausted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    count = _fake(tmp_path, f"echo '{_limit(4e9)}'; echo '{REFUSED}'; exit 1", monkeypatch)
    ledger = tmp_path / ".yose" / usage.LEDGER
    pinned = _node(ONE.replace("    timeout_s: 60\n", "    model: sonnet\n    timeout_s: 60\n"))
    slot = _slot(tmp_path)
    for attempt in (1, 2, 3):
        routed(DEFAULT, ledger)(pinned, Context("t", slot, {}, "", attempt, "run-1", home=tmp_path / "slot"))
    assert _launches(count) == 1


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_launch_that_began_before_a_refusal_does_not_reopen_the_license_when_it_ends() -> None:

    refused = {"at": NOW - 10, "license": "claude", "model": "sonnet", "exhaustion": "window_exhausted", "resets_at": NOW + 900}
    long_one = {"at": NOW - 1200, "license": "claude", "model": "sonnet", "state": "done", "exhaustion": "none"}
    assert usage.blocked([refused, long_one], NOW, 1800) == {"claude": NOW + 900}


async def test_a_waiting_run_can_come_back_after_another_run_used_the_pool(tmp_path: Path) -> None:

    pool, journal, quota = _pool(tmp_path), MemoryJournal(), [False]
    plan = compile_plan(load(TWO))

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "review" and not quota[0]:
            return Outcome(ok=False, output="waiting for quota", wait_until=time.time() + 600)
        return Outcome(ok=True, output=f"{node.id} done")

    async def go(run_id: str) -> str:
        result = await run_plan(
            plan,
            RunRequest(task="t", run_id=run_id, pool=pool, base="HEAD", journal=journal, guard=lambda: None, executors={"prompt": prompt}),
        )
        return result.state

    assert await go("run-1") == "waiting"
    quota[0] = True
    assert await go("run-2") == "done"
    assert await go("run-1") == "done"


async def test_a_waiting_runs_slot_is_not_offered_to_a_person_as_leftovers_to_delete(tmp_path: Path) -> None:

    pool, plan = _pool(tmp_path), compile_plan(load(TWO))

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "review":
            return Outcome(ok=False, output="waiting for quota", wait_until=time.time() + 600)
        (ctx.slot / "work.py").write_text("x = 1\n", encoding="utf-8")
        return Outcome(ok=True, output="edited")

    result = await run_plan(
        plan,
        RunRequest(
            task="t", run_id="run-1", pool=pool, base="HEAD", journal=MemoryJournal(), guard=lambda: None, executors={"prompt": prompt}
        ),
    )
    assert result.state == "waiting"
    assert pool.status()[0].state != "blocked"


async def test_cancelling_a_run_stops_the_agent_it_launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    beats = tmp_path / "beats"
    _fake(tmp_path, f"for _ in $(seq 60); do echo x >> {beats}; sleep 0.1; done\necho '{OK}'", monkeypatch)
    pool = _pool(tmp_path)
    task = asyncio.create_task(
        run_plan(
            compile_plan(load(ONE)),
            RunRequest(
                task="t",
                run_id="run-1",
                pool=pool,
                base="HEAD",
                journal=MemoryJournal(),
                guard=lambda: None,
                executors={"prompt": routed(CLAUDE)},
            ),
        )
    )
    for _ in range(100):
        if beats.is_file() and beats.stat().st_size:
            break
        await asyncio.sleep(0.05)
    assert beats.stat().st_size, "the agent never started"
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    await asyncio.sleep(1.5)
    seen = beats.stat().st_size
    await asyncio.sleep(0.5)
    assert beats.stat().st_size == seen


async def test_a_runner_that_lost_its_fence_does_not_launch_the_next_node(tmp_path: Path) -> None:

    lost = [False]
    called: list[str] = []

    class Losing(MemoryJournal):
        @override
        async def append(self, entry: Entry, *, guard: Callable[[], None]) -> None:
            await super().append(entry, guard=guard)
            if "implement done" in entry.value:
                lost[0] = True

    def guard() -> None:
        if lost[0]:
            message = "fenced out"
            raise RuntimeError(message)

    def prompt(node: Node, ctx: Context) -> Outcome:
        called.append(node.id)
        return Outcome(ok=True, output=f"{node.id} done")

    with pytest.raises(RuntimeError):
        await run_plan(
            compile_plan(load(TWO)),
            RunRequest(
                task="t", run_id="run-1", pool=_pool(tmp_path), base="HEAD", journal=Losing(), guard=guard, executors={"prompt": prompt}
            ),
        )
    assert called == ["implement"]


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_a_tier_no_license_offers_is_refused_before_the_first_paid_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    count = _fake(tmp_path, f"echo '{OK}'", monkeypatch)
    workflow = TWO.replace("    depends_on: [implement]\n", "    depends_on: [implement]\n    model: 'tier:low'\n")
    crashed = ""
    try:
        await run_plan(
            compile_plan(load(workflow)),
            RunRequest(
                task="t",
                run_id="run-1",
                pool=_pool(tmp_path),
                base="HEAD",
                journal=MemoryJournal(),
                guard=lambda: None,
                executors={"prompt": routed(CLAUDE)},
            ),
        )
    except ValueError as exc:
        crashed = str(exc)
    assert (_launches(count), crashed) == (0, "") or "before" in crashed


def _assistant(message_id: str, out: int, text: str) -> dict[str, object]:
    used = {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200, "output_tokens": out}
    content = [{"type": "text", "text": text}]
    return {"type": "assistant", "message": {"id": message_id, "role": "assistant", "model": "m", "content": content, "usage": used}}


SPENT = {"input_tokens": 20, "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 400, "output_tokens": 800}
STREAM = [
    _assistant("m1", 1, "a"),
    _assistant("m1", 300, "b"),
    _assistant("m2", 2, "c"),
    _assistant("m2", 500, "d"),
    {"type": "result", "result": "did it", "session_id": "s1", "is_error": False, "num_turns": 2, "total_cost_usd": 0.5, "usage": SPENT},
]


def _spend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, object]], dict[str, object]]:
    _fake(tmp_path, "\n".join(f"echo '{json.dumps(line)}'" for line in STREAM), monkeypatch)
    ledger, log = tmp_path / ".yose" / usage.LEDGER, EventLog(tmp_path / ".yose" / "events" / "run-1.jsonl")
    assert routed(CLAUDE, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot", events=log)).ok
    (row,) = usage.read(ledger)
    return [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()], row


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_the_event_files_token_lines_add_up_to_the_output_the_result_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    lines, row = _spend(tmp_path, monkeypatch)
    assert row["output"] == 800
    assert sum(_int(x["output"]) for x in lines if x["type"] == "tokens") == 800


def test_the_ledger_row_tells_cache_writes_from_fresh_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    _lines, row = _spend(tmp_path, monkeypatch)
    assert (row["input"], row["cached"]) == (2420, 2000)
    assert row.get("cache_write") == 400


def test_a_row_appended_after_a_torn_line_is_still_read(tmp_path: Path) -> None:

    path = tmp_path / ".yose" / usage.LEDGER
    usage.append(path, {"license": "claude", "exhaustion": "none"})
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"at": 1, "lic')
    usage.append(
        path,
        {
            "at": NOW,
            "license": "claude",
            "model": "sonnet",
            "window": "five_hour",
            "exhaustion": "window_exhausted",
            "resets_at": NOW + 900,
        },
    )
    assert usage.blocked(usage.read(path), NOW, 1800) == {"claude": NOW + 900}


def test_a_budget_is_not_dropped_without_a_word_on_a_codex_license(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    lines = (
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "did it"}},
        {"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 20, "output_tokens": 7}},
    )
    count = _fake(tmp_path, "".join(f"echo '{json.dumps(x)}'\n" for x in lines), monkeypatch, name="codex")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    routes = Routes(licenses=(License("codex", "codex", {"mid": (Choice("gpt-mid", "medium"),)}),))
    ledger, log = tmp_path / ".yose" / usage.LEDGER, EventLog(tmp_path / "events.jsonl")
    outcome = routed(routes, ledger)(
        _node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot", budget_usd=0.5, events=log)
    )
    assert _launches(count) == 1
    assert outcome.ok
    assert "did it" in outcome.output
    assert "budget" in outcome.output.lower()
    assert "0.5" in outcome.output
    assert "cannot enforce" in outcome.output.lower()
