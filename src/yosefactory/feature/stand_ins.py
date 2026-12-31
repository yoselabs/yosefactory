from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from yosefactory import git_env
from yosefactory.feature.boxed import refused
from yosefactory.feature.jsonx import flag, items, number, obj, parse_object, strs, text
from yosefactory.feature.ports import Evidence, Item, Run
from yosefactory.feature.record import write_atomic
from yosefactory.feature.refs import submission_ref

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from yosefactory.feature.boxed import Run as Command
    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.model import Point

__all__ = ["Agent", "CommandProver", "JsonBuilder", "JsonTracker", "git"]

type Check = Callable[[Path], tuple[bool, str]]
type Agent = Callable[[Item, Path, Sequence[str]], float]


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(("git", *args), cwd=cwd, env=git_env.for_repo(), capture_output=True, text=True, check=check)


def _item(row: Obj) -> Item:
    return Item(
        text(row, "key"),
        text(row, "title"),
        text(row, "acceptance"),
        text(row, "body"),
        strs(row, "labels"),
        strs(row, "needs"),
        text(row, "parent"),
        flag(row, "closed"),
    )


def _read(path: Path) -> dict[str, Obj]:
    return {k: obj(v) for k, v in parse_object(path.read_text(encoding="utf-8")).items()} if path.is_file() else {}


class JsonTracker:
    def __init__(self, path: Path) -> None:
        self.path = path

    def put(self, item: Item, /) -> None:
        rows = _read(self.path)
        if item.key not in rows:
            rows[item.key] = {**asdict(item), "labels": list(item.labels), "needs": list(item.needs)}
            write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))

    def get(self, key: str, /) -> Item | None:
        row = _read(self.path).get(key)
        return _item(row) if row else None

    def children(self, parent: str, /) -> Sequence[Item]:
        return [_item(r) for r in _read(self.path).values() if r["parent"] == parent]

    def close(self, key: str, /) -> None:
        rows = _read(self.path)
        rows[key]["closed"] = True
        write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))


def _state(value: str) -> Literal["running", "built", "failed"]:
    return "built" if value == "built" else "failed" if value == "failed" else "running"


def _run(row: Obj) -> Run:
    return Run(
        text(row, "task"),
        int(number(row, "n")),
        _state(text(row, "state")),
        text(row, "head"),
        text(row, "started_from"),
        number(row, "cost_usd"),
        text(row, "report_ref"),
    )


class JsonBuilder:
    def __init__(self, path: Path, repo: Path, agent: Agent, hold: set[str] | None = None) -> None:
        self.path = path
        self.repo = repo
        self.agent = agent
        self.hold = hold if hold is not None else set()

    def _rows(self) -> dict[str, list[Obj]]:
        raw = parse_object(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
        return {k: items(v, k) for k, v in raw.items()}

    def _save(self, rows: dict[str, list[Obj]]) -> None:
        write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))

    def runs(self, task: str, /) -> Sequence[Run]:
        return [_run(r) for r in self._rows().get(task, [])]

    def running(self) -> int:
        return sum(1 for rows in self._rows().values() for r in rows if r["state"] == "running")

    def finish(self, item: Item) -> Run:
        rows = self._rows()
        last = rows[item.key][-1]
        last.update(self._work(item, text(last, "started_from"), int(number(last, "n")), []))
        self._save(rows)
        return _run(last)

    def _work(self, item: Item, base: str, n: int, notes: Sequence[str]) -> Obj:
        branch = f"task/{item.key.replace('/', '-')}-{n}"
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "slot"
            git(self.repo, "worktree", "add", "-q", "-B", branch, str(tree), base)
            try:
                cost = self.agent(item, tree, notes)
                head = self._commit(tree, item, n)
            except (RuntimeError, subprocess.CalledProcessError) as exc:
                return {"state": "failed", "head": "", "cost_usd": 0.0, "report_ref": f"agent:{exc}"}
            finally:
                git(self.repo, "worktree", "remove", "--force", str(tree), check=False)
        return {"state": "built", "head": head, "cost_usd": cost, "report_ref": ""}

    def _commit(self, tree: Path, item: Item, n: int) -> str:
        git(tree, "add", "-A")
        if git(tree, "status", "--porcelain").stdout.strip():
            git(tree, "commit", "-q", "-m", item.title or item.key)
        head = git(tree, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", submission_ref(item.parent, item.key, n), head)
        return head

    def start(self, task: Item, base: str, notes: Sequence[str], /) -> Run:
        rows = self._rows()
        n = len(rows.get(task.key, [])) + 1
        row: Obj = {"task": task.key, "n": n, "state": "running", "head": "", "started_from": base, "cost_usd": 0.0, "report_ref": ""}
        rows.setdefault(task.key, []).append(row)
        self._save(rows)
        if task.key not in self.hold:
            row.update(self._work(task, base, n, notes))
            self._save(rows)
        return _run(row)


def _verdict(value: str) -> Literal["proven", "failed", "stale", "unproven", "waived", "needs_look"]:
    for choice in ("proven", "failed", "stale", "waived", "needs_look"):
        if choice == value:
            return choice
    return "unproven"


class CommandProver:
    def __init__(self, repo: Path, state: Path, run: Command) -> None:
        self.repo = repo
        self.state = state
        self.run = run

    def _path(self, feature: str) -> Path:
        return self.state / f"{feature}.json"

    def current(self, feature: str, /) -> Sequence[Evidence]:
        path = self._path(feature)
        rows = items(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else []
        return [
            Evidence(text(r, "point"), text(r, "kind"), _verdict(text(r, "status")), text(r, "tree"), text(r, "summary"), text(r, "ref"))
            for r in rows
        ]

    def capture(self, feature: str, tip: str, points: Sequence[Point], /) -> Sequence[Evidence]:
        tree = git(self.repo, "rev-parse", f"{tip}^{{tree}}").stdout.strip()
        made = [self._prove(point, tip, tree) for point in points]
        have = {e.point: e for e in self.current(feature)}
        have.update({e.point: e for e in made})
        write_atomic(self._path(feature), json.dumps([asdict(e) for e in have.values()], indent=1, sort_keys=True))
        return made

    def _prove(self, point: Point, tip: str, tree: str) -> Evidence:
        if point.proof in {"look", "screenshot"} or not point.command:
            return Evidence(point.id, point.proof, "needs_look", tree, "waits for the owner's look")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "proof"
            git(self.repo, "worktree", "add", "-q", "--detach", str(work), tip)
            try:
                code, output = self.run(tuple(point.command), work)
            finally:
                git(self.repo, "worktree", "remove", "--force", str(work), check=False)
        if refused(code):
            return Evidence(point.id, point.proof, "failed", tree, f"not run: no box for repository commands ({output[-300:]})")
        status = "proven" if code == 0 else "failed"
        return Evidence(point.id, point.proof, status, tree, f"{' '.join(point.command)} exited {code}")
