"""The backlog line counts the findings that are still there, not every finding the revision had."""

import re
import shutil
from pathlib import Path

from tests.conftest import commit, git_repo  # noqa: F401

from ogy.adapters.cli import run

FIXTURES = Path(commit.__code__.co_filename).parent / "fixtures" / "v3"


def lay(repo: Path, fixture: str) -> None:
    shutil.rmtree(repo / "entries", ignore_errors=True)
    shutil.copytree(FIXTURES / fixture / "entries", repo / "entries")


def backlog(repo: Path, since: str, capsys) -> int:
    capsys.readouterr()
    assert run(["check", "entries", "--repo", str(repo), "--since", since]) == 0
    found = re.search(r"backlog since \S+: (\d+) older findings", capsys.readouterr().out)
    assert found
    return int(found.group(1))


def test_a_finding_fixed_since_the_revision_is_not_counted_as_backlog(git_repo, capsys):
    lay(git_repo, "delegate-missing")
    base = commit(git_repo, "the base with gaps")
    still_there = backlog(git_repo, base, capsys)
    assert still_there >= 1
    lay(git_repo, "delegate-handled")
    assert backlog(git_repo, base, capsys) < still_there
