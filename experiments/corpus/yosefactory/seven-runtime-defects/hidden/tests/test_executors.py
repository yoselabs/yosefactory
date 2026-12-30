"""The shell executor fills ``{task}``, ``{slot}`` and ``{run}`` once, in one pass."""

from __future__ import annotations

from typing import TYPE_CHECKING

from any_workflow import compile_plan, load

from yosefactory.executors import shell
from yosefactory.runner import Context

if TYPE_CHECKING:
    from pathlib import Path

WORKFLOW = """\
schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: say
    kind: tool
    exec: shell
    argv: [printf, "%s|%s|%s", "{task}", "{run}", "{slot}"]
"""


def test_a_placeholder_written_in_the_task_is_not_filled_in_again(tmp_path: Path) -> None:
    node = compile_plan(load(WORKFLOW)).steps[0].node
    outcome = shell(node, Context("fix {run} and {slot}", tmp_path, {}, "", 1, "run-7"))
    assert outcome.ok
    assert outcome.output == f"fix {{run}} and {{slot}}|run-7|{tmp_path}"
