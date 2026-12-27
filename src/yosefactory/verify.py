"""Verification: run the repo's gate through blueprint (`just check`) and read the result it leaves, instead of running tests here."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["GateResult", "StepResult", "VerifyError", "failure_report", "read_summary", "verify"]

GATE = ("uv", "run", "just", "check")
_TAIL = 40


class VerifyError(Exception):
    """The gate left no readable result for this run."""


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    status: str
    why: str
    seconds: float
    log: str


@dataclass(frozen=True, slots=True)
class GateResult:
    """One gate run as blueprint recorded it: ``state`` is its verdict, ``steps`` are in the order blueprint listed them."""

    run: str
    state: str
    seconds: float
    steps: tuple[StepResult, ...]
    exit_code: int | None = None

    @property
    def ok(self) -> bool:
        """Green needs an ok summary, no failed step, and exit 0: ``check-extra`` runs after the summarized steps."""
        return self.state == "ok" and not self.failed and self.exit_code in {None, 0}

    @property
    def failed(self) -> tuple[StepResult, ...]:
        return tuple(step for step in self.steps if step.status.lower() == "fail")  # gate-runner writes FAIL


def read_summary(text: str) -> GateResult:
    """Parse a gate ``summary.json``; anything missing or mistyped is a :class:`VerifyError`, never a guess."""
    try:
        raw = json.loads(text)
        steps = tuple(
            StepResult(str(s["step"]), str(s["status"]), str(s.get("why", "")), float(s.get("seconds", 0)), str(s.get("log", "")))
            for s in raw["steps"].values()
        )
        return GateResult(str(raw["run"]), str(raw["state"]), float(raw.get("seconds", 0)), steps)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        message = f"unreadable gate summary ({type(exc).__name__}: {exc})"
        raise VerifyError(message) from exc


def failure_report(result: GateResult, *, lines: int = _TAIL) -> str:
    """What a failed gate tells the next attempt: each failed step, why, and the tail of its log."""
    parts: list[str] = []
    if result.exit_code not in {None, 0} and result.state == "ok" and not result.failed:
        parts.append(f"## gate: exit {result.exit_code} after an ok summary (a check outside the summarized steps failed)")
    for step in result.failed:
        tail = ""
        if step.log:
            try:
                tail = "\n".join(Path(step.log).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
            except OSError:
                tail = "(log unreadable)"
        parts.append(f"## {step.name}: {step.status} ({step.why})\n{tail}".rstrip())
    return "\n\n".join(parts)


def _spawn(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str]) -> int:
    return subprocess.run(argv, cwd=cwd, env=env, check=False).returncode


def _gate_dir(repo: Path) -> Path:
    out = subprocess.run(("git", "rev-parse", "--absolute-git-dir"), cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    return Path(out) / "gate-logs"


def _snapshot(repo: Path) -> str:
    """HEAD plus a hash of the tracked changes: what a gate run is a verdict on."""
    head = subprocess.run(("git", "rev-parse", "HEAD"), cwd=repo, check=False, capture_output=True, text=True).stdout.strip()
    diff = subprocess.run(("git", "diff", "HEAD"), cwd=repo, check=False, capture_output=True).stdout
    return f"{head}:{hashlib.sha256(diff).hexdigest()}"


def verify(repo: Path, *, spawn: Callable[[tuple[str, ...], Path, Mapping[str, str]], int] = _spawn) -> GateResult:
    """Run the gate in ``repo`` and return the result blueprint recorded for that run.

    A run counts only if its ``summary.json`` is newer than the moment the gate started: a result left by an earlier run is
    never read as this one. Green needs exit 0 (``check-extra`` runs after the summary).
    A gate with no new result, or one that ran while HEAD or the tracked files changed, is a :class:`VerifyError`.

    The gate gets the ``check`` environment (no credentials, no ssh agent), not the caller's.
    """
    gate_dir = _gate_dir(repo)
    summary = gate_dir / "summary.json"
    before = summary.stat().st_mtime_ns if summary.exists() else 0
    snapshot = _snapshot(repo)
    code = spawn(GATE, repo, env_for("check", os.environ))
    if _snapshot(repo) != snapshot:
        message = "the tree changed while the gate ran; its result is not for the code being verified"
        raise VerifyError(message)
    if not summary.exists() or summary.stat().st_mtime_ns == before:
        message = f"the gate left no new summary in {gate_dir}"
        raise VerifyError(message)
    return replace(read_summary(summary.read_text(encoding="utf-8")), exit_code=code)
