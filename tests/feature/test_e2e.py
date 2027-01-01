from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from any_land import CheckJob, CheckResult
from any_proof import StreamRunner
from any_tracker.graph_testing import FakeGraph
from any_tracker.testing import FakeDispatch, FakeTracker

from tests.feature.fakes import JsonBuilder
from yosefactory import git_env
from yosefactory.feature.building.looping import Where, make_loop
from yosefactory.feature.controller import World, advance, observe, settle
from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items, obj
from yosefactory.feature.land import Land
from yosefactory.feature.ports import Tasks
from yosefactory.feature.proof import AnyProver
from yosefactory.feature.record import Record
from yosefactory.feature.review.serve import FeatureSource
from yosefactory.feature.review.view import Extra, feature_view, merges_from_git
from yosefactory.feature.shaping import steps

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from any_tracker import Claim, Held

    from yosefactory.feature.ports import Item

FEATURE = "F-20261231-0001"

POLICY = 'enabled = true\nquick = ["quick"]\nfull = ["full"]\nfull_interval_s = 0\ntests = ["tests/*"]\n'


class FnChecks:
    def __init__(self, red_files: Callable[[], set[str]]) -> None:
        self.red_files = red_files

    def run(self, job: CheckJob, /) -> CheckResult:
        bad = sorted(name for name in self.red_files() if (job.path / name).exists())
        return CheckResult(ok=not bad, report=f"{job.tier} red: {bad}" if bad else "")


WORDS = "when a run burns way more tokens than usual I want the board to show a badge and let me see which step"

SPEC: dict[str, object] = {
    "title": "Badge for costly runs",
    "intents": [{"id": "I1", "quote": "I want the board to show a badge"}],
    "decisions": [
        {"id": "D1", "text": "what counts as way more", "cost": "cheap", "mode": "asked", "value": "", "default": "twice the median"}
    ],
    "points": [
        {
            "id": "A1",
            "text": "a costly run shows a badge",
            "plain": "A costly run has a badge on the board",
            "proof": "command",
            "command": ["test", "-f", "badge.txt"],
        },
        {
            "id": "A2",
            "text": "the threshold is a setting",
            "plain": "You can change what counts as costly",
            "decisions": ["D1"],
            "proof": "command",
            "command": ["test", "-f", "setting.txt"],
        },
    ],
}


def task(key: str, serves: str, touches: Sequence[str] = (), needs: Sequence[str] = (), brief: str = "do the work") -> dict[str, object]:
    return {
        "key": key,
        "title": f"task {key}",
        "size": "s",
        "serves": [serves],
        "touches": list(touches),
        "needs": list(needs),
        "brief": brief,
    }


PLAN: dict[str, object] = {
    "tasks": [task("T1", "A1", ["badge.txt"], brief="write badge"), task("T2", "A2", ["setting.txt"], brief="write setting")]
}


def _model(spec: dict[str, object], plan: dict[str, object], objections: Sequence[dict[str, object]] = ()) -> Callable[[str, str], str]:
    def answer(role: str, prompt: str) -> str:
        if role == "plan":
            return json.dumps(plan)
        if role == "review":
            return json.dumps({"objections": list(objections), "questions": []})
        return json.dumps(spec)

    return answer


class Scene:
    def __init__(self, root: Path, files: dict[str, dict[str, str]], *, slots: int = 2, hold: set[str] | None = None) -> None:
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "README").write_text("hello\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
        (self.repo / ".config").mkdir()
        (self.repo / ".config" / "yose-integrate.toml").write_text(POLICY, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base_mirror = root / "base.git"
        git(root, "clone", "-q", "--bare", str(self.repo), str(self.base_mirror))
        self.root = root
        self.files = files
        self.fail: set[str] = set()
        self.record = Record(root / "records", "repo", FEATURE)
        self.hold = hold if hold is not None else set()
        self.slots = slots
        self.red: set[str] = set()
        self.override: FnChecks | None = None
        self.spec = SPEC
        self.land_class: type[Land] = Land
        self.tracker = FakeTracker()
        self.tasks = Tasks(self.tracker, FakeGraph(self.tracker), FakeDispatch(self.tracker))
        self.custom: Callable[[Item, Path, Sequence[str]], float] | None = None

    def agent(self, item: Item, tree: Path, notes: Sequence[str]) -> float:
        if self.custom is not None:
            return self.custom(item, tree, notes)
        key = item.key.split("/")[-1]
        if key in self.fail:
            message = "agent crashed"
            raise RuntimeError(message)
        for name, text in self.files.get(key, {}).items():
            (tree / name).write_text(text, encoding="utf-8")
        return 0.25

    def checks(self) -> FnChecks:
        return self.override or FnChecks(lambda: self.red)

    def use(self, checks: FnChecks) -> None:
        self.override = checks

    def land(self) -> Land:
        made = self.land_class(self.root / "state" / "integrate", self.repo, self.checks(), dict(os.environ))
        made.base_from = str(self.base_mirror)
        return made

    def world(self) -> World:
        state = self.root / "state"
        builder = JsonBuilder(state / "runs.json", self.repo, self.agent, self.hold)
        land = self.land()
        return World(
            self.record,
            self.tasks,
            make_loop(self.record, self.tasks, builder, land, Where(state / "loop", self.slots)),
            builder,
            land,
            AnyProver(self.repo, state / "evidence", state / "scratch", StreamRunner()),
            None,
            _model(self.spec, PLAN),
            self.slots,
        )

    def start(self) -> None:
        if git(self.repo, "remote", check=False).stdout.strip() == "":
            git(self.repo, "remote", "add", "origin", str(self.base_mirror))
            git(self.repo, "fetch", "-q", "origin")
        self.record.say(WORDS, by="coordinator")
        spec, problems = steps.propose_spec(_model(self.spec, PLAN), self.record)
        assert problems == [], problems
        assert steps.grill(_model(self.spec, PLAN), self.record, enough=True).ready
        assert steps.go(self.record, "main", 2.0, by="coordinator") == []
        assert spec.points


def test_a_normal_feature_goes_from_words_to_ready(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    assert report.view.state == "ready_for_review", report
    assert [t.state for t in report.view.tasks] == ["merged", "merged"]
    assert report.view.cost_usd == pytest.approx(0.5)
    tip = git(scene.repo, "rev-parse", f"refs/yose/feature/{FEATURE}").stdout.strip()
    tree = subprocess.run(
        ("git", "ls-tree", "--name-only", tip), cwd=scene.repo, env=git_env.for_repo(), capture_output=True, text=True, check=True
    )
    assert {"badge.txt", "setting.txt"} <= set(tree.stdout.split())


class KilledError(Exception):
    pass


class DyingDispatch(FakeDispatch):
    @override
    def close_claimed(self, claim: Claim, reason: str, /) -> Held:
        raise KilledError


class DyingIntegrator(Land):
    @override
    def submit(self, feature: str, task: str, head: str, started_from: str, ref: str, /) -> None:
        super().submit(feature, task, head, started_from, ref)
        raise KilledError


def _dying_tasks(scene: Scene) -> Tasks:
    return Tasks(scene.tracker, FakeGraph(scene.tracker), DyingDispatch(scene.tracker))


def _states(scene: Scene) -> dict[str, str]:
    report = advance(scene.world())
    assert report.view is not None
    return {t.key.split("/")[-1]: t.state for t in report.view.tasks}


def test_overlapping_files_become_a_dependency_not_a_conflict(tmp_path: Path) -> None:
    plan: dict[str, object] = {"tasks": [task("T1", "A1", ["x.py"]), task("T2", "A2", ["x.py"]), task("T3", "A2", ["y.py"])]}
    scene = Scene(tmp_path, {})
    scene.start()
    world = scene.world()
    world = replace(world, ask=_model(SPEC, plan))
    advance(world)
    items = {i.key.split("/")[-1]: i for i in observe(world).items}
    assert items["T2"].needs == (f"{FEATURE}/T1",)
    assert items["T1"].needs == ()


def test_a_failed_subtask_parks_alone_and_the_rest_continue(tmp_path: Path) -> None:
    plan: dict[str, object] = {"tasks": [task("T1", "A1"), task("T2", "A2"), task("T3", "A2", needs=["T2"])]}
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.fail = {"T2"}
    scene.start()
    world = scene.world()
    world = replace(world, ask=_model(SPEC, plan))
    report = settle(world)
    assert report.view is not None
    states = {t.key.split("/")[-1]: t.state for t in report.view.tasks}
    assert states == {"T1": "merged", "T2": "parked", "T3": "waiting"}
    assert report.view.state == "building"
    assert f"parked:{FEATURE}/T2" in report.view.needs_you
    assert [q.id for q in scene.record.questions()] == [f"parked-{FEATURE}/T2"]


def test_a_merge_conflict_sends_the_task_back_to_run_from_the_new_tip(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})

    def agent(item: Item, tree: Path, notes: Sequence[str]) -> float:
        name = tree / "shared.txt"
        key = item.key.split("/")[-1]
        name.write_text((name.read_text(encoding="utf-8") if name.exists() else "") + f"{key}\n", encoding="utf-8")
        (tree / ("badge.txt" if key == "T1" else "setting.txt")).write_text("x\n", encoding="utf-8")
        return 0.1

    scene.custom = agent
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    assert report.view.state == "ready_for_review", report
    runs = scene.world().builder.runs(f"{FEATURE}/T2")
    assert len(runs) == 2
    assert git(scene.repo, "show", f"refs/yose/feature/{FEATURE}:shared.txt").stdout.split() == ["T1", "T2"]


@pytest.mark.parametrize("dying", ["tracker", "integrator"])
def test_a_kill_at_any_point_is_repaired_by_the_next_pass(tmp_path: Path, dying: str) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    state = tmp_path / "state"
    world = scene.world()
    tasks = _dying_tasks(scene) if dying == "tracker" else world.tasks
    land = world.integrator
    if dying == "integrator":
        land = DyingIntegrator(state / "integrate", scene.repo, scene.checks(), dict(os.environ))
        land.base_from = str(scene.base_mirror)
    killed = World(
        world.record,
        tasks,
        make_loop(world.record, tasks, world.builder, land, Where(state / "loop", 2)),
        world.builder,
        land,
        world.prover,
        None,
        world.ask,
        2,
    )
    with pytest.raises(KilledError):
        settle(killed)
    report = settle(scene.world())
    assert report.view is not None
    assert report.view.state == "ready_for_review", report
    merges = [e for e in scene.world().integrator.events(FEATURE) if e.kind == "merged"]
    assert sorted(e.task for e in merges) == [f"{FEATURE}/T1", f"{FEATURE}/T2"]


def test_no_more_tasks_start_than_there_are_slots(tmp_path: Path) -> None:
    held = {f"{FEATURE}/T1", f"{FEATURE}/T2"}
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}}, slots=1, hold=held)
    scene.start()
    world = scene.world()
    advance(world)
    assert world.builder.running() == 1
    advance(world)
    assert world.builder.running() == 1
    first = next(k for k in sorted(held) if any(r.state == "running" for r in world.builder.runs(k)))
    item = next(i for i in observe(world).items if i.key == first)
    assert isinstance(world.builder, JsonBuilder)
    scene.hold.discard(first)
    world.builder.finish(item)
    settle(world)
    assert world.builder.running() == 1


def test_a_plan_that_repeats_the_owners_words_is_refused_and_filed_nowhere(tmp_path: Path) -> None:
    leaky: dict[str, object] = {"tasks": [task("T1", "A1", brief=WORDS), task("T2", "A2")]}
    scene = Scene(tmp_path, {})
    scene.start()
    world = scene.world()
    world = replace(world, ask=_model(SPEC, leaky))
    report = advance(world)
    assert report.did == ("plan:leak",)
    assert observe(world).items == []
    assert not scene.tracker.tasks
    assert [q.id for q in scene.record.questions()] == ["plan-leak"]


def test_a_red_quick_check_keeps_the_task_off_the_branch(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.red = {"badge.txt"}
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    assert {t.key.split("/")[-1]: t.state for t in report.view.tasks} == {"T1": "parked", "T2": "merged"}
    tree = git(scene.repo, "ls-tree", "-r", "--name-only", f"refs/yose/feature/{FEATURE}").stdout.split()
    assert "setting.txt" in tree
    assert "badge.txt" not in tree


def test_the_spec_gate_refuses_a_quote_the_owner_never_said_and_a_defaulted_costly_decision(tmp_path: Path) -> None:
    bad = {
        **SPEC,
        "intents": [{"id": "I1", "quote": "something nobody said"}],
        "decisions": [{"id": "D", "text": "t", "cost": "costly", "mode": "defaulted"}],
    }
    scene = Scene(tmp_path, {})
    scene.record.say(WORDS, by="coordinator")
    spec, problems = steps.propose_spec(_model(bad, PLAN), scene.record)
    assert spec.revision == 1
    assert "I1: quote is not in the stored words" in problems
    assert "D: a costly decision may not be defaulted" in problems
    assert scene.record.spec() is None


def test_grilling_revises_until_no_sure_objection_is_left(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})
    scene.record.say(WORDS, by="coordinator")
    steps.propose_spec(_model(SPEC, PLAN), scene.record)
    calls: Iterator[list[dict[str, object]]] = iter([[{"text": "A2 has no threshold value", "sure": True}], []])

    def model(role: str, prompt: str) -> str:
        if role == "review":
            return json.dumps({"objections": next(calls), "questions": []})
        return json.dumps(SPEC)

    result = steps.grill(model, scene.record, enough=True)
    assert result.ready
    assert result.spec.decisions[0].mode == "defaulted"
    assert steps.go(scene.record, "main", 1.0, by="coordinator") == []
    assert scene.record.feature_json().spec_revision == result.spec.revision


def test_the_review_view_carries_points_tasks_merges_and_hunks(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    world = scene.world()
    report = settle(world)
    assert report.view is not None
    inputs = observe(world)
    base = git(scene.repo, "rev-parse", "main").stdout.strip()
    merges = merges_from_git(scene.repo, base, report.view.tip)
    page = feature_view(inputs, report.view, base, Extra(merges))
    assert page["state"] == "ready_for_review"
    assert page["counts"] == {"tasks": 2, "merged": 2, "stuck": 0}
    assert [m["task"] for m in items(page["merges"])] == [f"{FEATURE}/T1", f"{FEATURE}/T2"]
    first_file = items(merges[0]["files"])[0]
    assert (first_file["path"], first_file["adds"]) == ("badge.txt", 1)
    assert items(first_file["hunks"])[0]["lines"] == [{"t": "add", "text": "b", "n": 1}]
    assert {p["status"] for p in items(obj(page["spec"])["points"])} == {"proven"}


def test_the_server_serves_the_feature_view_and_takes_intents(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    settle(scene.world())
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    assert [row["id"] for row in source.listing()] == [FEATURE]
    assert {"spec", "tasks", "merges", "evidence", "review"} <= set(source.listing()[0])
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] == "ready_for_review"
    assert source.one("F-20000101-0000") is None
    assert source.submit({"kind": "approve", "feature": FEATURE, "tip": page["tip"]}) == {"state": "pending", "kind": "approve"}
    with pytest.raises(ValueError, match="no such feature"):
        source.submit({"kind": "approve", "feature": "F-20000101-0000"})


def test_a_hand_resolved_merge_shows_its_fix_inside_its_own_subtask(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "f.txt").write_text("side\n", encoding="utf-8")
    git(repo, "commit", "-qam", "side")
    git(repo, "checkout", "-q", "main")
    (repo / "f.txt").write_text("main\n", encoding="utf-8")
    git(repo, "commit", "-qam", "main")
    git(repo, "merge", "--no-commit", "--no-ff", "side", check=False)
    (repo / "f.txt").write_text("both\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Merge side\n\nTask: F-1/T1")
    merges = merges_from_git(repo, base, "HEAD")
    assert [m["task"] for m in merges] == ["F-1/T1"]
    fix = items(merges[0]["fixes"])[0]
    assert fix["path"] == "f.txt"
    assert fix["adds"] == 1 or fix["adds"] == 2


class ParentInReady(FakeDispatch):
    @override
    def ready(self, label: str, /) -> Sequence[Held]:
        parent = [h for h in self.tracker.list(f"feature:{FEATURE}") if h.key == FEATURE and not h.closed]
        return [*parent, *super().ready(label)]


def test_the_feature_parent_is_never_taken_as_work_even_when_the_tracker_lists_it_ready(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.tasks = Tasks(scene.tracker, FakeGraph(scene.tracker), ParentInReady(scene.tracker))
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    assert report.view.state == "ready_for_review", report
    assert [t.state for t in report.view.tasks] == ["merged", "merged"]
    parent = next(h for h in scene.tracker.list(f"feature:{FEATURE}") if h.key == FEATURE)
    assert not parent.holder
    assert not parent.closed or report.view.state == "ready_for_review"
