"""``small-feature`` end to end with a fake agent: real runner, slot, check scripts and git; no model, no network."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yosefactory.fakes import World

TASK = "Add triple(a) to calc.py. AC-1: triple(2) returns 6."
START = ["install", "seal", "implement", "accept", "checks", "pack", "review", "review_check"]

# The fake agent's moves. ``prompt`` and ``again`` (this is a retry) are given by the fake claude.
SETUP = """
import json, pathlib, re
test, source, yose = pathlib.Path("tests/test_triple.py"), pathlib.Path("calc.py"), pathlib.Path(".yose")
reviewing = "# Review the change" in prompt
found = re.search(r"^tree ([0-9a-f]{40})$", prompt, re.M)
def build(named="tests/test_triple.py::test_triple", with_test=True):
    source.write_text(source.read_text() + "\\n\\ndef triple(a):\\n    return a * 3\\n")
    if with_test:
        test.write_text("from calc import triple\\n\\n\\ndef test_triple():\\n    assert triple(2) == 6\\n")
    (yose / "accept.json").write_text(json.dumps([{"id": "AC-1", "text": "triple(2) returns 6", "tests": [named]}]))
    (yose / "pr.md").write_text("# Add triple\\n\\n## What and why\\ncalc.py:9 triple\\n\\n## Proof\\npytest: 1 passed\\n")
def review(verdict="pass", severity="minor", tree=None):
    finding = {"severity": severity, "file": "calc.py", "line": 10, "problem": "AC-1: nothing tests triple(0)"}
    (yose / "review.json").write_text(json.dumps({"tree": tree or found.group(1), "verdict": verdict, "findings": [finding]}))
"""
GOOD = SETUP + "review() if reviewing else build()\n"
NAMES_A_MISSING_TEST = SETUP + "review() if reviewing else build() if again else build(named='tests/test_triple.py::test_nope')\n"
NO_TEST_FILE = (
    SETUP + "review() if reviewing else build() if again else build(named='tests/test_double.py::test_double', with_test=False)\n"
)
NO_REVIEW = SETUP + "reviewing or build()\n"
REVIEW_OF_ANOTHER_TREE = SETUP + "(review() if again else review(tree='0' * 40)) if reviewing else build()\n"
REVIEWER_EDITS = SETUP + "(review(), source.write_text(source.read_text() + '# better\\n')) if reviewing else build()\n"
BLOCKER = SETUP + "review('fail', 'blocker') if reviewing else build()\n"


def test_small_feature_ties_criteria_to_tests_and_prints_the_review_in_the_pull_request(world: World) -> None:
    result = world.run("small-feature", GOOD, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result) == [*START, "publish", "findings"]
    assert world.published() == ["Add triple", "first"]
    body = world.pr_body()
    assert "calc.py:9 triple" in body
    assert "## Review (advisory)\n\nVerdict: **pass**" in body
    assert "- minor `calc.py:10`: AC-1: nothing tests triple(0)" in body
    assert body.index("## Review (advisory)") < body.index("## Receipts")


def test_small_feature_sends_back_a_criterion_whose_test_does_not_exist(world: World) -> None:
    result = world.run("small-feature", NAMES_A_MISSING_TEST, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[2:6] == ["implement", "accept!", "implement", "accept"]


def test_small_feature_sends_back_a_change_with_no_test_file(world: World) -> None:
    result = world.run("small-feature", NO_TEST_FILE, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[2:6] == ["implement", "accept!", "implement", "accept"]
    assert "test_triple" in world.git(world.origin, "show", "yose/run-1:tests/test_triple.py")


def test_small_feature_asks_once_more_for_a_missing_review_then_publishes_it_as_unavailable(world: World) -> None:
    result = world.run("small-feature", NO_REVIEW, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[6:] == ["review", "review_check!", "review", "review_check", "publish", "findings"]
    assert "Verdict: **unavailable**. Nobody reviewed this change: the reviewer left no .yose/review.json." in world.pr_body()


def test_small_feature_takes_the_second_review_when_the_first_is_of_another_tree(world: World) -> None:
    result = world.run("small-feature", REVIEW_OF_ANOTHER_TREE, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[6:10] == ["review", "review_check!", "review", "review_check"]
    assert "Verdict: **pass**" in world.pr_body()


def test_small_feature_stops_without_a_pull_request_when_the_reviewer_edits_the_code(world: World) -> None:
    result = world.run("small-feature", REVIEWER_EDITS, task=TASK)
    assert (result["state"], result["failed_node"]) == ("failed", "review_check")
    assert world.ran(result)[6:] == ["review", "review_check!", "review", "review_check!", "findings"]
    assert not world.pr_body()


def test_small_feature_publishes_a_failed_review_with_its_blocker_listed(world: World) -> None:
    result = world.run("small-feature", BLOCKER, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result) == [*START, "publish", "findings"]
    body = world.pr_body()
    assert "Verdict: **fail**" in body
    assert "- blocker `calc.py:10`: AC-1: nothing tests triple(0)" in body


REVIEWER_CRASHES = SETUP + "import sys\nif reviewing:\n    sys.exit(3)\nbuild()\n"
EDITS_PYTEST_CONFIG = (
    SETUP
    + "build() if reviewing is False else review()\nif not reviewing:\n"
    + "    pathlib.Path('pyproject.toml').write_text('[tool.pytest.ini_options]\\naddopts = \"-k nothing\"\\n')\n"
)


def test_small_feature_publishes_when_the_advisory_reviewer_itself_fails(world: World) -> None:
    result = world.run("small-feature", REVIEWER_CRASHES, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[-2:] == ["publish", "findings"]
    assert "Verdict: **unavailable**" in world.pr_body()


def test_small_feature_freezes_the_test_settings_like_bugfix_does(world: World) -> None:
    result = world.run("small-feature", EDITS_PYTEST_CONFIG, task=TASK)
    assert "accept!" in world.ran(result)
    assert not world.pr_body()
