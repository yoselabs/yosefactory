from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from yosefactory.fakes import World, make_world
from yosefactory.unity.editor import EDITOR_ENV, PROBE, Editor, editor_for, find_project, launch

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


def _clear_git_selectors_exported_by_hooks_before_test_imports() -> None:
    for name in subprocess.check_output(("git", "rev-parse", "--local-env-vars"), text=True).split():
        os.environ.pop(name, None)


_clear_git_selectors_exported_by_hooks_before_test_imports()
os.environ["YOSE_CHECK_LOCK"] = str(Path(tempfile.mkdtemp(prefix="yose-check-lock-")) / "check.lock")

WORKFLOWS = Path(__file__).parent.parent / "workflows"
FAKE = Path(__file__).parent / "fakes" / "unity"


def object_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), f"Expected an object, got {type(value).__name__}"
    entries: dict[str, object] = value
    assert all(isinstance(key, str) for key in entries), "Expected string keys"
    return entries


def object_list(value: object) -> list[object]:
    assert isinstance(value, list), f"Expected a list, got {type(value).__name__}"
    entries: list[object] = value
    return entries


def _make_project(root: Path, *, probe: bool = False) -> Path:
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings" / "ProjectVersion.txt").write_text(
        "m_EditorVersion: 6000.7.1f1\nm_EditorVersionWithRevision: 6000.7.1f1 (abc)\n", encoding="utf-8"
    )
    (root / "Assets").mkdir()
    (root / "Assets" / "A.cs").write_text("class A {}", encoding="utf-8")
    if probe:
        (root / PROBE).parent.mkdir(parents=True)
        (root / PROBE).write_text("// probe", encoding="utf-8")
    return root


def _make_editor(root: Path, scenario: str = "ok") -> Editor:
    project = find_project(root)
    env = {"PATH": os.environ.get("PATH", ""), EDITOR_ENV: str(FAKE), "FAKE_UNITY": scenario}

    def scenario_launch(argv: tuple[str, ...], env: Mapping[str, str], timeout: float) -> int | None:
        return launch((*argv, "-fakeScenario", scenario), env, timeout)

    return Editor(project, editor_for(project, env), env, root / "Logs" / "yose", "osxuniversal", launch=scenario_launch)


@pytest.fixture
def make_project() -> Callable[..., Path]:
    return _make_project


@pytest.fixture
def make_editor() -> Callable[..., Editor]:
    return _make_editor


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path, WORKFLOWS)


SOURCE = """\
So about the gate. I should see in AI Factory   that it says
in the middle of just check which step it is on. And later we could create more cubes, I don't know.
"""

GOLDEN = """\
{
  "schema": "yose.shaped/1",
  "intake": "2026-12-27-a3f9c21e",
  "repo": "yoselabs/yosefactory",
  "source": {"file": "source.txt", "sha256": "<sha>"},
  "repairs": [
    {"heard": "codecs", "meant": "Codex", "basis": "reference/heard.md"}
  ],
  "intents": [
    {"id": "I1", "kind": "build", "quote": "I should see in AI Factory that it says in the middle of just check",
     "says": "Show each check under just check separately; one command and one configuration stay the source."},
    {"id": "I2", "kind": "musing", "quote": "create more cubes",
     "says": "A generic shelf module the factory could be built from.", "note": "Recorded, no ticket."}
  ],
  "decisions": [
    {"id": "D1", "kind": "default", "class": "none", "undo": "low", "intents": ["I1"],
     "says": "How does the factory learn the steps under just check?",
     "heard": "One source of truth; asked which path is more idiomatic.",
     "options": [
       {"id": "read-gate-summary", "label": "Read the step records the gate already writes."},
       {"id": "introspect-justfile", "label": "Introspect the justfile and run each recipe."}
     ],
     "chose": "read-gate-summary",
     "why": "The gate already records its steps, so nothing new has to be configured."}
  ],
  "tickets": [
    {"key": "T1", "title": "Journal each gate step as its own entry", "type": "feature", "size": "s",
     "intents": ["I1"],
     "outcome": "A finished gate node records every step the gate ran, so a run shows which check passed or failed.",
     "area": "runner gate handling",
     "names": ["GateResult.steps"],
     "acceptance": [
       {"id": "A1", "given": "a gate whose summary has two steps, one failed", "when": "the run ends",
        "then": "the run result lists both steps with name, status and seconds",
        "proof": {"kind": "new-test", "ref": "a runner test that journals two gate steps",
                  "observes": "two step rows, one FAIL"}}
     ],
     "non_goals": ["Live progress while the gate runs."],
     "rests_on": ["D1"], "gated_by": [], "start_after": []}
  ]
}
"""


REVIEW = """\
{
  "schema": "yose.review/1",
  "intake": "2026-12-27-a3f9c21e",
  "record_sha256": "",
  "asks": [
    {"id": "R1", "quote": "it says in the middle of just check which step it is on",
     "says": "See which step just check is on while it runs.", "kind": "build"},
    {"id": "R2", "quote": "later we could create more cubes", "says": "More cubes, some day.", "kind": "musing"}
  ],
  "tickets": [{"key": "T1", "verdict": "matches", "asks": ["R1"], "why": "The steps are what he wants to see."}],
  "missed": [],
  "decisions": [{"id": "D1", "verdict": "fine", "why": "Cheap to change."}]
}
"""


def _step(node: object, part: str) -> object:
    if isinstance(node, list):
        return object_list(node)[int(part)]
    return object_dict(node)[part]


def _bend(raw: object, path: str, value: object) -> None:
    *parents, last = path.split(".")
    node = raw
    for part in parents:
        node = _step(node, part)
    if isinstance(node, list):
        items = object_list(node)
        items[int(last) :] = [value, *items[int(last) + 1 :]]
    elif value is ...:
        del object_dict(node)[last]
    else:
        object_dict(node)[last] = value


def _edited(text: str, edits: dict[str, object]) -> str:
    raw: object = json.loads(text)
    for path, value in edits.items():
        _bend(raw, path, copy.deepcopy(value))
    return json.dumps(raw)


@pytest.fixture
def source_text() -> str:
    return SOURCE


@pytest.fixture
def second_reading() -> Callable[[dict[str, object]], str]:
    return lambda edits: _edited(REVIEW, edits)


@pytest.fixture
def shaped() -> Callable[[dict[str, object]], str]:

    return lambda edits: _edited(GOLDEN.replace("<sha>", hashlib.sha256(SOURCE.encode()).hexdigest()), edits)
