from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_proof import GitRepo, Kind, RunResult, Setup, State, capture, latest, status
from any_proof import Point as ProofPoint

from yosefactory import repo_box
from yosefactory.feature import binding
from yosefactory.feature.building.boxed import refused
from yosefactory.feature.ports import Artifact, Evidence
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from any_proof import CommandRunner, PointStatus

    from yosefactory.feature.model import Point
    from yosefactory.feature.ports import EvidenceStatus

__all__ = ["AnyProver", "BoxedProofRunner"]

type Launch = Callable[[tuple[str, ...], Path, repo_box.LaunchOptions], tuple[int | None, str]]

_PASS = ("EVIDENCE_OUT", "EVIDENCE_PHASE", "EVIDENCE_COMMIT", "EVIDENCE_REPORTS")
_WRITABLE = ("EVIDENCE_OUT", "EVIDENCE_REPORTS")
_TAIL = 800
TEST_COMMAND = ("uv", "run", "--locked", "pytest", "-q")
_STATUS: dict[State, EvidenceStatus] = {
    State.proven: "proven",
    State.failed: "failed",
    State.stale: "stale",
    State.unproven: "unproven",
    State.waived: "waived",
    State.needs_look: "needs_look",
}


@dataclass(frozen=True, slots=True)
class BoxedProofRunner:
    ambient: Mapping[str, str]
    launch: Launch = repo_box.run

    def run(self, argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float) -> RunResult:
        errors = Path(env["EVIDENCE_OUT"]) / "stderr.txt" if "EVIDENCE_OUT" in env else None
        wrapped = ("sh", "-c", 'exec "$@" 2>>"$0"', str(errors), *argv) if errors is not None else tuple(argv)
        passed = {k: v for k, v in env.items() if k in _PASS}
        base = env_for("check", self.ambient)
        if "EVIDENCE_REPORTS" in env:
            asked = f"--junitxml={shlex.quote(str(Path(env['EVIDENCE_REPORTS']) / 'junit.xml'))}"
            passed["PYTEST_ADDOPTS"] = " ".join(filter(None, (base.get("PYTEST_ADDOPTS", ""), asked)))
        options = repo_box.LaunchOptions(
            env={**base, **passed},
            timeout=timeout,
            writable=tuple(Path(env[k]) for k in _WRITABLE if k in env),
        )
        code, output = self.launch(wrapped, cwd, options)
        if refused(code):
            return RunResult(None, "", f"not run: no box for repository commands: {output[-_TAIL:]}")
        said = errors.read_text(encoding="utf-8", errors="replace") if errors is not None and errors.is_file() else ""
        return RunResult(code, output, said)


@dataclass(frozen=True, slots=True)
class _OutputIsLog:
    inner: CommandRunner
    commands: frozenset[tuple[str, ...]]

    def run(self, argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float) -> RunResult:
        done = self.inner.run(argv, cwd, env, timeout)
        if tuple(argv) not in self.commands:
            return done
        return RunResult(done.exit, "", done.stdout + done.stderr, timed_out=done.timed_out)


def _point(point: Point) -> ProofPoint:
    return ProofPoint(
        point.id, Kind(point.proof), tuple(point.command), before=point.before and point.proof == "screenshot", before_may_be_absent=True
    )


def _evidence(done: PointStatus, kinds: Mapping[str, str], tree: str, ref: str) -> Evidence:
    item = done.items[0] if done.items else None
    said = "; ".join(done.reasons)[:_TAIL] or (item.summary if item else "")
    ran = f" · ran: {' '.join(item.command)}" if item and kinds.get(done.acceptance) == "test" else ""
    return Evidence(
        done.acceptance, kinds.get(done.acceptance, "command"), _STATUS[done.state], item.tree if item else tree, (said + ran)[:_TAIL], ref
    )


class AnyProver:
    def __init__(
        self,
        repo: Path,
        root: Path,
        scratch: Path,
        runner: CommandRunner,
        main: str = "main",
    ) -> None:
        self.test_command: tuple[str, ...] = TEST_COMMAND
        self.repo = repo
        self.root = root
        self.git = GitRepo(repo, scratch, main)
        self.runner = runner
        self.main = main

    def capture(self, feature: str, tip: str, points: Sequence[Point], /) -> Sequence[Evidence]:
        bound = self._bound(tip, points)
        printing = frozenset(tuple(p.command) for p in bound if p.proof in {"test", "command"})
        setup = Setup(self.git, self.root, self.main, _OutputIsLog(self.runner, printing), dict(os.environ))
        capture(feature, tip, [_point(p) for p in bound], setup)
        return self.current(feature, tip, points)

    def _bound(self, tip: str, points: Sequence[Point]) -> list[Point]:
        named, _ = binding.read(self.repo, tip)
        return [
            replace(p, command=binding.command(self.test_command, named[p.id])) if p.proof == "test" and p.id in named else p
            for p in points
        ]

    def artifacts(self, feature: str, /) -> Sequence[Artifact]:
        found = latest(self.root, feature)
        if found is None:
            return []
        base = found.directory.resolve()
        out: list[Artifact] = []
        for item in found.evidence.items:
            for a in item.artifacts:
                file = (base / a.path).resolve()
                if file.is_relative_to(base) and file.is_file():
                    shown = (a.case or "", a.viewport or "", a.label, a.text or "")
                    out.append(Artifact(item.acceptance, a.path, file, a.mime, a.role, *shown))
        return out

    def current(self, feature: str, tip: str, points: Sequence[Point], /) -> Sequence[Evidence]:
        found = latest(self.root, feature)
        kinds = {p.id: p.proof for p in points}
        tree = self.git.tree(tip)
        ref = str(found.directory / "evidence.json") if found is not None else ""
        return [_evidence(done, kinds, tree, ref) for done in status(found, [_point(p) for p in self._bound(tip, points)], self.git, tip)]
