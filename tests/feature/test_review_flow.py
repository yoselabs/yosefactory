from __future__ import annotations

import http.client
import json
import shutil
import threading
import urllib.error
import urllib.request
from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from any_land import CheckJob, CheckResult, SourceUnreadableError

from tests.feature.test_e2e import FEATURE, SPEC, FnChecks, Scene
from yosefactory.feature import reviewing
from yosefactory.feature.controller import World, observe, settle
from yosefactory.feature.derive import derive
from yosefactory.feature.driver import Driver, ids_with_a_go
from yosefactory.feature.gitrun import git
from yosefactory.feature.intents import IntentError, StaleTipError
from yosefactory.feature.jsonx import items, obj, strs
from yosefactory.feature.land import Land
from yosefactory.feature.record import Record
from yosefactory.feature.review.serve import FeatureSource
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

    source.submit({"kind": "approve", "feature": FEATURE, "tip": back["tip"]})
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
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert "approve" not in strs(page, "can")
    with pytest.raises(StaleTipError, match="not ready for review"):
        source.submit({"kind": "approve", "feature": FEATURE, "tip": page["tip"]})
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] != "ready_for_review"
    assert page["approved"] is False
    assert page["intents"] == [], "a refused approval is not kept as if it were waiting"


def test_an_approval_that_goes_stale_after_it_was_sent_says_so_and_a_send_back_marks_its_comment_done_when_its_task_merges(
    tmp_path: Path,
) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}, "T101": {"badge.txt": "red\n"}})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    first = source.one(FEATURE)
    assert first is not None
    assert {"approve", "send_back", "comment"} <= set(strs(first, "can"))
    source.submit(
        {"kind": "send_back", "feature": FEATURE, "comments": [{"type": "change", "text": COMMENT, "layer": "task", "ref": "T1"}]}
    )
    source.submit({"kind": "approve", "feature": FEATURE, "tip": first["tip"]})
    mid = source.one(FEATURE)
    assert mid is not None
    assert [i["state"] for i in obj_list(mid["intents"])] == ["pending", "pending"]
    assert [c["done"] for c in obj_list(obj(mid["review"])["comments"])] == [False]
    driver.pass_once()
    back = source.one(FEATURE)
    assert back is not None
    assert [c["done"] for c in obj_list(obj(back["review"])["comments"])] == [True]
    states = [(i["kind"], i["state"]) for i in obj_list(back["intents"])]
    assert states[0] == ("send_back", "applied")
    assert states[1] == ("approve", "refused")
    assert "sent changes back" in str(obj_list(back["intents"])[1]["note"])
    assert back["approved"] is False, "the approval was of the old tip"


def test_a_waiver_is_recorded_and_counts_as_the_owners_decision(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"nothing.txt": "x\n"}})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["state"] != "ready_for_review"
    source.submit({"kind": "waive", "feature": FEATURE, "point": "A2", "text": "settings come later", "tip": page["tip"]})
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
    spec["points"][0] = {
        "id": "A1",
        "text": "a costly run shows a badge",
        "plain": "A costly run has a badge on the board",
        "proof": "screenshot",
        "command": ["python3", "-c", SHOT],
    }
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


def test_an_unreadable_base_stops_and_asks(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}}, hold={f"{FEATURE}/T1", f"{FEATURE}/T2"})
    scene.start()
    driver = _driver(scene)
    driver.pass_once()
    mirror = tmp_path / "base.git"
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
    land.base_from = ""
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


def test_without_an_origin_or_a_base_from_there_is_no_base_and_the_feature_stops(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})
    land = scene.land()
    land.base_from = ""
    with pytest.raises(SourceUnreadableError, match="no origin"):
        land.open_feature("F-20261231-0001", "main")


def _opened_on_origin(tmp_path: Path) -> tuple[Scene, Land, Path]:
    scene = Scene(tmp_path, {})
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(scene.repo), str(origin))
    git(scene.repo, "remote", "add", "origin", str(origin))
    land = scene.land()
    land.base_from = ""
    land.open_feature(FEATURE, "main")
    land.status(FEATURE)
    return scene, land, origin


def test_an_origin_that_changes_after_the_go_stops_the_feature_with_the_reason(tmp_path: Path) -> None:
    scene, land, _ = _opened_on_origin(tmp_path)
    git(scene.repo, "config", "remote.origin.url", str(tmp_path / "evil.git"))
    with pytest.raises(SourceUnreadableError, match="origin changed"):
        land.status(FEATURE)


def test_a_git_config_rewrite_cannot_redirect_the_recorded_base(tmp_path: Path) -> None:
    _, land, origin = _opened_on_origin(tmp_path)
    git(land.clone, "config", f"url.{tmp_path / 'evil.git'}.insteadOf", str(origin))
    with pytest.raises(SourceUnreadableError, match="rewrites"):
        land.status(FEATURE)


def _ready(tmp_path: Path) -> tuple[Scene, FeatureSource, Driver, str]:
    red = {"badge.txt": "red\n"}
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}, "T101": red, "T201": red})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    return scene, source, driver, str(page["tip"])


def test_an_intent_without_the_tip_or_with_an_older_one_is_refused(tmp_path: Path) -> None:
    _, source, _, tip = _ready(tmp_path)
    for kind in ("approve", "waive", "look"):
        with pytest.raises(IntentError):
            source.submit({"kind": kind, "feature": FEATURE, "point": "A1", "text": "x"})
        with pytest.raises(IntentError, match="changed since you opened it"):
            source.submit({"kind": kind, "feature": FEATURE, "point": "A1", "text": "x", "tip": "0" * 40})
    assert source.submit({"kind": "approve", "feature": FEATURE, "tip": tip})["state"] == "pending"


def test_an_approval_replayed_after_the_feature_moved_on_never_approves_the_newer_tip(tmp_path: Path) -> None:
    _, source, driver, tip = _ready(tmp_path)
    source.submit({"kind": "approve", "feature": FEATURE, "tip": tip})
    source.submit({"kind": "send_back", "feature": FEATURE, "comments": [{"type": "fix", "text": COMMENT, "layer": "1", "ref": "T1"}]})
    driver.pass_once()
    record = Record(tmp_path / "records", "repo", FEATURE)
    page = source.one(FEATURE)
    assert page is not None
    assert page["tip"] != tip
    assert record.feature_json().approved_tip == ""
    assert page["approved"] is False


def test_a_waiver_belongs_to_the_tip_it_was_given_on(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"nothing.txt": "x\n"}, "T201": {"setting.txt": "s\n"}})
    scene.start()
    driver = _driver(scene)
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    first = source.one(FEATURE)
    assert first is not None
    source.submit({"kind": "waive", "feature": FEATURE, "point": "A2", "text": "later", "tip": first["tip"]})
    driver.pass_once()
    ready = source.one(FEATURE)
    assert ready is not None
    assert ready["state"] == "ready_for_review"
    source.submit({"kind": "send_back", "feature": FEATURE, "comments": [{"type": "change", "text": COMMENT, "layer": "1", "ref": "T2"}]})
    driver.pass_once()
    after = source.one(FEATURE)
    assert after is not None
    assert after["tip"] != first["tip"]
    assert {e["acceptance"]: e["status"] for e in obj_list(obj(after["evidence"])["items"])}["A2"] != "waived"


def test_a_send_back_replayed_after_a_kill_between_the_plan_and_the_filing_is_planned_once(tmp_path: Path) -> None:
    _, source, driver, _ = _ready(tmp_path)
    source.submit({"kind": "send_back", "feature": FEATURE, "comments": [{"type": "fix", "text": COMMENT, "layer": "1", "ref": "T1"}]})
    record = Record(tmp_path / "records", "repo", FEATURE)
    before = record.plan_text()
    rows = json.loads(before)
    reviewing.apply_intents(record, "tip", "building")
    after = json.loads(record.plan_text())
    assert len(after) == len(rows) + 1
    record.mark_applied(0)
    reviewing.apply_intents(record, "tip", "building")
    assert len(json.loads(record.plan_text())) == len(after)
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    keys = [str(t["key"]).split("/")[-1] for t in obj_list(page["tasks"])]
    assert keys.count("T101") == 1
    assert page["state"] == "ready_for_review"


def test_a_torn_last_line_in_the_intent_log_is_set_aside_and_shown_without_stopping_anything(tmp_path: Path) -> None:
    _, source, driver, tip = _ready(tmp_path)
    record = Record(tmp_path / "records", "repo", FEATURE)
    with (record.dir / "intents.jsonl").open("a", encoding="utf-8") as stream:
        stream.write('{"kind": "approve", "feature": "F-2026')
    source.submit({"kind": "approve", "feature": FEATURE, "tip": tip})
    driver.pass_once()
    assert record.torn_intents() != []
    assert [q.id for q in record.questions() if not q.answer] == ["intents-torn"]
    assert record.feature_json().approved_tip == tip
    assert source.one(FEATURE) is not None


def test_the_http_server_answers_409_for_a_stale_tip_and_keeps_a_send_back_from_an_older_version(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    _driver(scene).pass_once()
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    server = serve(Config(ReadModel(scene.repo), Inbox(scene.repo), port=0, features=source))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        token = json.loads(OPENER.open(f"{server.url}api/session").read())["token"]

        def post(body: dict[str, object]) -> int:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
            headers = {"Content-Type": "application/json", "X-Yose-Token": token}
            connection.request("POST", "/api/intents", json.dumps(body), headers)
            response = connection.getresponse()
            response.read()
            connection.close()
            return response.status

        assert post({"kind": "approve", "feature": FEATURE, "tip": "0" * 40}) == 409
        assert post({"kind": "approve", "feature": FEATURE}) == 400
        comment = {"type": "fix", "text": COMMENT, "layer": "1", "ref": "T1"}
        assert post({"kind": "send_back", "feature": FEATURE, "tip": "0" * 40, "comments": [comment]}) == 202
    finally:
        server.shutdown()
        server.server_close()


def test_the_feature_cost_limit_starts_nothing_new_marks_it_stuck_with_the_amount_and_asks(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}}, slots=1)

    def expensive(item: Item, tree: Path, notes: Sequence[str]) -> float:
        name = "badge.txt" if item.key.endswith("T1") else "setting.txt"
        (tree / name).write_text("x\n", encoding="utf-8")
        return 10.0

    scene.custom = expensive
    scene.start()

    def world() -> World:
        return replace(scene.world(), feature_cap_usd=5.0)

    for _ in range(3):
        settle(world())
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: world()).one(FEATURE)
    assert page is not None
    states = {str(t["key"]).split("/")[-1]: t["state"] for t in obj_list(page["tasks"])}
    assert states["T2"] != "merged", states
    assert page["state"] == "stuck"
    assert [q.id for q in Record(tmp_path / "records", "repo", FEATURE).questions()] == ["cost-cap"]
    assert "10.00/5.00" in str(observe(world()) and derive(observe(world())).needs_you)


class BoomError(RuntimeError):
    pass


def test_the_driver_survives_any_exception_shows_it_and_retries_with_a_growing_delay(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    other = Record(tmp_path / "records", "repo", "F-20261231-0002")
    other.write_feature(replace(other.feature_json(), spec_revision=1))
    now = [0.0]
    calls: list[str] = []

    def world_for(record: Record) -> World:
        calls.append(record.feature)
        if record.feature == "F-20261231-0002":
            message = "the second feature is broken"
            raise BoomError(message)
        return scene.world()

    driver = Driver(tmp_path / "records", scene.repo, world_for, lambda: now[0])
    driver.pass_once()
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world()).one(FEATURE)
    assert page is not None
    assert page["state"] == "ready_for_review"
    asked = [q for q in other.questions() if q.id == "driver-failed"]
    assert asked
    assert "BoomError: the second feature is broken" in asked[0].text
    assert calls.count("F-20261231-0002") == 1
    driver.pass_once()
    assert calls.count("F-20261231-0002") == 1
    now[0] = 31.0
    driver.pass_once()
    assert calls.count("F-20261231-0002") == 2
    now[0] = 31.0 + 59.0
    driver.pass_once()
    assert calls.count("F-20261231-0002") == 2
    now[0] = 31.0 + 61.0
    driver.pass_once()
    assert calls.count("F-20261231-0002") == 3
