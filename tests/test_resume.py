"""A killed run resumes without redoing finished stages; a fenced writer journals nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING

import any_fence
import pytest
from any_pipeline import Flow, Limit, run_one
from sqlite_journal import SqliteJournal

from yosefactory.resume import Journaled

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

LIMIT = Limit(calls=1, seconds=10, tries=1)


class Counts:
    def __init__(self) -> None:
        self.plan = 0
        self.code = 0
        self.die = True


def _flow(counts: Counts, journal: SqliteJournal, guard: Callable[[], None]) -> Flow[str, str]:
    async def plan(task: str) -> str:
        counts.plan += 1
        return f"plan of {task}"

    async def code(plan_text: str) -> str:
        counts.code += 1
        if counts.die:
            message = "killed"
            raise RuntimeError(message)
        return f"code for {plan_text}"

    def stage(name: str, fn: Callable[[str], object]) -> Journaled[str, str]:
        return Journaled(
            name,
            fn,  # type: ignore[arg-type]
            LIMIT,
            journal=journal,
            version="1",
            guard=guard,
            input_of=_same,
            encode=_same,
            decode=_same,
        )

    return stage("plan", plan) >> stage("code", code)


def _same(text: str) -> str:
    return text


def _nothing() -> None:
    return None


async def test_a_killed_run_resumes_without_redoing_finished_stages(
    tmp_path: Path,
) -> None:
    journal = SqliteJournal(tmp_path / "j.sqlite")
    counts = Counts()
    with pytest.raises(RuntimeError, match="killed"):
        await run_one(_flow(counts, journal, _nothing), "t1", key="run-1")
    assert (counts.plan, counts.code) == (1, 1)
    counts.die = False
    result = await run_one(_flow(counts, SqliteJournal(tmp_path / "j.sqlite"), _nothing), "t1", key="run-1")
    assert result == "code for plan of t1"
    assert (counts.plan, counts.code) == (1, 2)  # plan was read back, code ran again


async def test_a_changed_input_is_not_reused(tmp_path: Path) -> None:
    journal = SqliteJournal(tmp_path / "j.sqlite")
    counts = Counts()
    counts.die = False
    await run_one(_flow(counts, journal, _nothing), "t1", key="run-1")
    await run_one(_flow(counts, journal, _nothing), "t2", key="run-1")
    assert counts.plan == 2


async def test_a_fenced_writer_journals_nothing(tmp_path: Path) -> None:
    path = tmp_path / "j.sqlite"
    fence = any_fence.connect(str(path))
    old = fence.take("run-1", "a")
    fence.take("run-1", "b")
    counts = Counts()
    counts.die = False
    with pytest.RaisesGroup(any_fence.FencedError):
        await run_one(
            _flow(counts, SqliteJournal(path), lambda: fence.check(old)),
            "t1",
            key="run-1",
        )
    assert await SqliteJournal(path).read("run-1") == ()
