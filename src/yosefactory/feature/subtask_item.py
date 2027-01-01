from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature.model import PROOF_DIR
from yosefactory.feature.ports import Item

if TYPE_CHECKING:
    from yosefactory.feature.model import Spec, TaskPlan

__all__ = ["published_item"]

_NAME_TESTS = (
    "\n\nProof: for each acceptance point above that is proven by tests, write the file(s) {files} as "
    '{{"tests": ["path/to/test_file.py::test_name"]}}: the exact ids of tests that you wrote or that exist, '
    "inside this repository, with no options. The tests must run and pass (skipped ones do not count). "
    "Never change the acceptance text or name a command. The subtask is sent back if a point names no passing test."
)


def published_item(spec: Spec, plan: TaskPlan) -> Item:
    texts = {p.id: p.text for p in spec.points}
    acceptance = "\n".join(f"{p}: {texts[p]}" for p in plan.serves if p in texts)
    named = [p.id for p in spec.points if p.id in plan.serves and p.proof == "test"]
    brief = plan.brief + _NAME_TESTS.format(files=" ".join(f"{PROOF_DIR}/{i}.json" for i in named)) if named else plan.brief
    labels = tuple(f"serves:{p}" for p in plan.serves)
    return Item(plan.key, plan.title, acceptance, brief, labels, plan.needs)
