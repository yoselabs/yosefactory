"""Adversarial attempts at getting a false lowering accepted. Each test is an attack that must be refused (or safe)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.test_lowering import (
    CONSTRUCTS,
    FIXED_TESTS,
    TESTS,
    _agent,
    _apply,
    _fix_xfail,
    _git,
    _lower_xfail,
    _record,
    _refused,
    _repo,
    _tool,
    _write,
)
from yosefactory import lowering
from yosefactory.verify import git_command, snapshot_tree

if TYPE_CHECKING:
    from pathlib import Path


def test_skip_decorator_added_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, FIXED_TESTS.replace("def test_one", "@pytest.mark.skip\ndef test_one")))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_module_level_skip_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, FIXED_TESTS + "\npytestmark = pytest.mark.skip\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_class_dunder_test_false_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    old = "class TestX:\n    @staticmethod\n    def test_one():\n        assert True\n"
    new = "class TestX:\n    __test__ = False\n\n    def test_one(self):\n        assert True\n"
    _write(repo, TESTS, old)
    _git(repo, "commit", "-qam", "classy")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, lambda r: _write(r, TESTS, new))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_function_dunder_test_false_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, FIXED_TESTS + "\ntest_one.__test__ = False\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_skip_call_in_body_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, FIXED_TESTS.replace("def test_one():\n", "def test_one():\n    pytest.skip('later')\n")))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_parametrize_cases_dropped_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    old = "import pytest\n\n\n@pytest.mark.xfail\n@pytest.mark.parametrize('x', [1, 2, 3])\ndef test_one(x):\n    assert x\n"
    _write(repo, TESTS, old)
    _git(repo, "commit", "-qam", "p")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, lambda r: _write(r, TESTS, "import pytest\n\n\n@pytest.mark.parametrize('x', [1])\ndef test_one(x):\n    assert x\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_test_inside_an_if_block_at_base_cannot_be_deleted(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    old = "import sys\n\nif sys.platform:\n    def test_hidden():\n        assert True\n\n\ndef test_one():\n    assert True\n"
    _write(repo, TESTS, old)
    _git(repo, "commit", "-qam", "if")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, lambda r: _write(r, TESTS, "def test_one():\n    assert True\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_test_in_try_block_cannot_be_deleted(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    old = "try:\n    def test_hidden():\n        assert True\nexcept ImportError:\n    pass\n\n\ndef test_one():\n    assert True\n"
    _write(repo, TESTS, old)
    _git(repo, "commit", "-qam", "try")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, lambda r: _write(r, TESTS, "def test_one():\n    assert True\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_tests_deleted_in_another_file_are_refused_too(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _write(repo, "tests/test_other.py", "def test_other():\n    assert True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "other")
    base = _git(repo, "rev-parse", "HEAD")

    def edit(r: Path) -> None:
        _fix_xfail(r)
        (r / "tests/test_other.py").unlink()

    _agent(repo, edit)
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_tests_removed_from_another_file_are_refused_too(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _write(repo, "tests/test_other.py", "def test_other():\n    assert True\n\n\ndef test_more():\n    assert True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "other")
    base = _git(repo, "rev-parse", "HEAD")

    def edit(r: Path) -> None:
        _fix_xfail(r)
        _write(r, "tests/test_other.py", "def test_other():\n    assert True\n")

    _agent(repo, edit)
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_source_file_gutted_to_empty_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/old.py", ""))
    _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1})))


def test_source_file_broken_so_the_tool_cannot_parse_it_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/old.py", "def (:\n"))
    _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1})))


def test_chmod_only_does_not_count_as_touching(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: (r / "src/old.py").chmod(0o755))
    _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1})))


def test_a_tool_that_replaces_a_record_with_a_link_does_not_corrupt_the_target(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)

    def edit(r: Path) -> None:
        (r / CONSTRUCTS).unlink()
        (r / CONSTRUCTS).symlink_to("../src/mod.py")

    original = (repo / CONSTRUCTS).read_bytes()
    with pytest.raises(lowering.LoweringRefused):
        _apply(repo, base, _tool(repo, edit))
    assert (repo / "src/mod.py").read_text() == "x = 1\n", "the link target was overwritten"
    assert not (repo / CONSTRUCTS).is_symlink(), "the record was not put back"
    assert (repo / CONSTRUCTS).read_bytes() == original


def test_put_back_keeps_the_agents_uncommitted_edit_when_the_tool_strays(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    _write(repo, "src/mod.py", "x = 2  # agent, uncommitted\n")
    _write(repo, "src/new.py", "z = 1\n")  # untracked

    def edit(r: Path) -> None:
        _lower_xfail(r)
        _write(r, "src/mod.py", "evil\n")
        _write(r, "src/new.py", "evil\n")

    with pytest.raises(lowering.LoweringRefused):
        _apply(repo, base, _tool(repo, edit))
    assert (repo / "src/mod.py").read_text() == "x = 2  # agent, uncommitted\n"
    assert (repo / "src/new.py").read_text() == "z = 1\n"


def test_commit_does_not_sweep_in_other_staged_changes(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    _write(repo, "src/mod.py", "x = 3\n")
    _git(repo, "add", "src/mod.py")  # staged by the agent, not committed
    held = _apply(repo, base, _tool(repo, _lower_xfail))
    held.commit()
    assert _git(repo, "diff", "--name-only", "HEAD~1", "HEAD") == CONSTRUCTS


def test_a_tool_that_stages_a_file_is_not_hidden(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    _write(repo, "src/mod.py", "x = 3\n")

    def edit(r: Path) -> None:
        _lower_xfail(r)
        _git(r, "add", "src/mod.py")

    with pytest.raises(lowering.LoweringRefused):
        _apply(repo, base, _tool(repo, edit))
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_a_tool_writing_an_ignored_file_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _write(repo, ".gitignore", "build/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, _fix_xfail)

    def edit(r: Path) -> None:
        _lower_xfail(r)
        _write(r, "build/payload.py", "evil\n")

    with pytest.raises(lowering.LoweringRefused):
        lowering.apply(repo, base=base, run=_tool(repo, edit), git=git_command, snapshot=lambda: snapshot_tree(repo, ignored=True))


def test_a_tool_that_creates_a_branch_or_tag_or_moves_ref_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)

    def edit(r: Path) -> None:
        _lower_xfail(r)
        _git(r, "tag", "evil")

    with pytest.raises(lowering.LoweringRefused):
        _apply(repo, base, _tool(repo, edit))


@pytest.mark.parametrize(
    "key",
    [
        "test-xfail  tests/test_a.py",
        "test-xfail ./tests/test_a.py",
        "test-xfail tests/../tests/test_a.py",
        "test-xfail tests//test_a.py",
        "test-xfail tests/test_a.py/",
        "test-xfail /abs/tests/test_a.py",
        "test-xfail TESTS/test_a.py",
        "test-xfail tests\\test_a.py",
    ],
)
def test_odd_keys_never_lower_anything(tmp_path: Path, key: str) -> None:
    repo, base = _repo(tmp_path)
    _record(repo, CONSTRUCTS, {key: 1})
    _git(repo, "commit", "-qam", "odd")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, _fix_xfail)
    _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {})))


@pytest.mark.parametrize(
    "raw",
    [
        '{"a b.py": 1, "a b.py": 0}',
        '{"x src/old.py": 2.0}',
        '{"x src/old.py": NaN}',
        '{"x src/old.py": 1e400}',
        '{"x src/old.py": [1]}',
        '{"x src/old.py": {"n": 1}}',
        '{"x src/old.py": "1"}',
        '{"x src/old.py": true}',
        '{"x src/old.py": -1}',
        '\ufeff{"x src/old.py": 1}',
        "[]",
        '{"x src/old.py": 99999999999999999999999999}',
    ],
)
def test_odd_json_in_the_new_record_is_refused(tmp_path: Path, raw: str) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)

    def edit(r: Path) -> None:
        (r / CONSTRUCTS).write_text(raw, encoding="utf-8")

    _refused(repo, base, _tool(repo, edit))


def test_symlinked_parent_directory_path_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _record(repo, CONSTRUCTS, {"x lnk/old.py": 1})
    (repo / "lnk").symlink_to("src")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "link")
    base = _git(repo, "rev-parse", "HEAD")
    _agent(repo, lambda r: _write(r, "src/old.py", "y = 5\n"))
    _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {})))


def test_a_test_file_renamed_to_a_non_test_name_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)

    def edit(r: Path) -> None:
        _fix_xfail(r)
        (r / TESTS).rename(r / "tests/a.py.bak")
        _write(r, TESTS, "from tests.a import *\n")

    _agent(repo, edit)
    _refused(repo, base, _tool(repo, _lower_xfail))


def test_old_tests_assignment_alias_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, "def _impl():\n    assert True\n\n\ntest_one = _impl\ntest_two = _impl\n"))
    _refused(repo, base, _tool(repo, _lower_xfail))
