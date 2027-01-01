from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.feature.test_e2e import FEATURE, Scene
from yosefactory.feature import receipts
from yosefactory.feature.controller import settle
from yosefactory.feature.driver import Driver
from yosefactory.feature.gitrun import git
from yosefactory.feature.model import Point, Spec
from yosefactory.feature.publish import (
    Leaks,
    Published,
    Publisher,
    PublishFailedError,
    PublishRefusedError,
    body_of,
    enabled_on,
    gitleaks,
    private_words,
    repeats,
    scan,
    slug_of,
    title_of,
)
from yosefactory.feature.record import Feature, Question, Record
from yosefactory.feature.review.serve import FeatureSource
from yosefactory.lowering import trust
from yosefactory.serve.intents import append_line

if TYPE_CHECKING:
    from collections.abc import Sequence

    from yosefactory.feature.ports import Item

ID = "F-20261231-0001"
SPEC = Spec(1, "Louder badge", (), (), (Point("P1", "the badge is red when far over budget", "test"),))


class Gh:
    def __init__(self, existing: str = "") -> None:
        self.calls: list[tuple[tuple[str, ...], str]] = []
        self.existing = existing

    def __call__(self, argv: Sequence[str], body: str) -> tuple[int, str]:
        self.calls.append((tuple(argv), body))
        if "GET" in argv:
            return 0, self.existing
        return 0, "https://github.com/acme/app/pull/9\n"


def _repo(tmp_path: Path, message: str = "add the badge", content: str = "badge\n") -> tuple[Path, Path, str]:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "badge.txt").write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    tip = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "update-ref", f"refs/yose/feature/{ID}", tip)
    return repo, origin, tip


def _clean(_repo: Path, _base: str, _tip: str) -> str:
    return ""


def _publisher(repo: Path, gh: Gh, leaks: Leaks = _clean) -> Publisher:
    return Publisher(repo, gh, lambda _url: "acme/app", leaks)


def _feature(tip: str) -> Feature:
    return Feature(ID, base="main", approved_tip=tip)


def test_the_accepted_commit_is_pushed_by_hash_and_a_pull_request_is_opened_from_records_only(tmp_path: Path) -> None:
    repo, origin, tip = _repo(tmp_path)
    gh = Gh()
    done = _publisher(repo, gh).publish(_feature(tip), SPEC, ["a 4 MB video in demo/"])
    assert done.url.endswith("/pull/9")
    assert git(origin, "rev-parse", f"refs/heads/yose/feature/{ID}").stdout.strip() == tip
    create = next(c for c in gh.calls if "POST" in c[0])
    assert "title=Louder badge" in create[0]
    assert "base=main" in create[0]
    assert "a 4 MB video in demo/" in create[1]
    assert "merge" not in " ".join(create[0]).replace("merges", "")


def test_a_second_publish_finds_the_branch_and_the_pull_request_and_opens_nothing_new(tmp_path: Path) -> None:
    repo, _origin, tip = _repo(tmp_path)
    first = Gh()
    _publisher(repo, first).publish(_feature(tip), SPEC)
    again = Gh(existing="https://github.com/acme/app/pull/9\n")
    assert _publisher(repo, again).publish(_feature(tip), SPEC).url.endswith("/pull/9")
    assert not any("POST" in c[0] for c in again.calls)


def test_a_secret_in_a_commit_message_or_in_the_change_refuses_before_anything_is_pushed(tmp_path: Path) -> None:
    repo, origin, tip = _repo(tmp_path, message="use token ghp_" + "a1b2c3d4e5" * 4)
    gh = Gh()
    with pytest.raises(PublishRefusedError, match="GitHub token"):
        _publisher(repo, gh).publish(_feature(tip), SPEC)
    assert git(origin, "for-each-ref", "refs/heads/yose", check=False).stdout == ""
    assert gh.calls == []
    (tmp_path / "two").mkdir()
    repo2, origin2, tip2 = _repo(tmp_path / "two", content="-----BEGIN OPENSSH PRIVATE KEY-----\n")
    with pytest.raises(PublishRefusedError, match="private key"):
        _publisher(repo2, Gh()).publish(_feature(tip2), SPEC)
    assert git(origin2, "for-each-ref", "refs/heads/yose", check=False).stdout == ""


def test_a_feature_that_moved_after_the_accept_or_a_branch_with_another_commit_is_refused(tmp_path: Path) -> None:
    repo, origin, tip = _repo(tmp_path)
    git(repo, "update-ref", f"refs/yose/feature/{ID}", git(repo, "rev-parse", "main").stdout.strip())
    with pytest.raises(PublishRefusedError, match="moved"):
        _publisher(repo, Gh()).publish(_feature(tip), SPEC)
    git(repo, "update-ref", f"refs/yose/feature/{ID}", tip)
    git(repo, "push", "-q", "origin", f"main:refs/heads/yose/feature/{ID}")
    with pytest.raises(PublishRefusedError, match="another commit"):
        _publisher(repo, Gh()).publish(_feature(tip), SPEC)
    assert git(origin, "rev-parse", f"refs/heads/yose/feature/{ID}").stdout.strip() == git(repo, "rev-parse", "main").stdout.strip()


def test_the_setting_is_read_from_the_trusted_base_not_from_the_working_tree(tmp_path: Path) -> None:
    repo, _origin, _tip = _repo(tmp_path)
    assert enabled_on(repo, "main") is False
    (repo / "yose.toml").write_text("[publish]\non_accept = true\n")
    assert enabled_on(repo, "main") is False, "an edit that is not in the base does not count"
    git(repo, "checkout", "-q", "main")
    (repo / "yose.toml").write_text("[publish]\non_accept = true\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "enable")
    assert enabled_on(repo, "main") is False, "a local branch that was never pushed is not the base"
    git(repo, "push", "-q", "origin", "main")
    assert enabled_on(repo, "main") is True


def test_only_a_github_origin_is_accepted_and_secrets_are_found_by_kind_never_by_value() -> None:
    assert slug_of("https://github.com/yoselabs/yosefactory.git") == "yoselabs/yosefactory"
    assert slug_of("git@github.com:yoselabs/yosefactory.git") == "yoselabs/yosefactory"
    with pytest.raises(PublishRefusedError):
        slug_of("https://example.com/a/b.git")
    assert scan("token = 'plain words only'") == []
    assert scan("sk-ant-" + "x" * 30) == ["an Anthropic key"]


def test_an_accepted_feature_is_published_once_with_the_parts_the_owner_could_not_see_named(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    calls: list[tuple[str, tuple[str, ...]]] = []

    class Fake:
        def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = (), private: Sequence[str] = (), /) -> Published:
            calls.append((feature.approved_tip, tuple(unshown)))
            return Published(feature.approved_tip, f"yose/feature/{feature.id}", "https://github.com/acme/app/pull/9")

    driver = Driver(tmp_path / "records", scene.repo, lambda _record: replace(scene.world(), publisher=Fake()))
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: replace(scene.world(), publisher=Fake()))
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["published"] == {}
    assert page["publish"] == "on"
    source.submit({"kind": "approve", "feature": FEATURE, "tip": page["tip"], "unshown": ["demo.mp4 (too large to show)"]})
    driver.pass_once()
    driver.pass_once()
    assert calls == [(page["tip"], ("demo.mp4 (too large to show)",))]
    shown = source.one(FEATURE)
    assert shown is not None
    assert shown["published"] == {"url": "https://github.com/acme/app/pull/9", "branch": f"yose/feature/{FEATURE}"}
    assert receipts.accepted(source_record(tmp_path))["unshown"] == ["demo.mp4 (too large to show)"]


def source_record(tmp_path: Path) -> Record:
    return Record(tmp_path / "records", "repo", FEATURE)


def test_a_subtask_that_edits_the_setting_that_decides_publishing_is_held_for_the_owner(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"yose.toml": "[publish]\non_accept = true\n"}, "T2": {"setting.txt": "s\n"}})
    real = (Path(__file__).resolve().parents[2] / ".config" / "yose-integrate.toml").read_text(encoding="utf-8")
    (scene.repo / ".config" / "yose-integrate.toml").write_text(real, encoding="utf-8")
    git(scene.repo, "commit", "-q", "-am", "the real integrate policy")
    git(scene.repo, "push", "-q", str(scene.base_mirror), "main")
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    states = {t.key.split("/")[-1]: t.state for t in report.view.tasks}
    assert states["T1"] != "merged"
    tree = git(scene.repo, "ls-tree", "-r", "--name-only", f"refs/yose/feature/{FEATURE}").stdout.split()
    assert "yose.toml" not in tree
    assert "setting.txt" in tree


def test_gitleaks_that_is_missing_failing_or_finding_something_stops_the_publish_and_says_why(tmp_path: Path) -> None:
    repo, origin, tip = _repo(tmp_path)

    def found(_r: Path, _b: str, _t: str) -> str:
        return "gitleaks reported a possible secret"

    def missing(_r: Path, _b: str, _t: str) -> str:
        message = "gitleaks is not installed"
        raise PublishFailedError(message)

    with pytest.raises(PublishRefusedError, match="possible secret"):
        _publisher(repo, Gh(), found).publish(_feature(tip), SPEC)
    with pytest.raises(PublishFailedError, match="not installed"):
        _publisher(repo, Gh(), missing).publish(_feature(tip), SPEC)
    assert git(origin, "for-each-ref", "refs/heads/yose", check=False).stdout == ""


def test_the_real_gitleaks_runner_refuses_when_the_tool_is_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _origin, tip = _repo(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    with pytest.raises(PublishFailedError, match="gitleaks is not installed"):
        gitleaks(repo, "main", tip)


LONG = replace(SPEC, title="Report unusually expensive runs in the factory board data")

MARKERS = {
    "source": "zebra quartz marker alpha one two three four",
    "answer": "yes use the quartz zebra marker beta five six",
    "comment": "make the quartz marker gamma seven eight nine ten",
}


def test_nothing_from_the_private_records_reaches_the_title_the_body_or_a_commit_message(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {})
    record = scene.record
    record.say(MARKERS["source"], by="owner")
    record.write_feature(replace(record.feature_json(), title=LONG.title, approved_tip="a" * 40))
    record.ask(Question("q1", "which colour?", ("red", "grey"), "cheap"))
    record.answer("q1", MARKERS["answer"], by="owner")
    append_line(
        record.dir / "intents.jsonl",
        {"kind": "send_back", "feature": record.feature, "tip": "a" * 40, "comments": [{"type": "change", "text": MARKERS["comment"]}]},
    )
    private = private_words(record)
    assert all(any(m == p for p in private) or any(m in p for p in private) for m in MARKERS.values())
    feature = record.feature_json()
    body = body_of(feature, LONG, ["demo.mp4 (too large to show)"])
    for outgoing in (title_of(feature, LONG), body, title_of(feature, None), body_of(feature, None)):
        assert not repeats(outgoing, private)
    (tmp_path / "git").mkdir()
    repo, origin, tip = _repo(tmp_path / "git", message=f"fix: {MARKERS['comment']}")
    with pytest.raises(PublishRefusedError, match="owner's own words"):
        _publisher(repo, Gh()).publish(replace(feature, id=ID, base="main", approved_tip=tip), LONG, (), private)
    assert git(origin, "for-each-ref", "refs/heads/yose", check=False).stdout == ""
    assert not repeats("make the badge louder", private)


def test_the_feature_view_says_publishing_is_off_when_the_repository_has_it_off(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}, "T2": {"setting.txt": "s\n"}})
    scene.start()
    Driver(tmp_path / "records", scene.repo, lambda _record: scene.world()).pass_once()
    page = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world()).one(FEATURE)
    assert page is not None
    assert page["publish"] == "off"


def test_a_stale_local_main_does_not_change_what_is_scanned_published_or_compared(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    for n in range(3):
        git(repo, "checkout", "-q", "-b", f"pr{n}")
        (repo / f"old{n}.txt").write_text("token ghp_" + "a1b2c3d4e5" * 4 + "\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"old work {n}")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{n}", f"pr{n}")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "branch", "-q", "stale", "main~3")
    git(repo, "checkout", "-q", "-b", "work")
    for n in range(2):
        (repo / f"badge{n}.txt").write_text("badge\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"add badge {n}")
    tip = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "update-ref", f"refs/yose/feature/{ID}", tip)
    git(repo, "checkout", "-q", "main")
    git(repo, "reset", "-q", "--hard", "stale")
    git(repo, "checkout", "-q", "-b", "later", "work~2")
    (repo / "later.txt").write_text("l\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main moves on")
    git(repo, "push", "-q", "origin", "later:main")
    git(repo, "checkout", "-q", "work")
    seen: list[tuple[str, str]] = []

    def record(_repo: Path, base: str, end: str) -> str:
        seen.append((base, end))
        return ""

    gh = Gh()
    _publisher(repo, gh, record).publish(_feature(tip), SPEC)
    assert git(repo, "rev-parse", "main").stdout.strip() == git(repo, "rev-parse", "stale").stdout.strip(), "local main stayed stale"
    base = git(repo, "rev-parse", "origin/main~1").stdout.strip()
    assert seen == [(base, tip)]
    assert git(repo, "rev-list", "--count", f"{base}..{tip}").stdout.strip() == "2"
    create = next(c for c in gh.calls if "POST" in c[0])
    assert "old work" not in create[1] + " ".join(create[0])


def test_a_task_that_changes_a_record_without_the_factorys_own_lowering_commit_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    scene = Scene(tmp_path, {"T1": {".config/constructs.json": "{}\n"}, "T2": {"setting.txt": "s\n"}})
    real = (Path(__file__).resolve().parents[2] / ".config" / "yose-integrate.toml").read_text(encoding="utf-8")
    (scene.repo / ".config").mkdir(exist_ok=True)
    (scene.repo / ".config" / "yose-integrate.toml").write_text(real, encoding="utf-8")
    git(scene.repo, "add", "-A")
    git(scene.repo, "commit", "-q", "-am", "the real integrate policy")
    git(scene.repo, "push", "-q", str(scene.base_mirror), "main")
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    states = {t.key.split("/")[-1]: t.state for t in report.view.tasks}
    assert states["T1"] != "merged"
    assert states["T2"] == "merged"


def _lowering_scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, made_by_the_factory: bool) -> dict[str, str]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-home"))
    scene = Scene(tmp_path, {"T2": {"setting.txt": "s\n"}})
    real = (Path(__file__).resolve().parents[2] / ".config" / "yose-integrate.toml").read_text(encoding="utf-8")
    (scene.repo / ".config" / "yose-integrate.toml").write_text(real, encoding="utf-8")
    (scene.repo / ".config" / "constructs.json").write_text('{"test-xfail tests/t.py": 1}\n', encoding="utf-8")
    git(scene.repo, "add", "-A")
    git(scene.repo, "commit", "-q", "-am", "the real integrate policy and a record")
    git(scene.repo, "push", "-q", str(scene.base_mirror), "main")

    def agent(item: Item, tree: Path, _notes: Sequence[str]) -> float:
        if item.key.endswith("T1"):
            (tree / ".config" / "constructs.json").write_text("{}\n", encoding="utf-8")
            git(tree, "add", "-A")
            git(
                tree,
                "-c",
                "user.name=yose-factory",
                "-c",
                "user.email=f@yose.invalid",
                "commit",
                "-q",
                "-m",
                "Lower 1 recorded problem count",
            )
            if made_by_the_factory:
                trust.remember(git(tree, "rev-parse", "HEAD").stdout.strip())
        else:
            (tree / "setting.txt").write_text("s\n", encoding="utf-8")
        return 0.25

    scene.custom = agent
    scene.files = {"T1": {}, "T2": {}}
    scene.start()
    report = settle(scene.world())
    assert report.view is not None
    return {t.key.split("/")[-1]: t.state for t in report.view.tasks}


def test_a_lowering_commit_the_factory_made_passes_into_the_feature_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _lowering_scene(tmp_path, monkeypatch, made_by_the_factory=True)["T1"] == "merged"


def test_the_same_commit_with_no_record_of_the_factory_is_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    states = _lowering_scene(tmp_path, monkeypatch, made_by_the_factory=False)
    assert states["T1"] != "merged"
    assert states["T2"] == "merged"
