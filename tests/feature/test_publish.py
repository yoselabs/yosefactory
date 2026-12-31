from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from tests.feature.test_e2e import FEATURE, Scene
from yosefactory.feature import receipts
from yosefactory.feature.driver import Driver
from yosefactory.feature.gitrun import git
from yosefactory.feature.model import Point, Spec
from yosefactory.feature.publish import Published, Publisher, PublishRefusedError, enabled_on, scan, slug_of
from yosefactory.feature.record import Feature, Record
from yosefactory.feature.review.serve import FeatureSource

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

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
    git(repo, "checkout", "-q", "-b", "work")
    (repo / "badge.txt").write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    tip = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "update-ref", f"refs/yose/feature/{ID}", tip)
    return repo, origin, tip


def _publisher(repo: Path, gh: Gh) -> Publisher:
    return Publisher(repo, gh, lambda _url: "acme/app")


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
    assert git(origin, "for-each-ref", check=False).stdout == ""
    assert gh.calls == []
    (tmp_path / "two").mkdir()
    repo2, origin2, tip2 = _repo(tmp_path / "two", content="-----BEGIN OPENSSH PRIVATE KEY-----\n")
    with pytest.raises(PublishRefusedError, match="private key"):
        _publisher(repo2, Gh()).publish(_feature(tip2), SPEC)
    assert git(origin2, "for-each-ref", check=False).stdout == ""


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
        def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = (), /) -> Published:
            calls.append((feature.approved_tip, tuple(unshown)))
            return Published(feature.approved_tip, f"yose/feature/{feature.id}", "https://github.com/acme/app/pull/9")

    driver = Driver(tmp_path / "records", scene.repo, lambda _record: replace(scene.world(), publisher=Fake()))
    source = FeatureSource(tmp_path / "records", scene.repo, lambda _record: scene.world())
    driver.pass_once()
    page = source.one(FEATURE)
    assert page is not None
    assert page["published"] == {}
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
