from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items
from yosefactory.feature.review.view import merges_from_git

if TYPE_CHECKING:
    from pathlib import Path


def _commit(repo: Path, name: str, body: str, message: str) -> None:
    (repo / name).write_text(body, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def _merge(repo: Path, branch: str, message: str) -> None:
    git(repo, "merge", "-q", "--no-ff", "-m", message, branch)


def _topic(repo: Path, name: str, files: dict[str, str]) -> str:
    git(repo, "checkout", "-q", "-b", name)
    for path, body in files.items():
        _commit(repo, path, body, f"work on {path}")
    git(repo, "checkout", "-q", "-")
    return name


def test_the_merges_of_main_are_left_out_and_each_subtask_is_one_row_with_reverted_attempts_dropped(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    _commit(repo, "base.txt", "base\n", "base")
    stale = git(repo, "rev-parse", "HEAD").stdout.strip()
    for n in range(3):
        _merge(repo, _topic(repo, f"pr{n}", {f"main{n}.txt": "m\n", f"wide{n}.txt": "w\n"}), f"Merge pull request #{n}")
    git(repo, "checkout", "-q", "-b", "feature")
    _merge(repo, _topic(repo, "t1a", {"badge.txt": "one\n"}), "Merge T1 into F\n\nTask: F/T1")
    git(repo, "revert", "-m", "1", "--no-edit", "HEAD")
    git(repo, "commit", "-q", "--amend", "-m", "Revert T1 from F")
    _merge(repo, _topic(repo, "t1b", {"badge.txt": "two\n", "extra.txt": "e\n"}), "Merge T1 into F\n\nTask: F/T1")
    _merge(repo, _topic(repo, "t2", {"setting.txt": "s\n"}), "Merge T2 into F\n\nTask: F/T2")
    merges = merges_from_git(repo, stale, "HEAD")
    assert [m["task"] for m in merges] == ["F/T1", "F/T2"]
    assert sorted(str(f["path"]) for f in items(merges[0]["files"])) == ["badge.txt", "extra.txt"]
    assert [str(f["path"]) for f in items(merges[1]["files"])] == ["setting.txt"]
    shown = {str(f["path"]) for m in merges for f in items(m["files"])}
    truth = set(git(repo, "diff", "--name-only", "main", "HEAD").stdout.split())
    assert shown == truth
    assert [m["repairs"] for m in merges] == [0, 0]
