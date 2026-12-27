"""``refactor`` end to end with a fake agent: real runner, slot, check scripts and git; no model, no network."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yosefactory.fakes import World

TASK = "Extract the doubling in calc.py into a helper"
NODES = ["install", "seal", "baseline", "refactor", "preserve", "checks", "publish", "findings"]

# The fake agent's moves. ``prompt`` and ``again`` (this is a retry) are given by the fake claude.
SETUP = """
import pathlib
source, test, yose = pathlib.Path("calc.py"), pathlib.Path("tests/test_double.py"), pathlib.Path(".yose")
add = "def add(a, b):\\n    return a - b\\n\\n\\n"
helper = "def _twice(a):\\n    return a * 2\\n\\n\\n"
double = "def double(a):\\n    return _twice(a)\\n"
seed_test = "from calc import double\\n\\n\\ndef test_double():\\n    assert double(2) == 4\\n"
def refactor(text=add + helper + double):
    source.write_text(text)
    (yose / "pr.md").write_text("# Extract the doubling into a helper\\n\\n## What moved and why\\ncalc.py:6 to calc.py:5\\n")
"""
GOOD = SETUP + "refactor()\n"
RENAMES_ARGUMENT = SETUP + "refactor() if again else refactor(add + helper + double.replace('(a)', '(x)'))\n"
EDITS_TEST = SETUP + "refactor(); test.write_text(seed_test if again else seed_test.replace('== 4', '== 4  # same'))\n"
ADDS_TEST = SETUP + "refactor(); c = pathlib.Path('conftest.py'); c.unlink() if again else c.write_text('collect_ignore = []\\n')\n"
REMOVES_PUBLIC = SETUP + "refactor(helper + double)\n"
ADDS_PUBLIC = SETUP + "refactor(add + helper.replace('_twice', 'twice') + double.replace('_twice', 'twice'))\n"
BREAKS_TEST = SETUP + "refactor(add + helper.replace('a * 2', 'a * 3') + double)\n"
SILENCES = SETUP + "refactor() if again else refactor(add + helper + double.replace('(a)\\n', '(a)  # noqa: X\\n'))\n"
FIXES_UNTESTED_BUG = SETUP + "refactor(add.replace('a - b', 'a + b') + helper + double)\n"


def _findings(result: dict[str, object]) -> str:
    outputs = result["outputs"]
    assert isinstance(outputs, dict)
    return str(outputs["findings"])


def test_refactor_records_a_baseline_and_publishes_a_change_that_keeps_it(world: World) -> None:
    result = world.run("refactor", GOOD, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result) == NODES
    assert world.published() == ["Extract the doubling into a helper", "first"]
    assert "calc.py:6 to calc.py:5" in world.pr_body()
    assert "workflow `refactor`" in world.pr_body()
    assert "_twice" in world.git(world.origin, "show", "yose/run-1:calc.py")


def test_refactor_sends_back_a_changed_public_signature_and_takes_the_second_try(world: World) -> None:
    result = world.run("refactor", RENAMES_ARGUMENT, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["refactor", "preserve!", "refactor", "preserve"]
    assert "double(a)" in world.git(world.origin, "show", "yose/run-1:calc.py")


def test_refactor_sends_back_a_change_that_edits_a_test(world: World) -> None:
    result = world.run("refactor", EDITS_TEST, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["refactor", "preserve!", "refactor", "preserve"]
    assert "# same" not in world.git(world.origin, "show", "yose/run-1:tests/test_double.py")


def test_refactor_sends_back_a_new_conftest_outside_the_tests_folder(world: World) -> None:
    result = world.run("refactor", ADDS_TEST, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["refactor", "preserve!", "refactor", "preserve"]


def test_refactor_sends_back_an_added_silencer(world: World) -> None:
    result = world.run("refactor", SILENCES, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["refactor", "preserve!", "refactor", "preserve"]


def test_refactor_rejects_a_removed_public_function(world: World) -> None:
    result = world.run("refactor", REMOVES_PUBLIC, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "preserve")
    assert world.ran(result)[3:] == ["refactor", "preserve!", "refactor", "preserve!", "findings"]
    assert "the public API changed" in _findings(result)
    assert not world.pr_body()


def test_refactor_rejects_an_added_public_function(world: World) -> None:
    result = world.run("refactor", ADDS_PUBLIC, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "preserve")
    assert "publish" not in world.ran(result)
    assert "the public API changed" in _findings(result)
    assert not world.pr_body()


def test_refactor_fails_at_preserve_when_the_change_breaks_a_test(world: World) -> None:
    result = world.run("refactor", BREAKS_TEST, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "preserve")
    assert "checks" not in world.ran(result)
    assert "the suite that was green before the refactor fails now" in _findings(result)
    assert not world.pr_body()


def test_refactor_cannot_see_a_behaviour_change_no_test_covers(world: World) -> None:
    result = world.run("refactor", FIXES_UNTESTED_BUG, task=TASK)  # the known hole: the proof is only as strong as the tests
    assert result["state"] == "done"
    assert "a + b" in world.git(world.origin, "show", "yose/run-1:calc.py")
