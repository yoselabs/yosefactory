"""Verification: run the repo's gate through blueprint (`just check`) and read the result it leaves, instead of running tests here."""

from __future__ import annotations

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

from yosefactory import proc, protected, repo_box
from yosefactory.git_env import for_repo
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable

    from yosefactory.place import Place

__all__ = ["GateResult", "StepResult", "VerifyError", "failure_report", "proc", "read_summary", "verify"]

GATE = ("uv", "run", "just", "check")
_TAIL = 40
_STEP_CHARS = 3000
_GREEN = frozenset({"pass", "skipped"})

type Spawn = Callable[[tuple[str, ...], Path], int]


class VerifyError(Exception):
    """The gate left no readable result for this run; ``output`` is the tail of what the gate itself printed."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    status: str
    why: str
    seconds: float
    log: str


@dataclass(frozen=True, slots=True)
class GateResult:
    """One gate run as blueprint recorded it: ``state`` is its verdict, ``steps`` are in the order blueprint listed them.

    ``exit_code`` is the gate command's own; a summary read without it is never green. ``output`` is the tail of what the
    gate printed, kept for a red gate that names no failed step.
    """

    run: str
    state: str
    seconds: float
    steps: tuple[StepResult, ...]
    exit_code: int | None = None
    output: str = ""
    started: float | None = None

    @property
    def ok(self) -> bool:
        """Green needs an ok summary, at least one step that really passed (all skipped is not green), every step passed or
        skipped, and exit 0 (``check-extra`` runs after the summarized steps).
        A step left running, pending or stopped judged nothing, so it is not green."""
        return self.state == "ok" and self.ran and not self.unjudged and not self.failed and self.exit_code == 0

    @property
    def ran(self) -> bool:
        """At least one step passed. A gate whose every step was skipped checked nothing, so it is never green."""
        return any(step.status.lower() == "pass" for step in self.steps)

    @property
    def failed(self) -> tuple[StepResult, ...]:
        return tuple(step for step in self.steps if step.status.lower() == "fail")  # gate-runner writes FAIL

    @property
    def unjudged(self) -> tuple[StepResult, ...]:
        """Steps that neither passed nor failed: running, pending or stopped when the gate ended."""
        return tuple(step for step in self.steps if step.status.lower() not in _GREEN | {"fail"})


def read_summary(text: str) -> GateResult:
    """Parse a gate ``summary.json``; anything missing or mistyped is a :class:`VerifyError`, never a guess."""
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
    """What a gate that is not green tells the next attempt; empty only for a green gate.

    The first line names the verdict and every failed step, so a reader that keeps only the start still knows what failed.
    Then each failed step with why and the tail of its log, at most ``lines`` lines and ``chars`` characters each. A red gate
    with no failed step (interrupted, busy, killed, stopped early) gets the tail of the gate's own output instead.
    """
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


def _git(repo: Path, *args: str, check: bool = False) -> bytes:
    """git as the factory runs it in a checkout an agent wrote in: no hook and no fsmonitor from that checkout's config."""
    env = for_repo()
    env.update(git_porcelain.hardened_env(env))
    return subprocess.run(("git", *args), cwd=repo, env=env, check=check, capture_output=True).stdout


def _gate_dir(repo: Path) -> Path:
    folder = Path(_git(repo, "rev-parse", "--absolute-git-dir", check=True).decode().strip()) / "gate-logs"
    if folder.is_symlink():
        message = "the gate folder is a symlink"
        raise VerifyError(message)
    return folder


def _confined(step: StepResult, folder: Path) -> StepResult:
    """The step with its log kept only when it is a regular file, not a link, inside ``folder``: the gate's own code names the log,
    and what is read from it goes into prompts and reports."""
    path = Path(step.log)
    if not step.log or (not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(folder.resolve())):
        return step
    return replace(step, log="", why=f"{step.why} (log outside the gate folder, not read)".strip())


def _snapshot(repo: Path) -> dict[str, str]:
    """What a gate run is a verdict on: HEAD and the content of every file that differs from it, untracked ones included."""
    listed = _git(repo, "ls-files", "-z", "--modified", "--deleted", "--others", "--exclude-standard")
    staged = _git(repo, "diff", "--cached", "--name-only", "-z")
    state = {"HEAD": _git(repo, "rev-parse", "HEAD").decode().strip()}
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


def _protected_changes(repo: Path, base: str) -> tuple[str, ...]:
    paths = b""
    for refs in ((base, "HEAD"), ("--cached",), ()):
        paths += _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", *refs, "--", check=True)
    paths += _git(repo, "ls-files", "--others", "--exclude-standard", "-z", check=True)
    # Include ignored files, pruning installed dependencies and the pool's nested checkouts before walking them.
    paths += _git(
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


def verify(
    repo: Path,
    *,
    base: str = "HEAD",
    spawn: Spawn | None = None,
    timeout: float | None = None,
    slot: Path | None = None,
    place: Place | None = None,
    home: Path | None = None,
) -> GateResult:
    """Run the gate in ``repo`` and return the result blueprint recorded for that run.

    Protected paths changed since the trusted ``base`` block the gate before any checkout code runs. The caller must supply
    the run's starting commit when agents can commit; the bare-call default only checks changes since HEAD.

    A run needs a changed ``summary.json`` whose ``started`` is not before this gate (to whole seconds).
    Older test producers without ``started`` use only the changed-mtime check. Green needs exit 0 (``check-extra`` runs
    after the summary). What the gate prints is captured,
    never passed to this process's stdout (the MCP stream, the command line's JSON). A gate with no new result, one that
    ran past ``timeout`` seconds (its process group is killed), or one that ran while HEAD or a changed or untracked file
    moved is a :class:`VerifyError` naming the cause. ``spawn`` replaces the real gate command in tests;
    ``slot`` notes the gate as a writer of that slot while it runs.

    A step's log is kept only when it is a regular file inside the gate's own folder. The gate gets the ``check``
    environment (no credentials, no ssh agent), not the caller's.
    """
    try:
        changed = _protected_changes(repo, base)
    except subprocess.CalledProcessError as err:
        message = "could not compare protected paths against the trusted base"
        raise VerifyError(message) from err
    if changed:
        output = (
            "Protected paths changed: "
            + ", ".join(changed)
            + ". Restore them before running the gate; a task that needs to change them goes to the owner."
        )
        return GateResult("", "blocked", 0, (), output=output)
    gate_dir = _gate_dir(repo)
    summary = gate_dir / "summary.json"
    if summary.is_symlink():
        message = "the gate summary is a symlink"
        raise VerifyError(message)
    before = summary.stat().st_mtime_ns if summary.exists() else 0
    snapshot = _snapshot(repo)
    started = int(time.time())  # gate-runner truncates its start to whole seconds
    code, output = (
        (spawn(GATE, repo), "")
        if spawn is not None
        else repo_box.run(GATE, repo, env=env_for("check", os.environ), timeout=timeout, slot=slot, place=place, home=home)
    )
    output = output[-_STEP_CHARS:]
    if code == 126:
        raise VerifyError(output or "the gate could not start", output)
    if code is None:
        message = f"the gate ran past its {timeout}s limit and was stopped"
        raise VerifyError(message, output)
    after = _snapshot(repo)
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
    steps = tuple(replace(step, log=str(repo / step.log)) if step.log else step for step in result.steps)  # absolute paths stay as they are
    return replace(result, steps=tuple(_confined(step, gate_dir) for step in steps), exit_code=code, output=output)
