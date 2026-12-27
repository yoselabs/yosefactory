"""Test commands are asked for a per-test report where that is known to work, and canaries are chosen the same way each time."""

from __future__ import annotations

from typing import TYPE_CHECKING

from any_repo_detect import Command

from yosefactory.onboard.measure import instrument, pick_canaries

if TYPE_CHECKING:
    from pathlib import Path


def _repo(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_test_commands_are_asked_for_a_per_test_report_where_that_is_known_to_work(tmp_path: Path) -> None:
    assert instrument(Command(("go", "test", "./..."), "", "go"), tmp_path) == ("go", "test", "-json", "./...")
    jest = instrument(Command(("npm", "test"), "", "jest"), tmp_path)
    assert jest == ("npm", "test", "--", "--json", f"--outputFile={tmp_path}/jest-1.json")
    assert instrument(Command(("pnpm", "test"), "", "vitest"), tmp_path)[2] == "--reporter=default"
    assert instrument(Command(("make", "test"), "", "go"), tmp_path) == ("make", "test")
    assert instrument(Command(("npm", "test"), ""), tmp_path) == ("npm", "test")


def test_canaries_are_source_files_never_tests_and_the_same_ones_each_time(tmp_path: Path) -> None:
    names = ("src/a.py", "src/b.py", "tests/test_a.py", "src/__init__.py", "docs/conf.py", "src/tiny.py", "src/c.go", "conftest.py")
    _repo(tmp_path, {name: "x" * (10 if "tiny" in name else 300) for name in names})
    picked = pick_canaries(names, ("python",), 5, tmp_path)
    assert sorted(picked) == ["src/a.py", "src/b.py"]
    assert pick_canaries(tuple(reversed(names)), ("python",), 5, tmp_path) == picked
    assert len(pick_canaries(names, ("python",), 1, tmp_path)) == 1
