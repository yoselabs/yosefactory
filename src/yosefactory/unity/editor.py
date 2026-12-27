"""Start a Unity Editor in batch mode and judge the run from what it left behind, never from its exit code alone.

Every verdict is one of three: ``pass``; ``fail`` (the work is wrong: compiler errors, failing tests) to hand back to whoever
wrote it; ``error`` (licence, a second Editor, a timeout, a crash, no proof) which says nothing about the work. The strings
matched in the log are Unity 6.x's, kept in one table: ``confirm.py`` confirms them on a real Editor.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["EDITOR_ENV", "ERROR", "FAIL", "PASS", "PROBE", "Editor", "Failure", "Outcome", "Project", "UnityError"]
__all__ += ["editor_for", "find_project", "launch", "render", "scan"]

EDITOR_ENV = "YOSE_UNITY"
HUB = Path("/Applications/Unity/Hub/Editor")
PROBE = Path("Assets") / "YoseFactoryProbe" / "Editor" / "YoseProbe.cs"  # one top folder of ours: two ignore lines keep it out of commits
PASS, FAIL, ERROR = "pass", "fail", "error"

_MAX_XML = 64 * 1024 * 1024
_SHOWN = 20
_PNG = b"\x89PNG\r\n\x1a\n"
# In priority order: a licence or lock failure explains every later line of the log.
_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("licence", re.compile(r"No valid Unity Editor license|No valid entitlement found|Acquiring license failed")),
    ("locked", re.compile(r"another Unity instance is running with this project open|Multiple Unity instances cannot open")),
    ("compile", re.compile(r"error CS\d+|Scripts have compiler errors")),
    ("abort", re.compile(r"Aborting batchmode due to")),
)
_COMPILE_LINE = re.compile(r"^.*\berror CS\d+.*$", re.MULTILINE)

type Launch = Callable[[tuple[str, ...], Mapping[str, str], float], int | None]


class UnityError(Exception):
    """Nothing was started: the project, its Editor or the slot is not in a state to run."""


@dataclass(frozen=True, slots=True)
class Project:
    """A Unity project folder and the Editor version it asks for."""

    root: Path
    version: str


@dataclass(frozen=True, slots=True)
class Failure:
    name: str
    message: str


@dataclass(frozen=True, slots=True)
class Outcome:
    """One Editor run as judged. ``kind`` names the reason when it is not a pass; ``proof`` says what a pass rests on."""

    verb: str
    verdict: str
    kind: str
    seconds: float
    exit_code: int | None
    log: str
    errors: tuple[str, ...] = ()
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    failures: tuple[Failure, ...] = ()
    evidence: str = ""
    proof: str = ""

    @property
    def ok(self) -> bool:
        return self.verdict == PASS


def find_project(root: Path) -> Project:
    """The Unity project at ``root``, by its ``ProjectSettings/ProjectVersion.txt``."""
    root = root.resolve()
    try:
        text = (root / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
    except OSError as exc:
        message = f"{root} is not a Unity project (no ProjectSettings/ProjectVersion.txt)"
        raise UnityError(message) from exc
    found = re.search(r"^m_EditorVersion:\s*(\S+)", text, re.MULTILINE)
    if found is None:
        message = f"{root}: ProjectVersion.txt names no m_EditorVersion"
        raise UnityError(message)
    return Project(root, found.group(1))


def editor_for(project: Project, ambient: Mapping[str, str]) -> Path:
    """The Editor binary for the project's version: ``$YOSE_UNITY`` when set, else the Hub's install folder on macOS."""
    binary = Path(ambient[EDITOR_ENV]) if ambient.get(EDITOR_ENV) else HUB / project.version / "Unity.app" / "Contents" / "MacOS" / "Unity"
    if not binary.is_file():
        message = f"no Unity Editor {project.version} at {binary}; install it (`unity install {project.version}`) or set {EDITOR_ENV}"
        raise UnityError(message)
    return binary


def launch(argv: tuple[str, ...], env: Mapping[str, str], timeout: float) -> int | None:
    """Run ``argv`` to its exit from outside the project folder; at ``timeout`` kill its whole process group and return None."""
    with subprocess.Popen(
        argv,
        cwd=tempfile.gettempdir(),
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as proc:
        try:
            return proc.wait(timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return None


def scan(log: str) -> tuple[str, tuple[str, ...]]:
    """The first kind of trouble a log shows (``""`` for none) and its distinct compiler error lines."""
    kind = next((name for name, pattern in _MARKERS if pattern.search(log)), "")
    errors = tuple(dict.fromkeys(line.strip() for line in _COMPILE_LINE.findall(log)))
    return kind, errors


@dataclass(frozen=True, slots=True)
class _Ran:
    code: int | None
    seconds: float
    log: Path
    nonce: str


@dataclass(frozen=True, slots=True)
class Editor:
    """One project's Editor command. ``out`` receives logs, results and proofs; ``target`` is passed as ``-buildTarget``."""

    project: Project
    binary: Path
    env: Mapping[str, str]
    out: Path
    target: str = ""
    workers: int = 0
    launch: Launch = launch

    def compile(self, timeout: float) -> Outcome:
        """Open the project, let it import and compile, quit. With the probe in the project a pass needs its proof."""
        probe = (self.project.root / PROBE).is_file()
        proof = self.out / f"compile-{secrets.token_hex(6)}.json"
        extra = ("-executeMethod", "YoseFactory.Probe.Ready", "-yoseOut", str(proof)) if probe else ()
        ran = self._start("compile", ("-quit", "-nographics", *extra), timeout)
        judged = self._common("compile", ran, allowed=(0,))
        if judged is not None:
            return judged
        if probe and not _proved(proof, ran.nonce):
            return self._outcome("compile", ERROR, "no-proof", ran)
        return self._outcome("compile", PASS, "", ran, proof="probe" if probe else "exit")

    def tests(self, platform: str, timeout: float, *, only: str = "") -> Outcome:
        """Run the Test Framework for ``EditMode`` or ``PlayMode`` and read its NUnit result file; no result is never a pass."""
        if platform not in {"EditMode", "PlayMode"}:
            message = f"platform must be EditMode or PlayMode, not {platform!r}"
            raise UnityError(message)
        verb = f"test-{platform.lower()}"
        results = self.out / f"{verb}-{secrets.token_hex(6)}.xml"
        extra = ["-runTests", "-testPlatform", platform, "-testResults", str(results)]  # -quit is not supported with -runTests
        extra += ["-nographics"] if platform == "EditMode" else []
        extra += ["-testFilter", only] if only else []
        ran = self._start(verb, tuple(extra), timeout)
        judged = self._common(verb, ran, allowed=(0, 2))
        if judged is not None:
            return judged
        read = _results(results)
        if read is None:
            return self._outcome(verb, ERROR, "no-results", ran)
        counts, failures = read
        if counts["total"] == 0:
            return self._outcome(verb, ERROR, "no-tests", ran, evidence=str(results), **counts)
        if counts["failed"] or failures:
            return self._outcome(verb, FAIL, "tests", ran, failures=failures, evidence=str(results), **counts)
        if ran.code != 0:  # every test passed and the Editor still exited non-zero: something outside the tests broke
            return self._outcome(verb, ERROR, "abort", ran, evidence=str(results), **counts)
        return self._outcome(verb, PASS, "", ran, evidence=str(results), proof="results", **counts)

    def shot(self, png: Path, timeout: float, *, scene: str = "") -> Outcome:
        """Render a scene's camera to ``png`` through the probe; needs a graphics device, so no ``-nographics``."""
        if not (self.project.root / PROBE).is_file():
            message = f"a screenshot needs the probe at {PROBE} in the project"
            raise UnityError(message)
        png.unlink(missing_ok=True)
        extra = ["-quit", "-executeMethod", "YoseFactory.Probe.Shot", "-yoseOut", str(png)]
        extra += ["-yoseScene", scene] if scene else []
        ran = self._start("shot", tuple(extra), timeout)
        judged = self._common("shot", ran, allowed=(0,))
        if judged is not None:
            return judged
        if not (png.is_file() and png.read_bytes()[: len(_PNG)] == _PNG):
            return self._outcome("shot", ERROR, "no-evidence", ran)
        return self._outcome("shot", PASS, "", ran, evidence=str(png), proof="file")

    def _start(self, verb: str, extra: tuple[str, ...], timeout: float) -> _Ran:
        self.out.mkdir(parents=True, exist_ok=True)
        nonce = secrets.token_hex(8)
        log = self.out / f"{verb}-{nonce}.log"
        argv = [str(self.binary), "-batchmode", "-projectPath", str(self.project.root), "-logFile", str(log), "-yoseNonce", nonce]
        argv += ["-buildTarget", self.target] if self.target else []
        argv += ["-job-worker-count", str(self.workers)] if self.workers else []
        started = time.monotonic()
        code = self.launch((*argv, *extra), self.env, timeout)
        return _Ran(code, round(time.monotonic() - started, 1), log, nonce)

    def _common(self, verb: str, ran: _Ran, *, allowed: tuple[int, ...]) -> Outcome | None:
        """What the log and the exit decide by themselves, whatever the verb; None when the verb's own evidence must decide."""
        try:
            text = ran.log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        kind, errors = scan(text)
        if kind in {"licence", "locked"}:
            return self._outcome(verb, ERROR, kind, ran)
        if kind == "compile":  # checked before the exit code: Unity has exited 0 with compiler errors
            return self._outcome(verb, FAIL, "compile", ran, errors=errors)
        if ran.code is None:
            return self._outcome(verb, ERROR, "timeout", ran)
        if ran.code < 0:
            return self._outcome(verb, ERROR, "crash", ran)
        if kind == "abort" or ran.code not in allowed:
            return self._outcome(verb, ERROR, "abort", ran)
        return None

    def _outcome(self, verb: str, verdict: str, kind: str, ran: _Ran, **more: object) -> Outcome:
        return Outcome(verb, verdict, kind, ran.seconds, ran.code, str(ran.log), **more)  # pyrefly: ignore[bad-argument-type]


def _proved(proof: Path, nonce: str) -> bool:
    """True when the probe wrote this launch's nonce after import and compile ended cleanly."""
    try:
        said = json.loads(proof.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(said, dict) and said.get("nonce") == nonce and said.get("compiling") is False and said.get("failed") is False


def _results(path: Path) -> tuple[dict[str, int], tuple[Failure, ...]] | None:
    """Counts and failed cases of an NUnit 3 result file; None when it is missing, too large or not a test run."""
    try:
        if path.stat().st_size > _MAX_XML:
            return None
        root = ET.parse(path).getroot()  # noqa: S314 - see the import
    except (OSError, ET.ParseError):
        return None
    if root.tag != "test-run":
        return None
    try:
        counts = {name: int(root.get(name, "0")) for name in ("total", "passed", "failed", "skipped")}
        counts["failed"] += int(root.get("inconclusive", "0"))
    except ValueError:
        return None
    failures = tuple(
        Failure(case.get("fullname") or case.get("name") or "?", (case.findtext("failure/message") or "").strip())
        for case in root.iter("test-case")
        if case.get("result") in {"Failed", "Inconclusive"}
    )
    return counts, failures


def render(outcome: Outcome, *, shown: int = _SHOWN) -> str:
    """The few lines an agent needs: the verdict, then only what failed. The full log stays on disk at ``outcome.log``."""
    head = f"unity {outcome.verb}: {outcome.verdict}" + (f" ({outcome.kind})" if outcome.kind else "") + f" in {outcome.seconds}s"
    lines = [head]
    if outcome.total:
        lines.append(f"tests: {outcome.passed} passed, {outcome.failed} failed, {outcome.skipped} skipped of {outcome.total}")
    lines += list(outcome.errors[:shown])
    for failure in outcome.failures[:shown]:
        first = "\n    ".join(failure.message.splitlines()[:4])
        lines.append(f"FAILED {failure.name}\n    {first}".rstrip())
    hidden = max(len(outcome.errors), len(outcome.failures)) - shown
    if hidden > 0:
        lines.append(f"... {hidden} more in {outcome.log}")
    if outcome.verdict == ERROR:
        lines.append(f"This says nothing about the change: the run itself did not hold ({outcome.kind}). Log: {outcome.log}")
    return "\n".join(lines)
