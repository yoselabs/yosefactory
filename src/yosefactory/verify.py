from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import git_porcelain

from yosefactory import lowering, proc, protected, repo_box
from yosefactory.git_env import for_repo
from yosefactory.lowering import trust
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from contextlib import AbstractContextManager

    from yosefactory.place import Place

_BOX_DENIED = 126
_LOWER_LIMIT = 900.0

__all__ = ["GateResult", "StepResult", "VerifyError", "failure_report", "proc", "protected_changes", "read_summary", "verify"]

GATE = ("uv", "run", "just", "check")
_TAIL = 40
_STEP_CHARS = 3000
_GREEN = frozenset({"pass", "skipped"})

type Spawn = Callable[[tuple[str, ...], Path], int]


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifyOptions:
    base: str = "HEAD"
    spawn: Spawn | None = None
    timeout: float | None = None
    slot: Path | None = None
    place: Place | None = None
    home: Path | None = None
    clock: Callable[[], float] | None = None
    lower: bool = False
    watch: AbstractContextManager[None] | None = None


class VerifyError(Exception):
    def __init__(self, message: str, output: str = "", *, timed_out: bool = False, final: bool = False) -> None:
        super().__init__(message)
        self.output = output
        self.timed_out = timed_out
        self.final = final or timed_out


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    status: str
    why: str
    seconds: float
    log: str


@dataclass(frozen=True, slots=True)
class GateResult:
    run: str
    state: str
    seconds: float
    steps: tuple[StepResult, ...]
    exit_code: int | None = None
    output: str = ""
    started: float | None = None
    lowered: tuple[lowering.Lowered, ...] = ()
    head: str = ""

    @property
    def ok(self) -> bool:

        return self.state == "ok" and self.ran and not self.unjudged and not self.failed and self.exit_code == 0

    @property
    def ran(self) -> bool:

        return any(step.status.lower() == "pass" for step in self.steps)

    @property
    def failed(self) -> tuple[StepResult, ...]:
        return tuple(step for step in self.steps if step.status.lower() == "fail")

    @property
    def unjudged(self) -> tuple[StepResult, ...]:

        return tuple(step for step in self.steps if step.status.lower() not in _GREEN | {"fail"})


def read_summary(text: str) -> GateResult:

    try:
        raw = json.loads(text)
        steps = tuple(
            StepResult(str(s["step"]), str(s["status"]), str(s.get("why", "")), float(s.get("seconds", 0)), str(s.get("log", "")))
            for s in raw["steps"].values()
        )
        started = dt.datetime.strptime(raw["started"], "%Y-%m-%dT%H:%M:%S%z").timestamp() if "started" in raw else None
        return GateResult(str(raw["run"]), str(raw["state"]), float(raw.get("seconds", 0)), steps, started=started)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"unreadable gate summary ({type(exc).__name__}: {exc})"
        raise VerifyError(message) from exc


def failure_report(result: GateResult, *, lines: int = _TAIL, chars: int = _STEP_CHARS) -> str:

    if result.ok:
        return ""
    head = f"## gate: {result.state}, exit {result.exit_code}"
    if result.failed:
        head += "; failed: " + ", ".join(step.name for step in result.failed)
    if result.unjudged:
        head += "; not judged: " + ", ".join(f"{step.name} ({step.status})" for step in result.unjudged)
    if result.state == "ok" and not result.failed and not result.unjudged and result.exit_code not in {None, 0}:
        head += " after an ok summary (a check outside the summarized steps failed)"
    parts = [head]
    for step in result.failed:
        tail = ""
        if step.log and Path(step.log).is_symlink():
            tail = "(log is a link, not read)"
        elif step.log:
            try:
                text = Path(step.log).read_text(encoding="utf-8", errors="replace")
                tail = "\n".join(text.splitlines()[-lines:])[-chars:]
            except OSError:
                tail = "(log unreadable)"
        parts.append(f"## {step.name}: {step.status} ({step.why})\n{tail}".rstrip())
    if not result.failed and result.output.strip():
        parts.append(result.output.strip()[-chars:])
    return "\n\n".join(parts)


def git_command(repo: Path, *args: str, check: bool = False, env: Mapping[str, str] | None = None) -> bytes:

    env = {**for_repo(), **(env or {})}
    env.update(git_porcelain.hardened_env(env))
    return subprocess.run(("git", *args), cwd=repo, env=env, check=check, capture_output=True).stdout


def gate_directory(repo: Path) -> Path:
    folder = Path(git_command(repo, "rev-parse", "--absolute-git-dir", check=True).decode().strip()) / "gate-logs"
    if folder.is_symlink():
        message = "the gate folder is a symlink"
        raise VerifyError(message)
    return folder


def _confined(step: StepResult, folder: Path) -> StepResult:

    path = Path(step.log)
    if not step.log or (not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(folder.resolve())):
        return step
    return replace(step, log="", why=f"{step.why} (log outside the gate folder, not read)".strip())


_CACHES = (".venv", "venv", "node_modules", "__pycache__", ".yose", ".cache", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis")


def snapshot_tree(repo: Path, *, ignored: bool = False) -> dict[str, str]:
    listed = git_command(repo, "ls-files", "-z", "--modified", "--deleted", "--others", "--exclude-standard")
    if ignored:
        skip = tuple(f":(exclude,glob)**/{name}/**" for name in _CACHES)
        listed += git_command(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", ".", *skip)
    staged = git_command(repo, "diff", "--cached", "--name-only", "-z")
    state = {"HEAD": git_command(repo, "rev-parse", "HEAD").decode().strip()}
    for raw in sorted(set((listed + staged).split(b"\0")) - {b""}):
        name = raw.decode("utf-8", errors="surrogateescape")
        path = repo / name
        link = next(
            (parent for parent in (path, *path.parents) if parent != repo and parent.is_relative_to(repo) and parent.is_symlink()), None
        )
        if link is not None:
            state[name] = "link:" + str(link.readlink())
        else:
            state[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "gone"
    return state


def protected_changes(repo: Path, base: str) -> tuple[str, ...]:
    paths = b""
    for refs in ((base, "HEAD"), ("--cached",), ()):
        paths += git_command(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", *refs, "--", check=True)
    paths += git_command(repo, "ls-files", "--others", "--exclude-standard", "-z", check=True)

    paths += git_command(
        repo,
        "ls-files",
        "--others",
        "-z",
        "--exclude=.venv/",
        "--exclude=venv/",
        "--exclude=node_modules/",
        "--exclude=vendor/",
        "--exclude=.yose/slots/",
        check=True,
    )
    return protected.touched(sorted({raw.decode("utf-8", errors="surrogateescape") for raw in paths.split(b"\0") if raw}))


def _changed(repo: Path, base: str) -> tuple[str, ...]:
    try:
        return protected_changes(repo, base)
    except subprocess.TimeoutExpired as err:
        message = f"comparing protected paths against the trusted base ran out of its {err.timeout:g}s setup limit; the gate was not run"
        raise VerifyError(message) from err
    except subprocess.CalledProcessError as err:
        message = "could not compare protected paths against the trusted base"
        raise VerifyError(message) from err


def verify(repo: Path, options: VerifyOptions = VerifyOptions()) -> GateResult:
    changed = _changed(repo, options.base)
    if changed:
        output = (
            "Protected paths changed: "
            + ", ".join(changed)
            + ". Restore them before running the gate; a task that needs to change them goes to the owner."
        )
        return GateResult("", "blocked", 0, (), output=output)
    if not options.lower:
        return _gate(repo, options)
    held = _lower(repo, options)
    result: GateResult | None = None
    try:
        result = _gate(repo, options)
    finally:
        if result is None or not result.ok or not held.entries:
            held.revert()
    if not result.ok or not held.entries:
        return result
    head = held.commit()
    trust.remember(head)
    return replace(result, lowered=held.entries, head=head)


def _lower(repo: Path, options: VerifyOptions) -> lowering.Held:
    def run(argv: tuple[str, ...]) -> int | None:
        if options.spawn is not None:
            return options.spawn(argv, repo)
        limit = _LOWER_LIMIT if options.timeout is None else min(options.timeout, _LOWER_LIMIT)
        code, _ = repo_box.run(
            argv,
            repo,
            options=repo_box.LaunchOptions(
                env=env_for("check", os.environ), timeout=limit, slot=options.slot, place=options.place, home=options.home
            ),
        )
        return code

    try:
        return lowering.apply(repo, base=options.base, run=run, git=git_command, snapshot=lambda: snapshot_tree(repo, ignored=True))
    except lowering.LoweringError as refused:
        message = f"recorded counts: {refused.reason}"
        raise VerifyError(message, final=not refused.retry) from refused


def _gate(repo: Path, options: VerifyOptions) -> GateResult:
    gate_dir = gate_directory(repo)
    summary = gate_dir / "summary.json"
    if summary.is_symlink():
        message = "the gate summary is a symlink"
        raise VerifyError(message)
    before = summary.stat().st_mtime_ns if summary.exists() else 0
    snapshot = snapshot_tree(repo)
    started = int(time.time() if options.clock is None else options.clock())
    with options.watch or contextlib.nullcontext():
        code, output = (
            (options.spawn(GATE, repo), "")
            if options.spawn is not None
            else repo_box.run(
                GATE,
                repo,
                options=repo_box.LaunchOptions(
                    env=env_for("check", os.environ), timeout=options.timeout, slot=options.slot, place=options.place, home=options.home
                ),
            )
        )
    output = output[-_STEP_CHARS:]
    if code == _BOX_DENIED:
        raise VerifyError(output or "the gate could not start", output)
    if code is None:
        message = f"the gate ran past its {options.timeout}s limit and was stopped; its logs so far are in {gate_dir}"
        raise VerifyError(message, output, timed_out=True)
    after = snapshot_tree(repo)
    if after != snapshot:
        moved = sorted(name for name in snapshot.keys() | after.keys() if snapshot.get(name) != after.get(name))
        message = f"the tree changed while the gate ran ({', '.join(moved)}); its result is not for the code being verified"
        raise VerifyError(message, output)
    if not summary.exists() or summary.stat().st_mtime_ns == before:
        message = f"the gate left no new summary in {gate_dir} (exit {code})"
        raise VerifyError(message, output)
    if summary.is_symlink():
        message = "the gate summary is a symlink"
        raise VerifyError(message)
    result = read_summary(summary.read_text(encoding="utf-8"))
    if result.started is not None and result.started < started:
        message = "the summary's run started before this gate; its result is not for this run"
        raise VerifyError(message, output)
    steps = tuple(replace(step, log=str(repo / step.log)) if step.log else step for step in result.steps)
    return replace(result, steps=tuple(_confined(step, gate_dir) for step in steps), exit_code=code, output=output)
