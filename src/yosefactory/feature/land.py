from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_land import CheckJob, CheckResult, Integrator, RoundBusyError, SourceUnreadableError
from git_porcelain import Identity

from yosefactory.feature.building.boxed import refused
from yosefactory.feature.gitrun import git
from yosefactory.feature.ports import Event, Status
from yosefactory.feature.record import write_atomic
from yosefactory.lowering import LoweringError, trust

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from any_land import Checks
    from any_land import Event as LandEvent

    from yosefactory.feature.building.boxed import Run

__all__ = ["EXPOSED", "BoxedLandChecks", "Land", "short"]

_TAIL = 20000
EXPOSED = "refs/yose/feature/"
_IDENTITY = Identity("yose-integrate", "integrate@yose.invalid")


def short(task: str) -> str:
    return task.rsplit("/", 1)[-1]


@dataclass(frozen=True, slots=True)
class BoxedLandChecks:
    run: Run

    def run_job(self, job: CheckJob) -> CheckResult:
        code, output = self.run(job.argv, job.path)
        if refused(code):
            return CheckResult(ok=False, report=f"not run: no box for repository commands\n{output[-_TAIL:]}")
        return CheckResult(ok=code == 0, report=output[-_TAIL:])


class _Adapter:
    def __init__(self, checks: BoxedLandChecks) -> None:
        self.checks = checks

    def run(self, job: CheckJob, /) -> CheckResult:
        return self.checks.run_job(job)


class Land:
    def __init__(
        self,
        root: Path,
        source: Path,
        checks: Checks | BoxedLandChecks,
        ambient: Mapping[str, str],
        clock: Callable[[], float] | None = None,
    ) -> None:
        wrapped: Checks = _Adapter(checks) if isinstance(checks, BoxedLandChecks) else checks
        self.root = root
        self.source = source
        self.base_from = ""
        self.inner = Integrator(root, source, wrapped, ambient=ambient, identity=_IDENTITY)
        if clock is not None:
            self.inner.set_clock(clock)

    @property
    def clone(self) -> Path:
        return self.inner.clone

    def branch(self, feature: str) -> str:
        return self.inner.branch(feature)

    def open_feature(self, feature: str, base: str, /) -> str:
        event = self.inner.open_feature(feature, self._pinned(feature), base)
        return str(event.data.get("base", ""))

    def _pins(self) -> dict[str, dict[str, str]]:
        path = self.root / "pins.json"
        raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        return {str(k): {str(a): str(b) for a, b in v.items()} for k, v in raw.items()}

    def _pinned(self, feature: str) -> str:
        pins = self._pins()
        if feature in pins:
            return pins[feature]["url"]
        found = git(self.source, "config", "--get", "remote.origin.url", check=False).stdout.strip()
        url, kind = (self.base_from, "setting") if self.base_from else (found, "origin")
        if not url:
            message = "cannot read the base repository: no origin and no base_from in yose.toml, so the feature has no base to start from"
            raise SourceUnreadableError(message)
        self.root.mkdir(parents=True, exist_ok=True)
        write_atomic(self.root / "pins.json", json.dumps({**pins, feature: {"url": url, "kind": kind}}, indent=1, sort_keys=True))
        return url

    def check_pin(self, feature: str) -> None:
        pin = self._pins().get(feature)
        if pin is None:
            return
        url = pin["url"]
        now = git(self.source, "config", "--get", "remote.origin.url", check=False).stdout.strip()
        if pin["kind"] == "origin" and now != url:
            message = f"cannot read the base repository: the origin changed from {url} to {now or 'nothing'} since the go; nothing merges"
            raise SourceUnreadableError(message)
        expanded = git(self.clone, "ls-remote", "--get-url", url, check=False).stdout.strip()
        if expanded and expanded != url:
            message = f"cannot read the base repository: git config rewrites {url} to {expanded}; nothing merges until it is fixed"
            raise SourceUnreadableError(message)

    def submit(self, feature: str, task: str, head: str, started_from: str, ref: str, /) -> None:
        listed = git(self.source, "log", "--no-renames", "--format=%x00%H", "--name-only", f"{started_from}..{head}", check=False).stdout
        if problems := trust.foreign(trust.parse_log(listed), trust.trusted()):
            message = "; ".join(problems)
            raise LoweringError(message)
        self.inner.submit(feature, short(task), head, started_from, ref)

    def expose(self, feature: str, /) -> None:
        git(self.source, "fetch", "-q", str(self.clone), f"+{self.branch(feature)}:{EXPOSED}{feature}")

    def step(self) -> int:
        try:
            return len(self.inner.step())
        except RoundBusyError:
            return 0

    def events(self, feature: str, after: int = 0, /) -> Sequence[Event]:
        return [self._event(feature, e) for e in self.inner.events(feature, after)]

    def status(self, feature: str, open_tasks: Sequence[str] = (), /) -> Status:
        self.check_pin(feature)
        done = self.inner.status(feature, [short(t) for t in open_tasks])
        suspects = tuple(f"{feature}/{t}" for t in done.suspects)
        return Status(done.tip, tuple(f"{feature}/{t}" for t in done.queue), done.paused, suspects, done.tip_tree, done.complete)

    def pause(self, feature: str, /) -> None:
        self.inner.pause(feature)

    def revert(self, feature: str, task: str, dependents: Sequence[str] = (), /) -> int:
        return len(self.inner.revert(feature, short(task), [short(d) for d in dependents]))

    def _event(self, feature: str, event: LandEvent) -> Event:
        data = event.data
        task = str(data.get("task", ""))
        suspects = data.get("suspects", [])
        listed: list[object] = list(suspects) if isinstance(suspects, list) else []
        names = tuple(f"{feature}/{name}" for name in listed if isinstance(name, str))
        return Event(
            event.seq,
            event.kind,
            f"{feature}/{task}" if task else "",
            str(data.get("head", "")),
            str(data.get("tip", data.get("merge_sha", ""))),
            str(data.get("tree", "")),
            str(data.get("report_ref", "")),
            names,
        )
