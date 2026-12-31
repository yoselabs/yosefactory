from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING, override

import pytest
from any_slot import Config, Pool
from any_slot.fakes import Script

from tests.test_feature_runner_builder import FEATURE, ITEM, FakeProcs
from yosefactory import given_slot
from yosefactory.feature.controller import BusyError, World, advance, split_only
from yosefactory.feature.derive import Inputs, derive
from yosefactory.feature.ports import Event, Item, Run, Status
from yosefactory.feature.record import Feature, Record
from yosefactory.feature.runner_builder import RunnerBuilder, Wiring
from yosefactory.feature.stand_ins import CommandProver, GitIntegrator, JsonBuilder, JsonTracker, git

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

FEATURE_ID = "F-20261231-0001"
HOLD = (
    "import sys,time;from pathlib import Path;from process_lock import ProcessLock;"
    "ProcessLock.acquire_exclusive(Path(sys.argv[1]));print(1,flush=True);time.sleep(30)"
)


def _inputs(events: list[Event], items: list[Item], runs: dict[str, list[Run]]) -> Inputs:
    feature = Feature(FEATURE_ID, spec_revision=1, planned="x", branch="b")
    return Inputs(feature, None, items, runs, events, Status("tip"), [], [])


def test_a_second_pass_while_one_is_running_is_refused_not_run_beside_it(tmp_path: Path) -> None:
    record = Record(tmp_path, "r", FEATURE_ID)
    record.dir.mkdir(parents=True)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            HOLD,
            str(record.dir / "advance.lock"),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "1"
        world = World(
            record,
            JsonTracker(tmp_path / "t.json"),
            JsonBuilder(tmp_path / "b.json", tmp_path, lambda *_a: 0.0),
            GitIntegrator(tmp_path, tmp_path / "i", lambda _t: (True, ""), lambda _t: (True, "")),
            CommandProver(tmp_path, tmp_path / "e", lambda _a, _c: (0, "")),
        )
        with pytest.raises(BusyError):
            advance(world)
    finally:
        holder.kill()
        holder.wait()
        if holder.stdout is not None:
            holder.stdout.close()


def test_a_tip_red_is_not_hidden_by_a_later_event_about_another_task() -> None:
    events = [Event(1, "merged", "F/T1", head="a"), Event(2, "tip_red"), Event(3, "conflict", "F/T2", head="b")]
    assert derive(_inputs(events, [], {})).tip_red is True
    assert derive(_inputs([*events, Event(4, "merged", "F/T2", head="c")], [], {})).tip_red is False


def test_a_reverted_task_is_built_again_even_though_the_tracker_closed_it() -> None:
    item = Item("F/T1", "t", "a", "b", (), (), "F", closed=True)
    run = Run("F/T1", 1, "built", "h1")
    events = [Event(1, "merged", "F/T1", head="h1"), Event(2, "reverted", "F/T1", head="h1")]
    view = derive(_inputs(events, [item], {"F/T1": [run]}))
    assert view.tasks[0].state != "merged"


def test_a_kill_after_the_row_is_saved_but_before_the_slot_is_taken_finds_the_same_run_again(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text(".venv/\n.yose/\n", encoding="utf-8")
    (repo / "README").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    pool = Pool(
        repo,
        Script(),
        {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        Config(root=tmp_path / "slots", state=tmp_path / "st", min_free_gb=0.0),
    )
    wiring = Wiring(tmp_path / "runs.json", repo, repo / "w.yaml", FEATURE)

    class Killed(FakeProcs):
        @override
        def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None:
            raise KeyboardInterrupt

    builder = RunnerBuilder(wiring, pool, Killed(repo))
    with pytest.raises(KeyboardInterrupt):
        builder.start(ITEM, base, [])
    again = RunnerBuilder(wiring, pool, FakeProcs(repo))
    [run] = again.runs(ITEM.key)
    assert run.n == 1
    assert given_slot.lookup(repo, f"{FEATURE}-T1-1") is not None


def test_splitting_alone_keeps_the_plan_and_files_and_starts_nothing(tmp_path: Path) -> None:
    from tests.test_feature_e2e import PLAN, SPEC, Scene, _model  # noqa: PLC0415

    scene = Scene(tmp_path, {})
    scene.start()
    tasks, problems, _ = split_only(scene.record, _model(SPEC, PLAN))
    assert problems == []
    assert [t.key for t in tasks]
    assert scene.record.plan_text()
    assert scene.record.feature_json().planned == ""
    assert not (scene.root / "state" / "tracker.json").exists()
