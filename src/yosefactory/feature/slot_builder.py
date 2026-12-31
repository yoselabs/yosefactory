from __future__ import annotations

from typing import TYPE_CHECKING, override

from any_slot import SlotError

from yosefactory.feature.stand_ins import Agent, JsonBuilder, git

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from any_slot import Pool, Slot

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Item

__all__ = ["SlotBuilder", "submission_ref"]


def submission_ref(feature: str, task: str, n: int) -> str:
    return f"refs/yose/submit/{feature}/{task.rsplit('/', 1)[-1]}/{n}"


class SlotBuilder(JsonBuilder):
    def __init__(self, path: Path, repo: Path, agent: Agent, pool: Pool, feature: str) -> None:
        super().__init__(path, repo, agent)
        self.pool = pool
        self.feature = feature

    def _run_in(self, slot: Slot, item: Item, n: int, notes: Sequence[str]) -> Obj:
        try:
            cost = self.agent(item, slot.path, notes)
        except Exception as exc:  # noqa: BLE001
            slot.keep(f"agent failed: {exc}")
            return {"state": "failed", "head": "", "cost_usd": 0.0, "report_ref": f"agent:{exc}"}
        git(slot.path, "add", "-A")
        if git(slot.path, "status", "--porcelain").stdout.strip():
            git(slot.path, "commit", "-q", "-m", item.title or item.key)
        head = git(slot.path, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", submission_ref(self.feature, item.key, n), head)
        slot.finish()
        return {"state": "built", "head": head, "cost_usd": cost, "report_ref": ""}

    @override
    def _work(self, item: Item, base: str, n: int, notes: Sequence[str]) -> Obj:
        short = item.key.rsplit("/", 1)[-1]
        try:
            with self.pool.acquire(f"{self.feature}-{short}-{n}", base, ticket=short) as slot:
                return self._run_in(slot, item, n, notes)
        except SlotError as exc:
            return {"state": "failed", "head": "", "cost_usd": 0.0, "report_ref": f"slot:{type(exc).__name__}: {exc}"}
