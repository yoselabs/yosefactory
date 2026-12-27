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


def test_since_an_unknown_revision_is_a_usage_refusal(missing_then_handled, git_repo, capsys):
    assert check(git_repo, "--since", "no-such-revision") == 2
    assert "no-such-revision" in capsys.readouterr().err


