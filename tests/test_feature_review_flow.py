from __future__ import annotations

from typing import TYPE_CHECKING, override

from any_land import CheckJob, CheckResult

from tests.test_feature_e2e import FEATURE, FnChecks, Scene
from yosefactory.feature.driver import Driver, ids_with_a_go
from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items, obj
from yosefactory.feature.record import Record
from yosefactory.feature.serve import FeatureSource

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from yosefactory.feature.ports import Item


def obj_list(value: object) -> list[dict[str, object]]:
    return items(value)


COMMENT = "the badge must be red, not grey, when the run is far over budget"


def _driver(scene: Scene) -> Driver:
    return Driver(scene.root / "records", scene.repo, lambda _record: scene.world())


def test_a_feature_with_a_go_is_advanced_by_the_driver_with_nobody_calling_advance(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    assert ids_with_a_go(tmp_path / "records", scene.repo) == []
    scene.start()
    assert ids_with_a_go(tmp_path / "records", scene.repo) == [FEATURE]
    _driver(scene).pass_once()
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world()).one(FEATURE)
    assert page is not None
    assert page["state"] == "ready_for_review"


def test_go_to_ready_send_back_with_a_comment_comes_back_and_is_accepted_without_merging(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}, "T101": {"badge.txt": "red\n"}})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    main_before = git(scene.repo, "rev-parse", "main").stdout.strip()
    driver.pass_once()
    first = source.one(FEATURE)
    assert first is not None
    assert first["state"] == "ready_for_review"

    source.submit(
        {"kind": "send_back", "feature": FEATURE, "comments": [{"type": "change", "text": COMMENT, "layer": "task", "ref": "T1"}]}
    )
    assert first["approved"] is False
    driver.pass_once()

    back = source.one(FEATURE)
    assert back is not None
    assert back["state"] == "ready_for_review"
    assert obj(back["review"])["comments"] != []
    assert back["tip"] != first["tip"]
    keys = {str(t["key"]).split("/")[-1]: t["state"] for t in obj_list(back["tasks"])}
    assert keys == {"T1": "merged", "T2": "merged", "T101": "merged"}
    assert len(scene.tracker.tasks) == 4
    for stored in scene.tracker.tasks.values():
        assert COMMENT not in f"{stored.title} {stored.body} {stored.acceptance}"
    assert COMMENT in Record(tmp_path / "records", "repo", FEATURE).plan_text()

    source.submit({"kind": "approve", "feature": FEATURE})
    driver.pass_once()
    accepted = source.one(FEATURE)
    assert accepted is not None
    assert accepted["approved"] is True
    assert "gh pr create" in str(accepted["merge_help"])
    assert git(scene.repo, "rev-parse", "main").stdout.strip() == main_before


def test_an_approval_of_a_feature_that_is_not_ready_is_refused(tmp_path: Path) -> None:
    scene = Scene(
        tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}, "T101": {"badge.txt": "red\n"}}, hold={f"{FEATURE}/T2"}
    )
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    source.submit({"kind": "approve", "feature": FEATURE})
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] != "ready_for_review"
    assert page["approved"] is False


def test_a_waiver_is_recorded_and_counts_as_the_owners_decision(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"nothing.txt": "x\n"}})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] != "ready_for_review"
    source.submit({"kind": "waive", "feature": FEATURE, "point": "A2", "text": "settings come later"})
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] == "ready_for_review"
    assert {e["acceptance"]: e["status"] for e in obj_list(obj(page["evidence"])["items"])}["A2"] == "waived"


class FullOnlyChecks(FnChecks):
    @override
    def run(self, job: CheckJob, /) -> CheckResult:
        broken = job.tier == "full" and (job.path / "setting.txt").is_file() and (job.path / "setting.txt").read_text() == "bad\n"
        return CheckResult(ok=not broken, report="full: setting.txt is bad" if broken else "")


def test_a_break_only_the_full_check_sees_is_bisected_reverted_reopened_and_rebuilt(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.use(FullOnlyChecks(set))
    attempts: list[str] = []

    def agent(item: Item, tree: Path, notes: Sequence[str]) -> float:
        key = item.key.split("/")[-1]
        if key == "T1":
            (tree / "badge.txt").write_text("b\n", encoding="utf-8")
        else:
            attempts.append(key)
            (tree / "setting.txt").write_text("bad\n" if len(attempts) == 1 else "good\n", encoding="utf-8")
        return 0.25

    scene.custom = agent
    scene.start()
    driver = _driver(scene)
    for _ in range(4):
        driver.pass_once()
    kinds = [e.kind for e in scene.world().integrator.events(FEATURE)]
    assert {"full_red", "culprit", "reverted"} <= set(kinds), kinds
    assert attempts == ["T2", "T2"]
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world()).one(FEATURE)
    assert page is not None
    assert page["state"] == "ready_for_review", page["state"]
    assert {str(t["key"]).split("/")[-1]: t["state"] for t in obj_list(page["tasks"])} == {"T1": "merged", "T2": "merged"}
    tip = str(page["tip"])
    assert git(scene.repo, "show", f"{tip}:setting.txt").stdout == "good\n"
