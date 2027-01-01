from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_proof import GitRepo
from any_test_results import Outcome, collect

from yosefactory.feature.derive import serves
from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import JsonError, parse_object, strs
from yosefactory.feature.model import PROOF_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from yosefactory.feature.building.boxed import Run
    from yosefactory.feature.model import Point, Spec
    from yosefactory.feature.ports import Item

__all__ = ["Guard", "command", "read", "refuse"]

MAX_IDS = 50
_TAIL = 1200
_REPORTS = ".yose-proof-reports"


def command(test_command: Sequence[str], ids: Sequence[str]) -> tuple[str, ...]:
    return (*test_command, *ids)


def refuse(repo: Path, ref: str, ids: Sequence[str]) -> str:
    if not ids:
        return "names no test"
    if len(ids) > MAX_IDS:
        return f"names {len(ids)} tests; at most {MAX_IDS}"
    for given in ids:
        reason = _refuse_one(repo, ref, given)
        if reason:
            return f"{given!r}: {reason}"
    return ""


def _refuse_one(repo: Path, ref: str, given: str) -> str:
    if not given.strip():
        return "empty"
    if "\n" in given or "\r" in given or "\0" in given:
        return "an id is one line"
    if given.startswith("-"):
        return "an option, not a test id"
    path = given.partition("::")[0]
    parts = path.split("/")
    if path.startswith("/") or ".." in parts or "" in parts:
        return "a test file inside the repository, written relative to its root"
    if git(repo, "cat-file", "-e", f"{ref}:{path}", check=False).returncode != 0:
        return "no such file at this commit"
    return ""


def read(repo: Path, ref: str) -> tuple[dict[str, tuple[str, ...]], dict[str, str]]:
    found: dict[str, tuple[str, ...]] = {}
    problems: dict[str, str] = {}
    listing = git(repo, "ls-tree", "-r", "--name-only", ref, "--", PROOF_DIR, check=False).stdout.split("\n")
    for path in (p for p in listing if p.endswith(".json")):
        point = path.rsplit("/", 1)[-1].removesuffix(".json")
        body = git(repo, "show", f"{ref}:{path}", check=False).stdout
        ids, why = _parse(body)
        if why:
            problems[point] = why
        else:
            found[point] = ids
    return found, problems


def _parse(body: str) -> tuple[tuple[str, ...], str]:
    try:
        raw = parse_object(body)
        if set(raw) != {"tests"}:
            return (), "only `tests` may be set: the acceptance text and the command are not the agent's to change"
        return strs(raw, "tests"), ""
    except JsonError as exc:
        return (), str(exc)


@dataclass(frozen=True, slots=True)
class Guard:
    repo: Path
    scratch: Path
    spec: Callable[[], Spec | None]
    run: Run
    test_command: tuple[str, ...]

    def __call__(self, item: Item, head: str, started_from: str = "") -> str:
        spec = self.spec()
        if spec is None:
            return ""
        points = {p.id: p for p in spec.points if p.proof == "test"}
        bound, broken = read(self.repo, head)
        problems = [f"{p}: {broken[p]}" for p in points if p in broken]
        problems += self._disturbed(item, started_from, bound, broken)
        for p in (q for q in points if q in serves(item) and q not in bound and q not in broken):
            problems.append(self._unnamed(points[p], head))
        for point in (p for p in points if p in bound):
            problems.append(self._one(point, bound[point], head))
        return "\n".join(p for p in problems if p)

    def _disturbed(self, item: Item, started_from: str, bound: dict[str, tuple[str, ...]], broken: dict[str, str]) -> list[str]:
        if not started_from:
            return []
        before, _ = read(self.repo, started_from)
        mine = serves(item)
        return [
            f"{p}: not served by this subtask, yet its named tests were {'changed' if p in bound or p in broken else 'removed'}"
            for p, ids in before.items()
            if p not in mine and bound.get(p) != ids
        ]

    def _unnamed(self, point: Point, head: str) -> str:
        how = (
            f"{point.id}: this subtask serves it but no test is named; write {PROOF_DIR}/{point.id}.json as "
            '{"tests": ["path/to/test_file.py::test_name"]}, naming tests that exist and pass'
        )
        if not point.command or not any(w.rsplit("/", 1)[-1] == "pytest" for w in point.command):
            return how
        at = next(i for i, w in enumerate(point.command) if w.rsplit("/", 1)[-1] == "pytest")
        with GitRepo(self.repo, self.scratch).checkout(head) as work:
            reports = work / _REPORTS
            reports.mkdir(exist_ok=True)
            argv = (*point.command[: at + 1], f"--junitxml={reports / 'junit.xml'}", *point.command[at + 1 :])
            code, output = self.run(argv, work)
            counted = collect(work, reports, output, 0.0)
        passed = [o for o, _ in counted.values()].count(Outcome.PASSED)
        failed = [o for o, _ in counted.values()].count(Outcome.FAILED)
        return (
            ""
            if code == 0 and passed > 0 and failed == 0
            else f"{how} (the spec's own command ran {passed} passing tests: {output[-_TAIL:]})"
        )

    def _one(self, point: str, ids: tuple[str, ...], head: str) -> str:
        why = refuse(self.repo, head, ids)
        if why:
            return f"{point}: {why}"
        with GitRepo(self.repo, self.scratch).checkout(head) as work:
            reports = work / _REPORTS
            reports.mkdir(exist_ok=True)
            asked = f"--junitxml={reports / 'junit.xml'}"
            code, output = self.run((*command(self.test_command, ids), asked), work)
            counted = collect(work, reports, output, 0.0)
        outcomes = [o for o, _ in counted.values()]
        if code == 0 and outcomes.count(Outcome.FAILED) == 0 and outcomes.count(Outcome.PASSED) > 0:
            return ""
        return (
            f"{point}: no passing test ({outcomes.count(Outcome.PASSED)} passed, {outcomes.count(Outcome.FAILED)} failed, "
            f"{outcomes.count(Outcome.SKIPPED)} skipped; skipped tests do not count): {output[-_TAIL:]}"
        )
