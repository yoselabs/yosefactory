from __future__ import annotations

import json
import shutil
import threading
import urllib.error
import urllib.request
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from any_land import CheckJob, CheckResult

from tests.test_feature_e2e import FEATURE, SPEC, FnChecks, Scene
from yosefactory.feature.driver import Driver, ids_with_a_go
from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items, obj
from yosefactory.feature.land import Land
from yosefactory.feature.record import Record
from yosefactory.feature.serve import FeatureSource
from yosefactory.serve.intents import Inbox
from yosefactory.serve.model import ReadModel
from yosefactory.serve.web import Config, serve

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from yosefactory.feature.ports import Event, Item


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


OPENER = urllib.request.build_opener(urllib.request.HTTPHandler)
PNG_HEX = (
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)
WRITE = "import os;open(os.environ['EVIDENCE_OUT']+'/shot.png','wb').write(bytes.fromhex("
SHOT = f"{WRITE}'{PNG_HEX}'));print('shot.png\\trole=after')"


def _screenshot_scene(tmp_path: Path) -> Scene:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    spec = json.loads(json.dumps(SPEC))
    spec["points"][0] = {"id": "A1", "text": "a costly run shows a badge", "proof": "screenshot", "command": ["python3", "-c", SHOT]}
    scene.spec = spec
    return scene


def _get(source: FeatureSource, tip: str, path: str) -> tuple[bytes, str] | None:
    return source.evidence_file(FEATURE, tip, path)


def test_a_real_screenshot_is_served_through_the_server_and_nothing_else_is(tmp_path: Path) -> None:
    scene = _screenshot_scene(tmp_path)
    scene.start()
    _driver(scene).pass_once()
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    page = source.one(FEATURE)
    assert page is not None
    shots = [a for e in obj_list(obj(page["evidence"])["items"]) for a in obj_list(e["artifacts"])]
    assert shots, page["evidence"]
    path = str(shots[0]["path"])
    tip = str(page["tip"])
    found = _get(source, tip, path)
    assert found is not None
    assert found[1] == "image/png"
    assert found[0].startswith(b"\x89PNG")
    assert _get(source, tip, "../../../../etc/passwd") is None
    assert _get(source, tip, "evidence.json") is None
    assert _get(source, "0" * 40, path) is None
    assert source.evidence_file("F-20000101-0000", tip, path) is None


def test_the_http_server_serves_a_screenshot_with_safe_headers_and_refuses_other_paths(tmp_path: Path) -> None:
    scene = _screenshot_scene(tmp_path)
    scene.start()
    _driver(scene).pass_once()
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    page = source.one(FEATURE)
    assert page is not None
    path = str(next(a["path"] for e in obj_list(obj(page["evidence"])["items"]) for a in obj_list(e["artifacts"])))
    model = ReadModel(scene.repo)
    server = serve(Config(model, Inbox(scene.repo), port=0, features=source))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"{server.url}api/features/{FEATURE}/evidence/{page['tip']}/"
        with OPENER.open(base + path) as response:
            assert response.headers["Content-Type"] == "image/png"
            assert "sandbox" in response.headers["Content-Security-Policy"]
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.read().startswith(b"\x89PNG")
        for bad in ("evidence.json", "..%2F..%2Fevidence.json", "nothing.png"):
            with pytest.raises(urllib.error.HTTPError) as caught:
                OPENER.open(base + bad)
            assert caught.value.code == 404
            caught.value.close()
    finally:
        server.shutdown()
        server.server_close()


class RevertRefused(Land):
    @override
    def events(self, feature: str, after: int = 0, /) -> Sequence[Event]:
        return [replace(e, kind="revert_failed") if e.kind == "reverted" else e for e in super().events(feature, after)]


def test_a_revert_the_library_refuses_marks_the_feature_stuck_and_is_not_retried_or_reopened(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.use(FullOnlyChecks(set))
    attempts: list[str] = []

    def agent(item: Item, tree: Path, notes: Sequence[str]) -> float:
        key = item.key.split("/")[-1]
        attempts.append(key)
        name = "badge.txt" if key == "T1" else "setting.txt"
        (tree / name).write_text("b\n" if key == "T1" else "bad\n", encoding="utf-8")
        return 0.25

    scene.custom = agent
    scene.land_class = RevertRefused
    scene.start()
    driver = _driver(scene)
    for _ in range(4):
        driver.pass_once()
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world()).one(FEATURE)
    assert page is not None
    assert page["state"] == "stuck"
    assert attempts.count("T2") == 1
    questions = [str(q["id"]) for q in obj_list(page["questions"])]
    assert any(q.startswith("revert-failed-") for q in questions), questions


def test_the_base_is_a_mirror_the_factory_owns_and_an_unreadable_one_stops_and_asks(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}}, hold={f"{FEATURE}/T1", f"{FEATURE}/T2"})
    scene.start()
    driver = _driver(scene)
    driver.pass_once()
    mirror = tmp_path / "state" / "integrate" / "base.git"
    assert mirror.is_dir()
    (scene.repo / "later.txt").write_text("x\n", encoding="utf-8")
    git(scene.repo, "add", "-A")
    git(scene.repo, "commit", "-q", "-m", "main moves in the source")
    shutil.rmtree(mirror)
    assert driver.pass_once() == []
    questions = [q.id for q in Record(tmp_path / "records", "repo", FEATURE).questions()]
    assert "source-unreadable" in questions


def _advance_main(repo: Path, name: str) -> str:
    (repo / name).write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def test_a_second_feature_starts_from_the_updated_main_of_origin_and_the_first_keeps_its_base(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(scene.repo), str(origin))
    git(scene.repo, "remote", "add", "origin", str(origin))
    land = scene.land()
    first = land.open_feature("F-20261231-0001", "main")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "t")
    moved = _advance_main(other, "merged-by-owner.txt")
    git(other, "push", "-q", "origin", "HEAD:main")
    second = land.open_feature("F-20261231-0002", "main")
    assert second == moved
    assert first != second
    assert land.inner.events("F-20261231-0001")[0].data["base"] == first
    assert not (tmp_path / "state" / "integrate" / "base.git").exists()


def test_without_an_origin_the_mirror_follows_the_source_when_a_feature_opens(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})
    land = scene.land()
    first = land.open_feature("F-20261231-0001", "main")
    moved = _advance_main(scene.repo, "later.txt")
    assert land.open_feature("F-20261231-0002", "main") == moved
    assert first != moved
