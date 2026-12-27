"""``shape`` end to end with a fake agent: real runner, slot, check scripts, shape gate and git; no model, no network."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("yosefactory.shape")

if TYPE_CHECKING:
    from collections.abc import Callable

    from yosefactory.fakes import World

type Shaped = Callable[[dict[str, object]], str]

INTAKE = "docs/intake/run-1"
ASK: dict[str, object] = {
    "id": "D2",
    "kind": "ask",
    "class": "contract",
    "undo": "high",
    "intents": ["I1"],
    "says": "May the run result gain a steps field?",
    "options": [{"id": "yes", "label": "Add the field."}, {"id": "no", "label": "Not now."}],
    "chose": "yes",
    "why": "It ends with one interface every reader uses.",
    "cost": "Every reader of the run result changes if the field is added later.",
}
HELD: dict[str, object] = {"decisions.1": ASK, "tickets.0.gated_by": ["D2"]}
VAGUE: dict[str, object] = {"tickets.0.acceptance.0.then": "the run result works properly"}

# The fake agent's moves. ``again`` (this is a retry) is given by the fake claude.
SETUP = """
import hashlib, json, pathlib
intake = pathlib.Path("docs/intake/run-1")
def write(record):
    (intake / "record.json").write_text(record)
"""


def _agent(moves: str, **records: str) -> str:
    """The fake agent: ``moves`` run with each record bound to its name as JSON text."""
    return SETUP + "".join(f"{name} = {text!r}\n" for name, text in records.items()) + moves


def test_shape_publishes_the_record_beside_the_owners_words(world: World, shaped: Shaped, source_text: str) -> None:
    result = world.run("shape", _agent("write(good)\n", good=shaped({})), task=source_text)
    assert result["state"] == "done"
    assert world.ran(result) == ["install", "seal", "source", "shape", "shape_check", "publish", "findings"]
    assert world.published() == ["Shape: 1 ready, 0 held", "first"]
    changed = world.git(world.origin, "diff", "--name-only", "main", "yose/run-1").splitlines()
    assert changed == [f"{INTAKE}/record.json", f"{INTAKE}/source.txt"]
    # `git show` output loses its last newline to World.git; the gate has already matched the stored bytes to the record's digest
    assert world.git(world.origin, "show", f"yose/run-1:{INTAKE}/source.txt") == source_text.strip()
    assert json.loads(world.git(world.origin, "show", f"yose/run-1:{INTAKE}/record.json"))["schema"] == "yose.shaped/1"
    body = world.pr_body()
    assert "- T1 [ready] Journal each gate step as its own entry" in body
    assert "## Questions\n\nnone" in body
    assert "D1 How does the factory learn the steps under just check?" in body  # the owner's read-back


def test_shape_gives_the_agent_the_skill_and_the_place_of_the_message(world: World, shaped: Shaped, source_text: str) -> None:
    moves = (
        "assert pathlib.Path('.yose/yose-shape/SKILL.md').is_file() and pathlib.Path('.yose/yose-shape/reference/record.md').is_file()\n"
        "assert 'docs/intake/run-1/source.txt' in prompt\n"
        "write(good)\n"
    )
    result = world.run("shape", _agent(moves, good=shaped({})), task=source_text)
    assert result["state"] == "done"


def test_shape_sends_back_a_record_the_gate_rejects(world: World, shaped: Shaped, source_text: str) -> None:
    moves = "assert not again or 'vague word in then: works' in prompt\nwrite(good if again else bad)\n"
    result = world.run("shape", _agent(moves, good=shaped({}), bad=shaped(VAGUE)), task=source_text)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["shape", "shape_check!", "shape", "shape_check"]
    assert "works properly" not in world.git(world.origin, "show", f"yose/run-1:{INTAKE}/record.json")


def test_shape_rejects_a_record_that_is_not_the_schema(world: World, source_text: str) -> None:
    result = world.run("shape", _agent("write('{}')\n"), task=source_text)
    assert (result["state"], result["failed_node"]) == ("stuck", "shape_check")
    assert world.ran(result)[-1] == "findings"
    assert not world.pr_body()


def test_shape_rejects_an_agent_that_rewrites_the_owners_words(world: World, shaped: Shaped, source_text: str) -> None:
    # The agent tidies the message and makes the record's digest agree, so the gate alone would pass it.
    moves = (
        "tidy = ' '.join((intake / 'source.txt').read_text().split())\n"
        "(intake / 'source.txt').write_text(tidy)\n"
        "record = json.loads(good)\n"
        "record['source']['sha256'] = hashlib.sha256(tidy.encode()).hexdigest()\n"
        "write(json.dumps(record))\n"
    )
    result = world.run("shape", _agent(moves, good=shaped({})), task=source_text)
    assert (result["state"], result["failed_node"]) == ("stuck", "shape_check")
    assert "publish" not in world.ran(result)
    assert not world.pr_body()


def test_shape_sends_back_a_record_whose_digest_is_not_the_stored_message(world: World, shaped: Shaped, source_text: str) -> None:
    moves = "assert not again or 'does not match the source text' in prompt\nwrite(good if again else bad)\n"
    result = world.run("shape", _agent(moves, good=shaped({}), bad=shaped({"source.sha256": "0" * 64})), task=source_text)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["shape", "shape_check!", "shape", "shape_check"]


def test_shape_sends_back_an_agent_that_edits_another_tracked_file(world: World, shaped: Shaped, source_text: str) -> None:
    moves = (
        "calc = pathlib.Path('calc.py')\n"
        "seed = calc.read_text().replace('a + b', 'a - b')\n"
        "calc.write_text(seed if again else seed.replace('a - b', 'a + b'))\n"
        "write(good)\n"
    )
    result = world.run("shape", _agent(moves, good=shaped({})), task=source_text)
    assert result["state"] == "done"
    assert world.ran(result)[3:7] == ["shape", "shape_check!", "shape", "shape_check"]
    assert "a - b" in world.git(world.origin, "show", "yose/run-1:calc.py")


def test_shape_rejects_a_new_file_outside_the_intake_folder(world: World, shaped: Shaped, source_text: str) -> None:
    moves = "pathlib.Path('docs/notes.md').write_text('thoughts\\n')\nwrite(good)\n"
    result = world.run("shape", _agent(moves, good=shaped({})), task=source_text)
    assert (result["state"], result["failed_node"]) == ("stuck", "shape_check")
    assert not world.pr_body()


def test_shape_ends_done_with_a_held_ticket_and_its_question_in_the_pull_request(world: World, shaped: Shaped, source_text: str) -> None:
    result = world.run("shape", _agent("write(held)\n", held=shaped(HELD)), task=source_text)
    assert result["state"] == "done"
    assert world.published() == ["Shape: 0 ready, 1 held", "first"]
    body = world.pr_body()
    assert "- T1 [held, waits on D2] Journal each gate step as its own entry" in body
    assert "- D2: May the run result gain a steps field? Recommended: Add the field." in body


def test_shape_ends_without_a_pull_request_when_there_is_no_record(world: World, source_text: str) -> None:
    result = world.run("shape", SETUP, task=source_text)
    assert (result["state"], result["failed_node"]) == ("stuck", "shape_check")
    assert world.ran(result)[-1] == "findings"
    assert not world.pr_body()
