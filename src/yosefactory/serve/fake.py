"""Fake runs: write what a real run writes (journal entries, event lines, usage rows, a slot lease) with no model and no cost.

    python -m yosefactory.serve.fake <folder> [--runs 3] [--seconds 40]

plays several runs at once into ``<folder>/.yose`` and serves them, so the board, the floor and the needs-you list can be
watched moving. The folder needs no git repository: the slots are plain leases. Run 2 stops at a gate question until it is
answered from the UI; run 3 fails its gate. Tests use :class:`FakeRun` directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from any_lease import Leases
from any_pipeline import Entry, fingerprint
from sqlite_journal import SqliteJournal

from yosefactory.serve.fold import SLOT_NODE
from yosefactory.serve.hooks import RunRecord, StartOptions
from yosefactory.serve.intents import Inbox, append_line
from yosefactory.serve.model import ReadModel, SlotRow, Thresholds
from yosefactory.serve.web import Config, serve

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from any_lease import Held

__all__ = ["FakeRun", "ToolResult", "Workflow", "lease_slots"]

_FAILED_TOOL = 2
_ASKING_RUN = 2
_FAILING_RUN = 3


@dataclass(frozen=True, slots=True)
class Workflow:
    path: str = "workflows/fake.yaml"
    steps: Sequence[str] = ()
    plan: Mapping[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ToolResult:
    done: bool
    ok: bool = True
    exit_: int = 0
    ms: int = 100


_DEFAULT_WORKFLOW = Workflow()


class FakeRun:
    def __init__(self, repo: Path, run: str, *, clock: Callable[[], float] = time.time) -> None:
        self.repo, self.run, self.clock = repo, run, clock
        self.record = RunRecord(repo, run, clock=clock)
        self._journal = SqliteJournal(repo / ".yose" / "journal.sqlite")
        self._held: Held | None = None
        self._n = 0

    def _event(self, type_: str, **fields: object) -> None:
        append_line(self.repo / ".yose" / "events" / f"{self.run}.jsonl", {"at": self.clock(), "type": type_, **fields})

    def _entry(self, stage: str, value: str) -> None:
        self._n += 1
        entry = Entry(self.run, fingerprint(stage, "v1", f"{self.run}-{self._n}"), value, self.clock())
        asyncio.run(self._journal.append(entry, guard=lambda: None))

    def start(
        self,
        task: str,
        slot: str,
        *,
        budget_usd: float | None = None,
        workflow: Workflow = _DEFAULT_WORKFLOW,
    ) -> None:
        self.record.start(
            StartOptions(
                task=task, workflow=workflow.path, base="origin/main", budget_usd=budget_usd, steps=workflow.steps, plan=workflow.plan
            )
        )
        self._held = Leases(self.repo / ".yose" / "leases").try_claim(f"slot/{slot}", label=self.run)
        self._entry(SLOT_NODE, slot)

    def node_start(self, node: str, attempt: int = 1, *, model: str = "") -> None:
        self._event("node", node=node, attempt=attempt, state="start")
        if model:
            self._event("start", node=node, attempt=attempt, model=model, pid=1)

    def tool(self, node: str, id_: str, text: str, result: ToolResult) -> None:
        if result.done:
            self._event("tool", node=node, attempt=1, id=id_, text=text, done=True, ok=result.ok, exit=result.exit_, ms=result.ms, out="")
        else:
            self._event("tool", node=node, attempt=1, id=id_, text=text, done=False)

    def tokens(self, node: str, *, input_: int, cached: int, output: int, cache_write: int = 0) -> None:
        self._event("tokens", node=node, attempt=1, input=input_, cached=cached, output=output, cache_write=cache_write)

    def node_end(self, node: str, attempt: int = 1, *, ok: bool = True, output: str = "ok", cost_usd: float | None = None) -> None:
        if cost_usd is not None:
            self._event("end", node=node, attempt=attempt, status="done" if ok else "failed", cost_usd=cost_usd)
        self._event("node", node=node, attempt=attempt, state="end", ok=ok)
        self._entry(node, json.dumps({"ok": ok, "output": output}))

    def usage(self, license_: str, model: str, **fields: object) -> None:
        row = {"at": self.clock(), "run": self.run, "license": license_, "model": model, "state": "done", "exhaustion": "none"}
        append_line(self.repo / ".yose" / "usage.jsonl", {**row, **fields})

    def finish(self, result: str = "done", failed_node: str = "") -> None:
        self.record.end(result, failed_node)
        self.release()

    def release(self) -> None:
        if self._held is not None:
            self._held.release()
            self._held = None


def lease_slots(repo: Path, names: Sequence[str]) -> Callable[[], Sequence[SlotRow]]:
    leases = Leases(repo / ".yose" / "leases")
    return lambda: [SlotRow(n, "leased" if leases.probe_claim(f"slot/{n}").held else "free") for n in names]


def _play(repo: Path, index: int, seconds: float) -> None:
    run = FakeRun(repo, f"demo-{index}")
    step = seconds / 8
    run.start(f"Demo task {index}: tidy module {index}", f"slot-{index}", budget_usd=2.0, workflow=Workflow(steps=["implement", "gate"]))
    run.node_start("implement", model="sonnet")
    run.usage("claude" if index % 2 else "codex", "sonnet" if index % 2 else "gpt-5")
    for n in range(4):
        run.tool("implement", f"t{n}", f"rg -n todo src/module_{index}", ToolResult(done=False))
        time.sleep(step)
        run.tool(
            "implement",
            f"t{n}",
            f"rg -n todo src/module_{index}",
            ToolResult(done=True, ok=n != _FAILED_TOOL, exit_=int(n == _FAILED_TOOL)),
        )
        run.tokens("implement", input_=3000, cached=2500, output=120)
    run.node_end("implement", cost_usd=0.03 * index)
    run.node_start("gate")
    time.sleep(step)
    if index == _ASKING_RUN:
        run.record.ask("q-merge", "Gate passed. Merge the pull request?", ["Approve", "Reject"], kind="gate")
        while run.record.answer("q-merge") is None and not run.record.stop_requested():
            time.sleep(0.5)
    run.node_end("gate", ok=index != _FAILING_RUN, output="212 passed" if index != _FAILING_RUN else "FAILED tests/test_b.py")
    run.finish("done" if index != _FAILING_RUN else "failed", "" if index != _FAILING_RUN else "gate")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m yosefactory.serve.fake", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("folder")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--seconds", type=float, default=40)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--ui")
    args = ap.parse_args(argv)
    repo = Path(args.folder).resolve()
    names = [f"slot-{n}" for n in range(1, args.runs + 2)]
    model = ReadModel(repo, slots=lease_slots(repo, names), thresholds=Thresholds(10, 30))
    server = serve(Config(model, Inbox(repo), ui=Path(args.ui) if args.ui else None, port=args.port))
    sys.stderr.write(f"fake runs in {repo}\n{server.url}\n")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    players = [threading.Thread(target=_play, args=(repo, n, args.seconds)) for n in range(1, args.runs + 1)]
    for player in players:
        player.start()
    try:
        for player in players:
            player.join()
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        pass
    server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
