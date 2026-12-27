"""decision/new-blocking-check-has-a-baseline: `check --since <revision>` reports only findings the revision did not have."""

import shutil
from pathlib import Path

import pytest
from tests.conftest import commit

from ogy.adapters.cli import run

FIXTURES = Path(__file__).parents[1] / "fixtures" / "v3"


def lay(repo: Path, fixture: str) -> None:
    """Make `repo/entries` the named fixture's entries, nothing left over."""
    shutil.rmtree(repo / "entries", ignore_errors=True)
    shutil.copytree(FIXTURES / fixture / "entries", repo / "entries")


@pytest.fixture
def missing_then_handled(git_repo: Path) -> str:
    """A repository whose commit holds the base with gaps; the worktree is left for the test to lay."""
    lay(git_repo, "delegate-missing")
    return commit(git_repo, "the base with gaps")


def check(repo: Path, *flags: str) -> int:
    return run(["check", "entries", "--repo", str(repo), *flags])


def test_findings_the_revision_already_had_are_backlog_and_not_reported(missing_then_handled, git_repo, capsys):
    assert check(git_repo) == 0
    plain = capsys.readouterr().out
    assert "C5d flow/launch#steps/spawn" in plain
    assert check(git_repo, "--since", missing_then_handled) == 0
    out = capsys.readouterr().out
    assert "C5d" not in out
    assert "backlog since" in out and "not shown" in out
    assert "computed work" in out


def test_findings_the_revision_did_not_have_are_reported_and_exit_one(git_repo, capsys):
    lay(git_repo, "delegate-handled")
    base = commit(git_repo, "the handled base")
    lay(git_repo, "delegate-missing")
    assert check(git_repo, "--since", base) == 1
    out = capsys.readouterr().out
    assert "C5d flow/launch#steps/spawn" in out
    assert "backlog since" not in out or "backlog since " + base[:7] in out


def test_a_finding_fixed_since_the_revision_is_not_reported(missing_then_handled, git_repo, capsys):
    lay(git_repo, "delegate-handled")
    assert check(git_repo, "--since", missing_then_handled) == 0
    assert "C5d" not in capsys.readouterr().out


def test_without_since_nothing_changes(missing_then_handled, git_repo, capsys):
    assert check(git_repo) == 0
    assert "backlog" not in capsys.readouterr().out


def test_since_an_unknown_revision_is_a_usage_refusal(missing_then_handled, git_repo, capsys):
    assert check(git_repo, "--since", "no-such-revision") == 2
    assert "no-such-revision" in capsys.readouterr().err


def test_since_cannot_be_combined_with_ready(missing_then_handled, git_repo, capsys):
    assert check(git_repo, "--since", missing_then_handled, "--ready", "flow/launch") == 2
    assert "--since" in capsys.readouterr().err
