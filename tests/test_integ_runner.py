"""Integration assessment of the seams between the runner, the event file, the usage ledger and resume.

Each test states what SHOULD hold and fails on the combined branch as it is. No model and no network: agent launches go to a fake
``claude`` (or ``codex``) first on PATH, everything else to fake executors.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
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
from yosefactory.runner import Context, Outcome, run_plan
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
CLAUDE = Routes(licenses=(License("claude", "claude", {"mid": Choice("sonnet")}),))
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
    """A fake CLI first on PATH; every launch appends a line to the returned file."""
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


# -- 1. quota: launches with no pause, and the shipped workflows never wait ----------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_refusal_whose_reset_is_already_past_is_not_launched_again_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The vendor refuses and names a reset a few seconds ago (the boundary of a window, or a skewed clock). ``usage.blocked`` drops a
    block that is not in the future, so the executor's ``while True`` picks the same license and launches again with no pause, for as
    long as the vendor refuses. The fake gives in at the eighth launch only so that the test ends."""
    count = tmp_path / "claude.launches"
    body = f"if [ $(wc -l < {count}) -ge 8 ]; then echo '{OK}'; exit 0; fi\necho '{_limit(time.time() - 5)}'; echo '{REFUSED}'; exit 1"
    _fake(tmp_path, body, monkeypatch)
    routed(CLAUDE, tmp_path / ".yose" / usage.LEDGER)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1"))
    assert _launches(count) <= 2  # one refusal, at most one more try: then wait (retry_unknown_s) or fail


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_node_with_a_pinned_model_waits_for_quota_instead_of_failing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``workflows/direct.yaml`` and ``bugfix.yaml`` set ``model: sonnet``: every agent node is pinned. A pinned node whose launch is
    refused for an exhausted window is a plain failed node (a retry is spent, the run ends failed), never ``waiting``."""
    _fake(tmp_path, f"echo '{_limit(4e9)}'; echo '{REFUSED}'; exit 1", monkeypatch)
    pinned = _node(ONE.replace("    timeout_s: 60\n", "    model: sonnet\n    timeout_s: 60\n"))
    outcome = routed(DEFAULT, tmp_path / ".yose" / usage.LEDGER)(pinned, Context("t", _slot(tmp_path), {}, "", 1, "run-1"))
    assert outcome.wait_until == 4e9


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_pinned_node_is_not_launched_on_a_license_the_ledger_says_is_exhausted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every retry of a pinned node launches against the closed window again: the ledger is written but not read for it."""
    count = _fake(tmp_path, f"echo '{_limit(4e9)}'; echo '{REFUSED}'; exit 1", monkeypatch)
    ledger = tmp_path / ".yose" / usage.LEDGER
    pinned = _node(ONE.replace("    timeout_s: 60\n", "    model: sonnet\n    timeout_s: 60\n"))
    slot = _slot(tmp_path)
    for attempt in (1, 2, 3):
        routed(DEFAULT, ledger)(pinned, Context("t", slot, {}, "", attempt, "run-1"))
    assert _launches(count) == 1


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_launch_that_began_before_a_refusal_does_not_reopen_the_license_when_it_ends() -> None:
    """Rows are appended when a launch ENDS. A long launch of another run that started before the window closed is appended after the
    refusal and reads as "a later launch got through": every run launches into the closed window once more."""
    refused = {"at": NOW - 10, "license": "claude", "model": "sonnet", "exhaustion": "window_exhausted", "resets_at": NOW + 900}
    long_one = {"at": NOW - 1200, "license": "claude", "model": "sonnet", "state": "done", "exhaustion": "none"}
    assert usage.blocked([refused, long_one], NOW, 1800) == {"claude": NOW + 900}


# -- 2. a run that waits ---------------------------------------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_a_waiting_run_can_come_back_after_another_run_used_the_pool(tmp_path: Path) -> None:
    """A run that stops as ``waiting`` gives its lease back. With a clean slot the next run takes it, and the waiting run can never
    be resumed (its recorded slot has another owner): the nodes it already paid for are lost with it."""
    pool, journal, quota = _pool(tmp_path), MemoryJournal(), [False]
    plan = compile_plan(load(TWO))

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "review" and not quota[0]:
            return Outcome(ok=False, output="waiting for quota", wait_until=time.time() + 600)
        return Outcome(ok=True, output=f"{node.id} done")

    async def go(run_id: str) -> str:
        result = await run_plan(
            plan, task="t", run_id=run_id, pool=pool, base="HEAD", journal=journal, guard=lambda: None, executors={"prompt": prompt}
        )
        return result.state

    assert await go("run-1") == "waiting"
    quota[0] = True
    assert await go("run-2") == "done"  # any other run in the hours the first one waits
    assert await go("run-1") == "done"  # before: SlotReusedError, for ever


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_a_waiting_runs_slot_is_not_offered_to_a_person_as_leftovers_to_delete(tmp_path: Path) -> None:
    """With uncommitted work the waiting run's slot reads ``blocked``: no other run can start, and ``slot status`` hands the owner a
    prompt to "decide what to keep, commit or delete" in a slot that a live run will come back to."""
    pool, plan = _pool(tmp_path), compile_plan(load(TWO))

    def prompt(node: Node, ctx: Context) -> Outcome:
        if node.id == "review":
            return Outcome(ok=False, output="waiting for quota", wait_until=time.time() + 600)
        (ctx.slot / "work.py").write_text("x = 1\n", encoding="utf-8")
        return Outcome(ok=True, output="edited")

    result = await run_plan(
        plan, task="t", run_id="run-1", pool=pool, base="HEAD", journal=MemoryJournal(), guard=lambda: None, executors={"prompt": prompt}
    )
    assert result.state == "waiting"
    assert pool.status()[0].state != "blocked"  # kept for the waiting run (leased or reserved), not "leftovers of an earlier run"


# -- 3. the runner and its node thread -------------------------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_cancelling_a_run_stops_the_agent_it_launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run task is cancelled (the MCP client went away, Ctrl-C in ``asyncio.run``): the node's thread is not told, the lease is
    released, and the agent keeps running (and spending) in a slot nobody holds until its own timeout."""
    pid_file = tmp_path / "pid"
    _fake(tmp_path, f"echo $$ > {pid_file}\nsleep 6\necho '{OK}'", monkeypatch)
    pool = _pool(tmp_path)
    task = asyncio.create_task(
        run_plan(
            compile_plan(load(ONE)),
            task="t",
            run_id="run-1",
            pool=pool,
            base="HEAD",
            journal=MemoryJournal(),
            guard=lambda: None,
            executors={"prompt": routed(CLAUDE)},
        )
    )
    for _ in range(100):
        if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip():
            break
        await asyncio.sleep(0.05)
    pid = int(pid_file.read_text(encoding="utf-8"))
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    try:
        await asyncio.sleep(1.5)
        alive = True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
        assert not alive
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            group = os.getpgid(pid)
            if group == os.getpgid(0):  # not a group of its own: stop the agent alone, never the group the tests run in
                os.kill(pid, signal.SIGKILL)
            else:
                os.killpg(group, signal.SIGKILL)


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_a_runner_that_lost_its_fence_does_not_launch_the_next_node(tmp_path: Path) -> None:
    """The guard is only checked when a node is journaled, after it ran. A runner that was fenced out between two nodes still runs
    the whole next node (a paid launch, in a slot it no longer owns) and only then finds it may not record it."""
    lost = [False]
    called: list[str] = []

    class Losing(MemoryJournal):
        @override
        async def append(self, entry: Entry, *, guard: Callable[[], None]) -> None:
            await super().append(entry, guard=guard)
            if "implement done" in entry.value:
                lost[0] = True  # another owner took the run over right after the first node was journaled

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
            task="t",
            run_id="run-1",
            pool=_pool(tmp_path),
            base="HEAD",
            journal=Losing(),
            guard=guard,
            executors={"prompt": prompt},
        )
    assert called == ["implement"]


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
async def test_a_tier_no_license_offers_is_refused_before_the_first_paid_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later node asks for a tier the routes file does not offer (``tier:low`` with only ``mid`` mapped). The runner checks executors
    before it starts, not tiers: the first node is launched and paid for, then a ValueError comes out of the node thread and the run
    crashes with no result (nothing journaled for the node, nothing parked, the slot left as it is)."""
    count = _fake(tmp_path, f"echo '{OK}'", monkeypatch)
    workflow = TWO.replace("    depends_on: [implement]\n", "    depends_on: [implement]\n    model: 'tier:low'\n")
    crashed = ""
    try:
        await run_plan(
            compile_plan(load(workflow)),
            task="t",
            run_id="run-1",
            pool=_pool(tmp_path),
            base="HEAD",
            journal=MemoryJournal(),
            guard=lambda: None,
            executors={"prompt": routed(CLAUDE)},  # CLAUDE offers tier mid only
        )
    except ValueError as exc:
        crashed = str(exc)
    assert (_launches(count), crashed) == (0, "") or "before" in crashed  # refused before anything ran, or a failed node: not a crash


# -- 4. what the event file and the ledger say was spent -------------------------------------------------------------------------


def _assistant(message_id: str, out: int, text: str) -> dict[str, object]:
    used = {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200, "output_tokens": out}
    content = [{"type": "text", "text": text}]
    return {"type": "assistant", "message": {"id": message_id, "role": "assistant", "model": "m", "content": content, "usage": used}}


SPENT = {"input_tokens": 20, "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 400, "output_tokens": 800}
STREAM = [
    _assistant("m1", 1, "a"),  # the CLI repeats a message id as it streams: the first line has almost no output yet
    _assistant("m1", 300, "b"),
    _assistant("m2", 2, "c"),
    _assistant("m2", 500, "d"),
    {"type": "result", "result": "did it", "session_id": "s1", "is_error": False, "num_turns": 2, "total_cost_usd": 0.5, "usage": SPENT},
]


def _spend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, object]], dict[str, object]]:
    _fake(tmp_path, "\n".join(f"echo '{json.dumps(line)}'" for line in STREAM), monkeypatch)
    ledger, log = tmp_path / ".yose" / usage.LEDGER, EventLog(tmp_path / ".yose" / "events" / "run-1.jsonl")
    assert routed(CLAUDE, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", events=log)).ok
    (row,) = usage.read(ledger)
    return [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()], row


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_the_event_files_token_lines_add_up_to_the_output_the_result_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A UI that follows the event file shows 3 output tokens for a launch that produced 800: only the first stream line of each
    message id becomes a ``tokens`` line, and the result's totals are never written."""
    lines, row = _spend(tmp_path, monkeypatch)
    assert row["output"] == 800  # the ledger is right
    assert sum(_int(x["output"]) for x in lines if x["type"] == "tokens") == 800


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_the_ledger_row_tells_cache_writes_from_fresh_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``input`` is fresh + cache read + cache write (2420) and ``cached`` is the read (2000): the 400 written (the dearest input)
    and the 20 fresh cannot be told apart, so a cap or a capacity view computed from the ledger cannot price a launch."""
    _lines, row = _spend(tmp_path, monkeypatch)
    assert (row["input"], row["cached"]) == (2420, 2000)
    assert row.get("cache_write") == 400


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_row_appended_after_a_torn_line_is_still_read(tmp_path: Path) -> None:
    """A writer died inside a line (no newline). The next append continues that line: the new row is lost with the torn one, and if
    it was a refusal the license reads open."""
    path = tmp_path / ".yose" / usage.LEDGER
    usage.append(path, {"license": "claude", "exhaustion": "none"})
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"at": 1, "lic')
    usage.append(path, {"at": NOW, "license": "claude", "model": "sonnet", "exhaustion": "window_exhausted", "resets_at": NOW + 900})
    assert usage.blocked(usage.read(path), NOW, 1800) == {"claude": NOW + 900}


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_budget_is_not_dropped_without_a_word_on_a_codex_license(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``budget_usd`` reaches only a claude launch. With a codex license in the routes the same run is launched with no cap at all and
    nothing says so: not the outcome, not the ledger row, not the event file."""
    lines = (
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "did it"}},
        {"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 20, "output_tokens": 7}},
    )
    count = _fake(tmp_path, "".join(f"echo '{json.dumps(x)}'\n" for x in lines), monkeypatch, name="codex")
    monkeypatch.setenv("HOME", str(tmp_path))
    routes = Routes(licenses=(License("codex", "codex", {"mid": Choice("gpt-mid", "medium")}),))
    ledger, log = tmp_path / ".yose" / usage.LEDGER, EventLog(tmp_path / "events.jsonl")
    outcome = routed(routes, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", budget_usd=0.5, events=log))
    said = outcome.output + ledger.read_text(encoding="utf-8") + (log.path.read_text(encoding="utf-8") if log.path.is_file() else "")
    assert _launches(count) == 0 or "budget" in said or "uncapped" in said
